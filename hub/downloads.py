"""Torrents, usenet queue and the Sonarr/Radarr import queue."""
import time
import re
import urllib.parse
from .settings import CFG
from .util import ApiError, cached, bust, gather, failed
from .clients import arr, sab, qbit, _poster
from .overview import transfer


# ---------------------------------------------------------------- downloads

def _tracker_host(url):
    try:
        return urllib.parse.urlparse(url).hostname or ""
    except ValueError:
        return ""


def torrents():
    keep = ("hash", "name", "state", "progress", "dlspeed", "upspeed", "size", "eta", "category", "ratio",
            "seeding_time", "added_on", "private", "num_seeds", "num_leechs", "uploaded", "amount_left", "tags",
            "last_activity", "completion_on")
    out = []
    for t in qbit("torrents/info"):
        row = {k: t.get(k) for k in keep}
        row["tracker"] = _tracker_host(t.get("tracker") or "")
        out.append(row)
    return out


def sab_queue():
    q = sab("queue")["queue"]
    slots = [{"id": s["nzo_id"], "name": s["filename"], "status": s["status"], "cat": s.get("cat"),
              "progress": float(s.get("percentage") or 0) / 100, "size": int(float(s.get("mb") or 0) * 1048576),
              "left": int(float(s.get("mbleft") or 0) * 1048576), "timeleft": s.get("timeleft")} for s in q.get("slots", [])]
    return {"paused": bool(q.get("paused")), "speed": int(float(q.get("kbpersec") or 0) * 1024),
            "timeleft": q.get("timeleft"), "slots": slots}


def arr_queue():
    def one(app):
        inc = ({"includeSeries": "true", "includeEpisode": "true", "includeUnknownSeriesItems": "true"} if app == "sonarr"
               else {"includeMovie": "true", "includeUnknownMovieItems": "true"})
        rows = []
        for r in arr(app, "queue", params={"pageSize": 500, **inc}).get("records", []):
            if app == "sonarr":
                title = (r.get("series") or {}).get("title") or r.get("title")
                poster = _poster((r.get("series") or {}).get("images"))
                ep = r.get("episode") or {}
                sub = f"S{ep.get('seasonNumber', 0):02d}E{ep.get('episodeNumber', 0):02d} · {ep.get('title', '')}" if ep else ""
            else:
                mv = r.get("movie") or {}
                title = f"{mv['title']} ({mv.get('year')})" if mv else r.get("title")
                poster = _poster(mv.get("images"))
                sub = ""
            msgs = [m for sm in r.get("statusMessages") or [] for m in ([sm.get("title")] + (sm.get("messages") or [])) if m]
            if r.get("errorMessage"):
                msgs.insert(0, r["errorMessage"])
            rows.append({"app": app, "id": r["id"], "title": title, "sub": sub, "release": r.get("title"),
                         "status": r.get("status"), "tracked": r.get("trackedDownloadStatus"),
                         "state": r.get("trackedDownloadState"), "messages": msgs[:6],
                         "size": r.get("size"), "left": r.get("sizeleft"), "timeleft": r.get("timeleft"),
                         "protocol": r.get("protocol"), "client": r.get("downloadClient"), "downloadId": r.get("downloadId"),
                         "quality": ((r.get("quality") or {}).get("quality") or {}).get("name"), "poster": poster})
        return rows
    res = gather({"sonarr": lambda: one("sonarr"), "radarr": lambda: one("radarr")})
    items, errors = [], {}
    for app, r in res.items():
        if failed(r):
            errors[app] = r["error"]
        else:
            items += r
    return {"items": items, "errors": errors}


def downloads():
    return gather({"torrents": lambda: cached("dl-torrents", 3, torrents),
                   "sab": lambda: cached("dl-sab", 3, sab_queue),
                   "queue": lambda: cached("dl-queue", 5, arr_queue),
                   "transfer": lambda: cached("ov-transfer", 3, transfer)})


def torrent_action(body):
    action, hashes = body.get("action"), body.get("hashes") or []
    if not hashes or not all(re.fullmatch(r"[0-9a-fA-F]{40,64}", h) for h in hashes):
        raise ApiError("no valid torrents selected", 400)
    joined = "|".join(hashes)
    if action in ("pause", "resume"):
        new, old = ("stop", "pause") if action == "pause" else ("start", "resume")
        try:
            qbit(f"torrents/{new}", form={"hashes": joined})
        except ApiError as e:  # qBittorrent 4.x naming
            if "HTTP 404" not in str(e):
                raise
            qbit(f"torrents/{old}", form={"hashes": joined})
    elif action in ("recheck", "reannounce"):
        qbit(f"torrents/{action}", form={"hashes": joined})
    elif action == "delete":
        qbit("torrents/delete", form={"hashes": joined, "deleteFiles": "true" if body.get("deleteFiles") else "false"})
    else:
        raise ApiError("unknown action", 400)
    bust("dl-torrents", "ov-transfer")
    return {"ok": True, "count": len(hashes)}


def sab_action(body):
    action, nzo = body.get("action"), body.get("id")
    if action in ("pause_all", "resume_all"):
        sab("pause" if action == "pause_all" else "resume")
    elif action in ("pause", "resume") and nzo:
        sab("queue", name=action, value=nzo)
    elif action == "delete" and nzo:
        sab("queue", name="delete", value=nzo, del_files=1)
    else:
        raise ApiError("unknown action", 400)
    bust("dl-sab", "ov-transfer")
    return {"ok": True}


def queue_remove(body):
    app = body.get("app")
    if app not in ("sonarr", "radarr"):
        raise ApiError("unknown app", 400)
    arr(app, f"queue/{int(body['id'])}", method="DELETE", params={
        "removeFromClient": "true" if body.get("removeFromClient", True) else "false",
        "blocklist": "true" if body.get("blocklist") else "false",
        # with blocklisting, let Sonarr/Radarr look for another release straight away
        "skipRedownload": "false" if body.get("blocklist") else "true"})
    bust("dl-queue", "stuck")
    return {"ok": True}


# ---------------------------------------------------------------- stuck downloads

IMPORT_STATES = {"importBlocked", "importFailed", "importPending", "failedPending", "failed"}


def stuck_items():
    """Queue items that are not progressing. kind 'stalled' can be replaced safely; kind 'import' needs a look."""
    stall_h = float(CFG.get("stuck", {}).get("stall_hours", 6))
    res = gather({"queue": arr_queue, "torrents": lambda: qbit("torrents/info")})
    if failed(res["queue"]):
        raise ApiError(res["queue"]["error"])
    tor = {} if failed(res["torrents"]) else {t["hash"].lower(): t for t in res["torrents"]}
    now = time.time()
    out = []
    for q in res["queue"]["items"]:
        t = tor.get((q.get("downloadId") or "").lower())
        kind = reason = None
        if q.get("state") in IMPORT_STATES and (q.get("left") or 0) == 0:
            kind, reason = "import", (q["messages"][0] if q["messages"] else f"import {q['state']}")
        elif q.get("tracked") == "error":
            kind, reason = "stalled", (q["messages"][0] if q["messages"] else "download error")
        elif t:
            idle = now - max(t.get("last_activity") or 0, t.get("added_on") or 0)
            if t.get("state") in ("metaDL", "forcedMetaDL") and now - (t.get("added_on") or now) > 3600:
                kind, reason = "stalled", "no metadata after 1 h (no peers)"
            elif t.get("state") in ("error", "missingFiles"):
                kind, reason = "stalled", "torrent error"
            elif t.get("state") == "stalledDL" and (t.get("progress") or 0) < 1 and idle > stall_h * 3600:
                kind, reason = "stalled", f"no download activity for {round(idle / 3600)} h"
        if kind:
            out.append({**q, "kind": kind, "reason": reason, "private": bool(t and t.get("private")),
                        "progress": (t or {}).get("progress", 1 - (q.get("left") or 0) / (q.get("size") or 1))})
    return {"items": out, "stall_hours": stall_h, "auto": bool(CFG.get("stuck", {}).get("auto"))}


def replace_stuck(body):
    """Blocklist the release, remove it from the client and let Sonarr/Radarr search again."""
    return queue_remove({"app": body.get("app"), "id": body["id"], "blocklist": True, "removeFromClient": True})

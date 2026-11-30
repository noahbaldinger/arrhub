"""Home page data: service health, transfer, storage, streams, counts."""
import re
from datetime import datetime, timezone
from .settings import SVC, configured
from .util import ApiError, http, cached, gather, failed, _timed
from .clients import arr, bazarr, seerr, jellyfin, sab, qbit, svc
from .dockerops import containers


# ---------------------------------------------------------------- overview



def _check_arr(app):
    def run():
        st, ms = _timed(lambda: arr(app, "system/status"))
        health = arr(app, "health") or []
        return {"version": st.get("version"), "ms": ms,
                "issues": [{"level": h.get("type"), "text": h.get("message")} for h in health]}
    return run


def _check_bazarr():
    st, ms = _timed(lambda: bazarr("system/status"))
    issues = []
    try:
        for h in (bazarr("system/health") or {}).get("data", []):
            issues.append({"level": "warning", "text": f"{h.get('object')}: {h.get('issue')}"})
    except ApiError:
        pass
    return {"version": st["data"].get("bazarr_version"), "ms": ms, "issues": issues}


def _check_seerr():
    st, ms = _timed(lambda: seerr("status"))
    issues = []
    if st.get("restartRequired"):
        issues.append({"level": "warning", "text": "restart required"})
    if st.get("updateAvailable"):
        issues.append({"level": "notice", "text": "update available"})
    return {"version": st.get("version"), "ms": ms, "issues": issues}


def _check_sab():
    st, ms = _timed(lambda: sab("version"))
    issues = []
    try:
        for w in (sab("warnings") or {}).get("warnings", [])[-3:]:
            issues.append({"level": "warning", "text": re.sub(r"<[^>]+>", " ", str(w.get("text", w)))[:200]})
    except ApiError:
        pass
    return {"version": st.get("version"), "ms": ms, "issues": issues}


def _check_qbit():
    ver, ms = _timed(lambda: qbit("app/version"))
    info = qbit("transfer/info")
    issues = []
    if info.get("connection_status") != "connected":
        issues.append({"level": "error", "text": f"connection is {info.get('connection_status')} (port not reachable?)"})
    return {"version": str(ver).lstrip("v"), "ms": ms, "issues": issues}


def _check_jellyfin():
    st, ms = _timed(lambda: http("GET", f"{svc('jellyfin')['url']}/System/Info/Public")[0])
    return {"version": st.get("Version"), "ms": ms, "issues": []}


def _check_plain(name, path):
    def run():
        _, ms = _timed(lambda: http("GET", f"{svc(name)['url']}{path}", raw=True))
        return {"version": None, "ms": ms, "issues": []}
    return run


SERVICES = [
    # key, label, role, checker
    ("sonarr", "Sonarr", "TV", _check_arr("sonarr")),
    ("radarr", "Radarr", "Movies", _check_arr("radarr")),
    ("prowlarr", "Prowlarr", "Indexers", _check_arr("prowlarr")),
    ("bazarr", "Bazarr", "Subtitles", _check_bazarr),
    ("seerr", "Seerr", "Requests", _check_seerr),
    ("qbittorrent", "qBittorrent", "Torrents", _check_qbit),
    ("sabnzbd", "SABnzbd", "Usenet", _check_sab),
    ("jellyfin", "Jellyfin", "Media server", _check_jellyfin),
    ("wizarr", "Wizarr", "Invites", _check_plain("wizarr", "/health")),
    ("authentik", "Authentik", "Sign-in", _check_plain("authentik", "/-/health/live/")),
]


def service_status():
    res = gather({key: fn for key, _, _, fn in SERVICES if configured(key)})
    out = []
    for key, label, role, _ in SERVICES:
        if not configured(key):
            continue
        r = res[key]
        row = {"key": key, "label": label, "role": role, "port": SVC[key].get("port")}
        if failed(r):
            row.update(ok=False, error=r["error"], issues=[])
        else:
            row.update(ok=True, **r)
        out.append(row)
    return out


def disks():
    seen, out = set(), []
    for d in arr("radarr", "diskspace"):
        sig = (d["totalSpace"], d["freeSpace"] // (1 << 30))
        if sig in seen or not d["totalSpace"]:
            continue
        seen.add(sig)
        out.append({"path": d["path"], "free": d["freeSpace"], "total": d["totalSpace"]})
    return out


def transfer():
    def qb():
        i = qbit("transfer/info")
        return {"dl": i.get("dl_info_speed", 0), "up": i.get("up_info_speed", 0),
                "status": i.get("connection_status"), "ip": i.get("last_external_address_v4") or None,
                "session_dl": i.get("dl_info_data"), "session_up": i.get("up_info_data")}

    def sb():
        q = sab("queue", limit=0)["queue"]
        return {"dl": int(float(q.get("kbpersec") or 0) * 1024), "paused": bool(q.get("paused")),
                "left": int(float(q.get("mbleft") or 0) * 1048576), "count": q.get("noofslots_total", 0)}
    return gather({"qbittorrent": qb, "sabnzbd": sb})


def streams():
    out = []
    for s in jellyfin("Sessions?ActiveWithinSeconds=300") or []:
        it = s.get("NowPlayingItem")
        if not it:
            continue
        title = it.get("Name")
        if it.get("SeriesName"):
            ep = f"S{it.get('ParentIndexNumber', 0):02d}E{it.get('IndexNumber', 0):02d}"
            title = f"{it['SeriesName']} - {ep} - {it.get('Name')}"
        elif it.get("ProductionYear"):
            title = f"{title} ({it['ProductionYear']})"
        ps = s.get("PlayState", {})
        run = it.get("RunTimeTicks") or 0
        out.append({"user": s.get("UserName"), "client": s.get("Client"), "device": s.get("DeviceName"),
                    "title": title, "paused": bool(ps.get("IsPaused")), "method": ps.get("PlayMethod"),
                    "progress": (ps.get("PositionTicks") or 0) / run if run else 0})
    return out


def counts():
    def lib():
        c = cached("jf-counts", 300, lambda: jellyfin("Items/Counts"))
        return {"movies": c.get("MovieCount"), "series": c.get("SeriesCount"), "episodes": c.get("EpisodeCount")}
    tasks = {
        "library": lib,
        "missing_movies": lambda: arr("radarr", "wanted/missing", params={"pageSize": 1, "monitored": "true"})["totalRecords"],
        "missing_episodes": lambda: arr("sonarr", "wanted/missing", params={"pageSize": 1, "monitored": "true"})["totalRecords"],
        "queue_movies": lambda: arr("radarr", "queue/status"),
        "queue_episodes": lambda: arr("sonarr", "queue/status"),
        "requests": lambda: seerr("request/count"),
        "subtitles": lambda: bazarr("badges"),
    }
    return gather(tasks)


def overview():
    res = gather({
        "services": lambda: cached("ov-services", 8, service_status),
        "disks": lambda: cached("ov-disks", 60, disks),
        "transfer": lambda: cached("ov-transfer", 3, transfer),
        "streams": lambda: cached("ov-streams", 8, streams),
        "counts": lambda: cached("ov-counts", 20, counts),
        "containers": lambda: cached("containers-lite", 8, lambda: containers(stats=False)),
    })
    res["time"] = datetime.now(timezone.utc).isoformat()
    return res

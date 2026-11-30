"""Manual release search, library index & stats, subtitles (Bazarr), Jellyfin activity, Wizarr invites."""
import re
import urllib.parse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from .clients import arr, jellyfin, svc, _poster
from .settings import SVC
from .util import ApiError, http, cached, bust, gather, failed

# ---------------------------------------------------------------- manual release search


def _release(r, app):
    q = (r.get("quality") or {}).get("quality") or {}
    return {
        "guid": r.get("guid"), "indexerId": r.get("indexerId"), "indexer": (r.get("indexer") or "").replace(" (Prowlarr)", ""),
        "title": r.get("title"), "size": r.get("size"), "age": r.get("ageHours"), "protocol": r.get("protocol"),
        "seeders": r.get("seeders"), "leechers": r.get("leechers"), "quality": q.get("name"),
        "score": r.get("customFormatScore"), "approved": bool(r.get("approved")), "rejected": bool(r.get("rejected")),
        "rejections": r.get("rejections") or [], "group": r.get("releaseGroup"), "flags": r.get("indexerFlags"),
        "languages": [x.get("name") for x in r.get("languages") or []], "fullSeason": r.get("fullSeason"),
        "info": r.get("infoUrl") or r.get("commentUrl"), "app": app,
    }


def releases(q):
    app = q.get("app", [""])[0]
    if app == "radarr":
        params = {"movieId": int(q["movieId"][0])}
    elif app == "sonarr" and q.get("episodeId"):
        params = {"episodeId": int(q["episodeId"][0])}
    elif app == "sonarr":
        params = {"seriesId": int(q["seriesId"][0]), "seasonNumber": int(q["seasonNumber"][0])}
    else:
        raise ApiError("unknown app", 400)
    rows = [_release(r, app) for r in arr(app, "release", params=params, timeout=150) or []]
    rows.sort(key=lambda r: (not r["approved"], -(r["score"] or 0), -(r["seeders"] or 0), -(r["size"] or 0)))
    return {"items": rows}


def grab(body):
    app = body.get("app")
    if app not in ("sonarr", "radarr"):
        raise ApiError("unknown app", 400)
    arr(app, "release", "POST", body={"guid": str(body["guid"]), "indexerId": int(body["indexerId"])}, timeout=60)
    bust("dl-", "ov-")
    return {"ok": True}


# ---------------------------------------------------------------- library index & stats


def _library():
    def movies():
        out = []
        for m in arr("radarr", "movie", timeout=60):
            mf = m.get("movieFile") or {}
            out.append({"kind": "movie", "app": "radarr", "id": m["id"], "title": m.get("title"), "year": m.get("year"),
                        "poster": _poster(m.get("images")), "monitored": m.get("monitored"), "hasFile": bool(m.get("hasFile")),
                        "size": m.get("sizeOnDisk") or 0, "root": m.get("rootFolderPath") or "",
                        "quality": ((mf.get("quality") or {}).get("quality") or {}).get("name"),
                        "added": m.get("added"), "slug": m.get("titleSlug"), "status": m.get("status"),
                        "available": m.get("isAvailable"),
                        "release": m.get("digitalRelease") or m.get("physicalRelease") or m.get("inCinemas")})
        return out

    def series():
        out = []
        for s in arr("sonarr", "series", timeout=60):
            st = s.get("statistics") or {}
            out.append({"kind": "series", "app": "sonarr", "id": s["id"], "title": s.get("title"), "year": s.get("year"),
                        "poster": _poster(s.get("images")), "monitored": s.get("monitored"),
                        "hasFile": bool(st.get("episodeFileCount")), "size": st.get("sizeOnDisk") or 0,
                        "root": s.get("rootFolderPath") or "", "added": s.get("added"), "slug": s.get("titleSlug"),
                        "status": s.get("status"), "episodes": st.get("episodeFileCount") or 0,
                        "episodesTotal": st.get("episodeCount") or 0, "network": s.get("network"),
                        "nextAiring": s.get("nextAiring")})
        return out
    res = gather({"movies": movies, "series": series})
    return {k: ([] if failed(v) else v) for k, v in res.items()} | {"errors": {k: v["error"] for k, v in res.items() if failed(v)}}


def library():
    return cached("library", 300, _library)


def library_index(_q):
    lib = library()
    keep = ("kind", "app", "id", "title", "year", "poster", "hasFile", "monitored")
    return {"items": [{k: x[k] for k in keep} for x in lib["movies"] + lib["series"]], "errors": lib["errors"]}


def stats(_q):
    lib = library()
    items = lib["movies"] + lib["series"]
    roots = defaultdict(lambda: {"count": 0, "size": 0})
    for x in items:
        roots[x["root"].rstrip("/") or "?"]["count"] += 1
        roots[x["root"].rstrip("/") or "?"]["size"] += x["size"]
    quality = Counter(m["quality"] or "Unknown" for m in lib["movies"] if m["hasFile"])
    months = Counter()
    cutoff = datetime.now(timezone.utc) - timedelta(days=365)
    for x in items:
        try:
            d = datetime.fromisoformat((x.get("added") or "").replace("Z", "+00:00"))
        except ValueError:
            continue
        if d >= cutoff:
            months[d.strftime("%Y-%m")] += 1
    return {
        "totals": {"movies": len(lib["movies"]), "series": len(lib["series"]),
                   "movieSize": sum(m["size"] for m in lib["movies"]), "seriesSize": sum(s["size"] for s in lib["series"]),
                   "episodes": sum(s.get("episodes", 0) for s in lib["series"]),
                   "unmonitored": sum(1 for x in items if not x["monitored"]),
                   "missing": sum(1 for m in lib["movies"] if m["monitored"] and not m["hasFile"] and m.get("available"))},
        "roots": sorted(({"path": k, **v} for k, v in roots.items()), key=lambda r: -r["size"]),
        "quality": [{"name": k, "count": v} for k, v in quality.most_common()],
        "largest": sorted(({k: x[k] for k in ("kind", "app", "id", "title", "year", "poster", "size")} for x in items),
                          key=lambda r: -r["size"])[:15],
        "added": [{"month": m, "count": months[m]} for m in sorted(months)],
        "errors": lib["errors"],
    }


def item(q):
    app, iid = q.get("app", [""])[0], int(q.get("id", ["0"])[0])
    if app == "radarr":
        m = arr("radarr", f"movie/{iid}")
        mf = m.get("movieFile") or {}
        return {"kind": "movie", "app": app, "id": iid, "title": m.get("title"), "year": m.get("year"),
                "overview": m.get("overview"), "poster": _poster(m.get("images")), "fanart": _poster(m.get("images"), "fanart"),
                "monitored": m.get("monitored"), "hasFile": m.get("hasFile"), "size": m.get("sizeOnDisk"),
                "quality": ((mf.get("quality") or {}).get("quality") or {}).get("name"), "path": m.get("path"),
                "runtime": m.get("runtime"), "status": m.get("status"), "slug": m.get("titleSlug"),
                "genres": m.get("genres") or [], "studio": m.get("studio")}
    if app == "sonarr":
        s = arr("sonarr", f"series/{iid}")
        st = s.get("statistics") or {}
        seasons = [{"number": x["seasonNumber"], "monitored": x.get("monitored"),
                    "have": (x.get("statistics") or {}).get("episodeFileCount", 0),
                    "total": (x.get("statistics") or {}).get("episodeCount", 0)} for x in s.get("seasons") or []]
        return {"kind": "series", "app": app, "id": iid, "title": s.get("title"), "year": s.get("year"),
                "overview": s.get("overview"), "poster": _poster(s.get("images")), "fanart": _poster(s.get("images"), "fanart"),
                "monitored": s.get("monitored"), "size": st.get("sizeOnDisk"), "path": s.get("path"),
                "status": s.get("status"), "slug": s.get("titleSlug"), "network": s.get("network"),
                "genres": s.get("genres") or [], "seasons": seasons,
                "episodes": st.get("episodeFileCount"), "episodesTotal": st.get("episodeCount")}
    raise ApiError("unknown app", 400)


def item_search(body):
    app, iid = body.get("app"), int(body["id"])
    if app == "radarr":
        arr("radarr", "command", "POST", body={"name": "MoviesSearch", "movieIds": [iid]})
    elif app == "sonarr" and body.get("season") is not None:
        arr("sonarr", "command", "POST", body={"name": "SeasonSearch", "seriesId": iid, "seasonNumber": int(body["season"])})
    elif app == "sonarr":
        arr("sonarr", "command", "POST", body={"name": "SeriesSearch", "seriesId": iid})
    else:
        raise ApiError("unknown app", 400)
    return {"ok": True}


# ---------------------------------------------------------------- subtitles (Bazarr)


def _bazarr(method, path, params=None, timeout=20):
    s = svc("bazarr")
    url = f"{s['url']}/api/{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    return http(method, url, {"X-API-KEY": s["api_key"]}, timeout=timeout)[0]


def subtitles(_q):
    res = gather({"episodes": lambda: _bazarr("GET", "episodes/wanted", {"start": 0, "length": 100}),
                  "movies": lambda: _bazarr("GET", "movies/wanted", {"start": 0, "length": 100})})
    out = {}
    for key, r in res.items():
        if failed(r):
            out[key] = r
            continue
        rows = []
        for x in r.get("data", []):
            langs = [{"code": m.get("code2"), "name": m.get("name"), "forced": m.get("forced"), "hi": m.get("hi")}
                     for m in x.get("missing_subtitles") or []]
            if key == "episodes":
                rows.append({"kind": "episode", "seriesId": x.get("sonarrSeriesId"), "episodeId": x.get("sonarrEpisodeId"),
                             "title": x.get("seriesTitle"), "sub": f"{x.get('episode_number')} · {x.get('episodeTitle') or ''}",
                             "release": x.get("sceneName"), "missing": langs})
            else:
                rows.append({"kind": "movie", "radarrId": x.get("radarrId"), "title": x.get("title"),
                             "release": x.get("sceneName"), "missing": langs})
        out[key] = {"total": r.get("total", len(rows)), "items": rows}
    return out


def subtitle_search(body):
    if body.get("all") in ("series", "movies"):
        _bazarr("POST", "system/tasks", {"taskid": f"wanted_search_missing_subtitles_{body['all']}"})
        return {"ok": True}
    lang = str(body.get("language") or "")
    if not re.fullmatch(r"[a-z]{2,3}(-[A-Za-z]{2,4})?", lang):
        raise ApiError("bad language code", 400)
    flags = {"language": lang, "forced": str(bool(body.get("forced"))), "hi": str(bool(body.get("hi")))}
    if body.get("kind") == "episode":
        _bazarr("PATCH", "episodes/subtitles", {"seriesid": int(body["seriesId"]), "episodeid": int(body["episodeId"]), **flags}, timeout=120)
    elif body.get("kind") == "movie":
        _bazarr("PATCH", "movies/subtitles", {"radarrid": int(body["radarrId"]), **flags}, timeout=120)
    else:
        raise ApiError("unknown kind", 400)
    bust("ov-counts")
    return {"ok": True}


# ---------------------------------------------------------------- Jellyfin: recently added + who watched what

JF_ID = re.compile(r"[0-9a-f]{32}")


def jellyfin_feed(_q):
    def recent():
        r = jellyfin("Items?SortBy=DateCreated&SortOrder=Descending&Recursive=true&IncludeItemTypes=Movie,Episode"
                     "&Limit=30&Fields=DateCreated,ProductionYear&EnableTotalRecordCount=false", timeout=15)
        out, seen = [], set()
        for i in r.get("Items", []):
            if i.get("Type") == "Episode":
                key = i.get("SeriesId")
                if key in seen:
                    continue
                seen.add(key)
                out.append({"id": key, "title": i.get("SeriesName"), "added": i.get("DateCreated"), "kind": "series",
                            "sub": f"S{i.get('ParentIndexNumber', 0):02d}E{i.get('IndexNumber', 0):02d} · {i.get('Name')}"})
            else:
                out.append({"id": i.get("Id"), "title": i.get("Name"), "added": i.get("DateCreated"), "kind": "movie",
                            "sub": str(i.get("ProductionYear") or "")})
        return out[:20]

    def watched():
        r = jellyfin("System/ActivityLog/Entries?limit=200", timeout=15)
        out = []
        for e in r.get("Items", []):
            if e.get("Type") != "VideoPlaybackStopped":
                continue
            m = re.match(r"(.+?) has finished playing (.+) on (.+)$", e.get("Name") or "")
            if m:
                out.append({"user": m.group(1), "title": m.group(2), "device": m.group(3), "date": e.get("Date")})
        dedup, seen = [], set()
        for x in out:
            k = (x["user"], x["title"])
            if k not in seen:
                seen.add(k)
                dedup.append(x)
        return dedup[:20]
    return gather({"recent": lambda: cached("jf-recent", 120, recent), "watched": lambda: cached("jf-watched", 60, watched)})


def jellyfin_image(q):
    """Raw (bytes, content type) of an item's primary image, so the browser never talks to Jellyfin directly."""
    iid = q.get("id", [""])[0]
    if not JF_ID.fullmatch(iid):
        raise ApiError("bad id", 400)
    try:
        h = max(60, min(int(q.get("h", ["300"])[0]), 600))
    except ValueError:
        raise ApiError("bad height", 400) from None
    data, headers = http("GET", f"{svc('jellyfin')['url']}/Items/{iid}/Images/Primary?maxHeight={h}&quality=85", raw=True, timeout=15)
    return data, headers.get("Content-Type") or "image/jpeg"


# ---------------------------------------------------------------- Wizarr invites


def _invite_url(url, code):
    """Wizarr may return a relative link (/j/CODE); prefix the public Wizarr address from services.wizarr.link."""
    link = (SVC.get("wizarr") or {}).get("link", "").rstrip("/")
    if url and url.startswith("/"):
        return link + url if link else url
    return url or (f"{link}/j/{code}" if link and code else None)


def _wizarr(method, path, body=None):
    s = SVC.get("wizarr") or {}
    if not s.get("api_key"):
        raise ApiError("no Wizarr API key configured (services.wizarr.api_key)", 409)
    return http(method, f"{s['url']}/api/{path}", {"X-API-Key": s["api_key"]}, body=body, timeout=20)[0]


def invites(_q):
    if not (SVC.get("wizarr") or {}).get("api_key"):
        return {"configured": False}
    res = gather({"invites": lambda: _wizarr("GET", "invitations"), "servers": lambda: _wizarr("GET", "servers")})
    if failed(res["invites"]):
        raise ApiError(res["invites"]["error"])
    inv = res["invites"]
    inv = inv.get("invitations", inv) if isinstance(inv, dict) else inv
    servers = res["servers"] if not failed(res["servers"]) else []
    servers = servers.get("servers", servers) if isinstance(servers, dict) else servers
    rows = []
    for i in inv or []:
        rows.append({"id": i.get("id"), "code": i.get("code"), "used": i.get("used"), "expires": i.get("expires"),
                     "created": i.get("created"), "unlimited": i.get("unlimited"), "status": i.get("status"),
                     "url": _invite_url(i.get("url"), i.get("code")),
                     "usedBy": i.get("used_by") or i.get("used_by_username")})
    rows.sort(key=lambda r: r.get("created") or "", reverse=True)
    return {"configured": True, "invites": rows[:30], "servers": [{"id": s.get("id"), "name": s.get("name")} for s in servers or []]}


def invite_create(body):
    days = body.get("days")
    payload = {"expires_in_days": days if days in (1, 7, 30) else None, "unlimited": bool(body.get("unlimited", False)),
               "server_ids": [int(x) for x in body.get("server_ids") or []]}
    if not payload["server_ids"]:
        servers = invites({}).get("servers") or []
        payload["server_ids"] = [s["id"] for s in servers[:1]]
    res = _wizarr("POST", "invitations", body=payload)
    inv = (res or {}).get("invitation") or {}
    return {"ok": True, "url": _invite_url(inv.get("url"), inv.get("code")), "code": inv.get("code"), "expires": inv.get("expires")}


def invite_delete(body):
    _wizarr("DELETE", f"invitations/{int(body['id'])}")
    return {"ok": True}

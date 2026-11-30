"""Calendar, wanted, history, search & add, commands, requests and indexers."""
from datetime import datetime, timedelta, timezone
from .util import ApiError, POOL, cached, bust, gather, failed, iso
from .clients import arr, seerr, jellyfin, _poster


# ---------------------------------------------------------------- calendar / wanted / history

def calendar(days, start=None):
    """Default window: yesterday + `days`. With start=YYYY-MM-DD (month view) the window starts there."""
    days = max(1, min(int(days), 62))
    if start:
        start = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        end = start + timedelta(days=days)
    else:
        start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
        end = start + timedelta(days=days + 1)
    win = {"start": iso(start), "end": iso(end), "unmonitored": "false"}

    def tv():
        rows = []
        for e in arr("sonarr", "calendar", params={**win, "includeSeries": "true"}):
            rows.append({"app": "sonarr", "id": e["id"], "date": e.get("airDateUtc"),
                         "title": (e.get("series") or {}).get("title", "?"),
                         "sub": f"S{e.get('seasonNumber', 0):02d}E{e.get('episodeNumber', 0):02d} · {e.get('title', '')}",
                         "have": bool(e.get("hasFile")), "kind": "episode",
                         "poster": _poster((e.get("series") or {}).get("images"))})
        return rows

    def movies():
        rows = []
        for m in arr("radarr", "calendar", params=win):
            for field, kind in (("digitalRelease", "digital"), ("physicalRelease", "physical"), ("inCinemas", "cinema")):
                d = m.get(field)
                if d and win["start"] <= d <= win["end"]:
                    rows.append({"app": "radarr", "id": m["id"], "date": d, "title": f"{m['title']} ({m.get('year')})",
                                 "sub": {"digital": "Digital release", "physical": "Physical release", "cinema": "In cinemas"}[kind],
                                 "have": bool(m.get("hasFile")), "kind": kind, "poster": _poster(m.get("images"))})
        return rows
    res = gather({"sonarr": tv, "radarr": movies})
    items, errors = [], {}
    for app, r in res.items():
        if failed(r):
            errors[app] = r["error"]
        else:
            items += r
    items.sort(key=lambda x: x["date"] or "")
    return {"items": items, "errors": errors}


def wanted():
    def tv():
        r = arr("sonarr", "wanted/missing", params={"pageSize": 200, "monitored": "true", "includeSeries": "true",
                                                    "sortKey": "episodes.airDateUtc", "sortDirection": "descending"})
        return {"total": r["totalRecords"], "items": [
            {"app": "sonarr", "id": e["id"], "title": (e.get("series") or {}).get("title", "?"),
             "seriesId": e.get("seriesId"), "poster": _poster((e.get("series") or {}).get("images")),
             "sub": f"S{e.get('seasonNumber', 0):02d}E{e.get('episodeNumber', 0):02d} · {e.get('title', '')}",
             "date": e.get("airDateUtc")} for e in r["records"]]}

    def movies():
        r = arr("radarr", "wanted/missing", params={"pageSize": 200, "monitored": "true"})
        items = [{"app": "radarr", "id": m["id"], "title": f"{m['title']} ({m.get('year')})",
                  "sub": "Released" if m.get("isAvailable") else "Not released yet", "poster": _poster(m.get("images")),
                  "date": m.get("digitalRelease") or m.get("physicalRelease") or m.get("inCinemas")} for m in r["records"]]
        items.sort(key=lambda x: x["date"] or "", reverse=True)
        return {"total": r["totalRecords"], "items": items}
    return gather({"sonarr": tv, "radarr": movies})


def wanted_search(body):
    app, ids = body.get("app"), [int(i) for i in body.get("ids") or []]
    if not ids:
        raise ApiError("nothing selected", 400)
    if app == "sonarr":
        arr("sonarr", "command", "POST", body={"name": "EpisodeSearch", "episodeIds": ids})
    elif app == "radarr":
        arr("radarr", "command", "POST", body={"name": "MoviesSearch", "movieIds": ids})
    else:
        raise ApiError("unknown app", 400)
    return {"ok": True, "count": len(ids)}


EVENTS = {"grabbed": "Grabbed", "downloadFolderImported": "Imported", "downloadFailed": "Failed",
          "episodeFileDeleted": "Deleted", "movieFileDeleted": "Deleted", "episodeFileRenamed": "Renamed",
          "movieFileRenamed": "Renamed", "downloadIgnored": "Ignored", "seriesFolderImported": "Imported",
          "movieFolderImported": "Imported"}


def history():
    def one(app):
        inc = {"includeSeries": "true", "includeEpisode": "true"} if app == "sonarr" else {"includeMovie": "true"}
        rows = []
        for h in arr(app, "history", params={"pageSize": 60, "sortKey": "date", "sortDirection": "descending", **inc})["records"]:
            if app == "sonarr":
                ep = h.get("episode") or {}
                title = (h.get("series") or {}).get("title", "?")
                poster = _poster((h.get("series") or {}).get("images"))
                sub = f"S{ep.get('seasonNumber', 0):02d}E{ep.get('episodeNumber', 0):02d} · {ep.get('title', '')}" if ep else ""
            else:
                mv = h.get("movie") or {}
                title, sub = (f"{mv['title']} ({mv.get('year')})" if mv else "?"), ""
                poster = _poster(mv.get("images"))
            data = h.get("data") or {}
            rows.append({"app": app, "date": h.get("date"), "event": EVENTS.get(h.get("eventType"), h.get("eventType")),
                         "title": title, "sub": sub, "release": h.get("sourceTitle"),
                         "quality": ((h.get("quality") or {}).get("quality") or {}).get("name"),
                         "detail": data.get("message") or data.get("indexer") or data.get("downloadClientName") or "",
                         "poster": poster})
        return rows
    res = gather({"sonarr": lambda: one("sonarr"), "radarr": lambda: one("radarr")})
    items, errors = [], {}
    for app, r in res.items():
        if failed(r):
            errors[app] = r["error"]
        else:
            items += r
    items.sort(key=lambda x: x["date"] or "", reverse=True)
    return {"items": items[:100], "errors": errors}


# ---------------------------------------------------------------- search & add



def search(term):
    term = term.strip()
    if len(term) < 2:
        return {"movies": [], "series": []}

    def movies():
        return [{"kind": "movie", "id": m.get("tmdbId"), "title": m.get("title"), "year": m.get("year"),
                 "overview": (m.get("overview") or "")[:400], "poster": _poster(m.get("images")),
                 "fanart": _poster(m.get("images"), "fanart"), "inLibrary": bool(m.get("id")), "have": bool(m.get("hasFile")), "meta": m.get("studio") or "",
                 "runtime": m.get("runtime")} for m in arr("radarr", "movie/lookup", params={"term": term}, timeout=25)[:15]]

    def series():
        out = []
        for s in arr("sonarr", "series/lookup", params={"term": term}, timeout=25)[:15]:
            st = s.get("statistics") or {}
            out.append({"kind": "series", "id": s.get("tvdbId"), "title": s.get("title"), "year": s.get("year"),
                        "overview": (s.get("overview") or "")[:400], "poster": _poster(s.get("images")),
                        "fanart": _poster(s.get("images"), "fanart"), "inLibrary": bool(s.get("id")), "have": bool(st.get("episodeFileCount")),
                        "meta": " · ".join(x for x in [s.get("network"), f"{st.get('seasonCount') or len(s.get('seasons') or [])} seasons",
                                                       s.get("status")] if x),
                        "anime": s.get("seriesType") == "anime" or "Anime" in (s.get("genres") or []) or "Animation" in (s.get("genres") or []) and s.get("originalLanguage", {}).get("name") == "Japanese"})
        return out
    return gather({"movies": movies, "series": series})


def options():
    def one(app):
        return {"roots": [{"path": r["path"], "free": r.get("freeSpace")} for r in arr(app, "rootfolder")],
                "profiles": [{"id": p["id"], "name": p["name"]} for p in arr(app, "qualityprofile")]}
    return cached("options", 120, lambda: gather({"radarr": lambda: one("radarr"), "sonarr": lambda: one("sonarr")}))


def add(body):
    kind = body.get("kind")
    app = {"movie": "radarr", "series": "sonarr"}.get(kind)
    if not app:
        raise ApiError("unknown kind", 400)
    opts = options()[app]
    if failed(opts):
        raise ApiError(opts["error"])
    root, profile = body.get("root"), body.get("profileId")
    if root not in [r["path"] for r in opts["roots"]] or profile not in [p["id"] for p in opts["profiles"]]:
        raise ApiError("pick a root folder and quality profile", 400)
    ext = int(body["id"])
    if app == "radarr":
        found = arr("radarr", "movie/lookup", params={"term": f"tmdb:{ext}"}, timeout=25)
        item = next((m for m in found if m.get("tmdbId") == ext), None)
        if not item:
            raise ApiError("movie not found", 404)
        if item.get("id"):
            raise ApiError("already in Radarr", 409)
        item.update(qualityProfileId=profile, rootFolderPath=root, monitored=True,
                    minimumAvailability=body.get("availability") or "released",
                    addOptions={"searchForMovie": bool(body.get("search", True)), "monitor": "movieOnly"})
        res = arr("radarr", "movie", "POST", body=item, timeout=30)
    else:
        found = arr("sonarr", "series/lookup", params={"term": f"tvdb:{ext}"}, timeout=25)
        item = next((s for s in found if s.get("tvdbId") == ext), None)
        if not item:
            raise ApiError("series not found", 404)
        if item.get("id"):
            raise ApiError("already in Sonarr", 409)
        monitor = body.get("monitor") if body.get("monitor") in ("all", "future", "missing", "firstSeason", "lastSeason", "pilot", "none") else "all"
        stype = body.get("seriesType") if body.get("seriesType") in ("standard", "anime", "daily") else "standard"
        item.update(qualityProfileId=profile, rootFolderPath=root, monitored=True, seasonFolder=True, seriesType=stype,
                    addOptions={"monitor": monitor, "searchForMissingEpisodes": bool(body.get("search", True)),
                                "searchForCutoffUnmetEpisodes": False})
        res = arr("sonarr", "series", "POST", body=item, timeout=30)
    bust("ov-counts")
    return {"ok": True, "title": res.get("title"), "app": app}


# ---------------------------------------------------------------- commands

COMMANDS = {
    ("sonarr", "search_missing"): {"name": "MissingEpisodeSearch", "monitored": True},
    ("sonarr", "rss"): {"name": "RssSync"},
    ("sonarr", "refresh"): {"name": "RefreshSeries"},
    ("sonarr", "backup"): {"name": "Backup"},
    ("radarr", "search_missing"): {"name": "MissingMoviesSearch", "filterKey": "monitored", "filterValue": "true"},
    ("radarr", "rss"): {"name": "RssSync"},
    ("radarr", "refresh"): {"name": "RefreshMovie"},
    ("radarr", "backup"): {"name": "Backup"},
    ("prowlarr", "sync"): {"name": "ApplicationIndexerSync"},
    ("prowlarr", "backup"): {"name": "Backup"},
}


def command(body):
    app, name = body.get("app"), body.get("name")
    if (app, name) == ("jellyfin", "scan"):
        jellyfin("Library/Refresh", method="POST", timeout=15)
        return {"ok": True}
    payload = COMMANDS.get((app, name))
    if not payload:
        raise ApiError("unknown command", 400)
    arr(app, "command", "POST", body=payload, timeout=20)
    return {"ok": True}


# ---------------------------------------------------------------- requests (seerr)

REQ_STATUS = {1: "pending", 2: "approved", 3: "declined", 4: "failed", 5: "completed"}
MEDIA_STATUS = {1: "unknown", 2: "pending", 3: "processing", 4: "partially available", 5: "available", 6: "blocklisted", 7: "deleted"}


def _seerr_title(kind, tmdb):
    def fetch():
        d = seerr(f"{'movie' if kind == 'movie' else 'tv'}/{tmdb}", timeout=12)
        date = d.get("releaseDate") or d.get("firstAirDate") or ""
        return {"title": d.get("title") or d.get("name") or f"tmdb:{tmdb}", "year": date[:4],
                "poster": f"https://image.tmdb.org/t/p/w154{d['posterPath']}" if d.get("posterPath") else None}
    try:
        return cached(f"seerr-title-{kind}-{tmdb}", 86400, fetch)
    except ApiError:
        return {"title": f"tmdb:{tmdb}", "year": "", "poster": None}


def requests_list():
    def page(flt, take):
        return seerr(f"request?take={take}&skip=0&sort=added&filter={flt}").get("results", [])
    res = gather({"pending": lambda: page("pending", 50), "recent": lambda: page("all", 30),
                  "count": lambda: seerr("request/count")})
    if failed(res["pending"]):
        raise ApiError(res["pending"]["error"])
    seen, rows = set(), []
    for r in res["pending"] + (res["recent"] if not failed(res["recent"]) else []):
        if r["id"] in seen:
            continue
        seen.add(r["id"])
        rows.append(r)
    metas = list(POOL.map(lambda r: _seerr_title(r.get("type"), (r.get("media") or {}).get("tmdbId")), rows))
    out = []
    for r, meta in zip(rows, metas, strict=True):
        seasons = [s.get("seasonNumber") for s in r.get("seasons") or []]
        out.append({"id": r["id"], "kind": r.get("type"), "status": REQ_STATUS.get(r.get("status"), "?"),
                    "media": MEDIA_STATUS.get((r.get("media") or {}).get("status"), "?"),
                    "by": (r.get("requestedBy") or {}).get("displayName") or (r.get("requestedBy") or {}).get("email"),
                    "date": r.get("createdAt"), "is4k": r.get("is4k"), "seasons": seasons, **meta})
    return {"items": out, "count": None if failed(res["count"]) else res["count"]}


def request_act(body):
    action = body.get("action")
    if action not in ("approve", "decline"):
        raise ApiError("unknown action", 400)
    seerr(f"request/{int(body['id'])}/{action}", method="POST")
    bust("ov-counts")
    return {"ok": True}


# ---------------------------------------------------------------- indexers (prowlarr)

def indexers():
    res = gather({"list": lambda: arr("prowlarr", "indexer"),
                  "status": lambda: arr("prowlarr", "indexerstatus"),
                  "stats": lambda: cached("ix-stats", 300, lambda: arr("prowlarr", "indexerstats", timeout=20))})
    if failed(res["list"]):
        raise ApiError(res["list"]["error"])
    status = {s["indexerId"]: s for s in ([] if failed(res["status"]) else res["status"])}
    stats = {s["indexerId"]: s for s in ([] if failed(res["stats"]) else res["stats"].get("indexers", []))}
    out = []
    for i in sorted(res["list"], key=lambda x: x["name"].lower()):
        st, sx = status.get(i["id"]), stats.get(i["id"], {})
        out.append({"id": i["id"], "name": i["name"], "enabled": i.get("enable"), "protocol": i.get("protocol"),
                    "privacy": i.get("privacy"), "priority": i.get("priority"),
                    "disabledTill": (st or {}).get("disabledTill"), "lastFailure": (st or {}).get("mostRecentFailure"),
                    "queries": sx.get("numberOfQueries"), "grabs": sx.get("numberOfGrabs"),
                    "failures": sx.get("numberOfFailedQueries"), "avgMs": sx.get("averageResponseTime")})
    return {"items": out}


def indexers_test(_body):
    res = arr("prowlarr", "indexer/testall", "POST", timeout=180) or []
    names = {i["id"]: i["name"] for i in arr("prowlarr", "indexer")}
    bad = [{"name": names.get(r.get("id"), r.get("id")),
            "error": "; ".join(f.get("errorMessage", "") for f in r.get("validationFailures") or [])}
           for r in res if not r.get("isValid")]
    return {"ok": True, "tested": len(res), "failed": bad}

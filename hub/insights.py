"""Library insights: audio/subtitle languages, trending titles not in the library, and the state of every show."""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from .clients import _poster, arr, bazarr, seerr
from .util import ApiError, bust, cached, failed, gather

# ISO 639-2 codes as found in media files -> names (Bazarr already uses names)
LANG = {
    "eng": "English", "ger": "German", "deu": "German", "gsw": "Swiss German", "fre": "French", "fra": "French",
    "ita": "Italian", "spa": "Spanish", "jpn": "Japanese", "kor": "Korean", "chi": "Chinese", "zho": "Chinese",
    "cmn": "Chinese", "yue": "Cantonese", "rus": "Russian", "por": "Portuguese", "dut": "Dutch", "nld": "Dutch",
    "swe": "Swedish", "nor": "Norwegian", "nob": "Norwegian", "nno": "Norwegian", "dan": "Danish", "fin": "Finnish",
    "pol": "Polish", "tur": "Turkish", "hin": "Hindi", "ara": "Arabic", "heb": "Hebrew", "tha": "Thai",
    "cze": "Czech", "ces": "Czech", "hun": "Hungarian", "gre": "Greek", "ell": "Greek", "ukr": "Ukrainian",
    "rum": "Romanian", "ron": "Romanian", "ind": "Indonesian", "may": "Malay", "msa": "Malay", "vie": "Vietnamese",
    "fil": "Filipino", "tgl": "Filipino", "tam": "Tamil", "tel": "Telugu", "hrv": "Croatian", "srp": "Serbian",
    "bul": "Bulgarian", "slo": "Slovak", "slk": "Slovak", "slv": "Slovenian", "est": "Estonian", "lav": "Latvian",
    "lit": "Lithuanian", "ice": "Icelandic", "isl": "Icelandic", "cat": "Catalan", "baq": "Basque", "eus": "Basque",
    "glg": "Galician", "per": "Persian", "fas": "Persian", "ben": "Bengali", "urd": "Urdu", "mal": "Malayalam",
    "kan": "Kannada", "mar": "Marathi", "lat": "Latin",
}
UNKNOWN = {"", "und", "unk", "mis", "mul", "zxx", "unknown"}


def _codes(text):
    """'eng/ger/eng' -> ['English', 'German'] (order kept, duplicates and 'und' dropped)."""
    out = []
    for c in re.split(r"[/,]", str(text or "")):
        c = c.strip().lower()
        if c in UNKNOWN:
            continue
        name = LANG.get(c, c.upper() if len(c) <= 3 else c.title())
        if name not in out:
            out.append(name)
    return out


def _names(items):
    out = []
    for i in items or []:
        n = (i or {}).get("name")
        if n and n.lower() not in UNKNOWN and n not in out:
            out.append(n)
    return out


# ---------------------------------------------------------------- languages

def _languages():
    res = gather({
        "movies": lambda: arr("radarr", "movie", timeout=60),
        "series": lambda: arr("sonarr", "series", timeout=60),
        "bz_movies": lambda: bazarr("movies?start=0&length=-1", timeout=60).get("data", []),
    })
    errors = {k: v["error"] for k, v in res.items() if failed(v)}
    bz_movies = {} if failed(res["bz_movies"]) else {m.get("radarrId"): m for m in res["bz_movies"]}

    movies = []
    for m in [] if failed(res["movies"]) else res["movies"]:
        mf = m.get("movieFile")
        if not mf:
            continue
        audio = _codes((mf.get("mediaInfo") or {}).get("audioLanguages"))
        guessed = not audio
        if not audio:  # the file's tracks are untagged: fall back to the languages parsed from the release name
            audio = _names(mf.get("languages"))
        bz = bz_movies.get(m["id"]) or {}
        subs = _names(bz.get("subtitles")) if bz else _codes((mf.get("mediaInfo") or {}).get("subtitles"))
        movies.append({"id": m["id"], "title": m.get("title"), "year": m.get("year"), "poster": _poster(m.get("images")),
                       "audio": audio, "subs": subs, "guessed": guessed})

    series = [] if failed(res["series"]) else [s for s in res["series"] if (s.get("statistics") or {}).get("episodeFileCount")]

    def files_of(s):
        try:
            return s, arr("sonarr", "episodefile", params={"seriesId": s["id"]}, timeout=30)
        except ApiError:
            return s, []

    def bazarr_eps(ids):
        try:
            return bazarr("episodes?" + "&".join(f"seriesid[]={i}" for i in ids), timeout=60).get("data", [])
        except ApiError:
            return []

    with ThreadPoolExecutor(max_workers=6) as pool:
        files = list(pool.map(files_of, series))
        chunks = [[s["id"] for s in series[i:i + 15]] for i in range(0, len(series), 15)]
        bz_eps = [e for chunk in pool.map(bazarr_eps, chunks) for e in chunk]
    bz_by_path = {e.get("path"): e for e in bz_eps if e.get("path")}

    shows = []
    for s, eps in files:
        rows = []
        for f in eps:
            mi = f.get("mediaInfo") or {}
            audio = _codes(mi.get("audioLanguages"))
            guessed = not audio
            if not audio:
                audio = _names(f.get("languages"))
            bz = bz_by_path.get(f.get("path")) or {}
            subs = _names(bz.get("subtitles")) if bz else _codes(mi.get("subtitles"))
            m = re.search(r"[Ss](\d+)[Ee](\d+)", f.get("relativePath") or "")
            code = f"S{int(m.group(1)):02d}E{int(m.group(2)):02d}" if m else f"S{f.get('seasonNumber', 0):02d}"
            rows.append({"code": code, "audio": audio, "subs": subs, "guessed": guessed})
        rows.sort(key=lambda r: r["code"])
        shows.append({"id": s["id"], "title": s.get("title"), "year": s.get("year"), "poster": _poster(s.get("images")),
                      "files": rows})
    shows.sort(key=lambda s: (s["title"] or "").lower())
    movies.sort(key=lambda m: (m["title"] or "").lower())
    return {"movies": movies, "series": shows, "errors": errors}


def languages(_q):
    return cached("languages", 1800, _languages)


# ---------------------------------------------------------------- trending (via Seerr)

TMDB_IMG = "https://image.tmdb.org/t/p/w342"
LISTS = [("trending", "Trending this week", "discover/trending?page={p}"),
         ("movies", "Popular movies", "discover/movies?page={p}"),
         ("tv", "Popular shows", "discover/tv?page={p}")]


def _trending():
    def fetch(path):
        out = []
        for p in (1, 2):
            out += seerr(path.format(p=p)).get("results", [])
        return out
    res = gather({key: (lambda path=path: fetch(path)) for key, _, path in LISTS})
    lists = []
    for key, title, _ in LISTS:
        r = res[key]
        if failed(r):
            lists.append({"key": key, "title": title, "error": r["error"]})
            continue
        items, seen = [], set()
        for x in r:
            kind = x.get("mediaType") or ("movie" if key == "movies" else "tv" if key == "tv" else None)
            if kind not in ("movie", "tv") or x.get("adult"):
                continue
            status = (x.get("mediaInfo") or {}).get("status") or 1
            if status >= 2 or (kind, x.get("id")) in seen:  # 2 pending, 3 processing, 4 partly, 5 available
                continue
            seen.add((kind, x.get("id")))
            date = x.get("releaseDate") or x.get("firstAirDate") or ""
            items.append({"tmdb": x.get("id"), "kind": kind, "title": x.get("title") or x.get("name"),
                          "year": date[:4] or None, "overview": x.get("overview"),
                          "poster": TMDB_IMG + x["posterPath"] if x.get("posterPath") else None,
                          "vote": round(x.get("voteAverage") or 0, 1)})
        lists.append({"key": key, "title": title, "items": items[:30]})
    return {"lists": lists}


def trending(_q):
    return cached("trending", 1800, _trending)


def trending_request(body):
    kind = body.get("kind")
    tmdb = body.get("tmdb")
    if kind not in ("movie", "tv") or not isinstance(tmdb, int) or tmdb <= 0:
        raise ApiError("bad request", 400)
    req = {"mediaType": kind, "mediaId": tmdb}
    if kind == "tv":
        req["seasons"] = "all"
    seerr("request", "POST", req, timeout=20)
    bust("trending")  # drop it from the list on the next load
    return {"ok": True}


# ---------------------------------------------------------------- show tracker

def _shows():
    now = datetime.now(timezone.utc)
    res = gather({
        "series": lambda: arr("sonarr", "series", timeout=60),
        "calendar": lambda: arr("sonarr", "calendar", params={
            "start": (now - timedelta(days=30)).strftime("%Y-%m-%d"), "end": (now + timedelta(days=365)).strftime("%Y-%m-%d"),
            "unmonitored": "true"}, timeout=30),
    })
    if failed(res["series"]):
        return {"error": res["series"]["error"]}
    series = {s["id"]: s for s in res["series"]}
    cal = [] if failed(res["calendar"]) else res["calendar"]

    def base(s):
        st = s.get("statistics") or {}
        return {"id": s["id"], "title": s.get("title"), "year": s.get("year"), "poster": _poster(s.get("images")),
                "network": s.get("network"), "episodes": st.get("episodeFileCount") or 0, "slug": s.get("titleSlug")}

    premieres, started = [], []
    for e in cal:
        if e.get("episodeNumber") != 1 or not e.get("airDateUtc"):
            continue
        s = series.get(e.get("seriesId"))
        if not s:
            continue
        when = datetime.fromisoformat(e["airDateUtc"].replace("Z", "+00:00"))
        row = {**base(s), "season": e.get("seasonNumber"), "date": e["airDateUtc"], "new": e.get("seasonNumber") == 1}
        (premieres if when > now else started).append(row)
    premieres.sort(key=lambda r: r["date"])
    started.sort(key=lambda r: r["date"], reverse=True)
    busy = {r["id"] for r in premieres + started}

    airing, returning, ended = [], [], []
    for s in series.values():
        if s["id"] in busy:
            continue
        status = s.get("status")
        if status == "ended":
            last = s.get("lastAired") or s.get("previousAiring")
            if last and datetime.fromisoformat(last.replace("Z", "+00:00")) > now - timedelta(days=365):
                ended.append({**base(s), "date": last})
        elif status in ("continuing", "upcoming"):
            nxt = s.get("nextAiring")
            if nxt and datetime.fromisoformat(nxt.replace("Z", "+00:00")) < now + timedelta(days=30):
                airing.append({**base(s), "date": nxt})
            else:
                returning.append({**base(s), "date": s.get("previousAiring")})
    airing.sort(key=lambda r: r["date"])
    ended.sort(key=lambda r: r["date"], reverse=True)
    returning.sort(key=lambda r: (r["title"] or "").lower())
    return {"premieres": premieres, "started": started, "airing": airing, "returning": returning, "ended": ended}


def shows(_q):
    return cached("shows", 900, _shows)

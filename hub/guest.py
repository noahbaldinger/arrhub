"""Guest status page (/guest): a read-only page with a few harmless facts. Either open to anyone ("open": true)
or behind a separate guest password.

Guests get their own cookie and token type, so a guest can never reach the admin API: no other route accepts it,
and nothing a guest sees names an address, path, container, version, person or device.
"""
import hashlib
import re
import time
from datetime import datetime, timedelta, timezone

from . import extras, media, overview
from .auth import Limiter, check_password, sign, unsign
from .settings import CFG, SVC, configured
from .util import ApiError, cached

GCFG = CFG.get("guest") or {}
COOKIE = "arrhub_guest"
GUEST_DAYS = 30
LIMITER = Limiter()  # own lockout, so guessing the guest password can't lock the admin out

# what guests see as "status": friendly names, no versions, ports or error texts
GROUPS = [
    ("Streaming", "Jellyfin", ["jellyfin"]),
    ("Requests", "Seerr", ["seerr"]),
    ("New episodes and movies", "Sonarr and Radarr", ["sonarr", "radarr"]),
    ("Downloads", "qBittorrent and SABnzbd", ["qbittorrent", "sabnzbd"]),
    ("Subtitles", "Bazarr", ["bazarr"]),
]


def is_open():
    return bool(GCFG.get("open"))


def enabled():
    return is_open() or bool(GCFG.get("password_hash"))


def allowed(via_proxy):
    """Guest sign-in works from anywhere unless "anywhere": false (then only on the LAN)."""
    return enabled() and (GCFG.get("anywhere", True) or not via_proxy)


def admitted(cookie_header, via_proxy):
    """May this visitor see the guest page? Open mode lets everyone in; otherwise the guest cookie is needed."""
    return allowed(via_proxy) and (is_open() or read(cookie_header))


def image_ok(iid):
    """Guests only get the posters of titles the guest page itself lists, not any image in Jellyfin."""
    return iid in {r.get("id") for r in (status().get("recent") or [])}


def _pw_tag():
    """Short fingerprint of the current guest password hash. Guest cookies carry it, so setting a new guest password
    (passwd.py --guest, then a restart) signs out every guest who used the old one."""
    return hashlib.sha256((GCFG.get("password_hash") or "").encode()).hexdigest()[:16]


def login(password, ip, via_proxy):
    if not allowed(via_proxy) or not GCFG.get("password_hash"):
        raise ApiError("the guest page is turned off here", 403)
    LIMITER.check(ip)
    if not check_password(password, {"password_hash": GCFG["password_hash"]}):
        LIMITER.fail(ip)
        time.sleep(0.7)
        raise ApiError("wrong password", 401)
    LIMITER.reset(ip)
    return sign({"g": 1, "p": _pw_tag()}, GUEST_DAYS * 86400, "guest")


def read(cookie_header):
    for part in (cookie_header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE:
            data = unsign(v, "guest")
            if data and GCFG.get("password_hash") and data.get("p") == _pw_tag():
                return True
    return False


def _public_link(key):
    link = (SVC.get(key) or {}).get("link") or ""
    return link if link.startswith("https://") else None  # only addresses already public on the internet


def _status():
    ov = overview.overview()
    by_key = {s.get("key"): s for s in ov.get("services") or [] if isinstance(s, dict)}
    rows = []
    for label, apps, keys in GROUPS:
        present = [by_key[k] for k in keys if configured(k) and k in by_key]
        if present:
            rows.append({"label": label, "apps": apps, "ok": all(s.get("ok") for s in present)})
    counts = ov.get("counts") or {}
    lib = counts.get("library") if isinstance(counts.get("library"), dict) else {}
    queue = sum(x for x in (counts.get("queue_movies"), counts.get("queue_episodes")) if isinstance(x, int))

    upcoming = []
    try:
        cal = cached("cal-7-", 60, lambda: media.calendar(7, None))
        today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        for it in cal.get("items") or []:
            try:
                when = datetime.fromisoformat(str(it["date"]).replace("Z", "+00:00"))
            except (KeyError, ValueError):
                continue
            if today <= when < today + timedelta(days=8):
                upcoming.append({"title": it.get("title"), "sub": it.get("sub"), "date": it.get("date"),
                                 "kind": "series" if it.get("app") == "sonarr" else "movie", "poster": it.get("poster"),
                                 "have": bool(it.get("have"))})
    except Exception:  # noqa: BLE001 - the page still works without this row
        upcoming = None

    recent = []
    try:
        feed = extras.jellyfin_feed({})
        for it in (feed.get("recent") or [])[:20]:  # "watched" (who watched what) is never passed on
            recent.append({"id": it.get("id"), "title": it.get("title"), "sub": it.get("sub"), "kind": it.get("kind"),
                           "added": it.get("added")})
    except Exception:  # noqa: BLE001
        recent = None

    return {
        "ok": all(r["ok"] for r in rows),
        "status": rows,
        "library": {k: lib.get(k) for k in ("movies", "series", "episodes") if isinstance(lib.get(k), int)},
        "downloading": queue,
        "upcoming": upcoming,
        "recent": recent,
        "links": {k: v for k in ("jellyfin", "seerr") if (v := _public_link(k))},
        "time": ov.get("time"),
    }


def status():
    return cached("guest-status", 30, _status)


def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def search(q):
    """"Do we have it?": library matches with a plain state. Read-only; no IDs, paths or anything else leaves."""
    term = _norm(q.get("q", [""])[0])[:60]
    if len(term) < 2:
        return {"items": [], "seerr": _public_link("seerr")}
    lib = extras.library()
    now = datetime.now(timezone.utc)
    hits = []
    for x in lib["movies"] + lib["series"]:
        title = _norm(x.get("title"))
        if term not in title:
            continue
        if x["kind"] == "movie":
            if x.get("hasFile"):
                state, tone, date = "In the library", "ok", None
            else:
                rel = x.get("release")
                when = datetime.fromisoformat(rel.replace("Z", "+00:00")) if rel else None
                if when and when > now:
                    state, tone, date = "Coming", "info", rel
                else:
                    state, tone, date = "Wanted, not here yet", "warn", None
        else:
            have, total = x.get("episodes") or 0, x.get("episodesTotal") or 0
            state = f"In the library · {have} of {total} episodes" if have else "Wanted, not here yet"
            tone, date = ("ok" if have else "warn"), x.get("nextAiring")
        hits.append({"title": x.get("title"), "year": x.get("year"), "kind": x["kind"], "poster": x.get("poster"),
                     "state": state, "tone": tone, "date": date, "_rank": (not title.startswith(term), len(title))})
    hits.sort(key=lambda h: h.pop("_rank"))
    return {"items": hits[:12], "seerr": _public_link("seerr")}

"""Thin API clients for each service."""
import threading
import urllib.parse
from .settings import DOCKER, SVC, configured
from .util import ApiError, http


# ---------------------------------------------------------------- service clients

ARR_VER = {"sonarr": "v3", "radarr": "v3", "prowlarr": "v1"}


def svc(name):
    """A service's config, or a clear error when config.json does not set it up."""
    if not configured(name):
        raise ApiError(f"{name} is not set up in config.json", 503)
    return SVC[name]


def arr(app, path, method="GET", params=None, body=None, timeout=10):
    s = svc(app)
    url = f"{s['url']}/api/{ARR_VER[app]}/{path.lstrip('/')}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    return http(method, url, {"X-Api-Key": s["api_key"]}, body=body, timeout=timeout)[0]


def bazarr(path, timeout=8):
    s = svc("bazarr")
    return http("GET", f"{s['url']}/api/{path}", {"X-API-KEY": s["api_key"]}, timeout=timeout)[0]


def seerr(path, method="GET", body=None, timeout=10):
    s = svc("seerr")
    return http(method, f"{s['url']}/api/v1/{path}", {"X-Api-Key": s["api_key"]}, body=body, timeout=timeout)[0]


def jellyfin(path, method="GET", timeout=8):
    s = svc("jellyfin")
    hdr = {"Authorization": f'MediaBrowser Token="{s.get("api_key", "")}"'}
    return http(method, f"{s['url']}/{path.lstrip('/')}", hdr, timeout=timeout)[0]


def sab(mode, timeout=8, **params):
    s = svc("sabnzbd")
    q = {"mode": mode, "output": "json", "apikey": s["api_key"], **params}
    return http("GET", f"{s['url']}/api?{urllib.parse.urlencode(q)}", timeout=timeout)[0]


_qb = {"cookie": None}
_qb_lock = threading.Lock()


def _qb_login():
    s = svc("qbittorrent")
    if not s.get("password"):
        raise ApiError("no qBittorrent login configured (set services.qbittorrent.password in config.json)")
    _, rh = http("POST", f"{s['url']}/api/v2/auth/login",
                 {"Referer": s["url"]}, form={"username": s.get("username", "admin"), "password": s["password"]})
    ck = rh.get("Set-Cookie")
    if not ck:
        raise ApiError("qBittorrent rejected the stored login")
    _qb["cookie"] = ck.split(";")[0]


def qbit(path, form=None, timeout=10):
    s = svc("qbittorrent")
    for attempt in (1, 2):
        with _qb_lock:
            if not _qb["cookie"]:
                _qb_login()
            cookie = _qb["cookie"]
        try:
            return http("POST" if form is not None else "GET", f"{s['url']}/api/v2/{path}",
                        {"Cookie": cookie, "Referer": s["url"]}, form=form, timeout=timeout)[0]
        except ApiError as e:
            if attempt == 1 and "HTTP 403" in str(e):
                with _qb_lock:
                    _qb["cookie"] = None
                continue
            raise


def docker(path, method="GET", timeout=8, raw=False):
    return http(method, f"{DOCKER}{path}", timeout=timeout, raw=raw)[0]




def qb_reset():
    """Forget the qBittorrent session cookie (e.g. after the container restarted)."""
    with _qb_lock:
        _qb["cookie"] = None


def _poster(images, kind="poster"):
    """Remote artwork URL. TMDB links point at the original upload (often MBs), so ask for a card-sized one."""
    for i in images or []:
        if i.get("coverType") == kind and i.get("remoteUrl"):
            return i["remoteUrl"].replace("/t/p/original/", "/t/p/w342/" if kind == "poster" else "/t/p/w780/")
    return None

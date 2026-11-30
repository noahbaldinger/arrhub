"""HTTP layer: routing, auth gate, static files, server-sent events."""
import json
import mimetypes
import os
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import appupdate, auth, guest, insights, traffic, downloads, events, extras, maintenance, media, notify, overview, tracker
from .dockerops import container_act, container_logs, containers
from .settings import CFG, PORT, PUBLIC_URL, SESSION_DAYS, STATIC, SVC, TORRENT_CONTAINER, VPN_CONTAINER, configured
from .util import ApiError, bust, cached


def links():
    """Where the UI links each app: its public URL if one is set ("link"), otherwise http://<lan_host>:<port>."""
    lan = CFG.get("lan_host")
    out = {}
    for k, v in SVC.items():
        if v.get("link"):
            out[k] = v["link"]
        elif lan and v.get("port"):
            out[k] = f"http://{lan}:{v['port']}"
    return out


def _q(q, key, default):
    return q.get(key, [default])[0]


def _calendar(q):
    days = max(1, min(int(_q(q, "days", "14")), 62))
    start = _q(q, "start", "")
    if start and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start):
        raise ApiError("bad start date", 400)
    return cached(f"cal-{days}-{start}", 60, lambda: media.calendar(days, start or None))


GET_ROUTES = {
    "/api/overview": lambda q: overview.overview(),
    "/api/app": appupdate.info,
    "/api/downloads": lambda q: downloads.downloads(),
    "/api/calendar": lambda q: _calendar(q),
    "/api/wanted": lambda q: cached("wanted", 15, media.wanted),
    "/api/history": lambda q: cached("history", 15, media.history),
    "/api/search": lambda q: media.search(_q(q, "q", "")),
    "/api/options": lambda q: media.options(),
    "/api/requests": lambda q: cached("requests", 10, media.requests_list),
    "/api/indexers": lambda q: cached("indexers", 15, media.indexers),
    "/api/containers": lambda q: cached("containers-full", 6, containers),
    "/api/containers/logs": lambda q: container_logs(_q(q, "name", ""), _q(q, "tail", "300")),
    "/api/links": lambda q: links(),
    "/api/tracker": lambda q: cached("tracker", 15, tracker.tracker_view),
    "/api/stuck": lambda q: cached("stuck", 20, downloads.stuck_items),
    "/api/releases": extras.releases,
    "/api/library": extras.library_index,
    "/api/stats": extras.stats,
    "/api/item": extras.item,
    "/api/subtitles": lambda q: cached("subtitles", 30, lambda: extras.subtitles(q)),
    "/api/jellyfin": extras.jellyfin_feed,
    "/api/invites": extras.invites,
    "/api/maintenance": maintenance.maintenance,
    "/api/notifications": notify.status,
    "/api/languages": insights.languages,
    "/api/trending": insights.trending,
    "/api/shows": insights.shows,
    "/api/traffic": traffic.view,
}


def _after(fn, *prefixes):
    def run(body):
        res = fn(body)
        bust(*prefixes)
        return res
    return run


POST_ROUTES = {
    "/api/add": _after(media.add, "library"),
    "/api/command": media.command,
    "/api/wanted/search": media.wanted_search,
    "/api/queue/remove": downloads.queue_remove,
    "/api/torrents": _after(downloads.torrent_action, "tracker"),
    "/api/sab": downloads.sab_action,
    "/api/requests/act": _after(media.request_act, "requests"),
    "/api/indexers/test": _after(media.indexers_test, "indexers"),
    "/api/containers/act": container_act,
    "/api/stuck/replace": _after(downloads.replace_stuck, "stuck", "dl-"),
    "/api/releases/grab": extras.grab,
    "/api/item/search": extras.item_search,
    "/api/subtitles/search": _after(extras.subtitle_search, "subtitles"),
    "/api/invites": extras.invite_create,
    "/api/invites/delete": extras.invite_delete,
    "/api/notifications/test": notify.test,
    "/api/trending/request": insights.trending_request,
}

# Static files: a fixed allow-list built from what is on disk at start-up (no path from the request ever reaches open()).
STATIC_FILES = {"/": "index.html", "/guest": "guest.html"}
for _root, _dirs, _files in os.walk(STATIC):
    for _f in _files:
        _rel = os.path.relpath(os.path.join(_root, _f), STATIC).replace(os.sep, "/")
        STATIC_FILES["/" + _rel] = _rel
TYPES = {".woff2": "font/woff2", ".webmanifest": "application/manifest+json", ".js": "text/javascript", ".svg": "image/svg+xml"}
# every other response (JSON, redirects, the app hand-off page) gets a locked-down policy
CSP_DEFAULT = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
CSP = ("default-src 'self'; img-src 'self' https: data:; style-src 'self'; script-src 'self'; connect-src 'self'; "
       "manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "arrhub"
    timeout = 30  # seconds a client may stall while sending a request (slow clients are dropped)

    def log_message(self, fmt, *args):  # quiet: only log non-2xx/3xx
        if len(args) >= 2 and str(args[1])[:1] in ("4", "5"):
            print(f"{self.client()[0]} {fmt % args}", flush=True)

    # -------------------------------------------------- request context
    def client(self):
        if not hasattr(self, "_client"):
            self._client = auth.client_info(self.client_address[0], self.headers)
        return self._client

    def base_url(self):
        """Origin used for the sign-in return address. Only origins registered in Authentik are ever used, so a
        forged Host / X-Forwarded-Host header cannot steer the redirect_uri."""
        host = self.headers.get("X-Forwarded-Host") if self.client()[2] else None
        host = (host or self.headers.get("Host") or f"localhost:{PORT}").split(",")[0].strip()
        base = f"{self.client()[1]}://{host}"
        allowed = [o for o in (PUBLIC_URL, f"http://{CFG['lan_host']}:{PORT}" if CFG.get("lan_host") else None) if o]
        return base if not allowed or base in allowed else allowed[0]

    def session(self):
        return auth.read_session(self.headers.get("Cookie"))

    def cookie(self, name, value, max_age, same_site="Strict"):
        secure = "; Secure" if self.client()[1] == "https" else ""
        return f"{name}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite={same_site}{secure}"

    # -------------------------------------------------- responses
    def _send(self, status, body, ctype="application/json", extra=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, separators=(",", ":")).encode()
        extra = dict(extra or {})
        for v in extra.values():  # never let a value split the header block
            for item in (v if isinstance(v, list) else [v]):
                if "\r" in str(item) or "\n" in str(item):
                    raise ValueError("control character in response header")
        extra.setdefault("Content-Security-Policy", CSP_DEFAULT)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if self.client()[1] == "https":
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        if ctype == "application/json":
            cache = "no-store"
        elif ctype in ("font/woff2", "image/png"):
            cache = "public, max-age=604800"
        else:
            cache = "no-cache"
        self.send_header("Cache-Control", extra.pop("Cache-Control", cache))
        for k, v in extra.items():
            if isinstance(v, list):
                for item in v:
                    self.send_header(k, item)
            else:
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def redirect(self, location, cookies=None):
        self.close_connection = True
        self._send(302, b"", "text/plain", {"Location": location, **({"Set-Cookie": cookies} if cookies else {})})

    def session_info(self):
        s = self.session()
        ip, scheme, via = self.client()
        info = {"authed": bool(s), "oidc": auth.oidc_enabled(), "password": auth.password_allowed(via)}
        if s:
            info.update(user=s["u"], method=s.get("m"), client=ip, proxy=via, https=scheme == "https",
                        services=[k for k in SVC if configured(k)], vpn=VPN_CONTAINER, torrent=TORRENT_CONTAINER)
        return info

    # -------------------------------------------------- GET
    def do_GET(self):
        if self.headers.get("Content-Length") or self.headers.get("Transfer-Encoding"):
            self.close_connection = True  # a body on GET/HEAD is never read; don't parse it as the next request
        url = urllib.parse.urlparse(self.path)
        path, q = url.path, urllib.parse.parse_qs(url.query)
        if self.command == "HEAD" and (path.startswith("/auth/") or path == "/api/events"):
            return self._send(405, {"error": "method not allowed"})
        if path in STATIC_FILES:
            return self._static(STATIC_FILES[path])
        if path == "/healthz":
            return self._send(200, {"ok": True})
        if path == "/api/session":
            return self._send(200, self.session_info())
        if path == "/auth/login":
            return self._oidc_login(q)
        if path == "/auth/callback":
            return self._oidc_callback(q)
        if path == "/auth/app":
            return self._app_redeem(q)
        if path in ("/api/guest/status", "/api/guest/search", "/api/jfimg") and not self.session():
            # the guest page (open, or its own cookie): only these two read-only routes let guests in
            if not guest.admitted(self.headers.get("Cookie"), self.client()[2]):
                return self._send(401, {"error": "sign in required"})
            if path == "/api/guest/status":
                return self._run(guest.status, public=True)
            if path == "/api/guest/search":
                return self._run(lambda: guest.search(q), public=True)
            if not guest.image_ok(_q(q, "id", "")):
                return self._send(404, {"error": "not found"})
            return self._jfimg(q, public=True)
        if path == "/api/guest/status":
            return self._run(guest.status)  # admins may preview the guest page
        if path == "/api/guest/search":
            return self._run(lambda: guest.search(q))
        if path == "/api/guest/info":
            return self._send(200, {"enabled": guest.allowed(self.client()[2]), "open": guest.is_open()})
        if not path.startswith("/api/"):
            return self._send(404, {"error": "not found"})
        if not self.session():
            return self._send(401, {"error": "sign in required"})
        if path == "/api/events":
            return events.stream(self, _q(q, "topics", "overview").split(","))
        if path == "/api/jfimg":
            return self._jfimg(q)
        if path == "/api/app/arrhub.apk":
            try:
                data, name = appupdate.apk()
            except ApiError as e:
                return self._send(e.status, {"error": str(e)})
            return self._send(200, data, "application/vnd.android.package-archive",
                              {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})
        route = GET_ROUTES.get(path)
        if not route:
            return self._send(404, {"error": "not found"})
        self._run(lambda: route(q))

    do_HEAD = do_GET

    def _jfimg(self, q, public=False):
        try:
            data, ctype = extras.jellyfin_image(q)
        except ApiError as e:
            # guests get no upstream error text (it can name Jellyfin's address or its answers)
            return self._send(e.status if e.status < 500 or not public else 502,
                              {"error": "image not available" if public else str(e)})
        except Exception as e:  # noqa: BLE001
            print(f"error in {self.path}: {type(e).__name__}: {e}", flush=True)
            return self._send(500, {"error": "internal error" if public else f"{type(e).__name__}: {e}"})
        return self._send(200, data, ctype, {"Cache-Control": "private, max-age=86400"})

    def _static(self, rel):
        fn = os.path.join(STATIC, rel)
        try:
            with open(fn, "rb") as f:
                data = f.read()
        except OSError:
            return self._send(404, {"error": "not found"})
        ext = os.path.splitext(fn)[1]
        ctype = TYPES.get(ext) or mimetypes.guess_type(fn)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith(("javascript", "json")):
            ctype += "; charset=utf-8"
        extra = {"Content-Security-Policy": CSP}
        if rel == "sw.js":
            extra["Service-Worker-Allowed"] = "/"
        return self._send(200, data, ctype, extra)

    # -------------------------------------------------- Authentik sign-in
    def _oidc_login(self, q):
        if not auth.oidc_enabled():
            return self._send(404, {"error": "single sign-on is not configured"})
        challenge = _q(q, "ac", "") if _q(q, "app", "") == "1" else None
        if challenge is not None and not re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge):
            return self._send(400, {"error": "bad app challenge"})
        url, state = auth.oidc_start(self.base_url(), _q(q, "next", "/"), challenge)
        # Lax: the state cookie must come back on the top-level redirect from the identity provider
        self.redirect(url, self.cookie("arrhub_oidc", state, 600, "Lax"))

    def _oidc_callback(self, q):
        state = None
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "arrhub_oidc":
                state = v
        try:
            token, nxt, app_challenge = auth.oidc_finish({k: v[0] for k, v in q.items()}, state)
        except ApiError as e:
            print(f"sign-in failed: {e}", flush=True)
            return self.redirect(f"/?error={getattr(e, 'code', 'failed')}", self.cookie("arrhub_oidc", "", 0, "Lax"))
        if app_challenge:
            return self._app_handoff(auth.app_code(token, app_challenge, nxt))
        self.redirect(nxt, [self.cookie("arrhub", token, SESSION_DAYS * 86400), self.cookie("arrhub_oidc", "", 0, "Lax")])

    def _app_handoff(self, code):
        """Page shown in the phone's browser after an app sign-in: jumps back into the app with a one-time code."""
        link = "arrhub-app://login?code=" + urllib.parse.quote(code)
        html = ("<!doctype html><meta name='viewport' content='width=device-width,initial-scale=1'>"
                f"<meta http-equiv='refresh' content='0;url={link}'><title>arrhub</title>"
                "<body style='margin:0;background:#101010;color:#fff;font-family:sans-serif;display:flex;align-items:center;"
                "justify-content:center;min-height:100vh'><div style='text-align:center;padding:24px'>"
                "<h2 style='font-weight:400'>Signed in</h2><p style='color:#aaa'>Returning to the arrhub app…</p>"
                f"<p><a href='{link}' style='display:inline-block;padding:10px 22px;border-radius:999px;background:#00a4dc;"
                "color:#000;text-decoration:none'>Open arrhub</a></p></div>")
        self.close_connection = True
        self._send(200, html.encode(), "text/html; charset=utf-8",
                   {"Set-Cookie": self.cookie("arrhub_oidc", "", 0, "Lax"), "Cache-Control": "no-store"})

    def _app_redeem(self, q):
        # only the Android app redeems codes; a browser following a planted link must not get someone else's session
        if "arrhubApp/" not in (self.headers.get("User-Agent") or ""):
            return self.redirect("/?error=app_only")
        try:
            token, nxt = auth.app_redeem(_q(q, "code", ""), _q(q, "v", ""))
        except ApiError as e:
            return self.redirect(f"/?error={getattr(e, 'code', 'failed')}")
        self.redirect(nxt, self.cookie("arrhub", token, SESSION_DAYS * 86400))

    # -------------------------------------------------- POST
    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        self.close_connection = True  # error paths may leave the body unread
        # JSON-only bodies: a cross-site form cannot send this content type without a CORS preflight
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            return self._send(415, {"error": "json required"})
        try:
            if self.headers.get("Transfer-Encoding"):
                return self._send(411, {"error": "length required"})
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0 or n > 1_000_000:
                return self._send(413, {"error": "too large"})
            body = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._send(400, {"error": "bad json"})
        if path == "/api/login":
            ip, _, via = self.client()
            try:
                tok = auth.login(body.get("password", ""), ip, via)
            except ApiError as e:
                return self._send(e.status, {"error": str(e)})
            return self._send(200, {"ok": True}, extra={"Set-Cookie": self.cookie("arrhub", tok, SESSION_DAYS * 86400)})
        if path == "/api/guest/login":
            ip, _, via = self.client()
            try:
                tok = guest.login(body.get("password", ""), ip, via)
            except ApiError as e:
                return self._send(e.status, {"error": str(e)})
            return self._send(200, {"ok": True}, extra={"Set-Cookie": self.cookie(guest.COOKIE, tok, guest.GUEST_DAYS * 86400)})
        if path == "/api/guest/logout":
            return self._send(200, {"ok": True}, extra={"Set-Cookie": self.cookie(guest.COOKIE, "", 0)})
        if path == "/api/logout":
            s = self.session()
            out = {"ok": True, "logout": auth.oidc_logout_url() if s and s.get("m") == "authentik" else None}
            return self._send(200, out, extra={"Set-Cookie": self.cookie("arrhub", "", 0)})
        if not self.session():
            return self._send(401, {"error": "sign in required"})
        route = POST_ROUTES.get(path)
        if not route:
            return self._send(404, {"error": "not found"})
        self._run(lambda: route(body))

    def _run(self, fn, public=False):
        """public=True for visitors who are not signed in (the guest page): they get fixed error texts only,
        never exception details, which can name internal addresses or paths. The details still go to the log."""
        try:
            self._send(200, fn())
        except ApiError as e:
            self._send(e.status, {"error": "not available right now" if public and e.status >= 500 else str(e)})
        except (KeyError, ValueError, TypeError) as e:
            if public:
                print(f"error in {self.path}: {type(e).__name__}: {e}", flush=True)
            self._send(400, {"error": "bad request" if public else f"bad request ({type(e).__name__}: {e})"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001
            print(f"error in {self.path}: {type(e).__name__}: {e}", flush=True)
            self._send(500, {"error": "internal error" if public else f"{type(e).__name__}: {e}"})


def main():
    events.register("overview", overview.overview, 5)
    events.register("downloads", downloads.downloads, 3)
    notify.start()
    # inside the container; the compose port mapping decides what is exposed
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)  # nosec B104
    srv.daemon_threads = True
    print(f"arrhub listening on :{PORT} ({len(SVC)} services, sso={'on' if auth.oidc_enabled() else 'off'}, "
          f"notify targets={len(notify.NCFG.get('targets') or [])})", flush=True)
    srv.serve_forever()

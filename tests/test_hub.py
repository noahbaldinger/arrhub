"""Tests for arrhub. Standard library only: python -m unittest discover -s tests -v

They cover what is easy to get wrong and expensive when it is: sign-in, the reverse-proxy trust rules,
the private-tracker rule, the docker allowlist, and the HTTP auth gate. Service clients are not mocked;
the HTTP tests only use routes that need no upstream service.
"""
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.mkdtemp()
CONFIG = {
    "secret": "test-secret",
    "services": {"sonarr": {"url": "http://127.0.0.1:9", "api_key": "x", "port": 8989}},
    "trusted_proxies": ["100.64.0.0/10", "172.64.0.0/13"],
    "password_login": "lan",
    "tracker": {"min_seed_hours": 120, "window_days": 21},
}
with open(os.path.join(_TMP, "config.json"), "w") as _f:
    json.dump(CONFIG, _f)
os.environ["ARRHUB_CONFIG"] = os.path.join(_TMP, "config.json")
os.environ["ARRHUB_STATE"] = os.path.join(_TMP, "state")

from hub import appupdate, auth, maintenance, settings, tracker  # noqa: E402

settings.CFG["password_hash"] = auth.hash_password("correct horse")
from hub import guest  # noqa: E402

guest.GCFG["password_hash"] = auth.hash_password("guest pass 123")

import dockerproxy  # noqa: E402


class PasswordTests(unittest.TestCase):
    def test_hash_roundtrip(self):
        self.assertTrue(auth.check_password("correct horse"))
        self.assertFalse(auth.check_password("wrong"))

    def test_legacy_plaintext_still_accepted(self):
        self.assertTrue(auth.check_password("old", {"password": "old"}))
        self.assertFalse(auth.check_password("", {"password": ""}))

    def test_hash_is_salted(self):
        self.assertNotEqual(auth.hash_password("a"), auth.hash_password("a"))


class TokenTests(unittest.TestCase):
    def test_sign_unsign(self):
        tok = auth.make_session("alice", "authentik")
        self.assertEqual(auth.unsign(tok, "session")["u"], "alice")
        self.assertEqual(auth.read_session(f"x=1; arrhub={tok}")["m"], "authentik")

    def test_tampered_and_expired(self):
        tok = auth.make_session("alice", "password")
        body, sig = tok.split(".")
        self.assertIsNone(auth.unsign(body + "x." + sig, "session"))
        self.assertIsNone(auth.unsign(auth.sign({"u": "a"}, -1, "session"), "session"))
        self.assertIsNone(auth.read_session("arrhub=garbage"))


    def test_token_types_do_not_mix(self):
        state = auth.sign({"u": "x", "s": "1"}, 600, "state")
        self.assertIsNone(auth.unsign(state, "session"))  # a state cookie is never a session
        self.assertIsNone(auth.read_session("arrhub=" + state))
        self.assertIsNone(auth.unsign(auth.make_session("a", "b"), "state"))


class ProxyTrustTests(unittest.TestCase):
    def test_untrusted_peer_cannot_spoof(self):
        ip, scheme, via = auth.client_info("192.168.1.50", {"X-Forwarded-For": "1.2.3.4", "X-Forwarded-Proto": "https"})
        self.assertEqual((ip, scheme, via), ("192.168.1.50", "http", False))

    def test_trusted_proxy_chain(self):
        ip, scheme, via = auth.client_info("100.108.1.1", {"X-Forwarded-For": "9.9.9.9, 6.6.6.6", "X-Forwarded-Proto": "https"})
        self.assertEqual((ip, scheme, via), ("6.6.6.6", "https", True))

    def test_cloudflare_header_only_behind_trusted_hops(self):
        ip, _, _ = auth.client_info("100.108.1.1", {"X-Forwarded-For": "172.68.1.1", "CF-Connecting-IP": "5.5.5.5"})
        self.assertEqual(ip, "5.5.5.5")
        ip, _, _ = auth.client_info("100.108.1.1", {"X-Forwarded-For": "8.8.8.8", "CF-Connecting-IP": "5.5.5.5"})
        self.assertEqual(ip, "8.8.8.8")
        ip, _, _ = auth.client_info("10.0.0.9", {"CF-Connecting-IP": "5.5.5.5"})
        self.assertEqual(ip, "10.0.0.9")

    def test_password_lan_only(self):
        self.assertTrue(auth.password_allowed(via_proxy=False))
        self.assertFalse(auth.password_allowed(via_proxy=True))

    def test_safe_next(self):
        for bad in ("//evil.example", "https://evil.example", "\\\\evil", "", None, "/\t/evil.example",
                    "/\r\nSet-Cookie: a=b", "/\n/evil.example", "/ /x", "/x\x7f", "evil.example", "/" + "a" * 600):
            self.assertEqual(auth.safe_next(bad), "/", repr(bad))
        for good in ("/", "/#downloads", "/?q=1#calendar", "/#item?app=radarr&id=3"):
            self.assertEqual(auth.safe_next(good), good)


class AppHandoffTests(unittest.TestCase):
    def challenge(self, verifier):
        import base64
        import hashlib
        return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    def test_code_is_opaque(self):
        code = auth.app_code("session-token", self.challenge("v0"), "/")
        self.assertNotIn(".", code)
        self.assertNotIn("session-token", code)
        import base64
        decoded = base64.urlsafe_b64decode(code + "=" * (-len(code) % 4))
        self.assertNotIn(b"session-token", decoded)

    def test_redeem_once_with_the_right_secret(self):
        code = auth.app_code("session-token", self.challenge("secret-1"), "/#downloads")
        with self.assertRaises(auth.ApiError):
            auth.app_redeem(code, "someone-else")  # intercepted code without the app's secret
        self.assertEqual(auth.app_redeem(code, "secret-1"), ("session-token", "/#downloads"))
        with self.assertRaises(auth.ApiError):
            auth.app_redeem(code, "secret-1")  # single use

    def test_bad_or_expired_code(self):
        with self.assertRaises(auth.ApiError):
            auth.app_redeem("garbage", "x")
        code = auth.app_code("t", self.challenge("s"), "/")
        auth._app_codes[code] = auth._app_codes[code][:3] + (0,)
        with self.assertRaises(auth.ApiError):
            auth.app_redeem(code, "s")

    def test_next_is_sanitised(self):
        code = auth.app_code("tok", self.challenge("v"), "//evil.example")
        self.assertEqual(auth.app_redeem(code, "v")[1], "/")

    def test_state_is_single_use(self):
        self.assertTrue(auth.use_once("state:abc"))
        self.assertFalse(auth.use_once("state:abc"))


class LimiterTests(unittest.TestCase):
    def test_per_client_and_reset(self):
        lim = auth.Limiter(per_client=2, overall=100, window=60)
        lim.fail("a")
        lim.fail("a")
        with self.assertRaises(auth.ApiError):
            lim.check("a")
        lim.check("b")  # other clients are not locked out
        lim.reset("a")
        lim.check("a")

    def test_overall_ceiling(self):
        lim = auth.Limiter(per_client=50, overall=3, window=60)
        for ip in ("a", "b", "c"):
            lim.fail(ip)
        with self.assertRaises(auth.ApiError):
            lim.check("d")


class TrackerTests(unittest.TestCase):
    NOW = 2_000_000_000
    PREFS = {"max_seeding_time_enabled": True, "max_seeding_time": 86400, "max_ratio_act": 0}

    def torrent(self, **kw):
        base = {"hash": "h", "name": "n", "progress": 1, "completion_on": self.NOW - 86400, "seeding_time": 3600,
                "state": "uploading", "seeding_time_limit": -2, "category": "", "tracker": "https://t/announce"}
        return {**base, **kw}

    def test_met(self):
        r = tracker.evaluate(self.torrent(seeding_time=121 * 3600), {}, self.PREFS, self.NOW)
        self.assertEqual(r["status"], "met")

    def test_on_track(self):
        self.assertEqual(tracker.evaluate(self.torrent(), {}, self.PREFS, self.NOW)["status"], "seeding")

    def test_deadline_too_close(self):
        t = self.torrent(completion_on=self.NOW - 20 * 86400)
        r = tracker.evaluate(t, {}, self.PREFS, self.NOW)
        self.assertEqual((r["status"], r["why"]), ("at_risk", "not enough time left before the deadline"))

    def test_stopped(self):
        r = tracker.evaluate(self.torrent(state="stoppedUP"), {}, self.PREFS, self.NOW)
        self.assertEqual(r["status"], "at_risk")

    def test_category_limit_too_short(self):
        cats = {"fl": {"name": "fl", "seeding_time_limit": 60 * 24, "share_limit_action": "RemoveWithContent"}}
        r = tracker.evaluate(self.torrent(category="fl"), cats, self.PREFS, self.NOW)
        self.assertEqual(r["status"], "at_risk")
        self.assertIn("category fl", r["why"])

    def test_downloading(self):
        r = tracker.evaluate(self.torrent(progress=0.4, completion_on=0), {}, self.PREFS, self.NOW)
        self.assertEqual(r["status"], "downloading")


class ImageRefTests(unittest.TestCase):
    def test_parse(self):
        P = maintenance.parse_ref
        self.assertEqual(P("lscr.io/linuxserver/sonarr:latest"), ("ghcr.io", "linuxserver/sonarr", "latest", None))
        self.assertEqual(P("qmcgaw/gluetun"), ("docker.io", "qmcgaw/gluetun", "latest", None))
        self.assertEqual(P("postgres:16-alpine"), ("docker.io", "library/postgres", "16-alpine", None))
        self.assertEqual(P("ghcr.io/goauthentik/server:2026.8.5")[:3], ("ghcr.io", "goauthentik/server", "2026.8.5"))
        self.assertEqual(P("python:3.13-alpine@sha256:abc")[3], "sha256:abc")
        self.assertEqual(P("localhost:5000/x:1")[:2], ("localhost:5000", "x"))


class DockerAllowlistTests(unittest.TestCase):
    def allowed(self, method, path):
        return any(m == method and rx.match(path) for m, rx, _, _ in dockerproxy.RULES)

    def test_rules(self):
        self.assertTrue(self.allowed("GET", "/containers/json"))
        self.assertTrue(self.allowed("POST", "/containers/sonarr/restart"))
        self.assertTrue(self.allowed("GET", "/images/sha256:" + "a" * 64 + "/json"))
        for m, p in [("POST", "/containers/create"), ("POST", "/containers/sonarr/exec"), ("DELETE", "/containers/sonarr"),
                     ("GET", "/containers/sonarr/archive"), ("GET", "/images/json"), ("GET", "/images/python/json"),
                     ("POST", "/containers/sonarr/kill"), ("GET", "/containers/../images/json")]:
            self.assertFalse(self.allowed(m, p), (m, p))


class AppUpdateTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.saved = (appupdate.APK, appupdate.META)
        appupdate.APK = os.path.join(self.dir, "arrhub.apk")
        appupdate.META = os.path.join(self.dir, "arrhub.json")

    def tearDown(self):
        appupdate.APK, appupdate.META = self.saved

    def test_nothing_built(self):
        self.assertEqual(appupdate.info(), {"available": False})

    def test_apk_without_release_metadata_is_not_offered(self):
        with open(appupdate.APK, "wb") as f:
            f.write(b"debug build")
        self.assertFalse(appupdate.info()["available"])

    def test_release_build(self):
        import hashlib
        with open(appupdate.APK, "wb") as f:
            f.write(b"apk bytes")
        with open(appupdate.META, "w") as f:
            json.dump({"versionCode": 2100000123, "versionName": "2026.11.27-1300"}, f)
        info = appupdate.info()
        self.assertEqual(info["versionCode"], 2100000123)
        self.assertEqual(info["size"], 9)
        self.assertEqual(info["sha256"], hashlib.sha256(b"apk bytes").hexdigest())
        self.assertEqual(appupdate.apk(), (b"apk bytes", "arrhub.apk"))


class InsightTests(unittest.TestCase):
    def test_language_codes(self):
        from hub import insights
        self.assertEqual(insights._codes("eng/ger/eng/und"), ["English", "German"])
        self.assertEqual(insights._codes(""), [])
        self.assertEqual(insights._names([{"name": "Unknown"}, {"name": "French"}]), ["French"])

    def test_heal_plan(self):
        from hub import heal
        heal.HCFG.update(vpn=True, unhealthy=True, after_min=10)
        now = 10_000
        active = {"vpn:qbit": {"since": now - 11 * 60, "title": "x"},
                  "container:sonarr": {"since": now - 20 * 60, "title": "Container sonarr is unhealthy"},
                  "container:arrhub": {"since": now - 20 * 60, "title": "Container arrhub is unhealthy"},
                  "container:radarr": {"since": now - 60, "title": "Container radarr is unhealthy"}}
        targets = [t for t, _ in heal.plan(active, now)]
        self.assertEqual(targets, ["gluetun", "sonarr"])  # never arrhub itself, radarr not long enough
        heal.HCFG.update(vpn=False, unhealthy=False)
        self.assertEqual(heal.plan(active, now), [])

    def test_traffic_months(self):
        from hub import traffic
        days = {"2026-10-31": {"qb_dl": 100, "qb_ul": 10}, "2026-11-15": {"qb_dl": 150, "qb_ul": 40},
                "2026-11-28": {"qb_dl": 400, "qb_ul": 90}}
        orig_load, orig_sab, orig_months = traffic._load, traffic.sab, traffic._months
        traffic._load = lambda: {"days": days}
        traffic.sab = lambda mode: {"servers": {"a": {"daily": {"2026-11-01": 5, "2026-11-02": 7, "2026-10-03": 1}}}}
        traffic._months = lambda n=12: ["2026-10", "2026-11"]
        try:
            v = traffic._view()
        finally:
            traffic._load, traffic.sab, traffic._months = orig_load, orig_sab, orig_months
        oct_, nov = v["months"]
        self.assertEqual((oct_["qb_dl"], oct_["partial"], oct_["sab_dl"]), (0, True, 1))
        self.assertEqual((nov["qb_dl"], nov["qb_ul"], nov["partial"], nov["sab_dl"]), (300, 80, False, 12))


class OptionalServiceTests(unittest.TestCase):
    def test_configured_needs_url_and_key(self):
        self.assertTrue(settings.configured("sonarr"))
        self.assertFalse(settings.configured("radarr"))  # not in config.json
        settings.SVC["bazarr"] = {"url": "http://bazarr:6767"}  # no api key
        settings.SVC["wizarr"] = {"url": "http://wizarr:5690"}  # works without one
        settings.SVC["prowlarr"] = {"url": "http://p:9696", "api_key": "k", "enabled": False}
        try:
            self.assertFalse(settings.configured("bazarr"))
            self.assertTrue(settings.configured("wizarr"))
            self.assertFalse(settings.configured("prowlarr"))
        finally:
            for k in ("bazarr", "wizarr", "prowlarr"):
                settings.SVC.pop(k)

    def test_missing_service_is_a_clear_error(self):
        from hub import clients
        from hub.util import ApiError
        with self.assertRaises(ApiError) as cm:
            clients.arr("radarr", "movie")
        self.assertIn("not set up", str(cm.exception))

    def test_heal_uses_configured_vpn_container(self):
        from hub import heal
        old, heal.VPN_CONTAINER = heal.VPN_CONTAINER, "wg-vpn"
        heal.HCFG["vpn"] = True
        try:
            out = heal.plan({"vpn:qbit": {"since": 0}}, now=10**6)
            self.assertEqual(out[0][0], "wg-vpn")
        finally:
            heal.VPN_CONTAINER = old
            heal.HCFG["vpn"] = False


class HttpGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from hub import web
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        c.request(method, path, body=data, headers=headers or {})
        r = c.getresponse()
        out = (r.status, dict(r.getheaders()), r.read())
        c.close()
        return out

    def test_static_has_csp(self):
        st, hdr, body = self.req("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn("default-src 'self'", hdr["Content-Security-Policy"])
        self.assertIn(b"arrhub", body)

    def test_api_requires_session(self):
        for path in ("/api/overview", "/api/events", "/api/jfimg?id=" + "a" * 32, "/api/tracker", "/api/app", "/api/app/arrhub.apk",
                     "/api/languages", "/api/trending", "/api/shows", "/api/traffic", "/api/guest/search?q=ab"):
            self.assertEqual(self.req("GET", path)[0], 401, path)

    def test_post_requires_json(self):
        st, _, _ = self.req("POST", "/api/containers/act", b"name=sonarr&action=stop", {"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(st, 415)

    def test_guest_login_and_scope(self):
        st, _, _ = self.req("POST", "/api/guest/login", {"password": "correct horse"}, {"Content-Type": "application/json"})
        self.assertEqual(st, 401)  # the admin password does not open the guest page
        st, hdr, _ = self.req("POST", "/api/guest/login", {"password": "guest pass 123"}, {"Content-Type": "application/json"})
        self.assertEqual(st, 200)
        cookie = hdr["Set-Cookie"].split(";")[0]
        self.assertTrue(cookie.startswith("arrhub_guest="))
        # the guest cookie opens nothing else, read or write
        for path in ("/api/overview", "/api/containers", "/api/links", "/api/session", "/api/app"):
            st, _, body = self.req("GET", path, headers={"Cookie": cookie})
            if path == "/api/session":
                self.assertFalse(json.loads(body)["authed"])
            else:
                self.assertEqual(st, 401, path)
        st, _, _ = self.req("POST", "/api/containers/act", {"name": "x", "action": "stop"},
                            {"Content-Type": "application/json", "Cookie": cookie})
        self.assertEqual(st, 401)
        # but it passes the gate of the guest status route
        self.assertNotEqual(self.req("GET", "/api/guest/status", headers={"Cookie": cookie})[0], 401)
        self.assertEqual(self.req("GET", "/api/guest/status")[0], 401)
        # a guest token renamed to the admin cookie is still refused (different key and type)
        st, _, _ = self.req("GET", "/api/overview", headers={"Cookie": cookie.replace("arrhub_guest=", "arrhub=")})
        self.assertEqual(st, 401)

    def test_guest_open_mode(self):
        guest.GCFG["open"] = True
        try:
            self.assertNotEqual(self.req("GET", "/api/guest/status")[0], 401)  # no password needed
            self.assertNotEqual(self.req("GET", "/api/guest/search?q=a")[0], 401)
            self.assertEqual(self.req("POST", "/api/trending/request", {"kind": "movie", "tmdb": 1},
                                      {"Content-Type": "application/json"})[0], 401)
            self.assertEqual(self.req("GET", "/api/overview")[0], 401)       # admin API still closed
            self.assertEqual(self.req("POST", "/api/containers/act", {"name": "x", "action": "stop"},
                                      {"Content-Type": "application/json"})[0], 401)
        finally:
            guest.GCFG.pop("open", None)

    def test_guest_images_limited_to_listed_titles(self):
        orig = guest.status
        guest.status = lambda: {"recent": [{"id": "a" * 32}]}
        guest.GCFG["open"] = True
        try:
            self.assertEqual(self.req("GET", "/api/jfimg?id=" + "b" * 32)[0], 404)
        finally:
            guest.status = orig
            guest.GCFG.pop("open", None)

    def test_guest_password_change_signs_guests_out(self):
        st, hdr, _ = self.req("POST", "/api/guest/login", {"password": "guest pass 123"}, {"Content-Type": "application/json"})
        self.assertEqual(st, 200)
        cookie = hdr["Set-Cookie"].split(";")[0]
        self.assertNotEqual(self.req("GET", "/api/guest/status", headers={"Cookie": cookie})[0], 401)
        old = guest.GCFG["password_hash"]
        guest.GCFG["password_hash"] = auth.hash_password("a new guest pass")
        try:
            self.assertEqual(self.req("GET", "/api/guest/status", headers={"Cookie": cookie})[0], 401)
        finally:
            guest.GCFG["password_hash"] = old
        # a validly signed guest token without the password tag (made before this change) is refused too
        legacy = "arrhub_guest=" + auth.sign({"g": 1}, 3600, "guest")
        self.assertEqual(self.req("GET", "/api/guest/status", headers={"Cookie": legacy})[0], 401)

    def test_guest_image_bad_height_is_a_400(self):
        orig = guest.status
        guest.status = lambda: {"recent": [{"id": "a" * 32}]}
        guest.GCFG["open"] = True
        try:
            st, _, body = self.req("GET", "/api/jfimg?id=" + "a" * 32 + "&h=abc")
            self.assertEqual(st, 400)
            self.assertNotIn(b"ValueError", body)
        finally:
            guest.status = orig
            guest.GCFG.pop("open", None)

    def test_guest_errors_hide_details(self):
        orig = guest.status

        def boom():
            raise RuntimeError("http://192.168.1.10:8096 secret path /srv/media")
        guest.status = boom
        guest.GCFG["open"] = True
        try:
            st, _, body = self.req("GET", "/api/guest/status")
            self.assertEqual(st, 500)
            self.assertNotIn(b"192.168.1.10", body)
            self.assertNotIn(b"RuntimeError", body)
        finally:
            guest.status = orig
            guest.GCFG.pop("open", None)

    def test_guest_page_served(self):
        st, hdr, body = self.req("GET", "/guest")
        self.assertEqual(st, 200)
        self.assertIn(b"/js/guest.js", body)
        self.assertIn("default-src 'self'", hdr["Content-Security-Policy"])

    def test_login_flow(self):
        st, _, _ = self.req("POST", "/api/login", {"password": "nope"}, {"Content-Type": "application/json"})
        self.assertEqual(st, 401)
        st, hdr, _ = self.req("POST", "/api/login", {"password": "correct horse"}, {"Content-Type": "application/json"})
        self.assertEqual(st, 200)
        cookie = hdr["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertNotIn("Secure", cookie)  # plain http on the LAN
        st, _, body = self.req("GET", "/api/session", headers={"Cookie": cookie.split(";")[0]})
        self.assertTrue(json.loads(body)["authed"])

    def test_forwarded_header_ignored_from_untrusted_peer(self):
        st, _, body = self.req("POST", "/api/login", {"password": "correct horse"},
                               {"Content-Type": "application/json", "X-Forwarded-For": "1.2.3.4"})
        self.assertEqual(st, 200)  # direct peer 127.0.0.1 is not a trusted proxy, so the header is ignored

    def test_sso_off_without_config(self):
        self.assertEqual(self.req("GET", "/auth/login")[0], 404)

    def test_negative_or_chunked_body_refused(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.putrequest("POST", "/api/login")
        c.putheader("Content-Type", "application/json")
        c.putheader("Content-Length", "-1")
        c.endheaders()
        self.assertEqual(c.getresponse().status, 413)
        c.close()
        st, _, _ = self.req("POST", "/api/login", b'{"password":"x"}', {"Content-Type": "application/json", "Transfer-Encoding": "chunked"})
        self.assertIn(st, (400, 411))

    def test_head_not_allowed_on_auth_routes(self):
        self.assertEqual(self.req("HEAD", "/auth/app?code=x&v=y")[0], 405)
        self.assertEqual(self.req("HEAD", "/api/events")[0], 405)

    def test_app_redeem_only_from_the_app(self):
        st, hdr, _ = self.req("GET", "/auth/app?code=x&v=y")
        self.assertEqual((st, hdr.get("Location")), (302, "/?error=app_only"))
        st, hdr, _ = self.req("GET", "/auth/app?code=x&v=y", headers={"User-Agent": "Mozilla/5.0 arrhubApp/1"})
        self.assertEqual(hdr.get("Location"), "/?error=expired")

    def test_every_response_has_a_csp(self):
        for path in ("/api/session", "/healthz", "/api/overview"):
            self.assertIn("Content-Security-Policy", self.req("GET", path)[1], path)

    def test_forged_host_cannot_steer_redirect_uri(self):
        from hub import web
        old = web.PUBLIC_URL, dict(web.CFG.get("oidc") or {})
        web.PUBLIC_URL = "https://arr.example.com"
        web.auth.OIDC.update({"client_id": "c", "client_secret": "s", "public_base": "https://auth.example.com"})
        try:
            st, hdr, _ = self.req("GET", "/auth/login", headers={"Host": "evil.example"})
            self.assertEqual(st, 302)
            self.assertIn("redirect_uri=https%3A%2F%2Farr.example.com%2Fauth%2Fcallback", hdr["Location"])
            self.assertNotIn("evil.example", hdr["Location"])
        finally:
            web.PUBLIC_URL = old[0]
            web.auth.OIDC.clear()
            web.auth.OIDC.update(old[1])

    def test_static_cannot_escape(self):
        self.assertEqual(self.req("GET", "/../hub/auth.py")[0], 404)
        self.assertEqual(self.req("GET", "/%2e%2e/config.json")[0], 404)


if __name__ == "__main__":
    unittest.main()

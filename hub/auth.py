"""Sign-in: hashed password, signed session cookies, per-client lockout, and Authentik (OIDC) single sign-on."""
import base64
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import threading
import time
import urllib.parse

from .settings import CFG, SECRET, SESSION_DAYS, TRUSTED_PROXIES
from .util import ApiError, http

PBKDF2_ITERATIONS = 600_000


# ---------------------------------------------------------------- password hashing

def hash_password(password, salt=None, iterations=PBKDF2_ITERATIONS):
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${base64.b64encode(dk).decode()}"


def check_password(password, cfg=None):
    """True if password matches. Accepts the hashed form, and the legacy plain-text form for old configs."""
    cfg = CFG if cfg is None else cfg
    stored = cfg.get("password_hash")
    if stored:
        try:
            algo, iters, salt, _ = stored.split("$", 3)
        except ValueError:
            return False
        if algo != "pbkdf2_sha256":
            return False
        return hmac.compare_digest(hash_password(str(password), salt, int(iters)), stored)
    plain = cfg.get("password")
    return bool(plain) and hmac.compare_digest(str(password).encode(), plain.encode())


# ---------------------------------------------------------------- signed tokens

def _b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _key(typ):
    """Separate HMAC key per token type, so one kind of token can never be accepted as another."""
    return hmac.new(SECRET, f"arrhub-token:{typ}".encode(), hashlib.sha256).digest()


def sign(payload, ttl, typ):
    body = _b64(json.dumps({**payload, "typ": typ, "exp": int(time.time()) + ttl}, separators=(",", ":")).encode())
    return body + "." + _b64(hmac.new(_key(typ), body.encode(), hashlib.sha256).digest())


def unsign(token, typ):
    """Payload dict of a valid, unexpired token of the given type, else None."""
    try:
        body, sig = token.split(".", 1)
        good = _b64(hmac.new(_key(typ), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            return None
        data = json.loads(_unb64(body))
        if not isinstance(data, dict) or data.get("typ") != typ:
            return None
        return data if int(data.get("exp", 0)) > time.time() else None
    except (ValueError, AttributeError, TypeError):
        return None


class AuthError(ApiError):
    """Sign-in failure with a short code; the login page shows a fixed message per code (no reflected text)."""

    def __init__(self, msg, status, code):
        super().__init__(msg, status)
        self.code = code


_once = {}
_once_lock = threading.Lock()


def use_once(key, keep=900):
    """True the first time a key is seen (within `keep` seconds), False afterwards."""
    with _once_lock:
        now = time.time()
        for k in [k for k, ts in _once.items() if now - ts > keep]:
            del _once[k]
        if key in _once:
            return False
        _once[key] = now
        return True


def make_session(user, method):
    return sign({"u": user, "m": method}, SESSION_DAYS * 86400, "session")


def read_session(cookie_header):
    for part in (cookie_header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == "arrhub":
            data = unsign(v, "session")
            if data and "u" in data:
                return data
    return None


# ---------------------------------------------------------------- client address behind the reverse proxy

def _trusted(ip):
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.version == 6 and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return any(addr in net for net in TRUSTED_PROXIES)


def client_info(remote_ip, headers):
    """(client_ip, scheme, via_proxy). Forwarded headers count only when the direct peer is a trusted proxy."""
    if not _trusted(remote_ip):
        return remote_ip, "http", False
    chain = [p.strip() for p in (headers.get("X-Forwarded-For") or "").split(",") if p.strip()]
    client = remote_ip
    for hop in reversed(chain):  # right-most address that is not one of our proxies
        client = hop
        if not _trusted(hop):
            break
    # Behind Cloudflare -> NetBird, the chain may end at a Cloudflare edge address; Cloudflare then names
    # the visitor in CF-Connecting-IP. Only believed when every hop so far was a trusted proxy.
    cf = (headers.get("CF-Connecting-IP") or "").strip()
    if _trusted(client) and cf:
        try:
            client = str(ipaddress.ip_address(cf))
        except ValueError:
            pass
    proto = (headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip().lower()
    return client, "https" if proto == "https" else "http", True


# ---------------------------------------------------------------- lockout

class Limiter:
    """At most `per_client` failed logins per client per window, and a global ceiling against spraying."""

    def __init__(self, per_client=8, overall=100, window=300):
        self.per_client, self.overall, self.window = per_client, overall, window
        self.fails = {}
        self.lock = threading.Lock()

    def _prune(self, now):
        for ip in list(self.fails):
            self.fails[ip] = [t for t in self.fails[ip] if now - t < self.window]
            if not self.fails[ip]:
                del self.fails[ip]

    def check(self, ip):
        now = time.time()
        with self.lock:
            self._prune(now)
            if len(self.fails.get(ip, ())) >= self.per_client or sum(map(len, self.fails.values())) >= self.overall:
                raise ApiError("too many attempts, wait a few minutes", 429)

    def fail(self, ip):
        with self.lock:
            self.fails.setdefault(ip, []).append(time.time())

    def reset(self, ip):
        with self.lock:
            self.fails.pop(ip, None)


LIMITER = Limiter()


def password_allowed(via_proxy):
    """password_login: true (anywhere), "lan" (only when not coming through the public proxy) or false."""
    mode = CFG.get("password_login", True)
    if mode == "lan":
        return not via_proxy
    return bool(mode) and bool(CFG.get("password_hash") or CFG.get("password"))


def login(password, ip, via_proxy):
    if not password_allowed(via_proxy):
        raise ApiError("password sign-in is turned off here, use Authentik", 403)
    LIMITER.check(ip)
    if not check_password(password):
        LIMITER.fail(ip)
        time.sleep(0.7)
        raise ApiError("wrong password", 401)
    LIMITER.reset(ip)
    return make_session("admin", "password")


# ---------------------------------------------------------------- OIDC (Authentik)

OIDC = CFG.get("oidc") or {}


def oidc_enabled():
    return bool(OIDC.get("client_id") and OIDC.get("client_secret") and OIDC.get("public_base"))


def _endpoint(kind):
    public = OIDC["public_base"].rstrip("/")
    internal = (OIDC.get("internal_base") or public).rstrip("/")
    slug = OIDC.get("slug", "arrhub")
    return {
        "authorize": f"{public}/application/o/authorize/",
        "token": f"{internal}/application/o/token/",
        "userinfo": f"{internal}/application/o/userinfo/",
        "logout": f"{public}/application/o/{slug}/end-session/",
    }[kind]


_NEXT = re.compile(r"/(?!/)[A-Za-z0-9._~!$&'()*+,;=:@%/?#-]*")


def safe_next(nxt):
    """Only same-site relative paths of plain URL characters (no control characters, no //host, no backslash),
    so the sign-in redirect can be neither an open redirect nor a header injection."""
    if not isinstance(nxt, str) or len(nxt) > 512 or not _NEXT.fullmatch(nxt):
        return "/"
    parts = urllib.parse.urlsplit(nxt)
    if parts.scheme or parts.netloc:
        return "/"
    return nxt


def oidc_start(base_url, nxt, app_challenge=None):
    """Returns (authorize URL, signed state cookie value). PKCE + state, kept in a short-lived signed cookie.

    app_challenge: set when the Android app started the sign-in in the phone's browser; the session is then
    handed back to the app with a one-time code instead of a cookie (see app_code / app_redeem)."""
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(24)
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    redirect = base_url + "/auth/callback"
    query = urllib.parse.urlencode({
        "response_type": "code", "client_id": OIDC["client_id"], "redirect_uri": redirect,
        "scope": "openid profile email", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256",
    })
    payload = {"s": state, "v": verifier, "r": redirect, "n": safe_next(nxt)}
    if app_challenge:
        payload["a"] = app_challenge
    cookie = sign(payload, 600, "state")
    return f"{_endpoint('authorize')}?{query}", cookie


def oidc_finish(params, state_cookie):
    """Exchange the code (server to server) and return (session token, next path)."""
    st = unsign(state_cookie or "", "state")
    if not st:
        raise AuthError("sign-in expired", 400, "expired")
    if params.get("error"):
        raise AuthError("Authentik refused the sign-in", 403, "refused")
    if not hmac.compare_digest(str(params.get("state", "")), st["s"]):
        raise AuthError("sign-in state mismatch", 400, "mismatch")
    if not use_once("state:" + st["s"]):  # a state cookie works for exactly one callback
        raise AuthError("sign-in state already used", 400, "used")
    token, _ = http("POST", _endpoint("token"), form={
        "grant_type": "authorization_code", "code": params.get("code", ""), "redirect_uri": st["r"],
        "client_id": OIDC["client_id"], "client_secret": OIDC["client_secret"], "code_verifier": st["v"],
    }, timeout=15)
    if not isinstance(token, dict) or not token.get("access_token"):
        raise ApiError("Authentik did not return a token", 502)
    info, _ = http("GET", _endpoint("userinfo"), {"Authorization": f"Bearer {token['access_token']}"}, timeout=15)
    if not isinstance(info, dict):
        raise ApiError("Authentik did not return user info", 502)
    user = info.get("preferred_username") or info.get("email") or info.get("sub")
    allowed = OIDC.get("allowed_groups") or []
    if allowed and not set(allowed) & set(info.get("groups") or []):
        raise AuthError(f"{user} is not in an allowed group", 403, "denied")
    return make_session(user, "authentik"), st["n"], st.get("a")


def oidc_logout_url():
    return _endpoint("logout") if oidc_enabled() else None


# ---------------------------------------------------------------- Android app hand-off
# The app opens /auth/login?app=1&ac=<challenge> in the phone's browser (where passkeys work). After sign-in the
# browser gets an opaque one-time code for arrhub-app://login; the app redeems it inside its own WebView together
# with the secret behind the challenge. The code is only a random lookup key: the session itself stays on the
# server until it is redeemed, so a code caught by another app (or left in browser history) is useless.

APP_CODE_TTL = 120
_app_codes = {}
_app_codes_lock = threading.Lock()


def app_code(session_token, challenge, nxt):
    code = secrets.token_urlsafe(32)
    with _app_codes_lock:
        now = time.time()
        for k in [k for k, v in _app_codes.items() if v[3] < now]:
            del _app_codes[k]
        _app_codes[code] = (session_token, challenge, nxt, now + APP_CODE_TTL)
    return code


def app_redeem(code, verifier):
    with _app_codes_lock:
        entry = _app_codes.get(str(code or ""))
        if not entry or entry[3] < time.time():
            _app_codes.pop(str(code or ""), None)
            raise AuthError("sign-in link expired", 400, "expired")
        token, challenge, nxt, _ = entry
        expected = _b64(hashlib.sha256(str(verifier or "").encode()).digest())
        if not hmac.compare_digest(expected, challenge):
            raise AuthError("sign-in link does not belong to this app", 403, "foreign")
        del _app_codes[code]  # single use
    return token, safe_next(nxt)

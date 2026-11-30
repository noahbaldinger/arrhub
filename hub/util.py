"""Shared helpers: HTTP client, TTL cache, parallel gather."""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

POOL = ThreadPoolExecutor(max_workers=24)


class ApiError(Exception):
    def __init__(self, msg, status=502):
        super().__init__(msg)
        self.status = status


# ---------------------------------------------------------------- http helper

def http(method, url, headers=None, body=None, form=None, timeout=8, raw=False):
    """Returns (parsed_json_or_text_or_bytes, response_headers)."""
    data = None
    hdrs = {"Accept": "application/json", "User-Agent": "arrhub"}
    if headers:
        hdrs.update(headers)
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    elif form is not None:
        data = urllib.parse.urlencode(form).encode()
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"
    if not url.startswith(("http://", "https://")):
        raise ApiError(f"refusing non-http URL: {url[:40]}", 400)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
            payload = resp.read()
            rh = resp.headers
    except urllib.error.HTTPError as e:
        detail = e.read()[:50000].decode("utf-8", "replace")
        raise ApiError(f"HTTP {e.code}: {_error_text(detail) or e.reason}", 502) from None
    except Exception as e:  # noqa: BLE001  (timeouts, DNS, refused...)
        reason = getattr(e, "reason", e)
        raise ApiError(f"unreachable ({reason})", 502) from None
    if raw:
        return payload, rh
    text = payload.decode("utf-8", "replace")
    if not text.strip():
        return None, rh
    try:
        return json.loads(text), rh
    except ValueError:
        return text, rh


def _error_text(detail):
    try:
        j = json.loads(detail)
    except ValueError:
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", detail)).strip()[:200]
    if isinstance(j, list) and j and isinstance(j[0], dict):
        return "; ".join(str(x.get("errorMessage") or x.get("message") or x) for x in j)[:300]
    if isinstance(j, dict):
        return str(j.get("message") or j.get("error") or j)[:300]
    return str(j)[:200]


# ---------------------------------------------------------------- tiny ttl cache

_cache = {}
_cache_lock = threading.Lock()


def cached(key, ttl, fn):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
    val = fn()
    with _cache_lock:
        _cache[key] = (now + ttl, val)
    return val


def bust(*prefixes):
    with _cache_lock:
        for k in list(_cache):
            if any(k.startswith(p) for p in prefixes):
                del _cache[k]


def gather(tasks):
    """tasks: {name: callable} -> {name: result | {'error': str}} run in parallel."""
    futs = {k: POOL.submit(fn) for k, fn in tasks.items()}
    out = {}
    for k, f in futs.items():
        try:
            out[k] = f.result()
        except ApiError as e:
            out[k] = {"error": str(e)}
        except Exception as e:  # noqa: BLE001
            out[k] = {"error": f"{type(e).__name__}: {e}"}
    return out


def failed(x):
    return isinstance(x, dict) and "error" in x and len(x) == 1




def _timed(fn):
    t = time.time()
    val = fn()
    return val, int((time.time() - t) * 1000)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

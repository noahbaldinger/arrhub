"""The Android app's latest build, served by arrhub itself (the GitHub repo is private, so phones can't fetch it there).

android/build.sh writes android/dist/arrhub.apk and android/dist/arrhub.json ({"versionCode", "versionName"}).
Only release-signed builds write the JSON, so a debug build is never offered as an update.
"""
import hashlib
import json
import os
import threading

from .settings import APP_DIR
from .util import ApiError

DIST = os.path.join(APP_DIR, "android", "dist")
APK = os.path.join(DIST, "arrhub.apk")
META = os.path.join(DIST, "arrhub.json")

_lock = threading.Lock()
_cache = {}  # (mtime, size) of the APK -> sha256


def _sha256(stat):
    key = (stat.st_mtime_ns, stat.st_size)
    with _lock:
        if key not in _cache:
            h = hashlib.sha256()
            with open(APK, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 16), b""):
                    h.update(chunk)
            _cache.clear()
            _cache[key] = h.hexdigest()
        return _cache[key]


def info(_q=None):
    """{available, versionCode, versionName, size, sha256}; available is False when no release build is there."""
    try:
        with open(META, encoding="utf-8") as f:
            meta = json.load(f)
        stat = os.stat(APK)
        code = int(meta["versionCode"])
        name = str(meta.get("versionName") or code)[:40]
    except (OSError, ValueError, KeyError, TypeError):
        return {"available": False}
    return {"available": True, "versionCode": code, "versionName": name, "size": stat.st_size, "sha256": _sha256(stat)}


def apk():
    """(bytes, filename) of the current APK."""
    if not info().get("available"):
        raise ApiError("no app build available", 404)
    try:
        with open(APK, "rb") as f:
            return f.read(), "arrhub.apk"
    except OSError as e:
        raise ApiError("no app build available", 404) from e

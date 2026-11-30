#!/usr/bin/env python3
"""Collect API keys from the stack's own config files and write <stack config>/arrhub/config.json.

    python3 arrhub/discover.py [stack-config-dir]

stack-config-dir holds one folder per app (sonarr/config.xml, radarr/config.xml, sabnzbd/sabnzbd.ini,
bazarr/config/config.yaml, seerr/settings.json, ...). Default: ./config next to the arrhub folder,
or $ARRHUB_STACK_CONFIG. Apps without a folder there are left out; add them to config.json by hand if needed.

Re-run it whenever an app's API key changes, then `docker compose restart arrhub`.
Everything already in config.json (URLs, password hash, secret, oidc, notifications, links...) is preserved:
only API keys are refreshed. A plain-text "password" left over from older versions is replaced by its hash.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ARG = sys.argv[1] if __name__ == "__main__" and len(sys.argv) > 1 else None  # passwd.py imports this module
CFG = os.path.abspath(_ARG or os.environ.get("ARRHUB_STACK_CONFIG") or os.path.join(ROOT, "config"))
OUT = os.path.join(CFG, "arrhub", "config.json")
SECRET_KEYS = ("api_key", "password", "username")  # refreshed on every run; everything else is only filled in when missing


def read(path):
    with open(os.path.join(CFG, path), encoding="utf-8", errors="replace") as f:
        return f.read()


def hash_password(password, iterations=600_000):
    """Same format as hub/auth.py: pbkdf2_sha256$iterations$salt$base64."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${base64.b64encode(dk).decode()}"


def xml_key(app):
    return re.search(r"<ApiKey>(.*?)</ApiKey>", read(f"{app}/config.xml")).group(1)


def sab_key():
    return re.search(r"^api_key = (\S+)", read("sabnzbd/sabnzbd.ini"), re.M).group(1)


def bazarr_key():
    block = re.search(r"^auth:\n((?:  .*\n)+)", read("bazarr/config/config.yaml"), re.M).group(1)
    return re.search(r"^  apikey: '?([^'\n]+)'?", block, re.M).group(1)


def seerr():
    s = json.loads(read("seerr/settings.json"))
    return s["main"]["apiKey"], s.get("jellyfin", {}).get("apiKey", "")


def qbit_login():
    """qBittorrent only stores a password hash, so reuse the login Sonarr/Radarr already hold."""
    for app in ("sonarr", "radarr"):
        db = os.path.join(CFG, app, f"{app}.db")
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
            rows = con.execute(
                "SELECT Settings FROM DownloadClients WHERE Implementation='QBittorrent'"
            ).fetchall()
            con.close()
            for (raw,) in rows:
                s = json.loads(raw)
                if s.get("password"):
                    return s.get("username") or "admin", s["password"]
        except Exception as e:  # noqa: BLE001
            print(f"  ({app}.db: {e})")
    return "admin", ""


def attempt(label, fn, default=""):
    try:
        v = fn()
        print(f"  ok    {label}")
        return v
    except Exception as e:  # noqa: BLE001
        print(f"  MISS  {label}: {e}")
        return default


def main():
    old = {}
    if os.path.exists(OUT):
        with open(OUT) as f:
            old = json.load(f)
    print(f"Discovering credentials in {CFG}:")
    has = lambda app: os.path.isdir(os.path.join(CFG, app))  # noqa: E731
    seerr_key, jelly_key = attempt("seerr (+ its jellyfin key)", seerr, ("", "")) if has("seerr") else ("", "")
    qb_user, qb_pass = attempt("qbittorrent login (from sonarr/radarr)", qbit_login, ("admin", ""))
    # a torrent client behind gluetun is reached through gluetun's network namespace
    qb_host = "gluetun" if has("gluetun") else "qbittorrent"
    found = {
        "sonarr": {"url": "http://sonarr:8989", "port": 8989, "api_key": has("sonarr") and attempt("sonarr", lambda: xml_key("sonarr"))},
        "radarr": {"url": "http://radarr:7878", "port": 7878, "api_key": has("radarr") and attempt("radarr", lambda: xml_key("radarr"))},
        "prowlarr": {"url": "http://prowlarr:9696", "port": 9696, "api_key": has("prowlarr") and attempt("prowlarr", lambda: xml_key("prowlarr"))},
        "bazarr": {"url": "http://bazarr:6767", "port": 6767, "api_key": has("bazarr") and attempt("bazarr", bazarr_key)},
        "seerr": {"url": "http://seerr:5055", "port": 5055, "api_key": seerr_key},
        "sabnzbd": {"url": "http://sabnzbd:8080", "port": 8080, "api_key": has("sabnzbd") and attempt("sabnzbd", sab_key)},
        "qbittorrent": {"url": f"http://{qb_host}:8080", "port": 8080, "username": qb_user, "password": qb_pass},
        "jellyfin": {"url": "http://jellyfin:8096", "port": 8096, "api_key": jelly_key},
        "wizarr": {"url": "http://wizarr:5690", "port": 5690},
        "authentik": {"url": "http://authentik-server:9000", "port": 9000},
    }
    services = old.get("services", {})
    for name, vals in found.items():
        if name not in services and not has(name) and not (name == "qbittorrent" and qb_pass):
            continue  # not part of this stack
        cur = services.setdefault(name, {})
        for k, v in vals.items():
            if k in SECRET_KEYS:
                if v or k not in cur:  # never blank out a value that was set by hand
                    cur[k] = v or ""
            elif k not in cur:  # URLs and ports set by hand win
                cur[k] = v
    cfg = dict(old)  # keep everything set by hand: oidc, notifications, tracker, stuck, links...
    new_password = None
    if not old.get("password_hash"):
        new_password = old.get("password") or secrets.token_urlsafe(12)
        cfg["password_hash"] = hash_password(new_password)
    cfg.pop("password", None)  # never keep the plain-text password
    cfg.update({
        "secret": old.get("secret") or secrets.token_hex(32),
        # only manage this compose project's containers ("" = every container on the host)
        "compose_project": old.get("compose_project", os.environ.get("COMPOSE_PROJECT_NAME", "")),
        # host the UI uses for app links that have no public "link" set in services
        "lan_host": old.get("lan_host", ""),
        "docker": old.get("docker", "http://arrhub-docker:2375"),
        "services": services,
    })
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    fd = os.open(OUT, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2)
    os.chmod(OUT, 0o600)
    print(f"\nWrote {OUT}")
    if new_password and "password" not in old:
        print(f"Login password: {new_password}   (change it with: python3 arrhub/passwd.py)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

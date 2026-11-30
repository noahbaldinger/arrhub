"""Configuration loaded once at start-up from /config/config.json (written by discover.py)."""
import ipaddress
import json
import os

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.environ.get("ARRHUB_CONFIG", "/config/config.json")
STATE_DIR = os.environ.get("ARRHUB_STATE", "/state")
STATIC = os.path.join(APP_DIR, "static")
PORT = int(os.environ.get("ARRHUB_PORT", "8484"))
SESSION_DAYS = 30

with open(CONFIG_PATH) as _f:
    CFG = json.load(_f)
SVC = CFG.get("services", {})
SECRET = CFG["secret"].encode()
PROJECT = CFG.get("compose_project") or None  # only list this compose project's containers; unset = all containers
DOCKER = CFG.get("docker", "http://arrhub-docker:2375").rstrip("/")
PROTECTED = {"arrhub", "arrhub-docker"}  # never stop the console from inside the console
PUBLIC_URL = (CFG.get("public_url") or "").rstrip("/")  # e.g. https://arr.example.com; pins the sign-in redirect

# Reverse proxies whose X-Forwarded-* headers are believed (CIDRs). Default: none, so nobody can spoof a client address.
TRUSTED_PROXIES = [ipaddress.ip_network(n, strict=False) for n in CFG.get("trusted_proxies", [])]

# The VPN container and the torrent client that shares its network (restarted together; watched by self-healing).
VPN_CONTAINER = CFG.get("vpn_container", "gluetun")
TORRENT_CONTAINER = CFG.get("torrent_container", "qbittorrent")
# Services that cannot do anything without an API key
KEYED = {"sonarr", "radarr", "prowlarr", "bazarr", "seerr", "sabnzbd", "jellyfin"}


def configured(name):
    """True when a service is set up in config.json (it has a URL, and an API key where one is needed)."""
    s = SVC.get(name) or {}
    if not s.get("url") or s.get("enabled") is False:
        return False
    return bool(s.get("api_key")) if name in KEYED else True

TRACKER = {"min_seed_hours": 120, "window_days": 21, **CFG.get("tracker", {})}


def state_path(name):
    """Path inside the writable state volume, or None when it is not mounted/writable."""
    if os.path.isdir(STATE_DIR) and os.access(STATE_DIR, os.W_OK):
        return os.path.join(STATE_DIR, name)
    return None

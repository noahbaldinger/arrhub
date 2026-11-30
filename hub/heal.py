"""Self-healing (opt-in): fix known failure modes without a person stepping in.

config.json:
  "heal": {"vpn": true, "unhealthy": false, "after_min": 10, "cooldown_min": 60, "max_per_day": 4}

- vpn: the torrent client not connectable for after_min minutes -> restart the VPN container (vpn_container,
  default gluetun; the torrent client is restarted with it).
- unhealthy: a container reported unhealthy for after_min minutes -> restart it (never arrhub itself).
Each fix is notified (event "heal") and logged; cooldown and a daily cap stop restart loops.
"""
import json
import os
import threading
import time
from collections import deque

from .settings import CFG, PROTECTED, VPN_CONTAINER, state_path
from .util import ApiError

HCFG = {"vpn": False, "unhealthy": False, "after_min": 10, "cooldown_min": 60, "max_per_day": 4, **(CFG.get("heal") or {})}
LOG = deque(maxlen=40)
_last = {}  # target -> last action time
_lock = threading.Lock()


def _path():
    return state_path("heal.json")


def load():
    p = _path()
    if p and os.path.exists(p):
        try:
            with open(p) as f:
                data = json.load(f)
            _last.update(data.get("last", {}))
            LOG.extend(data.get("log", []))
        except (OSError, ValueError):
            pass


def _save():
    p = _path()
    if not p:
        return
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"last": _last, "log": list(LOG)}, f)
    os.replace(tmp, p)


def _allowed(target):
    now = time.time()
    if now - _last.get(target, 0) < HCFG["cooldown_min"] * 60:
        return False
    today = sum(1 for e in LOG if now - e["time"] < 86400)
    return today < HCFG["max_per_day"]


def plan(active, now=None):
    """Which containers to restart, from the watcher's active problems ({key: {"since", ...}})."""
    now = now or time.time()
    due = HCFG["after_min"] * 60
    out = []
    vpn = active.get("vpn:qbit")
    if HCFG["vpn"] and vpn and now - vpn["since"] >= due:
        out.append((VPN_CONTAINER, "qBittorrent was not connectable for {m} minutes"))
    if HCFG["unhealthy"]:
        for key, info in active.items():
            name = key.split(":", 1)[1] if key.startswith("container:") else None
            if name and name not in PROTECTED and "unhealthy" in info.get("title", "") and now - info["since"] >= due:
                if name != VPN_CONTAINER or not any(t == VPN_CONTAINER for t, _ in out):
                    out.append((name, f"{name} was unhealthy for {{m}} minutes"))
    return out


def run(active, notify):
    """Called by the watcher after each check. notify(title, message, priority, event)."""
    from .dockerops import container_act
    for target, why in plan(active):
        with _lock:
            if not _allowed(target):
                continue
            _last[target] = time.time()
        reason = why.format(m=HCFG["after_min"])
        try:
            res = container_act({"name": target, "action": "restart"})
            ok, detail = True, res.get("note") or "restarted"
        except ApiError as e:
            ok, detail = False, str(e)
        with _lock:
            LOG.appendleft({"time": time.time(), "target": target, "reason": reason, "ok": ok, "detail": detail})
            _save()
        notify(f"Self-healing: restarted {target}" if ok else f"Self-healing failed: {target}",
               f"{reason}. {detail}", "normal" if ok else "high", "heal")


def status():
    return {"rules": {**{k: HCFG[k] for k in ("vpn", "unhealthy", "after_min", "cooldown_min", "max_per_day")}, "vpn_container": VPN_CONTAINER},
            "log": list(LOG)[:20]}

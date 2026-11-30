"""Background watcher: sends a notification when something breaks (and when it recovers), optionally replaces stuck downloads.

Targets live in config.json under "notifications": {"targets": [...]} with entries like
  {"type": "ntfy", "url": "https://ntfy.sh/my-topic", "token": ""}
  {"type": "gotify", "url": "https://gotify.example", "token": "app-token"}
  {"type": "discord", "url": "https://discord.com/api/webhooks/..."}
"""
import functools
import json
import os
import threading
import time
from collections import deque

from .settings import CFG, VPN_CONTAINER, state_path
from .util import ApiError, http, gather, failed

NCFG = {"interval": 60, "disk_free_gb": 100, "targets": [], **(CFG.get("notifications") or {})}
EVENTS = {  # event key prefix -> (title, enabled by default)
    "service": ("Service down", True), "container": ("Container problem", True), "vpn": ("VPN / torrent port", True),
    "disk": ("Low disk space", True), "queue": ("Download problem", True), "failed": ("Import failed", True),
    "request": ("New request", True), "tracker": ("Tracker seeding rule at risk", True), "stuck": ("Stuck download replaced", True),
    "heal": ("Self-healing action", True),
}
ENABLED = {k: (NCFG.get("events") or {}).get(k, default) for k, (_, default) in EVENTS.items()}
# ntfy tags become emojis on the phone
TAGS = {"service": "rotating_light", "container": "whale", "vpn": "lock", "disk": "floppy_disk", "queue": "warning",
        "failed": "x", "request": "inbox_tray", "tracker": "shield", "stuck": "recycle", "test": "tada", "heal": "adhesive_bandage"}
LOG = deque(maxlen=60)
_state = {"active": {}, "seen": {}}
_lock = threading.Lock()


def _load():
    p = state_path("notify.json")
    if p and os.path.exists(p):
        try:
            with open(p) as f:
                data = json.load(f)
            _state.update(active=data.get("active", {}), seen=data.get("seen", {}))
            LOG.extend(data.get("log", []))
        except (OSError, ValueError):
            pass


def _save():
    p = state_path("notify.json")
    if not p:
        return
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"active": _state["active"], "seen": _state["seen"], "log": list(LOG)}, f)
    os.replace(tmp, p)


# ---------------------------------------------------------------- senders

def _send_one(t, title, message, priority, event=None):
    kind, url = t.get("type"), (t.get("url") or "").strip()
    if not url.startswith(("https://", "http://")):
        raise ApiError(f"{kind}: url must start with http(s)://", 400)
    if kind == "ntfy":
        tag = "white_check_mark" if title.startswith("Resolved") else TAGS.get(event, "bell")
        hdr = {"Title": title, "Priority": {"high": "4", "low": "2"}.get(priority, "3"), "Tags": tag}
        if NCFG.get("click"):  # tapping the notification opens arrhub
            hdr["Click"] = NCFG["click"]
        if t.get("token"):
            hdr["Authorization"] = f"Bearer {t['token']}"
        import urllib.request
        req = urllib.request.Request(url, data=message.encode(), headers={**hdr, "User-Agent": "arrhub"}, method="POST")
        with urllib.request.urlopen(req, timeout=10):  # nosec B310
            pass
    elif kind == "gotify":
        http("POST", f"{url.rstrip('/')}/message?token={t.get('token', '')}",
             body={"title": title, "message": message, "priority": {"high": 8, "low": 2}.get(priority, 5)}, timeout=10)
    elif kind == "discord":
        http("POST", url, body={"username": "arrhub", "content": f"**{title}**\n{message}"[:1900]}, timeout=10)
    else:
        raise ApiError(f"unknown notification type {kind!r}", 400)


def send(title, message, priority="normal", event=None):
    targets = NCFG.get("targets") or []
    errors = []
    for t in targets:
        try:
            _send_one(t, title, message, priority, event)
        except Exception as e:  # noqa: BLE001  one broken target must not stop the others
            errors.append(f"{t.get('type')}: {getattr(e, 'reason', e)}")
    LOG.appendleft({"time": time.time(), "title": title, "message": message, "event": event,
                    "delivered": len(targets) - len(errors), "errors": errors})
    return errors


# ---------------------------------------------------------------- conditions

def _conditions():
    """Current problems as {key: (event, title, message, priority)} plus one-shot events."""
    from . import downloads, overview, tracker
    from .clients import arr, seerr
    from .dockerops import containers
    cond, oneshot = {}, []
    res = gather({"services": overview.service_status, "disks": overview.disks, "transfer": overview.transfer,
                  "containers": lambda: containers(stats=False), "queue": downloads.arr_queue,
                  "tracker": tracker.tracker_view,
                  "requests": lambda: seerr("request?take=20&skip=0&sort=added&filter=pending").get("results", []),
                  "history": lambda: {app: arr(app, "history", params={"pageSize": 30, "sortKey": "date", "sortDirection": "descending",
                                                                         "eventType": 4})["records"]  # 4 = download failed
                                      for app in ("sonarr", "radarr")}})
    if not failed(res["services"]):
        for s in res["services"]:
            if not s["ok"]:
                cond[f"service:{s['key']}"] = ("service", f"{s['label']} is down", s.get("error", ""), "high")
    if not failed(res["containers"]):
        for c in res["containers"]:
            if c["state"] != "running":
                cond[f"container:{c['name']}"] = ("container", f"Container {c['name']} is {c['state']}", c["status"], "high")
            elif c.get("health") == "unhealthy":
                cond[f"container:{c['name']}"] = ("container", f"Container {c['name']} is unhealthy", c["status"], "high")
    qb = None if failed(res["transfer"]) else res["transfer"].get("qbittorrent")
    if qb and not failed(qb) and qb.get("status") != "connected":
        cond["vpn:qbit"] = ("vpn", "Torrent client not connectable", f"qBittorrent reports '{qb.get('status')}'. Check {VPN_CONTAINER}.", "high")
    if not failed(res["disks"]):
        for d in res["disks"]:
            if d["free"] < NCFG["disk_free_gb"] * 1024 ** 3:
                cond[f"disk:{d['path']}"] = ("disk", f"Low disk space on {d['path']}", f"{d['free'] / 1024 ** 3:.0f} GB free", "high")
    if not failed(res["queue"]):
        for q in res["queue"]["items"]:
            if q.get("tracked") == "error":
                cond[f"queue:{q['app']}:{q['id']}"] = ("queue", f"Download problem: {q['title']}", "; ".join(q["messages"][:2]) or q.get("state") or "", "normal")
    if not failed(res["tracker"]) and "torrents" in res["tracker"]:
        for t in res["tracker"]["torrents"]:
            if t["status"] == "at_risk":
                cond[f"tracker:{t['hash']}"] = ("tracker", f"Seeding rule at risk: {t['name'][:80]}", t.get("why", ""), "high")
    if not failed(res["requests"]):
        for r in res["requests"]:
            oneshot.append((f"request:{r['id']}", "request", "New request waiting for approval",
                            f"Requested by {(r.get('requestedBy') or {}).get('displayName') or 'someone'}", "normal"))
    if not failed(res["history"]):
        for app, rows in res["history"].items():
            for h in rows:
                title = (h.get("series") or {}).get("title") or (h.get("movie") or {}).get("title") or h.get("sourceTitle")
                oneshot.append((f"failed:{app}:{h.get('id')}", "failed", f"Download failed: {title}",
                                (h.get("data") or {}).get("message") or h.get("sourceTitle") or "", "normal"))
    return cond, oneshot


def check_once(first_run=False):
    cond, oneshot = _conditions()
    with _lock:
        active = _state["active"]
        for key, (event, title, msg, prio) in cond.items():
            if key not in active:
                active[key] = {"title": title, "since": time.time(), "event": event}
                if ENABLED.get(event):
                    send(title, msg, prio, event)
        for key in [k for k in active if k not in cond]:
            info = active.pop(key)
            if ENABLED.get(info.get("event")) and info.get("event") not in ("queue", "tracker"):
                send(f"Resolved: {info['title']}", "Back to normal.", "low", info.get("event"))
        seen = _state["seen"]
        for key, event, title, msg, prio in oneshot:
            if key in seen:
                continue
            seen[key] = time.time()
            if not first_run and ENABLED.get(event):
                send(title, msg, prio, event)
        cutoff = time.time() - 30 * 86400
        for k in [k for k, t in seen.items() if t < cutoff]:
            del seen[k]
        _save()


def auto_replace_stuck():
    """Optional (stuck.auto in config.json): replace stalled, non-private downloads. Private-tracker torrents are never touched."""
    if not CFG.get("stuck", {}).get("auto"):
        return
    from .downloads import replace_stuck, stuck_items
    for item in stuck_items()["items"]:
        if item["kind"] == "stalled" and not item["private"]:
            try:
                replace_stuck({"app": item["app"], "id": item["id"]})
                if ENABLED.get("stuck"):
                    send(f"Replaced stuck download: {item['title']}", item["reason"], "low", "stuck")
            except ApiError as e:
                print(f"stuck replace failed for {item['title']}: {e}", flush=True)


def _heal():
    from . import heal
    with _lock:
        active = {k: dict(v) for k, v in _state["active"].items()}
    heal.run(active, lambda title, msg, prio, event: send(title, msg, prio, event) if ENABLED.get(event) else None)


def _loop():
    from . import heal, traffic
    _load()
    heal.load()
    first = not _state["seen"]
    while True:
        for step in (functools.partial(check_once, first_run=first), auto_replace_stuck, _heal, traffic.sample):
            try:
                step()
            except Exception as e:  # noqa: BLE001  the watcher must survive anything, and one step must not stop the next
                print(f"watcher error: {type(e).__name__}: {e}", flush=True)
        first = False
        time.sleep(max(30, int(NCFG["interval"])))


def start():
    threading.Thread(target=_loop, name="notify", daemon=True).start()


# ---------------------------------------------------------------- API

def status(_q):
    def mask(t):
        url = t.get("url") or ""
        return {"type": t.get("type"), "target": url.split("?")[0][:60] + ("…" if len(url) > 60 else ""), "token": bool(t.get("token"))}
    with _lock:
        active = [{"key": k, **v} for k, v in _state["active"].items()]
    return {"targets": [mask(t) for t in NCFG.get("targets") or []], "events": [{"key": k, "title": v[0], "on": ENABLED[k]} for k, v in EVENTS.items()],
            "active": sorted(active, key=lambda a: -a["since"]), "log": list(LOG)[:40],
            "interval": NCFG["interval"], "disk_free_gb": NCFG["disk_free_gb"], "heal": _heal_status()}


def _heal_status():
    from . import heal
    return heal.status()


def test(_body):
    if not NCFG.get("targets"):
        raise ApiError("no notification targets configured yet (notifications.targets in config.json)", 409)
    errors = send("arrhub test", "If you can read this, notifications work.", "normal", "test")
    if errors:
        raise ApiError("; ".join(errors), 502)
    return {"ok": True, "count": len(NCFG["targets"])}

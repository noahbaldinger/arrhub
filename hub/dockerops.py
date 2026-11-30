"""Container list, stats, logs and start/stop/restart through the docker proxy."""
import json
import re
import time
import urllib.parse
from .settings import DOCKER, PROJECT, PROTECTED, TORRENT_CONTAINER, VPN_CONTAINER
from .util import ApiError, POOL, http, bust
from .clients import docker, qb_reset


# ---------------------------------------------------------------- docker

def _project_filter():
    if not PROJECT:
        return ""
    return "&filters=" + urllib.parse.quote(json.dumps({"label": [f"com.docker.compose.project={PROJECT}"]}))


def _stats(cid):
    try:
        s = docker(f"/containers/{cid}/stats?stream=false", timeout=6)
        cpu, pre = s.get("cpu_stats", {}), s.get("precpu_stats", {})
        dc = cpu.get("cpu_usage", {}).get("total_usage", 0) - pre.get("cpu_usage", {}).get("total_usage", 0)
        ds = cpu.get("system_cpu_usage", 0) - pre.get("system_cpu_usage", 0)
        mem = s.get("memory_stats", {})
        used = mem.get("usage", 0) - mem.get("stats", {}).get("inactive_file", 0)
        return {"cpu": round(dc / ds * (cpu.get("online_cpus") or 1) * 100, 1) if ds > 0 and dc >= 0 else 0.0, "mem": max(used, 0)}
    except (ApiError, AttributeError, TypeError):
        return {"cpu": None, "mem": None}


def containers(stats=True):
    rows = docker(f"/containers/json?all=true{_project_filter()}")
    out = []
    for c in rows:
        name = (c.get("Names") or ["/?"])[0].lstrip("/")
        status = c.get("Status", "")
        m = re.search(r"\((healthy|unhealthy|health: starting)\)", status)
        out.append({"id": c["Id"][:12], "name": name, "service": c.get("Labels", {}).get("com.docker.compose.service", name),
                    "image": c.get("Image"), "image_id": c.get("ImageID"), "state": c.get("State"), "status": status,
                    "health": m.group(1) if m else None, "created": c.get("Created"), "protected": name in PROTECTED})
    out.sort(key=lambda x: x["name"])
    if stats:
        running = [c for c in out if c["state"] == "running"]
        for c, s in zip(running, POOL.map(lambda c: _stats(c["id"]), running), strict=True):
            c.update(s)
    return out


def _container_name(name):
    names = {c["name"] for c in containers(stats=False)}
    if name not in names:
        raise ApiError("unknown container", 404)
    return name


def container_act(body):
    name, action = _container_name(body.get("name")), body.get("action")
    if action not in ("start", "stop", "restart"):
        raise ApiError("unknown action", 400)
    if name in PROTECTED and action != "restart":
        raise ApiError("arrhub will not stop itself", 400)
    note = None

    def run(n, a):
        http("POST", f"{DOCKER}/containers/{n}/{a}" + ("?t=120" if a != "start" and n == TORRENT_CONTAINER else ""), timeout=150)
    run(name, action)
    if name == VPN_CONTAINER and action in ("restart", "start") and TORRENT_CONTAINER in {c["name"] for c in containers(stats=False)}:
        # the torrent client lives in the VPN container's network namespace and loses it when that restarts
        time.sleep(3)
        try:
            run(TORRENT_CONTAINER, "restart")
            note = f"{TORRENT_CONTAINER} was restarted too (it shares {VPN_CONTAINER}'s network)"
        except ApiError as e:
            note = f"{VPN_CONTAINER} restarted but {TORRENT_CONTAINER} restart failed: {e}"
        qb_reset()
    bust("containers", "ov-")
    return {"ok": True, "note": note}


def _demux(buf):
    """Docker multiplexes stdout/stderr with 8 byte frame headers for non-tty containers."""
    if len(buf) < 8 or buf[0] not in (0, 1, 2) or buf[1:4] != b"\x00\x00\x00":
        return buf
    out, i = bytearray(), 0
    while i + 8 <= len(buf):
        n = int.from_bytes(buf[i + 4:i + 8], "big")
        out += buf[i + 8:i + 8 + n]
        i += 8 + n
    return bytes(out)


def container_logs(name, tail):
    name = _container_name(name)
    tail = max(10, min(int(tail), 2000))
    raw = docker(f"/containers/{name}/logs?stdout=1&stderr=1&tail={tail}&timestamps=0", timeout=15, raw=True)
    text = _demux(raw).decode("utf-8", "replace")
    return {"name": name, "text": re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)}

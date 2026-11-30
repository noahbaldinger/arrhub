"""Backups overview (*arr + Bazarr) and container image update checks against the registries (read-only)."""
import time
import urllib.parse

from .clients import arr, docker, svc
from .dockerops import containers
from .util import POOL, ApiError, http, cached, gather, failed


# ---------------------------------------------------------------- backups

def backups(_q=None):
    def arr_backups(app):
        rows = arr(app, "system/backup") or []
        return [{"name": b.get("name"), "time": b.get("time"), "size": b.get("size"), "type": b.get("type")} for b in rows]

    def bazarr_backups():
        s = svc("bazarr")
        r = http("GET", f"{s['url']}/api/system/backups", {"X-API-KEY": s["api_key"]})[0] or {}
        return [{"name": b.get("filename"), "time": b.get("date"), "size": b.get("size"), "type": None} for b in r.get("data", [])]
    res = gather({"sonarr": lambda: arr_backups("sonarr"), "radarr": lambda: arr_backups("radarr"),
                  "prowlarr": lambda: arr_backups("prowlarr"), "bazarr": bazarr_backups})
    out = []
    for app, rows in res.items():
        if failed(rows):
            out.append({"app": app, "error": rows["error"]})
            continue
        rows.sort(key=lambda b: b.get("time") or "", reverse=True)
        out.append({"app": app, "count": len(rows), "latest": rows[0] if rows else None})
    return out


# ---------------------------------------------------------------- image updates

ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json", "application/vnd.oci.image.manifest.v1+json",
])


def parse_ref(ref):
    """'lscr.io/linuxserver/sonarr:latest' -> (registry, repo, tag, pinned_digest)."""
    ref, _, digest = ref.partition("@")
    name, tag = ref, "latest"
    if ":" in ref.rsplit("/", 1)[-1]:
        name, tag = ref.rsplit(":", 1)
    first = name.split("/", 1)[0]
    if "/" in name and ("." in first or ":" in first or first == "localhost"):
        registry, repo = first, name.split("/", 1)[1]
    else:
        registry, repo = "docker.io", name if "/" in name else f"library/{name}"
    if registry == "lscr.io":  # LinuxServer's registry fronts ghcr.io
        registry = "ghcr.io"
    return registry, repo, tag, digest or None


def remote_digest(registry, repo, tag):
    if registry == "docker.io":
        tok = http("GET", "https://auth.docker.io/token?" + urllib.parse.urlencode(
            {"service": "registry.docker.io", "scope": f"repository:{repo}:pull"}), timeout=10)[0]
        host = "registry-1.docker.io"
    elif registry == "ghcr.io":
        tok = http("GET", "https://ghcr.io/token?" + urllib.parse.urlencode({"scope": f"repository:{repo}:pull"}), timeout=10)[0]
        host = "ghcr.io"
    else:
        raise ApiError(f"registry {registry} not supported", 400)
    token = (tok or {}).get("token") or (tok or {}).get("access_token")
    _, headers = http("HEAD", f"https://{host}/v2/{repo}/manifests/{tag}",
                      {"Accept": ACCEPT, **({"Authorization": f"Bearer {token}"} if token else {})}, raw=True, timeout=10)
    return headers.get("Docker-Content-Digest")


def _check(c):
    row = {"name": c["name"], "image": c["image"]}
    registry, repo, tag, pinned = parse_ref(c["image"])
    if pinned:
        return {**row, "status": "pinned", "detail": "pinned to an exact digest"}
    try:
        local = docker(f"/images/{c['image_id']}/json") or {}
        have = {d.split("@", 1)[1] for d in local.get("RepoDigests") or [] if "@" in d}
        latest = remote_digest(registry, repo, tag)
    except ApiError as e:
        return {**row, "status": "unknown", "detail": str(e)}
    if not latest:
        return {**row, "status": "unknown", "detail": "registry did not return a digest"}
    status = "current" if latest in have else "update"
    detail = f"newer :{tag} image available" if status == "update" else f"latest :{tag}"
    if status == "current" and tag not in ("latest", "stable", "release") and any(ch.isdigit() for ch in tag):
        detail = f"pinned to version {tag}"
    return {**row, "status": status, "detail": detail}


def _updates():
    rows = [c for c in containers(stats=False) if c.get("image_id")]
    out = list(POOL.map(_check, rows))
    return {"checked": time.time(), "items": sorted(out, key=lambda r: ({"update": 0, "unknown": 1}.get(r["status"], 2), r["name"]))}


def maintenance(q):
    if q.get("refresh", ["0"])[0] == "1":
        from .util import bust
        bust("updates")
    res = gather({"backups": lambda: cached("backups", 120, backups), "updates": lambda: cached("updates", 6 * 3600, _updates)})
    return res

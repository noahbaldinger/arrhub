"""Private-tracker view: seed-time rule per torrent, deadlines, and whether qBittorrent's share limits could break the rule."""
import time
import urllib.parse

from .clients import qbit
from .settings import TRACKER
from .util import gather, failed

# qBittorrent share-limit values: -2 = use the next level up, -1 = no limit, otherwise minutes.
GLOBAL, NONE = -2, -1
ACTIONS = {0: "Stop", 1: "Remove", 2: "Superseed", 3: "Remove with files", "Default": "Default", "Stop": "Stop",
           "Remove": "Remove", "RemoveWithContent": "Remove with files", "EnableSuperSeeding": "Superseed"}


def _effective_limit(t, cats, prefs):
    """(minutes or None, where it comes from, action) of the seeding-time limit that really applies to a torrent."""
    own = t.get("seeding_time_limit", GLOBAL)
    if own not in (GLOBAL, None):
        return (None if own == NONE else own), "torrent", ACTIONS.get(t.get("share_limit_action"), "Default")
    cat = cats.get(t.get("category") or "")
    if cat and cat.get("seeding_time_limit", GLOBAL) != GLOBAL:
        lim = cat["seeding_time_limit"]
        return (None if lim == NONE else lim), f"category {cat['name']}", ACTIONS.get(cat.get("share_limit_action"), "Default")
    if prefs.get("max_seeding_time_enabled"):
        return prefs.get("max_seeding_time"), "global", ACTIONS.get(prefs.get("max_ratio_act"), "Stop")
    return None, "global", None


def _host(url):
    try:
        return urllib.parse.urlparse(url).hostname or ""
    except ValueError:
        return ""


def evaluate(t, cats, prefs, now=None):
    """Status of one private torrent against the tracker's seeding rule."""
    now = now or time.time()
    need = TRACKER["min_seed_hours"] * 3600
    window = TRACKER["window_days"] * 86400
    seeded = t.get("seeding_time") or 0
    done = (t.get("progress") or 0) >= 1 and (t.get("completion_on") or 0) > 0
    limit, source, action = _effective_limit(t, cats, prefs)
    stopped = (t.get("state") or "").startswith(("stopped", "paused")) or t.get("state") in ("error", "missingFiles")
    row = {
        "hash": t["hash"], "name": t["name"], "category": t.get("category") or "", "state": t.get("state"),
        "tracker": _host(t.get("tracker") or ""), "tracker_ok": bool(t.get("tracker")),
        "ratio": t.get("ratio") or 0, "uploaded": t.get("uploaded") or 0, "downloaded": t.get("downloaded") or 0,
        "size": t.get("size") or 0, "progress": t.get("progress") or 0, "seeded": seeded, "need": need,
        "limit_minutes": limit, "limit_source": source, "limit_action": action, "upspeed": t.get("upspeed") or 0,
    }
    if not done:
        row.update(status="downloading", deadline=None, left_needed=need)
        return row
    deadline = t["completion_on"] + window
    left_needed = max(0, need - seeded)
    row.update(deadline=deadline, left_needed=left_needed)
    limit_breaks = limit is not None and limit * 60 < need and action not in (None, "Superseed")
    if left_needed == 0:
        row["status"] = "met"
    elif stopped or limit_breaks or now + left_needed > deadline:
        row["status"] = "at_risk"
        row["why"] = ("stopped before reaching the minimum" if stopped
                      else f"{source} limit {round(limit / 60)} h would {action.lower()} it first" if limit_breaks
                      else "not enough time left before the deadline")
    else:
        row["status"] = "seeding"
    return row


def tracker_view():
    res = gather({"torrents": lambda: qbit("torrents/info"), "cats": lambda: qbit("torrents/categories"),
                  "prefs": lambda: qbit("app/preferences")})
    for k in ("torrents", "cats", "prefs"):
        if failed(res[k]):
            return {"error": res[k]["error"]}
    cats, prefs = res["cats"], res["prefs"]
    rows = [evaluate(t, cats, prefs) for t in res["torrents"] if t.get("private")]
    order = {"at_risk": 0, "downloading": 1, "seeding": 2, "met": 3}
    rows.sort(key=lambda r: (order[r["status"]], r.get("deadline") or 0))
    need_min = TRACKER["min_seed_hours"] * 60
    limits = []
    for c in cats.values():
        lim = c.get("seeding_time_limit", GLOBAL)
        limits.append({"name": c["name"], "minutes": None if lim in (GLOBAL, NONE) else lim,
                       "inherits": lim == GLOBAL, "action": ACTIONS.get(c.get("share_limit_action"), "Default"),
                       "ok": lim in (GLOBAL, NONE) or lim >= need_min})
    glob = prefs.get("max_seeding_time") if prefs.get("max_seeding_time_enabled") else None
    up = sum(r["uploaded"] for r in rows)
    down = sum(r["downloaded"] for r in rows)
    return {
        "rule": {"min_seed_hours": TRACKER["min_seed_hours"], "window_days": TRACKER["window_days"]},
        "summary": {s: sum(1 for r in rows if r["status"] == s) for s in order},
        "ratio": (up / down) if down else None, "uploaded": up, "downloaded": down,
        "global_limit": {"minutes": glob, "action": ACTIONS.get(prefs.get("max_ratio_act"), "Stop") if glob else None,
                         "ok": glob is None or glob >= need_min},
        "categories": sorted(limits, key=lambda x: x["name"].lower()),
        "torrents": rows,
    }

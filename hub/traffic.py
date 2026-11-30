"""Traffic per month (SABnzbd and qBittorrent) and the private-tracker ratio over time.

SABnzbd keeps its own daily history. qBittorrent only knows all-time totals, so the watcher stores one snapshot per
day in /state/traffic.json and months are the difference between snapshots (history starts when arrhub first ran).
"""
import json
import os
import threading
import time
from datetime import datetime, timezone

from .clients import qbit, sab
from .settings import state_path
from .util import ApiError, cached

_lock = threading.Lock()
_last = {"at": 0}
KEEP_DAYS = 800


def _load():
    p = state_path("traffic.json")
    if p and os.path.exists(p):
        try:
            with open(p) as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            pass
    return {}


def sample(force=False):
    """Store today's counters (at most every 10 minutes). Called by the background watcher."""
    if not force and time.time() - _last["at"] < 600:
        return
    _last["at"] = time.time()
    p = state_path("traffic.json")
    if not p:
        return
    from .tracker import tracker_view
    day = datetime.now().strftime("%Y-%m-%d")
    row = {}
    try:
        st = qbit("sync/maindata?rid=0").get("server_state") or {}
        row.update(qb_dl=int(st.get("alltime_dl") or 0), qb_ul=int(st.get("alltime_ul") or 0))
    except ApiError:
        pass
    try:
        tv = cached("tracker", 15, tracker_view)
        if isinstance(tv, dict) and "uploaded" in tv:
            row.update(tr_up=int(tv.get("uploaded") or 0), tr_down=int(tv.get("downloaded") or 0))
    except ApiError:
        pass
    if not row:
        return
    with _lock:
        data = _load()
        days = data.setdefault("days", {})
        days[day] = {**days.get(day, {}), **row}
        for d in sorted(days)[:-KEEP_DAYS]:
            del days[d]
        tmp = p + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, p)


def _months(n=12):
    now = datetime.now()
    out = []
    y, m = now.year, now.month
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out[::-1]


def _view():
    months = _months()
    with _lock:
        days = _load().get("days", {})
    # SABnzbd: its own daily history, summed over all news servers
    sab_month, sab_error = {}, None
    try:
        for srv in (sab("server_stats").get("servers") or {}).values():
            for d, b in (srv.get("daily") or {}).items():
                sab_month[d[:7]] = sab_month.get(d[:7], 0) + int(b or 0)
    except ApiError as e:
        sab_error = str(e)
    # qBittorrent: month = last snapshot of the month minus the last snapshot before it
    snaps = sorted((d, v) for d, v in days.items() if "qb_dl" in v)
    rows = []
    for mo in months:
        inside = [v for d, v in snaps if d[:7] == mo]
        before = [v for d, v in snaps if d[:7] < mo]
        qb_dl = qb_ul = None
        partial = False
        if inside:
            start = before[-1] if before else inside[0]
            partial = not before
            qb_dl = max(0, inside[-1]["qb_dl"] - start["qb_dl"])
            qb_ul = max(0, inside[-1]["qb_ul"] - start["qb_ul"])
        rows.append({"month": mo, "sab_dl": sab_month.get(mo), "qb_dl": qb_dl, "qb_ul": qb_ul, "partial": partial})
    ratio = [{"date": d, "ratio": round(v["tr_up"] / v["tr_down"], 3)} for d, v in sorted(days.items())
             if v.get("tr_down") and "tr_up" in v][-180:]
    last = snaps[-1][1] if snaps else {}
    return {"months": rows, "ratio": ratio, "since": snaps[0][0] if snaps else None,
            "alltime": {"qb_dl": last.get("qb_dl"), "qb_ul": last.get("qb_ul")}, "sab_error": sab_error,
            "time": datetime.now(timezone.utc).isoformat()}


def view(_q):
    return cached("traffic", 300, _view)

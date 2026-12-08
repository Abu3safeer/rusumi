"""Episode renumbering of airing_schedule for series whose AniList episode numbers are known to be wrong.

Config: renumber.json  {"anchor_to_tracker": [<anilist_id>, ...], "match_tolerance_hours": 6}
Local only (no network): uses the cached AniList schedule + the tracker's episodes.json (read-only).
Shared by enrich.py and precheck.py so both compute the same anchor.
"""
import datetime as dt
import json
import os
import re

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(BASE, "renumber.json")
DEFAULT_TOLERANCE_H = 6


def _load(p, d):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return d


def load_config():
    c = _load(CONFIG, {})
    ids = set()
    for a in c.get("anchor_to_tracker") or []:
        try:
            ids.add(str(int(a)))
        except (TypeError, ValueError):
            pass
    tol = c.get("match_tolerance_hours", DEFAULT_TOLERANCE_H)
    try:
        tol = float(tol)
    except (TypeError, ValueError):
        tol = DEFAULT_TOLERANCE_H
    return ids, tol


def single_int(ep):
    if isinstance(ep, bool) or ep is None:
        return None
    if isinstance(ep, int):
        return ep
    if isinstance(ep, float):
        return int(ep) if ep.is_integer() else None
    s = str(ep).strip()
    return int(s) if s.isdigit() else None


def parse_time(s):
    if not s or not isinstance(s, str):
        return None
    try:
        t = dt.datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.astimezone(dt.timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def norm_time(s):
    t = parse_time(s)
    return iso(t) if t else (s if s else None)


def anilist_slots(media):
    """AniList slots in the same shape/order as enrich.airing_schedule: [{"episode", "air_time_utc"}],
    deduped by AniList episode number, sorted by episode number. For anchored series we only use the
    slot *positions/times* here; the episode numbers are then replaced."""
    nodes = ((media or {}).get("airingSchedule") or {}).get("nodes") or []
    seen = {}
    for n in nodes:
        if n.get("episode") is None or not n.get("airingAt"):
            continue
        seen[n["episode"]] = iso(dt.datetime.fromtimestamp(n["airingAt"], dt.timezone.utc))
    return [{"episode": e, "air_time_utc": seen[e]} for e in sorted(seen)]


def tracker_anchor(items, aid):
    """Latest (by air_time_utc) tracker row of the series whose episode is a single integer.
    Returns {"episode": int, "air_time_utc": iso} or None."""
    best = None
    for i in items:
        if not isinstance(i, dict) or str(i.get("anilist_id")) != str(aid):
            continue
        n = single_int(i.get("episode"))
        t = parse_time(i.get("air_time_utc"))
        if n is None or t is None:
            continue
        if best is None or t > best[0]:
            best = (t, n)
    if best is None:
        return None
    return {"episode": best[1], "air_time_utc": iso(best[0])}


def renumber(slots, anchor, tolerance_h=DEFAULT_TOLERANCE_H):
    """Return (new_slots, info). slots = AniList slots sorted by time.
    info: {"mode": "matched"|"after_anchor"|"no_anchor"|"no_slots", "slot_air_time_utc":..., "offset":...}"""
    if not anchor:
        return [dict(s) for s in slots], {"mode": "no_anchor"}
    times = [parse_time(s["air_time_utc"]) for s in slots]
    if not slots:
        return [], {"mode": "no_slots"}
    at = parse_time(anchor["air_time_utc"])
    n = anchor["episode"]
    tol = dt.timedelta(hours=tolerance_h)
    idx, best = None, None
    for k, t in enumerate(times):
        d = abs(t - at)
        if d <= tol:
            # tie (several slots at the same air time): take the last of them
            rank = (d, -k)
            if best is None or rank < best:
                idx, best = k, rank
    mode = "matched"
    if idx is None:
        mode = "after_anchor"
        for k, t in enumerate(times):
            if t > at:
                idx = k
                break
        if idx is None:
            return [dict(s) for s in slots], {"mode": "no_slot_after_anchor"}
    out = []
    for k, s in enumerate(slots):
        num = n + (k - idx)
        if num < 1:
            continue  # slots numbered below 1 are dropped
        out.append({"episode": num, "air_time_utc": s["air_time_utc"]})
    return out, {"mode": mode, "slot_air_time_utc": slots[idx]["air_time_utc"], "offset": n - idx}


def applied_record(anchor, info, schedule):
    """What gets stored in cache/status.json -> renumber_applied[<aid>]."""
    return {"anchor": anchor, "mode": info.get("mode"), "slot_air_time_utc": info.get("slot_air_time_utc"),
            "schedule_len": len(schedule)}


# ------------------------------------------------------------------ holds ("upcoming schedule delayed")
def load_holds():
    """renumber.json -> hold_upcoming: {"<anilist_id>": {"last_official": int, "since_utc": iso,
    "tracker_rows_at_hold": [{"episode":..., "air_time_utc":...}, ...]}}"""
    c = _load(CONFIG, {})
    out = {}
    for a, h in (c.get("hold_upcoming") or {}).items():
        try:
            out[str(int(a))] = h if isinstance(h, dict) else {}
        except (TypeError, ValueError):
            pass
    return out


def row_sig(ep, t):
    n = single_int(ep)
    return [n if n is not None else (str(ep) if ep is not None else None), norm_time(t)]


def tracker_rows(items, aid):
    return [row_sig(i.get("episode"), i.get("air_time_utc")) for i in items
            if isinstance(i, dict) and str(i.get("anilist_id")) == str(aid)]


def hold_signature(h):
    import hashlib
    snap = sorted(json.dumps(row_sig(r.get("episode"), r.get("air_time_utc")), sort_keys=True)
                  for r in (h.get("tracker_rows_at_hold") or []) if isinstance(r, dict))
    blob = json.dumps({"last_official": single_int(h.get("last_official")), "since_utc": norm_time(h.get("since_utc")),
                       "rows": snap}, sort_keys=True)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def hold_release_rows(items, aid, h):
    """Tracker rows of the series that were not present at hold time (new episode number or new air time)
    and whose episode is a single integer > last_official."""
    snap = {json.dumps(row_sig(r.get("episode"), r.get("air_time_utc")))
            for r in (h.get("tracker_rows_at_hold") or []) if isinstance(r, dict)}
    last = single_int(h.get("last_official"))
    if last is None:
        last = 0
    found = []
    for i in items:
        if not isinstance(i, dict) or str(i.get("anilist_id")) != str(aid):
            continue
        n = single_int(i.get("episode"))
        if n is None or n <= last:
            continue
        if json.dumps(row_sig(i.get("episode"), i.get("air_time_utc"))) in snap:
            continue
        found.append({"episode": n, "air_time_utc": norm_time(i.get("air_time_utc"))})
    return found


def hold_state(items, aid, h, hold_status):
    """Returns (state, release_row). state: 'held' | 'released'. A release is sticky for the same hold
    config (signature); editing the hold entry (e.g. new since_utc) re-arms it."""
    sig = hold_signature(h)
    prev = (hold_status or {}).get(str(aid)) or {}
    rel = hold_release_rows(items, aid, h)
    if rel:
        # latest by air time (rows without time last), then highest episode
        rel.sort(key=lambda r: (parse_time(r["air_time_utc"]) or dt.datetime.min.replace(tzinfo=dt.timezone.utc),
                                r["episode"]))
        return "released", rel[-1]
    if prev.get("released") and prev.get("signature") == sig:
        return "released", prev.get("released_by")
    return "held", None


def drop_after_episode(slots, last_official):
    """Keep slots up to and including the slot numbered last_official; drop everything after it.
    If no slot carries exactly last_official, keep slots numbered <= last_official.
    If last_official is not an integer, nothing is dropped (caller logs)."""
    last = single_int(last_official)
    if last is None:
        return [dict(s) for s in slots], False
    idx = None
    for k, s in enumerate(slots):
        if single_int(s.get("episode")) == last:
            idx = k  # last occurrence
    if idx is not None:
        return [dict(s) for s in slots[:idx + 1]], True
    return [dict(s) for s in slots if (single_int(s.get("episode")) or 0) <= last], True


def compute(aid, base, items, anchored, tol, holds, hold_status):
    """Full local schedule computation for one series.
    base = AniList slots (airing_schedule shape). Returns dict:
      schedule, numbering_source ('tracker'|'anilist'), schedule_status ('delayed'|None),
      anchor (the tracker anchor used), renum_info, hold ('held'|'released'|None), hold_release_row
    """
    aid = str(aid)
    res = {"numbering_source": "anilist", "schedule_status": None, "hold": None, "hold_release_row": None}
    anchor = tracker_anchor(items, aid)
    if aid in holds:
        state, rel = hold_state(items, aid, holds[aid], hold_status)
        res["hold"] = state
        res["hold_release_row"] = rel
        if state == "held":
            sched, info = renumber(base, anchor, tol) if aid in anchored else ([dict(s) for s in base], {"mode": "anilist"})
            if aid in anchored and info.get("mode") not in ("no_anchor", "no_slot_after_anchor"):
                res["numbering_source"] = "tracker"
            # while held: keep slots up to and including the one numbered last_official; drop all after it
            res["schedule"], ok = drop_after_episode(sched, holds[aid].get("last_official"))
            res["hold_cut_ok"] = ok
            res["schedule_status"] = "delayed"
            res["anchor"] = anchor
            res["renum_info"] = info
            return res
        if rel and rel.get("air_time_utc"):
            anchor = {"episode": rel["episode"], "air_time_utc": rel["air_time_utc"]}
    res["anchor"] = anchor
    if aid in anchored:
        sched, info = renumber(base, anchor, tol)
        if info.get("mode") not in ("no_anchor", "no_slot_after_anchor"):
            res["numbering_source"] = "tracker"
    else:
        sched, info = [dict(s) for s in base], {"mode": "anilist"}
    res["schedule"] = sched
    res["renum_info"] = info
    return res

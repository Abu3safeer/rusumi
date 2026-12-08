#!/usr/bin/env python3
"""Fast local gate for the hourly run (no network).
exit 0 + NOTHING_TO_DO : every (anilist_id:episode) in episodes.json already exists in enrich.json
                         (and its series too) and pending_translations.json is empty
                         AND no incomplete external (TMDB/TVDB) single-episode record is due for its 6h retry
                         AND AniList isAdult is known for every series.
exit 10 + WORK ...     : otherwise (prints why).
                         AND for every series in renumber.json (anchor_to_tracker), the tracker anchor
                             (latest single-integer episode + its air time) equals the anchor applied in enrich.json
                             (stored in cache/status.json -> renumber_applied) and the series is marked
                             episode_numbering_source=tracker (unless there is no usable anchor).
Rows without anilist_id cannot be keyed and are ignored (reported as skipped_no_anilist_id).
episode may be an int, a numeric string, a range 'a-b' or other text; the key uses it exactly as given.
"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import renumber as R

BASE = "/workspace/anime-enrichment"
EP_RETRY = 6 * 3600


def load(p, d):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return d


def is_single(ep):
    if isinstance(ep, bool) or ep is None:
        return False
    if isinstance(ep, int):
        return True
    return isinstance(ep, str) and ep.strip().isdigit()


items = [i for i in (load("/workspace/anime-tracker/episodes.json", {}).get("episodes") or []) if isinstance(i, dict)]
out = load(f"{BASE}/enrich.json", {})
eps, ser = out.get("episodes") or {}, out.get("series") or {}
keyed = [i for i in items if i.get("anilist_id") and i.get("episode") is not None]
no_id = len(items) - len([i for i in items if i.get("anilist_id")])
missing_eps = sorted({f"{i['anilist_id']}:{i['episode']}" for i in keyed} - set(eps))
missing_ser = sorted({str(i["anilist_id"]) for i in keyed} - set(ser))
pending = load(f"{BASE}/pending_translations.json", {}).get("items") or []
status = load(f"{BASE}/cache/status.json", {})
adult = set(status.get("adult") or [])
ext = load(f"{BASE}/cache/external_episodes.json", {})
now = time.time()
due = 0
for i in keyed:
    if str(i["anilist_id"]) in adult or not is_single(i["episode"]):
        continue
    r = ext.get(f"{i['anilist_id']}:{i['episode']}")
    if r is None:
        due += 1
        continue
    complete = r.get("title_en") and r.get("synopsis_en") and r.get("thumbnail_url")
    if not complete and now - r.get("attempt", 0) >= EP_RETRY:
        due += 1
flag_unknown = 0
for a in {str(i["anilist_id"]) for i in keyed} - adult:
    m = load(f"{BASE}/cache/anilist/{a}.json", None)
    if m is None or "isAdult" not in m:
        flag_unknown += 1
renum_changed = []
hold_changed = []
try:
    anchored, tol = R.load_config()
    holds = R.load_holds()
    applied = status.get("renumber_applied") or {}
    hstat = status.get("hold_status") or {}
    for a in sorted(set(anchored) | set(holds) | set(applied)):
        if a in adult:
            continue
        m = load(f"{BASE}/cache/anilist/{a}.json", None)
        if m is None:
            continue
        r = R.compute(a, R.anilist_slots(m), items, anchored, tol, holds, hstat)
        rec = ser.get(a) or {}
        if a not in anchored and a not in holds:
            # removed from config: enrich must revert to AniList numbering
            if rec.get("episode_numbering_source") == "tracker" or rec.get("schedule_status") == "delayed":
                renum_changed.append(a)
            continue
        if rec.get("airing_schedule") != r["schedule"]:
            renum_changed.append(a)
        elif rec.get("episode_numbering_source") != r["numbering_source"]:
            renum_changed.append(a)
        elif rec.get("schedule_status") != r["schedule_status"]:
            renum_changed.append(a)
        if a in holds:
            prev = hstat.get(a) or {}
            if prev.get("signature") != R.hold_signature(holds[a]) or bool(prev.get("released")) != (r["hold"] == "released"):
                hold_changed.append(f"{a}:{r['hold']}")
except Exception as e:  # never crash the gate; report it as work
    renum_changed.append(f"error:{type(e).__name__}")
if missing_eps or missing_ser or pending or due or flag_unknown or renum_changed or hold_changed:
    print(f"WORK missing_episodes={len(missing_eps)} missing_series={len(missing_ser)} "
          f"pending_translations={len(pending)} external_retry_due={due} adult_flag_unknown={flag_unknown} "
          f"skipped_no_anilist_id={no_id} renumber_changed={renum_changed} hold_changed={hold_changed}")
    sys.exit(10)
print("NOTHING_TO_DO")
sys.exit(0)

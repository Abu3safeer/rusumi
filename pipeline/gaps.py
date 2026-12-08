#!/usr/bin/env python3
"""Gap retry with backoff (no AI). Finds published episodes missing AniDB eid / TVDB / TMDB / official episode link / cover and
decides which retry passes are due, using config gap_backoff_hours and gap_give_up_days. Prints shell vars for run.sh:
MATCH_RETRY=0|1 LINKS_RETRY=0|1 ENRICH_FORCE=0|1. State: state/gaps.json."""
import json, os, sys
from datetime import datetime, timedelta, timezone
HERE = os.path.dirname(os.path.abspath(__file__)); CFG = json.load(open(os.path.join(HERE, "config.json")))
UTC = timezone.utc; now = datetime.now(UTC); NOW = now.strftime("%Y-%m-%dT%H:%M:%SZ")
def load(p, d):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return d
eps = load(os.path.join(HERE, "tracker/episodes.json"), {}).get("episodes", [])
matches = {"%s:%s" % (m.get("anilist_id"), m.get("episode")): m for m in load(os.path.join(HERE, "matching/matches.json"), [])}
links = {"%s:%s" % (l.get("anilist_id"), l.get("episode")): l for l in load(os.path.join(HERE, "links/links.json"), [])}
series = load(os.path.join(HERE, "enrichment/enrich.json"), {}).get("series", {})
gp = os.path.join(HERE, "state/gaps.json"); G = load(gp, {})
back = CFG.get("gap_backoff_hours", [1, 3, 12, 24]); give = timedelta(days=CFG.get("gap_give_up_days", 30))
due = {"match": 0, "links": 0, "enrich": 0}; cur = {}
for e in eps:
    if e.get("is_rerun") or e.get("release_status") not in (None, "released") or not isinstance(e.get("episode"), int): continue
    air = datetime.fromisoformat(e["air_time_utc"].replace("Z", "+00:00"))
    if air > now or now - air > give: continue
    k = "%s:%s" % (e.get("anilist_id"), e["episode"]); m = matches.get(k) or {}; l = links.get(k) or {}
    miss = []
    if not (m.get("anidb") or {}).get("episode_id") and not (m.get("anidb") or {}).get("eid"): miss.append("anidb_eid")
    if not (m.get("tvdb") or {}).get("episode_id") and not (m.get("tvdb") or {}).get("url"): miss.append("tvdb")
    if not (m.get("tmdb") or {}).get("url"): miss.append("tmdb")
    if not any(p.get("level") == "episode" for p in l.get("platforms") or []) and not e.get("platform_episode_url"): miss.append("episode_link")
    if not (series.get(str(e.get("anilist_id"))) or {}).get("cover_url"): miss.append("cover")
    if not miss: continue
    g = G.get(k) or {"first_seen_utc": NOW, "attempts": 0, "next_try_utc": NOW}
    g["missing"] = miss
    if g["next_try_utc"] <= NOW:
        if {"anidb_eid", "tvdb", "tmdb"} & set(miss): due["match"] = 1
        if "episode_link" in miss: due["links"] = 1
        if "cover" in miss: due["enrich"] = 1
        g["attempts"] += 1; g["last_try_utc"] = NOW
        g["next_try_utc"] = (now + timedelta(hours=back[min(g["attempts"] - 1, len(back) - 1)])).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur[k] = g
os.makedirs(os.path.dirname(gp), exist_ok=True); json.dump(cur, open(gp, "w"), ensure_ascii=False, indent=1)
summ = {f: sum(f in g["missing"] for g in cur.values()) for f in ("anidb_eid", "tvdb", "tmdb", "episode_link", "cover")}
hp = os.path.join(HERE, "state/health.json"); H = load(hp, {}); H["gaps"] = {"episodes_with_gaps": len(cur), "missing": summ, "due": due}
json.dump(H, open(hp, "w"), ensure_ascii=False, indent=1)
print("MATCH_RETRY=%d LINKS_RETRY=%d ENRICH_FORCE=%d" % (due["match"], due["links"], due["enrich"]))

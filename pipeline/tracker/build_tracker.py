#!/usr/bin/env python3
"""Deterministic replacement for the reviewer bot.
Discovery (AniList seasons/airing + Jikan/Kitsu seasons) -> multi-source verification (crosscheck.py: AniList, LiveChart,
Syoboi, Crunchyroll RSS, Simkl, TVmaze, AnimeSchedule, Bangumi, YouTube, Hikka, Shikimori) -> episodes.json (schema 1, same
fields the old bot wrote) + watchlist.json + health section. No AI.
Usage: build_tracker.py [--out PATH] [--links PATH] [--state DIR]"""
import argparse, json, os, sys, time, urllib.request
from datetime import datetime, timedelta, timezone
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import crosscheck as CC

UTC = timezone.utc; RIYADH = timezone(timedelta(hours=3))
ROOT = os.path.dirname(HERE)
CFG = json.load(open(os.path.join(ROOT, "config.json")))

def load(p, d):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return d

def save(p, obj):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True); t = p + ".tmp"
    json.dump(obj, open(t, "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(t, p)

def gql(q, v):
    for i in range(4):
        try:
            r = CC.http("https://graphql.anilist.co", json.dumps({"query": q, "variables": v}).encode(), {"Content-Type": "application/json"})
            j = json.loads(r)
            if "errors" in j: raise RuntimeError(str(j["errors"])[:200])
            return j["data"]
        except Exception as e:
            err = e; time.sleep(5 * (i + 1))
    raise err

META_Q = """query($ids:[Int],$p:Int){Page(page:$p,perPage:50){pageInfo{hasNextPage}
 media(id_in:$ids,type:ANIME){id idMal isAdult genres countryOfOrigin format status episodes title{romaji english native}
  nextAiringEpisode{episode airingAt} externalLinks{site url}}}}"""
SEASON_Q = """query($p:Int,$s:MediaSeason,$y:Int,$st:[MediaStatus]){Page(page:$p,perPage:50){pageInfo{hasNextPage}
 media(season:$s,seasonYear:$y,type:ANIME,status_in:$st,isAdult:false){id idMal isAdult genres countryOfOrigin format status episodes
  title{romaji english native} nextAiringEpisode{episode airingAt}}}}"""
RELEASING_Q = """query($p:Int){Page(page:$p,perPage:50){pageInfo{hasNextPage}
 media(status:RELEASING,type:ANIME,isAdult:false,sort:POPULARITY_DESC){id idMal isAdult genres countryOfOrigin format status episodes
  title{romaji english native} nextAiringEpisode{episode airingAt}}}}"""

def pages(q, v, maxp=20):
    out = []
    for p in range(1, maxp + 1):
        d = gql(q, dict(v, p=p))["Page"]; out += d["media"]
        if not d["pageInfo"]["hasNextPage"]: break
        time.sleep(0.8)
    return out

def season_of(dt):
    m = dt.month; s = ["WINTER", "SPRING", "SUMMER", "FALL"][(m - 1) // 3]; return s, dt.year

def next_season(s, y):
    i = ["WINTER", "SPRING", "SUMMER", "FALL"].index(s); return (["WINTER", "SPRING", "SUMMER", "FALL"][(i + 1) % 4], y + (1 if i == 3 else 0))

def adult(m): return bool(m.get("isAdult")) or any(g.lower() == "hentai" for g in (m.get("genres") or []))

def discover(state, status, now):
    """Daily: refresh the watchlist of all releasing + current/next season shows (AniList, Jikan, Kitsu)."""
    wl_p = os.path.join(state, "watchlist.json"); wl = load(wl_p, {"updated_utc": None, "shows": {}})
    last = wl.get("updated_utc")
    if last and (now - datetime.fromisoformat(last.replace("Z", "+00:00"))) < timedelta(hours=20): return wl
    found = {}
    try:
        s, y = season_of(now); ns, ny = next_season(s, y)
        ms = pages(RELEASING_Q, {}) + pages(SEASON_Q, {"s": s, "y": y, "st": ["RELEASING", "NOT_YET_RELEASED"]}) \
             + pages(SEASON_Q, {"s": ns, "y": ny, "st": ["RELEASING", "NOT_YET_RELEASED"]})
        for m in ms:
            if adult(m): continue
            found[str(m["id"])] = {"title": m["title"]["romaji"], "title_en": m["title"].get("english"), "mal_id": m.get("idMal"),
                                   "country": m.get("countryOfOrigin"), "format": m.get("format"), "status": m.get("status"),
                                   "genres": m.get("genres"), "ecchi": any(g.lower() == "ecchi" for g in m.get("genres") or []),
                                   "episodes": m.get("episodes"), "sources": ["anilist"]}
        status["discovery_anilist"] = {"ok": True, "shows": len(found)}
    except Exception as e:
        status["discovery_anilist"] = {"ok": False, "error": str(e)[:200]}
    if CFG["discovery"].get("jikan_seasons"):
        try:
            n = 0
            for path in ("seasons/now", "seasons/upcoming"):
                for p in range(1, 6):
                    j = json.loads(CC.http("https://api.jikan.moe/v4/%s?page=%d&sfw=true" % (path, p)))
                    mal = {v.get("mal_id"): k for k, v in found.items() if v.get("mal_id")}
                    for a in j.get("data", []):
                        k = mal.get(a.get("mal_id"))
                        if k and "jikan" not in found[k]["sources"]: found[k]["sources"].append("jikan"); n += 1
                    if not (j.get("pagination") or {}).get("has_next_page"): break
                    time.sleep(1.2)
            status["discovery_jikan"] = {"ok": True, "confirmed": n}
        except Exception as e:
            status["discovery_jikan"] = {"ok": False, "error": str(e)[:200]}
    if CFG["discovery"].get("kitsu_seasons"):
        try:
            s, y = season_of(now); n = 0; tl = {CC.norm(v["title"]): k for k, v in found.items()}
            url = "https://kitsu.io/api/edge/anime?filter[season]=%s&filter[seasonYear]=%d&page[limit]=20" % (s.lower(), y)
            for _ in range(10):
                j = json.loads(CC.http(url, headers={"Accept": "application/vnd.api+json"}))
                for a in j.get("data", []):
                    t = CC.norm((a.get("attributes") or {}).get("canonicalTitle") or "")
                    k = tl.get(t)
                    if k and "kitsu" not in found[k]["sources"]: found[k]["sources"].append("kitsu"); n += 1
                url = (j.get("links") or {}).get("next")
                if not url: break
            status["discovery_kitsu"] = {"ok": True, "confirmed": n}
        except Exception as e:
            status["discovery_kitsu"] = {"ok": False, "error": str(e)[:200]}
    if found:
        old = wl.get("shows", {})
        for k, v in found.items():
            if k not in old: v["added_utc"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            else: v["added_utc"] = old[k].get("added_utc")
        wl = {"updated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "shows": found}
        save(wl_p, wl)
    return wl

def meta_for(ids):
    out = {}; ids = sorted(set(int(i) for i in ids if i))
    for i in range(0, len(ids), 50):
        for m in pages(META_Q, {"ids": ids[i:i + 50]}): out[m["id"]] = m
    return out

def run_cc(start, end, status, only_anilist=False):
    baseline = CC.fetch_anilist(start, end); status["anilist"] = {"ok": True, "observations": len(baseline)}
    if only_anilist: return baseline, [], []
    maps = CC.Maps(); src = CFG["sources"]
    jobs = {"livechart": lambda: CC.fetch_livechart(start, end), "syoboi": lambda: CC.fetch_syoboi(start, end),
            "crunchyroll": lambda: CC.fetch_crunchyroll(start, end), "simkl": lambda: CC.fetch_simkl(start, end),
            "tvmaze": lambda: CC.fetch_tvmaze(maps, baseline, start, end), "animeschedule": lambda: CC.fetch_animeschedule(maps, start, end),
            "bangumi": lambda: CC.fetch_bangumi(maps, baseline, start, end), "hikka": lambda: CC.fetch_hikka(start, end),
            "shikimori": lambda: CC.fetch_shikimori(start, end), "youtube": lambda: CC.fetch_youtube(baseline, start, end)}
    jobs = {k: v for k, v in jobs.items() if src.get(k, True)}
    obs = []
    import concurrent.futures as cf
    with cf.ThreadPoolExecutor(max_workers=5) as ex:
        fs = {ex.submit(f): n for n, f in jobs.items()}
        for f in cf.as_completed(fs):
            n = fs[f]
            try: r = f.result(); status[n] = {"ok": True, "observations": len(r)}; obs += r
            except Exception as e: status[n] = {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:160])}
    results, unresolved = CC.compare(baseline, obs, maps, start, end)
    try: CC.add_explanations(results)
    except Exception: pass
    return baseline, results, obs + unresolved

def platform_episode_link(links, aid, ep):
    for r in (links.get("episodes") if isinstance(links, dict) else links) or []:
        if str(r.get("anilist_id")) == str(aid) and str(r.get("episode")) == str(ep):
            for l in r.get("platforms") or r.get("platform_links") or r.get("links") or []:
                if l.get("level") == "episode" and l.get("verified", True): return l.get("name")
    return None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/workspace/anime-tracker/episodes.json")
    ap.add_argument("--links", default="/workspace/anime-platform-links/links.json")
    ap.add_argument("--state", default=os.path.join(ROOT, "state"))
    ap.add_argument("--now"); a = ap.parse_args()
    now = datetime.fromisoformat(a.now).astimezone(UTC) if a.now else datetime.now(UTC)
    status = {}; t0 = time.time()
    wl = discover(a.state, status, now)
    prev = load(a.out, {}); prev_eps = prev.get("episodes", []) if isinstance(prev, dict) else []
    links = load(a.links, {})
    lastep_p = os.path.join(a.state, "last_episode.json"); lastep = load(lastep_p, {})
    vstart = now - timedelta(hours=CFG["verify_window_hours_back"]); vend = now + timedelta(hours=1)
    _, results, allobs = run_cc(vstart.astimezone(RIYADH), vend.astimezone(RIYADH), status)
    up, _, _ = run_cc(vend.astimezone(RIYADH), (now + timedelta(days=CFG["upcoming_days"])).astimezone(RIYADH), {}, only_anilist=True)
    ids = [r["anilist_id"] for r in results] + [o["ids"]["anilist"] for o in up]
    meta = meta_for(ids)
    recs = {}
    def base_rec(aid, ep, air, m):
        g = m.get("genres") or []
        return {"title": m["title"]["romaji"], "title_en": m["title"].get("english"), "title_ar": None, "anilist_id": aid,
                "anidb_id": None, "mal_id": m.get("idMal"), "episode": ep, "episode_total": m.get("episodes"),
                "air_time_utc": air, "platform": [l["site"] for l in (m.get("externalLinks") or []) if l.get("site")][:6],
                "jp_tv_stations": None, "type": m.get("format"), "country": m.get("countryOfOrigin"),
                "genres": g, "is_ecchi": any(x.lower() == "ecchi" for x in g)}
    # 1) verification window
    for r in results:
        aid = r["anilist_id"]; m = meta.get(aid)
        if not m or adult(m): continue
        ep = r["episode_anilist"]; air = datetime.fromisoformat(r["air_riyadh"]).astimezone(UTC)
        rec = base_rec(aid, ep, air.strftime("%Y-%m-%dT%H:%M:%SZ"), m)
        agree = sorted(set(r.get("agreeing_sources", [])) | set(r.get("explained_numbering_sources", [])))
        indep = [s for s in agree if s != "anilist"]
        is_cn = m.get("countryOfOrigin") == "CN"
        plat = platform_episode_link(links, aid, ep) if is_cn else None
        if plat: agree = agree + ["platform:" + plat]
        n = len(agree)
        last = lastep.get(str(aid))
        rerun = bool(last and ep <= last["episode"] and air > datetime.fromisoformat(last["air"].replace("Z", "+00:00")) + timedelta(hours=36))
        aired = air <= now
        if not aired: status_ = None
        elif is_cn and CFG["donghua_require_platform"] and not plat: status_ = "held_no_platform_listing"
        elif n >= CFG["min_sources_released"] and not r.get("majority_against_baseline"): status_ = "released"
        else: status_ = "held_low_confidence"
        conf = "high" if len(indep) >= 2 else "medium" if len(indep) == 1 else "low"
        rec.update({"new_or_rerun": "rerun" if rerun else "new", "is_rerun": rerun,
                    "verification_level": 2 if conf == "high" else 1 if conf == "medium" else 0,
                    "confidence": conf, "sources_agreed": agree, "sources_conflicting": r.get("conflicting_sources", []),
                    "cross_check": {"notes": (r.get("notes") or []) + (r.get("explanations") or [])},
                    "notes": "auto: %d sources agree (%s)" % (n, ", ".join(agree))})
        if status_: rec["release_status"] = status_
        recs["%s:%s" % (aid, ep)] = rec
    # 2) reruns / marathons seen by Syoboi etc. (kept, flagged, hidden by publisher)
    for o in allobs:
        aid = o.get("anilist_id") or (o.get("ids") or {}).get("anilist")
        if not aid or o.get("release") not in ("rerun", "marathon") or not o.get("air"): continue
        if not CC.in_window(o, vstart.astimezone(RIYADH), vend.astimezone(RIYADH)): continue
        m = meta.get(aid) or {}
        if not m:
            try: m = meta_for([aid]).get(aid) or {}; meta[aid] = m
            except Exception: m = {}
        if not m or adult(m): continue
        ep = o["ep"] if o["ep"] == o["ep_hi"] else "%s-%s" % (o["ep"], o["ep_hi"])
        k = "%s:%s" % (aid, ep)
        if k in recs: continue
        rec = base_rec(aid, ep, o["air"].astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), m)
        rec.update({"new_or_rerun": "rerun_marathon" if o["ep"] != o["ep_hi"] else "rerun", "is_rerun": True,
                    "verification_level": 1, "confidence": "medium", "sources_agreed": [o["source"]],
                    "jp_tv_stations": o.get("channel"), "cross_check": {}, "notes": "auto: rerun flagged by %s" % o["source"]})
        recs[k] = rec
    # 3) upcoming (AniList schedule only; publisher shows them as upcoming)
    for o in up:
        aid = o["ids"]["anilist"]; m = meta.get(aid)
        if not m or adult(m): continue
        k = "%s:%s" % (aid, o["ep"])
        if k in recs: continue
        rec = base_rec(aid, o["ep"], o["air"].astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), m)
        rec.update({"new_or_rerun": "new", "is_rerun": False, "verification_level": 0, "confidence": "scheduled",
                    "sources_agreed": ["anilist"], "cross_check": {}, "notes": "auto: scheduled (AniList)"})
        recs[k] = rec
    # 4) carry forward older records (keep_days_back) not re-observed; keep human-verified fields
    keep_from = now - timedelta(days=CFG["keep_days_back"])
    for e in prev_eps:
        k = "%s:%s" % (e.get("anilist_id"), e.get("episode"))
        try: air = datetime.fromisoformat(str(e.get("air_time_utc")).replace("Z", "+00:00"))
        except Exception: continue
        if k in recs:
            for f in ("title_ar", "anidb_id", "jp_tv_stations"):
                if e.get(f) and not recs[k].get(f): recs[k][f] = e[f]
            continue
        if air >= keep_from and (air < vstart or e.get("is_rerun") or e.get("release_status")): recs[k] = e
    eps = sorted(recs.values(), key=lambda e: (e["air_time_utc"], str(e.get("anilist_id"))))
    # last known released episode per show (rerun detection)
    for e in eps:
        if e.get("release_status") == "released" and not e.get("is_rerun") and isinstance(e.get("episode"), int):
            cur = lastep.get(str(e["anilist_id"]))
            if not cur or e["episode"] > cur["episode"]: lastep[str(e["anilist_id"])] = {"episode": e["episode"], "air": e["air_time_utc"]}
    save(lastep_p, lastep)
    out = {"schema": 1, "generated_at_riyadh": now.astimezone(RIYADH).isoformat(timespec="minutes"),
           "window_riyadh": "%s..%s" % (keep_from.astimezone(RIYADH).date(), (now + timedelta(days=CFG["upcoming_days"])).astimezone(RIYADH).date()),
           "sources": {k: v for k, v in status.items()}, "generator": "rusumi-pipeline/build_tracker.py (deterministic, no AI)",
           "verification_levels": {"2": ">=2 independent sources + AniList", "1": "AniList + 1 source", "0": "AniList only (held if aired)"},
           "episodes": eps, "last_checked_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
    save(a.out, out)
    held = [e for e in eps if str(e.get("release_status", "")).startswith("held")]
    h = {"tracker": {"ok": True, "secs": round(time.time() - t0), "episodes": len(eps), "held": len(held),
                     "watchlist": len(wl.get("shows", {})), "sources": status}}
    hp = os.path.join(a.state, "health.json"); H = load(hp, {}); H.update(h); H["tracker_run_utc"] = out["last_checked_utc"]; save(hp, H)
    print(json.dumps(h["tracker"], ensure_ascii=False)[:1500])

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Deterministic replacement for the reviewer bot.
Discovery (AniList seasons/airing + Jikan/Kitsu seasons) -> multi-source verification (crosscheck.py: AniList, LiveChart,
Syoboi, Crunchyroll RSS, Simkl, TVmaze, AnimeSchedule, Bangumi, YouTube, Hikka, Shikimori) -> episodes.json (schema 1, same
fields the old bot wrote) + watchlist.json + health section. No AI.
Usage: build_tracker.py [--out PATH] [--links PATH] [--state DIR]"""
import argparse, re, json, os, sys, time, urllib.request, glob
from datetime import datetime, timedelta, timezone
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import crosscheck as CC
import donghua as DH
import arabic_titles as AT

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
 media(id_in:$ids,type:ANIME){id idMal synonyms isAdult genres countryOfOrigin format status episodes season seasonYear startDate{year month day} coverImage{large} title{romaji english native}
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

def upcoming_end(now):
    """End of the upcoming window: the last moment (Riyadh) of the season AFTER the current one, so every announced
    premiere of the next season is listed well before it starts (was a fixed now + upcoming_days = 7 days)."""
    r = now.astimezone(RIYADH)
    s, y = season_of(r)
    if not CFG.get("upcoming_through_next_season", True):
        return now + timedelta(days=CFG["upcoming_days"])
    ns, ny = next_season(s, y)
    end_month = {"WINTER": 3, "SPRING": 6, "SUMMER": 9, "FALL": 12}[ns]
    if end_month == 12: end = datetime(ny + 1, 1, 1, tzinfo=RIYADH)
    else: end = datetime(ny, end_month + 1, 1, tzinfo=RIYADH)
    return max(end.astimezone(UTC), now + timedelta(days=CFG["upcoming_days"]))

SEASON_AR = {"WINTER": "شتاء", "SPRING": "ربيع", "SUMMER": "صيف", "FALL": "خريف"}

def season_label(season, year):
    """AniList season + year -> site label such as 'شتاء 2027' (None when AniList has no season)."""
    if not season or not year or season not in SEASON_AR: return None
    return "%s %s" % (SEASON_AR[season], year)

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
        stop = timedelta(days=CFG.get("finished_stop_after_days", 14))
        for k, v in old.items():
            if k in found: continue
            # gone from releasing/season lists = finished or cancelled: keep for `finished_stop_after_days`, then retire (no polling)
            v = dict(v); v.setdefault("missing_since_utc", now.strftime("%Y-%m-%dT%H:%M:%SZ"))
            if not v.get("retired_utc") and now - datetime.fromisoformat(v["missing_since_utc"].replace("Z", "+00:00")) > stop:
                v["retired_utc"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            found[k] = v
        wl = {"updated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "shows": found}
        save(wl_p, wl)
    return wl

CATALOG_Q = """query($ids:[Int],$p:Int){Page(page:$p,perPage:50){pageInfo{hasNextPage}
 media(id_in:$ids,type:ANIME){id idMal isAdult genres countryOfOrigin format status episodes season seasonYear
  startDate{year month day} coverImage{large} title{romaji english native} synonyms nextAiringEpisode{episode airingAt}
  airingSchedule(perPage:1){nodes{episode airingAt}}}}}"""

def _date(d):
    d = d or {}
    if not d.get("year"): return None
    return "%04d-%02d%s" % (d["year"], d.get("month") or 1, "-%02d" % d["day"] if d.get("day") else "")

def update_catalog(state, wl, status, now):
    """Season catalog (state/season_catalog.json): every non-retired watchlist show with AniList season, start date, cover and
    whether AniList has an airing schedule. The publisher uses it to give new-season shows a page before their first episode is
    listed, to keep shows without an AniList schedule visible, and to fill season labels. Refreshed every catalog_refresh_hours."""
    p = os.path.join(state, "season_catalog.json"); cat = load(p, {})
    shows_old = cat.get("shows", {}) if isinstance(cat, dict) else {}
    shows = {k: v for k, v in wl.get("shows", {}).items() if not v.get("retired_utc")}
    try: last = datetime.fromisoformat(str(cat.get("updated_utc")).replace("Z", "+00:00"))
    except Exception: last = None
    fresh = last and (now - last) < timedelta(hours=CFG.get("catalog_refresh_hours", 6))
    if fresh and all(k in shows_old for k in shows):
        return cat
    ids = sorted(int(k) for k in shows if k.isdigit())
    got = {}
    try:
        for i in range(0, len(ids), 50):
            for m in pages(CATALOG_Q, {"ids": ids[i:i + 50]}):
                nodes = (m.get("airingSchedule") or {}).get("nodes") or []
                syn = next((x for x in m.get("synonyms") or [] if x and any("\u0600" <= ch <= "\u06ff" for ch in x)), None)
                got[str(m["id"])] = {"title": m["title"]["romaji"], "title_en": m["title"].get("english"), "title_native": m["title"].get("native"),
                    "synonym_ar": syn, "mal_id": m.get("idMal"), "format": m.get("format"), "status": m.get("status"),
                    "country": m.get("countryOfOrigin"), "episodes": m.get("episodes"), "season": m.get("season"), "season_year": m.get("seasonYear"),
                    "start_date": _date(m.get("startDate")), "cover_url": (m.get("coverImage") or {}).get("large"),
                    "adult": adult(m), "has_schedule": bool(nodes), "next_airing": (m.get("nextAiringEpisode") or {}).get("airingAt")}
        out = {}
        for k in shows:
            if k in got: out[k] = got[k]
            elif k in shows_old: out[k] = shows_old[k]
        cat = {"updated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "shows": out}
        save(p, cat)
        status["season_catalog"] = {"ok": True, "shows": len(out), "no_schedule": sum(1 for v in out.values() if not v.get("has_schedule"))}
    except Exception as e:
        status["season_catalog"] = {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:160])}
        cat = {"updated_utc": cat.get("updated_utc") if isinstance(cat, dict) else None, "shows": shows_old}
    return cat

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
    # Each source runs in a daemon thread with its own time budget (CFG source_budget_secs, default 420 s).
    # A source that is slow or stuck is reported as failed and ignored; it can no longer hold the whole tracker
    # until the 1200 s step timeout (Bangumi answers took ~30 s per request on 2026-12-23 and did exactly that).
    import threading, queue as _q
    budget = float(CFG.get("source_budget_secs", 420))
    q = _q.Queue()
    def _worker(n, f):
        CC.set_deadline(time.monotonic() + budget)
        t = time.time()
        try: q.put((n, f(), None, round(time.time() - t)))
        except BaseException as e: q.put((n, None, e, round(time.time() - t)))
    pending = set(jobs)
    for n, f in jobs.items():
        threading.Thread(target=_worker, args=(n, f), daemon=True, name="src-" + n).start()
    deadline = time.monotonic() + budget + 30
    while pending:
        left = deadline - time.monotonic()
        if left <= 0: break
        try: n, r, e, secs = q.get(timeout=left)
        except _q.Empty: break
        pending.discard(n)
        if e is None:
            status[n] = {"ok": True, "observations": len(r), "secs": secs}; obs += r
        else:
            status[n] = {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:160]), "secs": secs}
        print("source %s %s %ss" % (n, "ok" if e is None else "failed", secs), flush=True)
    for n in sorted(pending):
        status[n] = {"ok": False, "error": "timeout: no result within %d s" % int(budget + 30)}
        print("source %s timeout" % n, flush=True)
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
    a_state = a.state
    status = {}; t0 = time.time()
    wl = discover(a.state, status, now)
    catalog = update_catalog(a.state, wl, status, now)
    prev = load(a.out, {}); prev_eps = prev.get("episodes", []) if isinstance(prev, dict) else []
    links = load(a.links, {})
    lastep_p = os.path.join(a.state, "last_episode.json"); lastep = load(lastep_p, {})
    vstart = now - timedelta(hours=CFG["verify_window_hours_back"]); vend = now + timedelta(hours=1)
    keep_from = now - timedelta(days=CFG["keep_days_back"])
    _, results, allobs = run_cc(vstart.astimezone(RIYADH), vend.astimezone(RIYADH), status)
    up_end = upcoming_end(now)
    up, _, _ = run_cc(vend.astimezone(RIYADH), up_end.astimezone(RIYADH), {}, only_anilist=True)
    ids = [r["anilist_id"] for r in results] + [o["ids"]["anilist"] for o in up]
    meta = meta_for(ids)
    recs = {}
    def base_rec(aid, ep, air, m):
        g = m.get("genres") or []
        return {"title": m["title"]["romaji"], "title_en": m["title"].get("english"), "title_ar": None, "anilist_id": aid,
                "anidb_id": None, "mal_id": m.get("idMal"), "episode": ep, "episode_total": m.get("episodes"),
                "air_time_utc": air, "platform": [l["site"] for l in (m.get("externalLinks") or []) if l.get("site")][:6],
                "jp_tv_stations": None, "type": m.get("format"), "country": m.get("countryOfOrigin"),
                "genres": g, "is_ecchi": any(x.lower() == "ecchi" for x in g),
                "season": season_label(m.get("season"), m.get("seasonYear"))}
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
    # 3b) donghua: official platform lists (platform numbering wins; required for CN releases)
    dmap = {k: v for k, v in load(os.path.join(HERE, "donghua_map.json"), {}).items() if not k.startswith("_")}
    published_keys = set()   # (anilist_id, episode) already on the site: backfill must not re-add or re-time them
    for _fn in glob.glob(os.path.join(ROOT, "..", "data", "days", "*.json")) + glob.glob(os.path.join(ROOT, "data", "days", "*.json")):
        for _e in (load(_fn, {}) or {}).get("episodes", []):
            published_keys.add((_e.get("anilist_id"), _e.get("episode")))
    for _fn in glob.glob(os.path.join(ROOT, "..", "data", "series", "*.json")) + glob.glob(os.path.join(ROOT, "data", "series", "*.json")):
        if _fn.endswith("index.json"): continue
        try: _aid = int(os.path.basename(_fn)[:-5])
        except Exception: continue
        for _e in (load(_fn, {}) or {}).get("episodes", []):
            if _e.get("air_time_utc"): published_keys.add((_aid, _e.get("episode")))

    auto_p = os.path.join(a.state, "donghua_map_auto.json"); auto = load(auto_p, {})
    retired = {k for k, v in wl.get("shows", {}).items() if v.get("retired_utc")}
    cn_ids = [int(k) for k, v in wl.get("shows", {}).items() if v.get("country") == "CN" and k not in retired] \
             + [i for i, m in meta.items() if m.get("countryOfOrigin") == "CN"]
    cn_ids = sorted(set(cn_ids) - {int(k) for k in dmap})
    def _stale(i):
        a = auto.get(str(i))
        if not a: return True
        age = now - datetime.fromisoformat(a.get("checked_utc", "2000-01-01T00:00:00+00:00"))
        mapped = any(a.get(p_) for p_ in ("tencent", "iqiyi", "youku", "bilibili", "iq_album"))
        # unmapped shows are retried daily (their AniList links may appear later, or link formats may become supported)
        return age > (timedelta(days=3) if mapped else timedelta(hours=CFG.get("donghua_unmap_retry_hours", 1)))
    need = [i for i in cn_ids if _stale(i)]
    if need:
        try:
            for i, m in meta_for(need).items():
                ent = DH.ids_from_links(m.get("externalLinks"))
                ent.update({"title": m["title"]["romaji"], "native": m["title"].get("native"), "checked_utc": now.isoformat()})
                if "youku" in ent: ent["youku_keyword"] = m["title"].get("native") or m["title"]["romaji"]
                auto[str(i)] = ent
            save(auto_p, auto)
        except Exception as e: status["donghua_automap"] = {"ok": False, "error": str(e)[:160]}
    for k, v in auto.items():
        if k not in dmap and k not in retired and any(v.get(p) for p in ("tencent", "iqiyi", "youku", "bilibili", "iq_album")): dmap[k] = v
    ENR = load("/workspace/anime-enrichment/enrich.json", {}).get("series", {}) or load(os.path.join(ROOT, "enrichment/enrich.json"), {}).get("series", {})
    dst_p = os.path.join(a.state, "donghua_state.json"); dst = load(dst_p, {}); dn = derr = 0
    corrected_detection = set(); dst_air = {}; st_detection = {}
    for k, ent in dmap.items():
        best, obs_, errs = DH.latest_for(ent)
        if errs: derr += 1
        if not best: continue
        aid = int(k); off = int(ent.get("episode_offset") or (auto.get(k) or {}).get("episode_offset") or 0)
        al = []
        if not off and not ent.get("anilist_numbering_wrong"):
            # older records are carried forward only after this platform pass, so also look at the previous output
            al = [r["episode"] for r in list(recs.values()) + [x for x in prev_eps if isinstance(x, dict)]
                  if r.get("anilist_id") == aid and isinstance(r.get("episode"), int) and not r.get("is_rerun")
                  and "anilist" in (r.get("sources_agreed") or []) and r["air_time_utc"] <= now.strftime("%Y-%m-%dT%H:%M:%SZ")]
            if not al or best["episode"] - max(al) <= 50:
                # smaller cumulative offsets (e.g. Youku 53 = season episode 27): use the Bangumi season/absolute pair
                # recorded by the cross-check ("الموسم الحلقة 27 = الترقيم التراكمي 53")
                for r in list(recs.values()) + [x for x in prev_eps if isinstance(x, dict)]:
                    if off or r.get("anilist_id") != aid: continue
                    for note in ((r.get("cross_check") or {}).get("notes") or []):
                        mm = re.search(r"الحلقة (\d+) = الترقيم التراكمي (\d+)", str(note)) or re.search(r"ترقيم تراكمي: (\d+) = الحلقة (\d+)", str(note))
                        if mm:
                            a_, b_ = int(mm.group(1)), int(mm.group(2))
                            se_, cu_ = (a_, b_) if b_ > a_ else (b_, a_)
                            # only when AniList itself counts within the season (its latest aired number is below the absolute one)
                            # cumulative rows released earlier do not block the mapping: they are dropped once the offset is known
                            if 0 <= best["episode"] - cu_ < 3 and al and max(al) <= se_ + 2:
                                off = cu_ - se_
                                if k in auto and off: auto[k]["episode_offset"] = off; save(auto_p, auto)
            if not off and al and best["episode"] - max(al) > 50:   # platform numbers cumulatively (e.g. 507 = season ep 233)
                off = best["episode"] - max(al); ent["episode_offset_auto"] = off
                if k in auto: auto[k]["episode_offset"] = off; save(auto_p, auto)
        if not off and not ent.get("anilist_numbering_wrong"):
            # an offset learned on an earlier run is written in that record's notes ("(offset N)"); reuse it so a later
            # run does not fall back to cumulative platform numbering (which duplicates episodes and hides future ones)
            for r in prev_eps:
                if isinstance(r, dict) and r.get("anilist_id") == aid:
                    mm = re.search(r"\(offset (\d+)\)", str(r.get("notes") or ""))
                    if mm and int(mm.group(1)) > 0:
                        off = int(mm.group(1))
                        if k in auto: auto[k]["episode_offset"] = off; save(auto_p, auto)
                        break
        st = dst.get(k) or {}
        prev_pe = st.get("platform_episode")
        if isinstance(prev_pe, int) and isinstance(best.get("episode"), int) and best["episode"] < prev_pe - 3:
            # the platform list went backwards by more than a preview correction (old tab / parser glitch):
            # keep the previously observed latest instead of recording an old episode as newly released
            print("donghua %s: platform latest went backwards %s -> %s, keeping %s" % (k, prev_pe, best["episode"], prev_pe), flush=True)
            best = dict(best, episode=prev_pe, url=st.get("url") or best.get("url"), publish_ms=None)
        ep = best["episode"] - off
        if st.get("episode") == ep and st.get("baseline_only"):
            st["checked_utc"] = now.strftime("%Y-%m-%dT%H:%M:%SZ"); continue
        # the stored episode may be the cumulative platform number while ep is the season number (offset applied later)
        same_latest = st.get("episode") == ep or (isinstance(st.get("platform_episode"), int) and st.get("platform_episode") == best.get("episode"))
        if same_latest and st.get("air_utc") and st["air_utc"] <= now.strftime("%Y-%m-%dT%H:%M:%SZ"):
            air = datetime.fromisoformat(st["air_utc"].replace("Z", "+00:00"))
            # a time that was only the detection time ("first seen") is replaced by the platform publish time when known
            if st.get("air_source") == "first seen on platform list" and best.get("publish_ms"):
                pt = datetime.fromtimestamp(best["publish_ms"] / 1000, UTC)
                if pt <= now and air - timedelta(days=7) <= pt <= air + timedelta(hours=1):
                    air_before = st["air_utc"]
                    print("donghua %s: episode %s detection time %s -> platform publish time %s" % (k, ep, st["air_utc"], pt.strftime("%Y-%m-%dT%H:%M:%SZ")), flush=True)
                    air = pt; st["air_utc"] = pt.strftime("%Y-%m-%dT%H:%M:%SZ"); st["air_source"] = "platform publish time"
                    dst_air["%s:%s" % (aid, ep)] = st["air_utc"]
                    corrected_detection.add("%s:%s" % (aid, ep))
                    st_detection["%s:%s" % (aid, ep)] = air_before
        else:
            air = None; how = None
            if best.get("publish_ms"): air = datetime.fromtimestamp(best["publish_ms"] / 1000, UTC); how = "platform publish time"
            if not air and ent.get("slot_utc"):
                hh, mm = map(int, ent["slot_utc"].split(":"))
                cand = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                wd = ent.get("weekdays_utc")   # 0=Mon..6=Sun; absent = any day
                while cand > now or (wd and cand.weekday() not in wd): cand -= timedelta(days=1)
                prev_air = datetime.fromisoformat(st["air_utc"].replace("Z", "+00:00")) if st.get("air_utc") else None
                if not prev_air or cand > prev_air: air = cand; how = "known slot"
            if not air:
                for it in ((ENR.get(str(aid)) or {}).get("airing_schedule") or []):
                    if isinstance(it, dict) and it.get("episode") == ep and it.get("air_time_utc") and it["air_time_utc"] <= now.strftime("%Y-%m-%dT%H:%M:%SZ"):
                        air = datetime.fromisoformat(it["air_time_utc"].replace("Z", "+00:00")); how = "AniList schedule (enrich)"; break
            if not air:
                al_rec = recs.get("%s:%s" % (aid, ep))
                if al_rec and "anilist" in (al_rec.get("sources_agreed") or []) and al_rec["air_time_utc"] <= now.strftime("%Y-%m-%dT%H:%M:%SZ"):
                    air = datetime.fromisoformat(al_rec["air_time_utc"].replace("Z", "+00:00")); how = "AniList schedule"
            if not air:
                cands = []
                for o in allobs:
                    if (o.get("anilist_id") or (o.get("ids") or {}).get("anilist")) == aid and o.get("ep") == ep and o.get("air"):
                        t = o["air"].astimezone(UTC)
                        if t.astimezone(timezone(timedelta(hours=9))).strftime("%H:%M") == "00:00": continue  # date-only (e.g. Simkl)
                        if t > now + timedelta(hours=1) or t < now - timedelta(days=8): continue  # implausible for a just-listed episode
                        cands.append((0 if o["source"] == "animeschedule" else 1, t, o["source"]))
                if cands: _, air, how = min(cands); how = "time from " + how
            if not air and st and st.get("episode") != ep:   # a NEW episode appeared since the last run (runs every 30 min) -> first seen
                air = now.replace(second=0, microsecond=0); how = "first seen on platform list"
            if not air:          # first sight of this show with no known time: remember baseline, publish nothing yet
                dst[k] = {"episode": ep, "platform_episode": best["episode"], "air_utc": None, "baseline_only": True,
                          "first_seen_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "url": best.get("url"), "platform": best["platform"],
                          "checked_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
                continue
            dst[k] = {"episode": ep, "platform_episode": best["episode"], "air_utc": air.strftime("%Y-%m-%dT%H:%M:%SZ"), "air_source": how,
                      "first_seen_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "url": best.get("url"), "platform": best["platform"]}
        dst[k]["checked_utc"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        # AniList-scheduled CN records beyond the platform's latest episode = not released (delayed / wrong numbering)
        for rk, r in recs.items():
            if r.get("anilist_id") == aid and isinstance(r.get("episode"), int) and not r.get("is_rerun") and r.get("release_status", "").startswith("held") and r["episode"] > ep:
                r["release_status"] = "not_released_delayed"; r["notes"] += "; official platform latest = %d" % ep
        # aired CN records up to the platform's latest episode were held only because no platform listing was known: release them
        for rk, r in recs.items():
            if r.get("anilist_id") == aid and isinstance(r.get("episode"), int) and not r.get("is_rerun") \
               and r.get("release_status") == "held_no_platform_listing" and r["episode"] <= ep \
               and r.get("air_time_utc", "") <= now.strftime("%Y-%m-%dT%H:%M:%SZ"):
                r["release_status"] = "released"
                r["sources_agreed"] = sorted(set(r.get("sources_agreed", []) + ["platform:" + best["platform"]]))
                r["notes"] = (r.get("notes") or "") + "; official platform latest = %d" % ep
        # only when the platform number is on the same scale as AniList: without a known offset a cumulative platform
        # number (e.g. 722) is larger than every season number and would delete the whole future season schedule
        same_scale = bool(off) or not al or best["episode"] <= max(al) + 10
        for rk in [rk for rk, r in recs.items() if same_scale and not ent.get("anilist_numbering_wrong") and r.get("anilist_id") == aid and isinstance(r.get("episode"), int) and r["episode"] < ep
                   and r.get("air_time_utc", "") > now.strftime("%Y-%m-%dT%H:%M:%SZ") and not r.get("is_rerun")]:
            del recs[rk]   # AniList schedules a number the platform already passed -> its numbering is off
        latest_in_window = air >= keep_from
        key = "%s:%s" % (aid, ep)
        agree = ["platform:" + o["platform"] for o in obs_ if o["episode"] - off == ep]
        for o in allobs:
            if (o.get("anilist_id") or (o.get("ids") or {}).get("anilist")) == aid and o.get("ep") == ep and o["source"] not in agree: agree.append(o["source"])
        if not latest_in_window:
            r = None   # latest episode is older than the keep window: do not re-list it, but still backfill gaps below
        elif key in recs:
            r = recs[key]; r["sources_agreed"] = sorted(set(r.get("sources_agreed", []) + agree))
            # only a record that still carries the detection time is moved; a record with its own scheduled time stays
            if key in corrected_detection and r.get("air_time_utc") == st_detection.get(key):
                r["air_time_utc"] = air.strftime("%Y-%m-%dT%H:%M:%SZ")
        elif key not in recs:
            m = meta.get(aid)
            if not m:
                try: m = meta_for([aid]).get(aid); meta[aid] = m
                except Exception: m = None
            if not m or adult(m): continue
            r = base_rec(aid, ep, air.strftime("%Y-%m-%dT%H:%M:%SZ"), m); r["cross_check"] = {}; r["sources_agreed"] = agree
            recs[key] = r; dn += 1
        if r is not None:
          n_ind = len(r["sources_agreed"])
          r.update({"new_or_rerun": "new", "is_rerun": False, "release_status": "released",
                  "confidence": "high" if n_ind >= 2 else "medium", "verification_level": 2 if n_ind >= 2 else 1,
                  "platform_episode": best["episode"], "platform_episode_url": best.get("url"),
                  "notes": "auto: official platform list (%s) latest = %d%s" % (best["platform"], best["episode"], " (offset %d)" % off if off else "")})
          r["cross_check"] = dict(r.get("cross_check") or {}, official_platform={"platform": best["platform"], "url": best.get("url"), "episode": best["episode"]})
        # earlier released platform episodes that no source listed (e.g. a show with no AniList schedule that dropped several
        # episodes at once): add those aired within keep_days_back, with the platform publish time
        for o in obs_:
            for pe in o.get("episodes") or []:
                pep = pe["episode"] - off
                if pep < 1 or pep >= ep or not pe.get("publish_ms"): continue
                pkey = "%s:%s" % (aid, pep)
                if pkey in recs: continue
                pair = datetime.fromtimestamp(pe["publish_ms"] / 1000, UTC)
                # backfill only a gap: the episode is not on the site, and the site lists both neighbouring episodes
                # (so episodes from before the site started tracking, and season archives, are not added)
                if (aid, pep) in published_keys: continue
                if off and (aid, pe["episode"]) in published_keys: continue   # already listed under the cumulative platform number
                # Da Wei Pian keeps cumulative rows (e.g. 716) whose offset differs by a few from the learned one (285);
                # such a row is the season episode, so do not add the season number again
                if off and any(a == aid and isinstance(n, int) and n > ep + 20 and abs((n - pep) - off) <= 4 for a, n in published_keys):
                    continue
                _below = [n for a, n in published_keys if a == aid and isinstance(n, int) and n < pep]
                _above = [n for a, n in published_keys if a == aid and isinstance(n, int) and pep < n <= ep]
                # the nearest listed episode below must be close: a hole between listed neighbours, not an episode
                # from before this series started being listed (those have only much older archive rows below them)
                if not _below or pep - max(_below) > 8 or not _above: continue
                if pair > now or pair < now - timedelta(days=30) or pep < ep - 8: continue
                m = meta.get(aid)
                if not m:
                    try: m = meta_for([aid]).get(aid); meta[aid] = m
                    except Exception: m = None
                if not m or adult(m): continue
                pr = base_rec(aid, pep, pair.strftime("%Y-%m-%dT%H:%M:%SZ"), m); pr["cross_check"] = {}
                pr.update({"new_or_rerun": "new", "is_rerun": False, "release_status": "released", "confidence": "medium",
                           "verification_level": 1, "sources_agreed": ["platform:" + o["platform"]], "platform_episode": pe["episode"],
                           "platform_episode_url": pe.get("url"), "notes": "auto: official platform list (%s) episode %d" % (o["platform"], pe["episode"])})
                recs[pkey] = pr; dn += 1
    save(dst_p, dst); status["donghua_platforms"] = {"ok": derr == 0, "shows": len(dmap), "new_records": dn, "errors": derr}
    # 4) carry forward older records (keep_days_back) not re-observed; keep human-verified fields
    for e in prev_eps:
        k = "%s:%s" % (e.get("anilist_id"), e.get("episode"))
        try: air = datetime.fromisoformat(str(e.get("air_time_utc")).replace("Z", "+00:00"))
        except Exception: continue
        if k in recs:
            for f in ("title_ar", "anidb_id", "jp_tv_stations"):
                if e.get(f) and not recs[k].get(f): recs[k][f] = e[f]
            continue
        if air >= keep_from and (air < vstart or e.get("is_rerun") or e.get("release_status")): recs[k] = e
    _prev_air = {"%s:%s" % (e.get("anilist_id"), e.get("episode")): e.get("air_time_utc") for e in prev_eps if isinstance(e, dict)}
    for key in corrected_detection:
        if key not in recs or key not in dst_air: continue
        # the previous record is the published one: correct it only if it still carries the detection time
        if _prev_air.get(key, st_detection.get(key)) == st_detection.get(key):
            recs[key]["air_time_utc"] = dst_air[key]
        elif key in _prev_air:
            recs[key]["air_time_utc"] = _prev_air[key]
    # self-correction of carried records ----------------------------------------------------------
    # 1) cumulative platform numbers recorded before the season offset was known (e.g. 207 = season 31)
    _offs = {}
    for _k, _v in list(dmap.items()) + list(auto.items()):
        try:
            _o = int((_v or {}).get("episode_offset") or (_v or {}).get("episode_offset_auto") or 0)
        except Exception: _o = 0
        if _o > 0: _offs.setdefault(int(_k), _o)
    for r in list(recs.values()) + [x for x in prev_eps if isinstance(x, dict)]:
        mm = re.search(r"\(offset (\d+)\)", str(r.get("notes") or ""))
        if mm and isinstance(r.get("anilist_id"), int): _offs.setdefault(r["anilist_id"], int(mm.group(1)))
    for k in list(recs):
        r = recs[k]; aid = r.get("anilist_id"); epn = r.get("episode"); off = _offs.get(aid)
        if not off or not isinstance(epn, int) or r.get("is_rerun"): continue
        note = str(r.get("notes") or "")
        if "official platform list" in note and "(offset" not in note and r.get("platform_episode") == epn and epn - off >= 1 \
           and ("%s:%s" % (aid, epn - off)) in recs:
            del recs[k]; print("donghua %s: dropped cumulative episode %d (= season %d)" % (aid, epn, epn - off), flush=True)
    # 2) an old episode reported as "latest" by a platform list glitch: its number is lower than an episode of the same
    #    series that aired earlier. Only for series without a cumulative offset (there the two numberings interleave).
    _by = {}
    for r in recs.values():
        if isinstance(r.get("anilist_id"), int) and isinstance(r.get("episode"), int) and not r.get("is_rerun"):
            _by.setdefault(r["anilist_id"], []).append(r)
    for aid, rs in _by.items():
        if aid in _offs: continue
        rs.sort(key=lambda r: str(r.get("air_time_utc")))
        mx = None; mx_t = None
        for r in rs:
            if mx is not None and r["episode"] < mx and str(r.get("air_time_utc")) > str(mx_t) and "official platform list" in str(r.get("notes") or "") \
               and ("latest = %d" % r["episode"]) in str(r.get("notes") or ""):
                k = "%s:%s" % (aid, r["episode"])
                if k in recs:
                    del recs[k]; print("donghua %s: dropped old episode %d listed after episode %d" % (aid, r["episode"], mx), flush=True)
                continue
            if mx is None or r["episode"] > mx: mx = r["episode"]; mx_t = r.get("air_time_utc")
    # older held CN records (outside the 72 h verification window) are carried forward above, after the platform pass:
    # release those the official platform has since passed, unless a source contradicts their number
    for k, r in recs.items():
        # held_low_confidence too: a CN episode that has an episode-level platform link can be held for conflicting
        # schedules even though the official platform has already passed that number
        if r.get("release_status") not in ("held_no_platform_listing", "held_low_confidence") or r.get("is_rerun") or not isinstance(r.get("episode"), int): continue
        if r.get("country") != "CN": continue
        st = dst.get(str(r.get("anilist_id"))) or {}
        pe = st.get("episode")
        if not isinstance(pe, int) or r["episode"] > pe: continue
        if r.get("air_time_utc", "") > now.strftime("%Y-%m-%dT%H:%M:%SZ"): continue
        # the official platform listing episode >= this number is the authority for CN releases, even if other sources disagree
        r["release_status"] = "released"
        if st.get("platform"): r["sources_agreed"] = sorted(set(r.get("sources_agreed", []) + ["platform:" + st["platform"]]))
        r["notes"] = (r.get("notes") or "") + "; official platform latest = %d" % pe
    # non-CN episodes held only for low confidence, whose air time passed more than low_confidence_release_hours ago and that no
    # source contradicts, are released (AniList is the primary schedule; a single unconfirmed airing should not stay hidden for days)
    lc_h = float(CFG.get("low_confidence_release_hours", 12))
    prev_by_key = {"%s:%s" % (e.get("anilist_id"), e.get("episode")): e for e in prev_eps if isinstance(e, dict)}
    for k, r in recs.items():
        if r.get("release_status") != "held_low_confidence" or r.get("is_rerun") or r.get("country") == "CN": continue
        if r.get("sources_conflicting"): continue
        try: air = datetime.fromisoformat(str(r.get("air_time_utc")).replace("Z", "+00:00"))
        except Exception: continue
        pk = "%s:%s" % (r.get("anilist_id"), r.get("episode"))
        was_shown = pk in prev_by_key and not prev_by_key[pk].get("release_status") and not prev_by_key[pk].get("is_rerun")
        if was_shown and air <= now:
            # the previous output listed this episode without a hold, so it is already on the site: do not hide it again
            r["release_status"] = "released"
            r["notes"] = (r.get("notes") or "") + "; kept released: already listed in the previous output"
        elif air <= now - timedelta(hours=lc_h):
            r["release_status"] = "released"
            r["notes"] = (r.get("notes") or "") + "; released after %d h without contradicting source" % int(lc_h)
    # released_at_utc = first time the pipeline marked the episode released (Telegram cutover filter uses it)
    prev_rel = {"%s:%s" % (e.get("anilist_id"), e.get("episode")): e.get("released_at_utc") for e in prev_eps if e.get("released_at_utc")}
    for k, r in recs.items():
        if r.get("release_status") == "released" and not r.get("is_rerun"):
            r["released_at_utc"] = prev_rel.get(k) or r.get("released_at_utc") or now.strftime("%Y-%m-%dT%H:%M:%SZ")
        else: r.pop("released_at_utc", None)
    # Arabic titles (no AI): stored > AniList synonym > TMDB ar > Wikidata ar; else publisher falls back to English/romaji
    try:
        enr = load(os.path.join(ROOT, "enrichment/enrich.json"), {}).get("series", {})
        known = {}
        for r in recs.values():
            aid = str(r.get("anilist_id"))
            t = (enr.get(aid) or {}).get("title_ar") or r.get("title_ar") or \
                ((load(os.path.join(ROOT, "publisher/state/series", aid + ".json"), {}).get("meta") or {}).get("title_ar"))
            if t: known[aid] = t
        tm = {}
        for m in load(os.path.join(ROOT, "matching/matches.json"), []):
            t = m.get("tmdb") or {}
            if t.get("tv_id") or t.get("movie_id"): tm[str(m.get("anilist_id"))] = (t.get("tv_id"), t.get("movie_id"))
        fr = load("/workspace/anime-data-mirrors/Fribb-anime-lists/anime-list-full.json", [])
        ids = {str(r.get("anilist_id")) for r in recs.values() if r.get("anilist_id")}
        for f in fr:
            fa = str(f.get("anilist_id"))
            if fa in ids and fa not in tm and f.get("themoviedb_id"):
                t = f["themoviedb_id"]
                tm[fa] = (t.get("tv"), t.get("movie")) if isinstance(t, dict) else ((t, None) if str(f.get("type", "TV")).upper() != "MOVIE" else (None, t))
        shows = {x: {"synonyms": (meta.get(int(x)) or {}).get("synonyms") or [], "mal_id": (meta.get(int(x)) or {}).get("idMal")} for x in ids}
        arm = AT.resolve(shows, a_state, tm, known)
        for r in recs.values():
            t = arm.get(str(r.get("anilist_id")))
            if t and not r.get("title_ar"): r["title_ar"] = t
        status["arabic_titles"] = {"ok": True, "shows": len(ids), "with_ar": sum(1 for x in ids if arm.get(x))}
    except Exception as e:
        status["arabic_titles"] = {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:160])}
    eps = sorted(recs.values(), key=lambda e: (e["air_time_utc"], str(e.get("anilist_id"))))
    # last known released episode per show (rerun detection)
    for e in eps:
        if e.get("release_status") == "released" and not e.get("is_rerun") and isinstance(e.get("episode"), int):
            cur = lastep.get(str(e["anilist_id"]))
            if not cur or e["episode"] > cur["episode"]: lastep[str(e["anilist_id"])] = {"episode": e["episode"], "air": e["air_time_utc"]}
    save(lastep_p, lastep)
    out = {"schema": 1, "generated_at_riyadh": now.astimezone(RIYADH).isoformat(timespec="minutes"),
           "window_riyadh": "%s..%s" % (keep_from.astimezone(RIYADH).date(), up_end.astimezone(RIYADH).date()),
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

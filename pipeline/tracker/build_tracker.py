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
 media(id_in:$ids,type:ANIME){id idMal synonyms isAdult genres countryOfOrigin format status episodes title{romaji english native}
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
    a_state = a.state
    status = {}; t0 = time.time()
    wl = discover(a.state, status, now)
    prev = load(a.out, {}); prev_eps = prev.get("episodes", []) if isinstance(prev, dict) else []
    links = load(a.links, {})
    lastep_p = os.path.join(a.state, "last_episode.json"); lastep = load(lastep_p, {})
    vstart = now - timedelta(hours=CFG["verify_window_hours_back"]); vend = now + timedelta(hours=1)
    keep_from = now - timedelta(days=CFG["keep_days_back"])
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
    # 3b) donghua: official platform lists (platform numbering wins; required for CN releases)
    dmap = {k: v for k, v in load(os.path.join(HERE, "donghua_map.json"), {}).items() if not k.startswith("_")}
    auto_p = os.path.join(a.state, "donghua_map_auto.json"); auto = load(auto_p, {})
    retired = {k for k, v in wl.get("shows", {}).items() if v.get("retired_utc")}
    cn_ids = [int(k) for k, v in wl.get("shows", {}).items() if v.get("country") == "CN" and k not in retired] \
             + [i for i, m in meta.items() if m.get("countryOfOrigin") == "CN"]
    cn_ids = sorted(set(cn_ids) - {int(k) for k in dmap})
    need = [i for i in cn_ids if str(i) not in auto or (now - datetime.fromisoformat(auto[str(i)].get("checked_utc", "2000-01-01T00:00:00+00:00"))) > timedelta(days=3)]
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
        if k not in dmap and k not in retired and any(v.get(p) for p in ("tencent", "iqiyi", "youku", "bilibili")): dmap[k] = v
    ENR = load("/workspace/anime-enrichment/enrich.json", {}).get("series", {}) or load(os.path.join(ROOT, "enrichment/enrich.json"), {}).get("series", {})
    dst_p = os.path.join(a.state, "donghua_state.json"); dst = load(dst_p, {}); dn = derr = 0
    for k, ent in dmap.items():
        best, obs_, errs = DH.latest_for(ent)
        if errs: derr += 1
        if not best: continue
        aid = int(k); off = int(ent.get("episode_offset") or 0)
        if not off and not ent.get("anilist_numbering_wrong"):
            al = [r["episode"] for r in recs.values() if r.get("anilist_id") == aid and isinstance(r.get("episode"), int) and not r.get("is_rerun")
                  and "anilist" in (r.get("sources_agreed") or []) and r["air_time_utc"] <= now.strftime("%Y-%m-%dT%H:%M:%SZ")]
            if al and best["episode"] - max(al) > 50:   # platform numbers cumulatively (e.g. 507 = season ep 233)
                off = best["episode"] - max(al); ent["episode_offset_auto"] = off
                if k in auto: auto[k]["episode_offset"] = off; save(auto_p, auto)
        ep = best["episode"] - off
        st = dst.get(k) or {}
        if st.get("episode") == ep and st.get("baseline_only"):
            st["checked_utc"] = now.strftime("%Y-%m-%dT%H:%M:%SZ"); continue
        if st.get("episode") == ep and st.get("air_utc") and st["air_utc"] <= now.strftime("%Y-%m-%dT%H:%M:%SZ"):
            air = datetime.fromisoformat(st["air_utc"].replace("Z", "+00:00"))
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
        for rk in [rk for rk, r in recs.items() if r.get("anilist_id") == aid and isinstance(r.get("episode"), int) and r["episode"] < ep
                   and r.get("air_time_utc", "") > now.strftime("%Y-%m-%dT%H:%M:%SZ") and not r.get("is_rerun")]:
            del recs[rk]   # AniList schedules a number the platform already passed -> its numbering is off
        if air < keep_from: continue
        key = "%s:%s" % (aid, ep)
        agree = ["platform:" + o["platform"] for o in obs_ if o["episode"] - off == ep]
        for o in allobs:
            if (o.get("anilist_id") or (o.get("ids") or {}).get("anilist")) == aid and o.get("ep") == ep and o["source"] not in agree: agree.append(o["source"])
        if key in recs:
            r = recs[key]; r["sources_agreed"] = sorted(set(r.get("sources_agreed", []) + agree))
        else:
            m = meta.get(aid)
            if not m:
                try: m = meta_for([aid]).get(aid); meta[aid] = m
                except Exception: m = None
            if not m or adult(m): continue
            r = base_rec(aid, ep, air.strftime("%Y-%m-%dT%H:%M:%SZ"), m); r["cross_check"] = {}; r["sources_agreed"] = agree
            recs[key] = r; dn += 1
        n_ind = len(r["sources_agreed"])
        r.update({"new_or_rerun": "new", "is_rerun": False, "release_status": "released",
                  "confidence": "high" if n_ind >= 2 else "medium", "verification_level": 2 if n_ind >= 2 else 1,
                  "platform_episode": best["episode"], "platform_episode_url": best.get("url"),
                  "notes": "auto: official platform list (%s) latest = %d%s" % (best["platform"], best["episode"], " (offset %d)" % off if off else "")})
        r["cross_check"] = dict(r.get("cross_check") or {}, official_platform={"platform": best["platform"], "url": best.get("url"), "episode": best["episode"]})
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

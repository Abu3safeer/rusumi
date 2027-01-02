#!/usr/bin/env python3
"""(v3: per-day files, dual GitHub+GitLab) Normalize /workspace/anime-tracker/episodes.json -> site schema and publish to GitHub.

Usage:
  publish.py                 # build + (git push if possible)
  publish.py --build-only    # only write out/episodes.json (+ report changed or not)
  publish.py --dry-run       # build, compare, don't commit/push

Output of the normalized file is always: /workspace/anime-site-publisher/out/episodes.json
Exit codes: 0 ok / nothing changed, 3 built but no way to push (connector method needed).
"""
import re, json, os, re, subprocess, sys, hashlib, datetime, shutil, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import linkfix                                        # link validation / dedupe / AniList+MAL chips (runs every build, every show)
LF = linkfix.LinkFix()

BASE = os.path.dirname(os.path.abspath(__file__))
SRC = "/workspace/anime-tracker/episodes.json"
ENRICH_DIRS = ["/workspace/anime-week"]            # optional: rows.json (ar title/season), chain.json (story)
STATE = os.path.join(BASE, "state"); OUT = os.path.join(BASE, "out")
CACHE = os.path.join(STATE, "enrich.json")
SITE = os.path.join(BASE, "site")                   # source of the site files (index.html, app.js, style.css...)
TREE = os.path.join(BASE, "tree")                    # full deployable tree = source of truth (site files + data/days/*)
CFG = os.path.join(BASE, "config.json")             # {"owner": "...", "repo": "...", "branch": "main"}
RIYADH = datetime.timezone(datetime.timedelta(hours=3))

# Official/legal platform home pages only. Unknown platform => name shown without a link.
PLATFORM_URLS = {
 "crunchyroll": "https://www.crunchyroll.com", "youtube": "https://www.youtube.com",
 "bilibili tv": "https://www.bilibili.tv", "bilibili": "https://www.bilibili.com",
 "iq": "https://www.iq.com", "iqiyi": "https://www.iqiyi.com", "netflix": "https://www.netflix.com",
 "tencent video": "https://v.qq.com", "wetv": "https://wetv.vip", "youku": "https://www.youku.com",
 "youku tv": "https://www.youku.tv", "amazon prime video": "https://www.primevideo.com",
 "prime video": "https://www.primevideo.com", "hulu": "https://www.hulu.com", "hidive": "https://www.hidive.com",
 "crackle": "https://www.crackle.com", "tubi tv": "https://tubitv.com", "tubi": "https://tubitv.com",
 "disney plus": "https://www.disneyplus.com", "disney+": "https://www.disneyplus.com",
 "abema": "https://abema.tv", "u-next": "https://video.unext.jp", "muse asia": "https://www.youtube.com/@MuseAsia",
}
SEASON_AR = {"خريف": "خريف", "شتاء": "شتاء", "ربيع": "ربيع", "صيف": "صيف"}
MEDIUM = {"TV": "tv", "TV_SHORT": "tv", "ONA": "web", "OVA": "ova", "MOVIE": "movie", "SPECIAL": "special", "ONA_SHORT": "web"}
REL_AR = {"SIDE_STORY": "جانبية", "SPIN_OFF": "سبين أوف", "ALTERNATIVE": "بديلة", "OTHER": "أخرى",
          "SUMMARY": "ملخص", "PARENT": "الأصل", "COMPILATION": "تجميعية", "CONTAINS": "يحتوي"}

def load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f: return json.load(f)
    except Exception: return default

def enrichment():
    """Best-effort extra fields keyed by anilist_id; cached so they survive if scratch files vanish."""
    cache = load(CACHE, {})
    for d in ENRICH_DIRS:
        rows, chain = load(os.path.join(d, "rows.json")), load(os.path.join(d, "chain.json"))
        if rows:   # row: [day,time,title,title_en,title_ar,ep,total,season,type_ar,platforms,jp,level,notes,arc,anilist_id]
            for r in rows:
                try: aid = str(r[14])
                except Exception: continue
                c = cache.setdefault(aid, {})
                if r[4]: c["title_ar"] = r[4]
                if r[7]: c["season"] = r[7]
        if chain:
            for aid, v in chain.items():
                c = cache.setdefault(str(aid), {})
                c["story"] = {"before": v.get("back", []), "after": v.get("fwd", []),
                              "side": ["%s: %s" % (REL_AR.get(a, a), b) for a, b in v.get("side", [])]}
    os.makedirs(STATE, exist_ok=True)
    with open(CACHE, "w", encoding="utf-8") as f: json.dump(cache, f, ensure_ascii=False)
    return cache

def season_from(ep):
    return None

CATALOG = os.path.join(os.path.dirname(BASE), "state", "season_catalog.json")   # written by the tracker
_SEASON_AR = {"WINTER": "شتاء", "SPRING": "ربيع", "SUMMER": "صيف", "FALL": "خريف"}
_CAT = None

def catalog():
    global _CAT
    if _CAT is None:
        d = load(CATALOG, {}) or {}
        _CAT = {str(k): v for k, v in (d.get("shows") or {}).items() if isinstance(v, dict)}
    return _CAT

def catalog_season(aid):
    c = catalog().get(str(aid)) or {}
    se, y = c.get("season"), c.get("season_year")
    return "%s %s" % (_SEASON_AR[se], y) if se in _SEASON_AR and y else None

def enrich_season(aid, ser_i):
    si = (ser_i or {}).get(str(aid)) or {}
    se, y = si.get("season"), si.get("year")
    return "%s %s" % (_SEASON_AR[se], y) if se in _SEASON_AR and y else None

_SER_I = None
def season_from_air(t):
    """Last resort for shows AniList gives no season (e.g. monthly ONAs): the broadcast season of the episode's Riyadh air date."""
    try:
        d = datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00"))
        if d.tzinfo is None: d = d.replace(tzinfo=datetime.timezone.utc)
        d = d.astimezone(RIYADH)
        return "%s %s" % (_SEASON_AR[["WINTER", "SPRING", "SUMMER", "FALL"][(d.month - 1) // 3]], d.year)
    except Exception:
        return None

def _season_pick(*vals_aid):
    """First real season label among the publisher cache, the tracker record, the season catalog and enrich.json.
    'غير محدد' is treated as missing."""
    *vals, aid = vals_aid
    global _SER_I
    if _SER_I is None: _SER_I = load_enrich()[0]
    for v in list(vals) + [catalog_season(aid), enrich_season(aid, _SER_I)]:
        if v and str(v).strip() and str(v).strip() != "غير محدد": return v
    return None


MATCHES = os.environ.get("MATCHES_FILE", "/workspace/anime-matching/matches.json")
DB_URL = {"anidb": "https://anidb.net/anime/%s", "tvdb": "https://thetvdb.com/dereferrer/series/%s", "tmdb": "https://www.themoviedb.org/tv/%s", "mal": "https://myanimelist.net/anime/%s"}

def _pick(o, *names):
    for n in names:
        if isinstance(o, dict) and o.get(n) not in (None, "", [], {}): return o[n]
    return None

def load_matches():
    """Optional matcher output (/workspace/anime-matching/matches.json). Silent on missing/malformed.
    Returns {(anilist_id, episode): {'anidb':obj,'tvdb':obj,'tmdb':obj,'platform_links':list,'match_notes':...}} with the
    matcher objects passed through AS GIVEN (tolerant: list or {"matches":[...]})."""
    d = load(MATCHES)
    if d is None: return {}
    items = d if isinstance(d, list) else (_pick(d, "matches", "episodes", "items") if isinstance(d, dict) else None)
    if not isinstance(items, list): return {}
    res = {}
    try:
        for m in items:
            if not isinstance(m, dict): continue
            aid = _pick(m, "anilist_id", "anilistId")
            ep = _pick(m, "episode", "anilist_episode")
            if aid is None or ep is None: continue
            r = {}
            for db in ("anidb", "tvdb", "tmdb"):
                if isinstance(m.get(db), dict) and m[db]: r[db] = m[db]
            pl = _pick(m, "platform_links", "platforms")
            if isinstance(pl, list) and pl: r["platform_links"] = [x for x in pl if isinstance(x, dict)]
            notes = _pick(m, "match_notes", "notes", "numbering_note")
            if notes: r["match_notes"] = notes
            if r: res[(str(aid), str(ep))] = r
    except Exception:
        return {}
    return res

LINKS = os.environ.get("LINKS_FILE", "/workspace/anime-platform-links/links.json")

def load_links():
    """Optional platform-links file: list (or {"links":[...]}) of {anilist_id, episode, platforms:[{name,url,level,region,checked_at_utc}]}.
    Returns {(anilist_id, episode): [platform dicts]}. Silent on missing/malformed."""
    d = load(LINKS)
    if d is None: return {}
    items = d if isinstance(d, list) else (_pick(d, "links", "items", "matches") if isinstance(d, dict) else None)
    if not isinstance(items, list): return {}
    res = {}
    try:
        for m in items:
            if not isinstance(m, dict): continue
            aid = _pick(m, "anilist_id", "anilistId"); ep = _pick(m, "episode", "anilist_episode")
            pl = _pick(m, "platforms", "platform_links")
            if aid is None or ep is None or not isinstance(pl, list): continue
            pl = [x for x in pl if isinstance(x, dict) and x.get("name")]
            if pl: res[(str(aid), str(ep))] = pl
    except Exception:
        return {}
    return res

ENRICH = os.environ.get("ENRICH_FILE", "/workspace/anime-enrichment/enrich.json")

def load_enrich():
    """Optional /workspace/anime-enrichment/enrich.json: {"series":{anilist_id:{...}}, "episodes":{"anilist_id:episode":{...}}}.
    Returns (series_by_str_id, episodes_by_"id:ep"). Never raises; missing/malformed -> ({}, {})."""
    try:
        d = load(ENRICH)
        if not isinstance(d, dict):
            if os.path.exists(ENRICH): print("[enrich] skipped: enrich.json is not a JSON object / malformed")
            return {}, {}
        ser = d.get("series"); eps = d.get("episodes")
        ser = {str(k): v for k, v in ser.items() if isinstance(v, dict) and v} if isinstance(ser, dict) else {}
        eps = {str(k): v for k, v in eps.items() if isinstance(v, dict) and v} if isinstance(eps, dict) else {}
        return ser, eps
    except Exception as ex:
        print("[enrich] skipped:", str(ex)[:150]); return {}, {}

def apply_episode_platform_links(plats, links):
    """Replace a platform's home-page url with the episode-level url from platform_links (same platform name, case-insensitive)."""
    ep_urls = {}
    for l in links or []:
        if str(l.get("level", "")).lower() == "episode" and l.get("url") and l.get("name"):
            ep_urls.setdefault(str(l["name"]).strip().lower(), l["url"])
    out = []
    for p in plats:
        q = dict(p); u = ep_urls.get(str(q.get("name", "")).strip().lower())
        if u: q["url"] = u; q["level"] = "episode"
        out.append(q)
    return out

def normalize():
    src = load(SRC)
    if not src or "episodes" not in src: sys.exit("source missing/invalid: " + SRC)
    en = enrichment(); mt = load_matches(); lk = load_links(); ser_i, ep_i = load_enrich(); out = []
    for e in src["episodes"]:
        aid = str(e.get("anilist_id") or "")
        x = en.get(aid, {})
        plats = []
        for p in (e.get("platform") or []):
            name = p.strip() if isinstance(p, str) else p.get("name", "")
            if not name: continue
            url = "" if isinstance(p, str) else p.get("url", "")
            url = url or PLATFORM_URLS.get(name.lower(), "")
            plats.append({"name": name, "url": url})
        out.append({
            "id": "al%s-e%s" % (aid or "x", e.get("episode")),
            "anilist_id": e.get("anilist_id"), "anidb_id": e.get("anidb_id"), "mal_id": e.get("mal_id"),
            "tvdb_id": e.get("tvdb_id"), "tmdb_id": e.get("tmdb_id"),
            "title": e.get("title"), "title_en": e.get("title_en"), "title_ar": x.get("title_ar") or e.get("title_ar"),
            "episode": e.get("episode"), "episode_total": e.get("episode_total"),
            "season": _season_pick(x.get("season"), e.get("season"), aid) or season_from_air(e.get("air_time_utc")),
            "air_time_utc": e.get("air_time_utc"),
            "platforms": plats,
            "medium": MEDIUM.get((e.get("type") or "").upper(), "other"),
            "format": e.get("type"),
            "is_new": (e.get("new_or_rerun") or "new") == "new",
            "is_rerun": e.get("is_rerun"),
            "verification_level": e.get("verification_level"),
            "story": x.get("story") or e.get("story") or {"before": [], "after": [], "side": []},
        })
        key = (aid, str(e.get("episode")))
        mm = dict(mt.get(key) or {})
        # platform_links: from links.json (platform-links bot); fall back to matches.json only if links.json has no entry
        pl = lk.get(key) or mm.get("platform_links")
        if pl: mm["platform_links"] = pl
        else: mm.pop("platform_links", None)
        if mm:
            for k in ("anidb", "tvdb", "tmdb", "platform_links", "match_notes"):
                if k in mm: out[-1][k] = mm[k]
            if mm.get("platform_links"):
                out[-1]["platforms"] = apply_episode_platform_links(out[-1]["platforms"], mm["platform_links"])
        if aid in ser_i: out[-1]["series_info"] = ser_i[aid]
        ek = aid + ":" + str(e.get("episode"))
        if ek in ep_i: out[-1]["episode_info"] = ep_i[ek]
    out.sort(key=lambda r: (r["air_time_utc"] or "", r["title"] or ""))
    for r in out:
        if r.get("anilist_id") is not None and r.get("mal_id"): LF.mal[str(r["anilist_id"])] = r["mal_id"]
    try: LF.run_episodes([(r, r.get("anilist_id")) for r in out])     # btn (platform pills) + db (AniList/MAL/AniDB/TVDB/TMDB chips)
    except Exception as ex: print("[linkfix] normalize skipped:", str(ex)[:200])
    return {"schema": 2, "generated_at": src.get("generated_at_riyadh"), "window_riyadh": src.get("window_riyadh"),
            "published_at": datetime.datetime.now(RIYADH).isoformat(timespec="seconds"), "episodes": out}

def riyadh_day(iso):
    return datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(RIYADH).strftime("%Y-%m-%d")

def cj(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))

def strip(e):
    o = {}
    for k, v in e.items():
        if k == "story":
            v = {kk: vv for kk, vv in (v or {}).items() if vv}
        if v in (None, "", [], {}): continue
        o[k] = v
    return o

def timedelta_h(a, b):
    return (a - b).total_seconds() / 3600.0

MOVED_IDS = set()   # episode ids moved off an already-passed day to a future date (series archive follows)

def merge_days(tree, data):
    """Upsert episodes into <tree>/data/days/YYYY-MM-DD.json (never deletes past entries), rebuild index.json.
    Returns list of changed relative paths."""
    ddir = os.path.join(tree, "data", "days"); os.makedirs(ddir, exist_ok=True)
    now = datetime.datetime.now(RIYADH); nowiso = now.isoformat(timespec="seconds")
    days = {}
    for fn in os.listdir(ddir):
        if fn.endswith(".json"):
            j = load(os.path.join(ddir, fn), {}); days[fn[:-5]] = j
    where = {e["id"]: d for d, j in days.items() for e in j.get("episodes", [])}
    touched = set()
    for e in data["episodes"]:
        e = strip(e); d = riyadh_day(e["air_time_utc"]); old_d = where.get(e["id"])
        if old_d and old_d != d:
            old = next(x for x in days[old_d]["episodes"] if x["id"] == e["id"])
            _nowu = datetime.datetime.now(datetime.timezone.utc)
            _oldt = datetime.datetime.fromisoformat(old["air_time_utc"].replace("Z", "+00:00"))
            _newt = datetime.datetime.fromisoformat(e["air_time_utc"].replace("Z", "+00:00"))
            # a detection time (first seen) later corrected to the platform publish time: the published time is more than
            # 20 h after the corrected one (a detection delay), and the correction is within 7 days
            _det = (_oldt <= _nowu and _newt <= _nowu and timedelta_h(_oldt, _newt) > 20 and timedelta_h(_oldt, _newt) < 24 * 7)
            if _oldt > _nowu or _newt > _nowu or _det:
                # rescheduled before airing, or postponed after the old (wrong) date had already passed:
                # the episode has not aired at its new date, so it moves there
                days[old_d]["episodes"] = [x for x in days[old_d]["episodes"] if x["id"] != e["id"]]; touched.add(old_d)
                if _oldt <= _nowu: MOVED_IDS.add(e["id"])
            else:
                # already aired in its old day: keep it there, but still merge late-arriving enrichment (match data)
                merged = dict(old); merged.update({k: v for k, v in e.items() if k != "air_time_utc"})
                if merged != old:
                    days[old_d]["episodes"] = [merged if x["id"] == e["id"] else x for x in days[old_d]["episodes"]]; touched.add(old_d)
                continue
        j = days.setdefault(d, {"d": d, "u": nowiso, "episodes": []})
        cur = {x["id"]: x for x in j["episodes"]}
        merged = dict(cur.get(e["id"], {})); merged.update(e)       # new non-empty values win, missing ones are kept
        if cur.get(e["id"]) != merged:
            cur[e["id"]] = merged; j["episodes"] = sorted(cur.values(), key=lambda x: (x["air_time_utc"], x.get("title", ""))); touched.add(d)
    changed = []
    for d in touched:
        j = days[d]
        if j["episodes"] or os.path.exists(os.path.join(ddir, d + ".json")):
            j["u"] = nowiso; j["d"] = d
            cj(os.path.join(ddir, d + ".json"), j); changed.append("data/days/%s.json" % d)
    idx_days = sorted(((d, j) for d, j in days.items() if j.get("episodes")), key=lambda x: x[0], reverse=True)
    old_idx = load(os.path.join(tree, "data", "index.json"), {})
    idx = {"schema": 3, "tz": "Asia/Riyadh", "updated": old_idx.get("updated", nowiso), "src_generated_at": data.get("generated_at"),
           "days": [{"d": d, "n": len(j["episodes"]), "u": j["u"]} for d, j in idx_days]}
    if idx["days"] != old_idx.get("days"):
        idx["updated"] = nowiso
        cj(os.path.join(tree, "data", "index.json"), idx); changed.append("data/index.json")
    return changed

def sync_site(tree):
    """copy static site files (everything except data/, recursively) into tree; return changed relative paths.
    If site/.hold exists, skip entirely (a front-end rewrite is in progress)."""
    ch = []
    if os.path.exists(os.path.join(SITE, ".hold")):
        print("[site] .hold present: skipping site sync"); return ch
    for root, dirs, fns in os.walk(SITE):
        rel_root = os.path.relpath(root, SITE)
        if rel_root == "." : dirs[:] = [d for d in dirs if d != "data"]
        dirs[:] = [d for d in dirs if not d.startswith(".git")]
        for fn in sorted(fns):
            if fn in (".hold",) or fn.endswith((".swp", "~")): continue
            s = os.path.join(root, fn); rel = os.path.normpath(os.path.join(rel_root, fn))
            d = os.path.join(tree, rel); os.makedirs(os.path.dirname(d), exist_ok=True)
            if not os.path.exists(d) or open(s, "rb").read() != open(d, "rb").read():
                shutil.copy2(s, d); ch.append(rel)
    return ch

def sh(*a, cwd=None, check=True):
    return subprocess.run(a, cwd=cwd, check=check, capture_output=True, text=True)

try: PIPE_CFG = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")))
except Exception: PIPE_CFG = {}

def tokens():
    gh = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not gh and shutil.which("gh"):
        r = sh("gh", "auth", "token", check=False)
        gh = r.stdout.strip() if r.returncode == 0 else None
    gl = os.environ.get("GITLAB_TOKEN") or os.environ.get("GL_TOKEN")
    return gh, gl

def remote_url(kind, cfg, tok):
    if kind == "github": return "https://x-access-token:%s@github.com/%s/%s.git" % (tok, cfg["github_owner"], cfg["repo"])
    return "https://oauth2:%s@gitlab.com/%s/%s.git" % (tok, cfg["gitlab_owner"], cfg["repo"])

def push_remote(kind, tok, cfg, tree, files):
    """tree is the single source of truth; mirror it to a clone of the remote and push only if files differ."""
    clone = os.path.join(BASE, "clone-" + kind); br = cfg.get("branch", "main"); url = remote_url(kind, cfg, tok)
    if not os.path.isdir(os.path.join(clone, ".git")): sh("git", "clone", "--quiet", url, clone)
    sh("git", "remote", "set-url", "origin", url, cwd=clone)
    sh("git", "pull", "--quiet", "--rebase", "origin", br, cwd=clone, check=False)
    for rel in files:
        src = os.path.join(tree, rel); dst = os.path.join(clone, rel)
        if not os.path.exists(src): continue   # deleted file: handled by the deletion pass below
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
    # full resync of anything missing remotely (first run / recovery)
    for root, _, fns in os.walk(tree):
        for fn in fns:
            rel = os.path.relpath(os.path.join(root, fn), tree)
            dst = os.path.join(clone, rel)
            if not os.path.exists(dst) or open(os.path.join(root, fn), "rb").read() != open(dst, "rb").read():
                os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.copy2(os.path.join(root, fn), dst)
    # propagate deletions: files under clone/data that no longer exist in tree (e.g. excluded adult series)
    for root, _, fns in os.walk(os.path.join(clone, "data")):
        for fn in fns:
            rel = os.path.relpath(os.path.join(root, fn), clone)
            if not os.path.exists(os.path.join(tree, rel)):
                os.remove(os.path.join(root, fn)); print("[%s] deleted %s" % (kind, rel))
    sh("git", "add", "-A", cwd=clone)
    if not sh("git", "status", "--porcelain", cwd=clone).stdout.strip(): print("[%s] unchanged: no commit" % kind); return
    sh("git", "-c", "user.name=rusumi-publisher", "-c", "user.email=publisher@users.noreply.%s.com" % kind,
       "commit", "--quiet", "-m", "Update episodes %s" % datetime.datetime.now(RIYADH).strftime("%Y-%m-%d %H:%M"), cwd=clone)
    sh("git", "push", "--quiet", "origin", "HEAD:" + br, cwd=clone)
    print("[%s] pushed" % kind)
    if "--init" in sys.argv: setup_platform(kind, tok, cfg)

def api(url, tok, auth_header="Authorization", method="GET", body=None):
    h = {auth_header: ("Bearer " + tok) if auth_header == "Authorization" else tok, "Accept": "application/vnd.github+json", "Content-Type": "application/json"}
    req = urllib.request.Request(url, method=method, headers=h, data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=30) as r: return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try: j = json.loads(e.read() or b"{}")
        except Exception: j = {}
        return e.code, j

def setup_platform(kind, tok, cfg):
    """One-time: enable Pages. Only for --init."""
    if kind == "github":
        st, j = api("https://api.github.com/repos/%s/%s/pages" % (cfg["github_owner"], cfg["repo"]), tok)
        if st == 200: print("[github] Pages already enabled:", j.get("html_url")); return
        st, j = api("https://api.github.com/repos/%s/%s/pages" % (cfg["github_owner"], cfg["repo"]), tok, "Authorization", "POST",
                    {"source": {"branch": cfg.get("branch", "main"), "path": "/"}, "build_type": "legacy"})
        print("[github] enable Pages ->", st, j.get("html_url") or j.get("message"))
    else:
        pid = "%s%%2F%s" % (cfg["gitlab_owner"], cfg["repo"])
        st, j = api("https://gitlab.com/api/v4/projects/" + pid, tok, "PRIVATE-TOKEN", "PUT", {"pages_access_level": "enabled", "visibility": "public"})
        print("[gitlab] pages public ->", st, j.get("message", "") if st != 200 else "")

# ---------------- permanent per-series archive ----------------
SERIES_STATE = os.path.join(STATE, "series")
EP_FIELDS = ("episode", "air_time_utc", "title", "anidb", "tvdb", "tmdb", "btn", "db", "episode_info", "is_rerun")

def _iso_utc(v):
    """unix seconds / ms / iso string -> iso utc 'YYYY-MM-DDTHH:MM:SSZ' or None"""
    try:
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().replace(".", "", 1).isdigit()):
            x = float(v)
            if x > 1e11: x /= 1000.0
            return datetime.datetime.fromtimestamp(x, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if isinstance(v, str) and v.strip():
            t = datetime.datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
            if t.tzinfo is None: t = t.replace(tzinfo=datetime.timezone.utc)
            return t.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        pass
    return None

def parse_airing_schedule(si):
    """Tolerant: list of {episode|ep|number, airingAt|airing_at|air_time_utc|airingAt_utc|timestamp} (or [ep, time] pairs),
    or dict {episode: time}. Returns {episode:int: iso_utc}."""
    out = {}
    try:
        sch = None
        if isinstance(si, dict):
            for k in ("airing_schedule", "airingSchedule", "schedule", "episodes_schedule"):
                if k in si: sch = si[k]; break
        if isinstance(sch, dict):
            if isinstance(sch.get("nodes"), list): sch = sch["nodes"]
            elif isinstance(sch.get("episodes"), list): sch = sch["episodes"]
            else: sch = [{"episode": k, "air_time_utc": v} for k, v in sch.items()]
        if not isinstance(sch, list): return out
        for it in sch:
            try:
                if isinstance(it, (list, tuple)) and len(it) >= 2: ep, t = it[0], it[1]
                elif isinstance(it, dict):
                    ep = _pick(it, "episode", "ep", "number", "episode_number")
                    t = _pick(it, "airingAt", "airing_at", "air_time_utc", "airingAt_utc", "airing_at_utc", "timestamp", "time")
                else: continue
                ep = int(str(ep).strip().lstrip("EePp"))
                iso = _iso_utc(t) if not isinstance(t, dict) else _iso_utc(_pick(t, "utc", "air_time_utc"))
                if ep >= 0 and iso: out[ep] = iso
            except Exception:
                continue
    except Exception:
        return {}
    return out

def _ep_sort_key(e):
    try: return (0, int(e.get("episode")))
    except Exception: return (1, 0)

def update_series_archive(tree, data, ser_i, blocked=frozenset(), rr=frozenset()):
    """Upsert into state/series/{anilist_id}.json (never deletes episodes), then publish tree/data/series/*.json.
    Returns list of changed relative paths in tree."""
    os.makedirs(SERIES_STATE, exist_ok=True)
    arch = {}
    def get(aid):
        aid = str(aid)
        if aid not in arch:
            arch[aid] = load(os.path.join(SERIES_STATE, aid + ".json"), None) or {"anilist_id": int(aid) if aid.isdigit() else aid, "series_info": {}, "meta": {}, "episodes": {}}
        return arch[aid]
    def up_ep(aid, ep, fields):
        if _ekey(aid, ep) in rr or (fields or {}).get("is_rerun") is True: return
        a = get(aid); eps = a.setdefault("episodes", {})
        k = str(ep); cur = eps.get(k, {})
        m = dict(cur); m.update({kk: vv for kk, vv in fields.items() if vv not in (None, "", [], {})})
        m["episode"] = cur.get("episode", ep)
        if m != cur: eps[k] = m
    # 1) every published day file (history) + current normalized source
    src_eps = []
    ddir = os.path.join(tree, "data", "days")
    if os.path.isdir(ddir):
        for fn in sorted(os.listdir(ddir)):
            if fn.endswith(".json"): src_eps += (load(os.path.join(ddir, fn), {}) or {}).get("episodes", [])
    src_eps += data.get("episodes", [])
    for e in src_eps:
        aid = e.get("anilist_id")
        if aid is None or e.get("episode") is None: continue
        a = get(aid); meta = a.setdefault("meta", {})
        for k in ("title", "title_en", "title_ar", "episode_total"):
            if e.get(k) not in (None, ""): meta[k] = e[k]
        if isinstance(e.get("series_info"), dict) and e["series_info"]: a["series_info"] = e["series_info"]
        up_ep(aid, e["episode"], {k: e.get(k) for k in EP_FIELDS if k != "episode"})
    # 2) enrich.json series (series_info incl. airing_schedule) and episode_info
    for aid, si in (ser_i or {}).items():
        a = get(aid)
        if isinstance(si, dict) and si: a["series_info"] = si
    try:
        _, ep_i = load_enrich()
        for k, v in ep_i.items():
            if ":" in k:
                aid, _, ep = k.partition(":")
                try: up_ep(aid, int(ep), {"episode_info": v})
                except Exception: pass
    except Exception:
        pass
    _slots = upstream_slots()
    # 3) past episodes from series_info.airing_schedule
    for aid in list(arch) + [str(x) for x in (ser_i or {})]:
        a = get(aid)
        for ep, iso in parse_airing_schedule(a.get("series_info")).items():
            sl = _slot(iso)
            claimed = _slots.get((str(aid), sl)) if sl else None
            if claimed and str(ep) not in claimed: continue          # slot belongs to a different episode number upstream
            up_slot = None
            for (a2, s2), eps2 in _slots.items():
                if a2 == str(aid) and str(ep) in eps2: up_slot = s2
            if up_slot and sl and up_slot != sl: continue              # upstream puts this episode number at another slot
            if str(ep) not in a.get("episodes", {}) or not a["episodes"][str(ep)].get("air_time_utc"):
                up_ep(aid, ep, {"air_time_utc": iso})
    # purge reruns already stored in the archive (explicit request: do not store reruns)
    for aid, a in arch.items():
        eps = a.get("episodes") or {}
        for k in [k for k, e in eps.items() if _ekey(aid, k) in rr or e.get("is_rerun") is True]:
            del eps[k]
    # retire stale duplicate rows (same series + same air slot, different episode number) in the archive
    _slots = upstream_slots()
    for aid, a in arch.items():
        dd = dedupe_archive_episodes(aid, a.setdefault("episodes", {}), _slots)
        if dd: print("[dedupe] archive %s retired episodes: %s" % (aid, dd))
    # write durable records
    for aid, a in arch.items():
        p = os.path.join(SERIES_STATE, aid + ".json")
        if load(p, None) != a: cj(p, a)
    # catalog records (season catalog shows without episodes) live only in state/series; load those not reached above,
    # otherwise their page is never written
    if os.path.isdir(SERIES_STATE):
        for fn in sorted(os.listdir(SERIES_STATE)):
            aid = fn[:-5]
            if not fn.endswith(".json") or aid in arch: continue
            a = load(os.path.join(SERIES_STATE, fn), None)
            if isinstance(a, dict) and a.get("catalog"): arch[aid] = a
    # publish
    out_dir = os.path.join(tree, "data", "series"); os.makedirs(out_dir, exist_ok=True)
    changed = []; index = []
    _delayed = delayed_series()
    now = datetime.datetime.now(datetime.timezone.utc)
    for aid in sorted(arch, key=lambda x: (0, int(x)) if x.isdigit() else (1, 0)):
        if str(aid) in blocked: continue
        a = arch[aid]; si = a.get("series_info") or {}; meta = a.get("meta") or {}
        eps = sorted(a.get("episodes", {}).values(), key=_ep_sort_key)
        pub_eps = []
        for e in eps:
            pub_eps.append({k: e.get(k) for k in EP_FIELDS if e.get(k) not in (None, "", [], {}) or k in ("episode",)})
        if a.get("catalog") and not (si.get("title") or si.get("title_en") or si.get("title_romaji")):
            ct = meta.get("title") or (catalog().get(str(aid)) or {}).get("title")
            if ct: si = dict(si, title=ct)
        pub = {"series_info": si, "episodes": pub_eps}
        p = os.path.join(out_dir, aid + ".json")
        if not pub_eps and not a.get("catalog"):
            if os.path.exists(p): os.remove(p); changed.append("data/series/%s.json" % aid)
            continue   # series left with no (non-rerun) episodes: not published
        if load(p, None) != pub: cj(p, pub); changed.append("data/series/%s.json" % aid)
        aired = []; nxt = []
        for e in eps:
            t = e.get("air_time_utc")
            try: dt = datetime.datetime.fromisoformat(t.replace("Z", "+00:00")) if t else None
            except Exception: dt = None
            if dt is None: continue
            (aired if dt <= now else nxt).append((dt, e.get("episode")))
        la = max(aired, key=lambda x: x[0])[1] if aired else None
        ne = min(nxt, key=lambda x: x[0]) if nxt else None
        entry = {
            "anilist_id": a.get("anilist_id"),
            "title": meta.get("title") or si.get("title_romaji") or si.get("title"),
            "title_en": meta.get("title_en") or si.get("title_en"),
            "title_ar": si.get("title_ar") or meta.get("title_ar"),
            "cover_url": si.get("cover_url"),
            "episode_total": si.get("episode_total") or meta.get("episode_total"),
            "latest_aired_episode": la,
            "next_episode": ne[1] if ne else None,
            "next_air_time_utc": ne[0].strftime("%Y-%m-%dT%H:%M:%SZ") if ne else None,
            "status": si.get("status"),
        }
        if str(aid) in _delayed:
            lo = _delayed[str(aid)].get("last_official_episode")
            if lo is not None: entry["latest_aired_episode"] = lo
            entry["next_episode"] = None; entry["next_air_time_utc"] = None
            entry["next_status"] = "delayed"
        index.append(entry)
    p = os.path.join(out_dir, "index.json")
    if load(p, None) != index: cj(p, index); changed.append("data/series/index.json")
    return changed

# ---------------- change detection (skip build/git when nothing changed) ----------------
HASH_STATE = os.path.join(STATE, "input_hashes.json")
INPUTS = {"episodes": SRC, "matches": MATCHES, "links": LINKS, "enrich": ENRICH, "catalog": os.path.join(os.path.dirname(BASE), "state", "season_catalog.json")}

def _sha_file(p):
    try:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for c in iter(lambda: f.read(1 << 20), b""): h.update(c)
        return h.hexdigest()
    except Exception:
        return "missing"

def _site_sha():
    h = hashlib.sha256()
    if os.path.exists(os.path.join(SITE, ".hold")): return "hold"
    for root, dirs, fns in os.walk(SITE):
        rel_root = os.path.relpath(root, SITE)
        if rel_root == ".": dirs[:] = [d for d in dirs if d != "data"]
        for fn in sorted(fns):
            if fn == ".hold": continue
            rel = os.path.normpath(os.path.join(rel_root, fn))
            h.update(rel.encode()); h.update(_sha_file(os.path.join(root, fn)).encode())
    return h.hexdigest()

def current_signature():
    sig = {k: _sha_file(v) for k, v in INPUTS.items()}
    sig["site"] = _site_sha()
    sig["config"] = _sha_file(CFG)
    sig["linkfix"] = _sha_file(os.path.join(os.path.dirname(BASE), "linkfix.py"))
    sig["riyadh_day"] = datetime.datetime.now(RIYADH).strftime("%Y-%m-%d")   # daily rebuild (today/yesterday, aired/next status)
    sig["aired"] = aired_count()
    return sig

def aired_count():
    """number of known episode air times already passed (tracker + series archive); changes when an episode airs -> rebuild"""
    now = datetime.datetime.now(datetime.timezone.utc); n = 0; seen = set()
    def cnt(ep, t, key):
        nonlocal n
        if key in seen or not t: return
        seen.add(key)
        try:
            if datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00")) <= now: n += 1
        except Exception: pass
    src = load(SRC, {}) or {}
    for e in src.get("episodes", []) if isinstance(src, dict) else []:
        cnt(e.get("episode"), e.get("air_time_utc"), (str(e.get("anilist_id")), str(e.get("episode"))))
    sd = os.path.join(STATE, "series")
    if os.path.isdir(sd):
        for fn in os.listdir(sd):
            a = load(os.path.join(sd, fn), {}) or {}
            for k, e in (a.get("episodes") or {}).items():
                cnt(k, e.get("air_time_utc"), (fn[:-5], str(k)))
    return n

# ---------------- adult (hentai) exclusion: publish output only; state/ keeps everything ----------------
def _genres_have_hentai(g):
    if isinstance(g, str): g = [g]
    return isinstance(g, list) and any(str(x).strip().lower() == "hentai" for x in g)

def adult_ids(cfg):
    ids = set(str(x) for x in (cfg.get("blocked_anilist_ids") or []))
    try:
        ser, _ = load_enrich()
        for aid, si in ser.items():
            if isinstance(si, dict) and (si.get("is_adult") is True or _genres_have_hentai(si.get("genres"))): ids.add(str(aid))
    except Exception: pass
    sd = os.path.join(STATE, "series")
    if os.path.isdir(sd):
        for fn in os.listdir(sd):
            a = load(os.path.join(sd, fn), {}) or {}
            si = a.get("series_info") or {}
            if isinstance(si, dict) and (si.get("is_adult") is True or _genres_have_hentai(si.get("genres"))): ids.add(fn[:-5])
    src = load(SRC, {}) or {}
    for e in (src.get("episodes", []) if isinstance(src, dict) else []):
        if e.get("is_adult") is True or _genres_have_hentai(e.get("genres")): ids.add(str(e.get("anilist_id")))
    return ids

def filter_published(tree, blocked):
    """Remove blocked series from tree/ published files (days, days index, series). Returns changed/deleted relative paths."""
    changed = []; removed_eps = 0
    if not blocked: return changed, removed_eps
    ddir = os.path.join(tree, "data", "days"); nowiso = datetime.datetime.now(RIYADH).isoformat(timespec="seconds")
    touched = False
    for fn in sorted(os.listdir(ddir)) if os.path.isdir(ddir) else []:
        if not fn.endswith(".json"): continue
        p = os.path.join(ddir, fn); j = load(p, {}) or {}
        eps = j.get("episodes", [])
        keep = [e for e in eps if str(e.get("anilist_id")) not in blocked]
        if len(keep) != len(eps):
            removed_eps += len(eps) - len(keep); j["episodes"] = keep; j["u"] = nowiso
            cj(p, j); changed.append("data/days/" + fn); touched = True
    # rebuild days index counts
    idx_p = os.path.join(tree, "data", "index.json"); idx = load(idx_p, {}) or {}
    days = []
    for fn in sorted(os.listdir(ddir)) if os.path.isdir(ddir) else []:
        if fn.endswith(".json"):
            j = load(os.path.join(ddir, fn), {}) or {}
            if j.get("episodes"): days.append({"d": fn[:-5], "n": len(j["episodes"]), "u": j.get("u")})
    days.sort(key=lambda x: x["d"], reverse=True)
    if days != idx.get("days"):
        idx["days"] = days; idx["updated"] = nowiso; cj(idx_p, idx); changed.append("data/index.json")
    sdir = os.path.join(tree, "data", "series")
    if os.path.isdir(sdir):
        for fn in os.listdir(sdir):
            if fn.endswith(".json") and fn != "index.json" and fn[:-5] in blocked:
                os.remove(os.path.join(sdir, fn)); changed.append("data/series/" + fn)
        ip = os.path.join(sdir, "index.json"); il = load(ip, None)
        if isinstance(il, list):
            keep = [x for x in il if str(x.get("anilist_id")) not in blocked]
            if len(keep) != len(il): cj(ip, keep); changed.append("data/series/index.json")
    return changed, removed_eps

DEFAULT_ATTRIBUTION = [
    {"name": "AniList", "url": "https://anilist.co"},
    {"name": "AniDB", "url": "https://anidb.net", "license": "CC BY-NC-SA 4.0"},
    {"name": "TMDB", "url": "https://www.themoviedb.org", "note": "This product uses the TMDB API but is not endorsed or certified by TMDB."},
    {"name": "TheTVDB", "url": "https://thetvdb.com"},
    {"name": "animap", "url": "https://github.com/cplieger/animap", "license": "ODbL"},
    {"name": "Anime-ID-Mapping-Dump", "url": "https://github.com/eiryui/Anime-ID-Mapping-Dump", "license": "ODbL"},
]

def apply_attribution(tree, cfg):
    """Ensure data/index.json carries `attribution` (from config.json, else defaults). Returns changed relative paths."""
    p = os.path.join(tree, "data", "index.json"); idx = load(p, None)
    if not isinstance(idx, dict): return []
    att = cfg.get("attribution")
    if not isinstance(att, list) or not att: att = DEFAULT_ATTRIBUTION
    if idx.get("attribution") == att: return []
    idx["attribution"] = att
    cj(p, idx); return ["data/index.json"]

# ---------------- reruns / marathons (is_rerun == true) are never published and never stored ----------------
EXCL_EP = os.path.join(STATE, "excluded_episodes.json")

def _ekey(aid, ep, title=None):
    if aid not in (None, ""): return "al%s:%s" % (aid, ep)
    return "t%s:%s" % (title or "", ep)

def rerun_keys(cfg):
    """Set of excluded episode keys. Sources: reviewer flag is_rerun==true in tracker, config blocked_episodes, remembered state file.
    Remembered so that later backfill (airing_schedule) cannot re-add them."""
    keys = set()
    for b in cfg.get("blocked_episodes") or []:
        try: keys.add(_ekey(b.get("anilist_id"), b.get("episode"), b.get("title")))
        except Exception: pass
    src = load(SRC, {}) or {}
    for e in (src.get("episodes", []) if isinstance(src, dict) else []):
        if e.get("is_rerun") is True and e.get("episode") is not None:
            keys.add(_ekey(e.get("anilist_id"), e.get("episode"), e.get("title")))
    # release_status: skip records whose release_status exists and is not "released"
    for e in (src.get("episodes", []) if isinstance(src, dict) else []):
        rs = e.get("release_status")
        if rs is not None and str(rs).strip().lower() != "released" and e.get("episode") is not None:
            keys.add(_ekey(e.get("anilist_id"), e.get("episode"), e.get("title")))
    old = load(EXCL_EP, []) or []
    keys |= set(old if isinstance(old, list) else [])
    # auto un-exclude: a remembered key whose CURRENT tracker record says is_rerun == false and release_status released/absent
    manual = set()
    for b in cfg.get("blocked_episodes") or []:
        try: manual.add(_ekey(b.get("anilist_id"), b.get("episode"), b.get("title")))
        except Exception: pass
    for e in (src.get("episodes", []) if isinstance(src, dict) else []):
        k = _ekey(e.get("anilist_id"), e.get("episode"), e.get("title"))
        rs = e.get("release_status")
        ok_release = rs is None or str(rs).strip().lower() == "released"
        if k in keys and k not in manual and e.get("is_rerun") is False and ok_release:
            keys.discard(k); print("[excl] auto un-excluded", k)
    if sorted(keys) != sorted(old if isinstance(old, list) else []):
        os.makedirs(STATE, exist_ok=True)
        with open(EXCL_EP, "w", encoding="utf-8") as f: json.dump(sorted(keys), f, ensure_ascii=False)
    return keys

def _is_rerun_ep(e, keys, aid=None):
    if e.get("is_rerun") is True: return True
    a = e.get("anilist_id", aid)
    return _ekey(a, e.get("episode"), e.get("title")) in keys

def purge_rerun_days(tree, rr):
    """Remove rerun episodes already present in published day files; fix index counts. Returns (changed, removed_count)."""
    changed = []; removed = 0
    ddir = os.path.join(tree, "data", "days")
    if not os.path.isdir(ddir): return changed, 0
    nowiso = datetime.datetime.now(RIYADH).isoformat(timespec="seconds")
    for fn in sorted(os.listdir(ddir)):
        if not fn.endswith(".json"): continue
        p = os.path.join(ddir, fn); j = load(p, {}) or {}
        eps = j.get("episodes", [])
        keep = [e for e in eps if not _is_rerun_ep(e, rr)]
        if len(keep) != len(eps):
            removed += len(eps) - len(keep); j["episodes"] = keep; j["u"] = nowiso
            cj(p, j); changed.append("data/days/" + fn)
    if changed:
        idx_p = os.path.join(tree, "data", "index.json"); idx = load(idx_p, {}) or {}
        days = []
        for fn in sorted(os.listdir(ddir)):
            if fn.endswith(".json"):
                j = load(os.path.join(ddir, fn), {}) or {}
                if j.get("episodes"): days.append({"d": fn[:-5], "n": len(j["episodes"]), "u": j.get("u")})
        days.sort(key=lambda x: x["d"], reverse=True)
        if days != idx.get("days"):
            idx["days"] = days; idx["updated"] = nowiso; cj(idx_p, idx); changed.append("data/index.json")
    return changed, removed

# ---------------- retire stale duplicate rows (same series + same air slot, different episode number) ----------------
def _slot(t):
    try: return datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00")).astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M")
    except Exception: return None

def upstream_slots():
    """{(anilist_id, slot): set(episode)} from tracker episodes.json (non-rerun entries only)."""
    m = {}
    src = load(SRC, {}) or {}
    for e in (src.get("episodes", []) if isinstance(src, dict) else []):
        aid = e.get("anilist_id"); sl = _slot(e.get("air_time_utc"))
        if aid is None or sl is None or e.get("episode") is None or e.get("is_rerun") is True: continue
        m.setdefault((str(aid), sl), set()).add(str(e["episode"]))
    return m


def _batch_neighbour(e, up, slots):
    src = load(SRC, {}) or {}
    notes = {}
    for r in (src.get("episodes", []) if isinstance(src, dict) else []):
        notes[(str(r.get("anilist_id")), str(r.get("episode")))] = str(r.get("notes") or "")
    try: epn = int(e.get("episode"))
    except Exception: return False
    aid = str(e.get("anilist_id"))
    for u in up:
        try: un = int(u)
        except Exception: return False
        note = notes.get((aid, str(u)), "")
        if abs(un - epn) > 3 or "official platform list" not in note or " episode " not in note or "latest =" in note:
            return False
    return True

def dedupe_days(tree, slots):
    """In published day files: drop rows whose (series, air slot) is claimed upstream by a different episode number."""
    changed = []; removed = []
    ddir = os.path.join(tree, "data", "days")
    if not os.path.isdir(ddir): return changed
    nowiso = datetime.datetime.now(RIYADH).isoformat(timespec="seconds")
    for fn in sorted(os.listdir(ddir)):
        if not fn.endswith(".json"): continue
        p = os.path.join(ddir, fn); j = load(p, {}) or {}
        eps = j.get("episodes", []); keep = []
        for e in eps:
            up = slots.get((str(e.get("anilist_id")), _slot(e.get("air_time_utc"))))
            if up and str(e.get("episode")) not in up and e.get("anilist_id") is not None:
                # a backfilled gap episode can share its publish time with a neighbouring episode released together
                # (e.g. Diyi Xulie 2 eps 1 and 2). That neighbour is not a stale duplicate, so keep it.
                if _batch_neighbour(e, up, slots):
                    keep.append(e); continue
                removed.append((e.get("anilist_id"), e.get("episode"))); continue
            keep.append(e)
        if len(keep) != len(eps):
            j["episodes"] = keep; j["u"] = nowiso; cj(p, j); changed.append("data/days/" + fn)
    if changed:
        idx_p = os.path.join(tree, "data", "index.json"); idx = load(idx_p, {}) or {}
        days = []
        for fn in sorted(os.listdir(ddir)):
            if fn.endswith(".json"):
                j = load(os.path.join(ddir, fn), {}) or {}
                if j.get("episodes"): days.append({"d": fn[:-5], "n": len(j["episodes"]), "u": j.get("u")})
        days.sort(key=lambda x: x["d"], reverse=True)
        if days != idx.get("days"):
            idx["days"] = days; idx["updated"] = nowiso; cj(idx_p, idx); changed.append("data/index.json")
    if removed: print("[dedupe] retired stale day rows:", removed)
    return changed

def dedupe_archive_episodes(aid, eps, slots):
    """eps: dict episode->row of one series in the archive. Drop rows that share an air slot with an upstream-claimed
    different episode number, and schedule-only rows for episode numbers that upstream places at another slot."""
    # upstream episode-number -> slot for this series
    up_ep_slot = {}
    for (a, sl), eps_ in slots.items():
        if a == str(aid):
            for ep in eps_: up_ep_slot[ep] = sl
    drop = []
    for k, e in eps.items():
        sl = _slot(e.get("air_time_utc"))
        up = slots.get((str(aid), sl)) if sl else None
        if up and str(k) not in up:
            if _batch_neighbour({"anilist_id": aid, "episode": k}, up, slots):
                continue
            drop.append(k); continue
        if str(k) in up_ep_slot and sl and up_ep_slot[str(k)] != sl:
            drop.append(k)   # same episode number, but upstream says it aired at a different slot
    for k in drop: del eps[k]
    return drop

def delayed_series():
    """Series whose LATEST tracker record (by air time) has release_status not_released_* .
    Returns {anilist_id: {"last_official_episode": x|None}}"""
    out = {}; latest = {}
    src = load(SRC, {}) or {}
    for e in (src.get("episodes", []) if isinstance(src, dict) else []):
        aid = e.get("anilist_id")
        if aid is None: continue
        t = str(e.get("air_time_utc") or "")
        if str(aid) not in latest or t >= latest[str(aid)][0]:
            latest[str(aid)] = (t, e)
    for aid, (_, e) in latest.items():
        rs = str(e.get("release_status") or "").lower()
        if rs.startswith("not_released"):
            out[aid] = {"last_official_episode": e.get("last_official_episode")}
    return out

def fill_day_seasons(tree):
    """Fill missing / 'غير محدد' season labels in already published day files (past days are never re-merged otherwise)."""
    ddir = os.path.join(tree, "data", "days"); changed = []; filled = 0
    if not os.path.isdir(ddir): return changed
    ser_i = load_enrich()[0]
    for fn in sorted(os.listdir(ddir)):
        if not fn.endswith(".json"): continue
        p = os.path.join(ddir, fn); j = load(p, {}) or {}; mod = False
        for e in j.get("episodes", []):
            cur = e.get("season")
            if cur and str(cur).strip() != "غير محدد": continue
            v = _season_pick(None, None, str(e.get("anilist_id") or ""))
            if not v:
                si = e.get("series_info") or {}
                v = enrich_season("", {}) or None
                se, y = si.get("season"), si.get("year")
                if se in _SEASON_AR and y: v = "%s %s" % (_SEASON_AR[se], y)
            if not v: v = season_from_air(e.get("air_time_utc"))
            if v:
                e["season"] = v; mod = True; filled += 1
            elif cur == "غير محدد":
                e.pop("season", None); mod = True
        if mod:
            j["u"] = datetime.datetime.now(RIYADH).isoformat(timespec="seconds"); cj(p, j); changed.append("data/days/" + fn)
    if filled or changed: print("[season] filled %d episode season labels in %d day files" % (filled, len(changed)))
    return changed

def add_catalog_series(blocked=frozenset()):
    """Season catalog shows that have no archived episode yet (new-season shows before their first listed episode, and shows
    without an AniList airing schedule) get a series archive record, so their page exists before/when they start.
    Only shows whose AniList season is the current or next season, or that are RELEASING, are added."""
    cat = catalog()
    if not cat: return 0
    os.makedirs(SERIES_STATE, exist_ok=True)
    now = datetime.datetime.now(RIYADH)
    order = ["WINTER", "SPRING", "SUMMER", "FALL"]
    cs = order[(now.month - 1) // 3]; cy = now.year
    ni = (order.index(cs) + 1) % 4; ns, ny = order[ni], cy + (1 if ni == 0 else 0)
    added = 0
    for aid, c in cat.items():
        if c.get("adult") or str(aid) in blocked: continue
        in_season = (c.get("season"), c.get("season_year")) in ((cs, cy), (ns, ny))
        if not (in_season or c.get("status") == "RELEASING"): continue
        p = os.path.join(SERIES_STATE, aid + ".json")
        a = load(p, None)
        if a is None:
            a = {"anilist_id": int(aid) if aid.isdigit() else aid, "series_info": {}, "meta": {}, "episodes": {}}
            added += 1
        before = json.dumps(a, sort_keys=True, ensure_ascii=False)
        a["catalog"] = True
        meta = a.setdefault("meta", {})
        for k, v in (("title", c.get("title")), ("title_en", c.get("title_en")), ("episode_total", c.get("episodes"))):
            if v not in (None, "") and not meta.get(k): meta[k] = v
        si = a.get("series_info") if isinstance(a.get("series_info"), dict) else {}
        base = {"title": c.get("title"), "title_en": c.get("title_en"), "title_native": c.get("title_native"),
                "title_ar": c.get("synonym_ar"), "cover_url": c.get("cover_url"), "format": c.get("format"),
                "status": c.get("status"), "season": c.get("season"), "year": c.get("season_year"),
                "episode_total": c.get("episodes"), "start_date": c.get("start_date"), "is_adult": bool(c.get("adult"))}
        if not c.get("has_schedule"): base["schedule_status"] = "no_anilist_schedule"
        merged = dict(si)
        for k, v in base.items():
            if v not in (None, "") and merged.get(k) in (None, "", [], {}): merged[k] = v
        if c.get("has_schedule"): merged.pop("schedule_status", None)
        a["series_info"] = merged
        if json.dumps(a, sort_keys=True, ensure_ascii=False) != before: cj(p, a)
    if added: print("[catalog] new series archive records: %d" % added)
    return added


# ---------------- self-correction of published rows (runs every publish, no manual data edits) ----------------
REMOVED_ROWS = {}   # (anilist_id, episode) -> air_time_utc removed from day files in this run

def _pipeline_root():
    return os.path.dirname(BASE)

def known_offsets():
    """{anilist_id: offset} platform cumulative number - season episode, from donghua maps and tracker notes."""
    offs = {}
    root = _pipeline_root()
    for p in (os.path.join(root, "tracker", "donghua_map.json"), os.path.join(root, "state", "donghua_map_auto.json")):
        d = load(p, {}) or {}
        for k, v in d.items() if isinstance(d, dict) else []:
            if not str(k).isdigit() or not isinstance(v, dict): continue
            try: o = int(v.get("episode_offset") or v.get("episode_offset_auto") or 0)
            except Exception: o = 0
            if o > 0: offs.setdefault(int(k), o)
    src = load(SRC, {}) or {}
    for e in (src.get("episodes", []) if isinstance(src, dict) else []):
        if not isinstance(e.get("anilist_id"), int): continue
        m = re.search(r"\(offset (\d+)\)", str(e.get("notes") or ""))
        if m: offs.setdefault(e["anilist_id"], int(m.group(1)))
        for note in ((e.get("cross_check") or {}).get("notes") or []):
            mm = re.search(r"الحلقة (\d+) = الترقيم التراكمي (\d+)", str(note)) or re.search(r"ترقيم تراكمي: (\d+) = الحلقة (\d+)", str(note))
            if mm:
                a_, b_ = int(mm.group(1)), int(mm.group(2))
                se_, cu_ = (a_, b_) if b_ > a_ else (b_, a_)
                if cu_ - se_ > 0: offs.setdefault(e["anilist_id"], cu_ - se_)
    return {k: v for k, v in offs.items() if v > 0}

def _all_day_rows(tree):
    ddir = os.path.join(tree, "data", "days"); out = []
    if not os.path.isdir(ddir): return out
    for fn in sorted(os.listdir(ddir)):
        if fn.endswith(".json"):
            for e in (load(os.path.join(ddir, fn), {}) or {}).get("episodes", []): out.append((fn[:-5], e))
    return out

def _rewrite_days(tree, drop_ids):
    """drop_ids: {episode id: reason}. Removes those rows from day files and fixes index.json."""
    changed = []
    if not drop_ids: return changed
    ddir = os.path.join(tree, "data", "days")
    nowiso = datetime.datetime.now(RIYADH).isoformat(timespec="seconds")
    for fn in sorted(os.listdir(ddir)):
        if not fn.endswith(".json"): continue
        p = os.path.join(ddir, fn); j = load(p, {}) or {}
        eps = j.get("episodes", [])
        keep = []
        for e in eps:
            if e.get("id") in drop_ids:
                REMOVED_ROWS[(e.get("anilist_id"), e.get("episode"))] = e.get("air_time_utc")
            else: keep.append(e)
        if len(keep) != len(eps):
            j["episodes"] = keep; j["u"] = nowiso; cj(p, j); changed.append("data/days/" + fn)
    if changed:
        idx_p = os.path.join(tree, "data", "index.json"); idx = load(idx_p, {}) or {}
        days = []
        for fn in sorted(os.listdir(ddir)):
            if fn.endswith(".json"):
                j = load(os.path.join(ddir, fn), {}) or {}
                if j.get("episodes"): days.append({"d": fn[:-5], "n": len(j["episodes"]), "u": j.get("u")})
        days.sort(key=lambda x: x["d"], reverse=True)
        if days != idx.get("days"):
            idx["days"] = days; idx["updated"] = nowiso; cj(idx_p, idx); changed.append("data/index.json")
    return changed

def _utc(t):
    try: return datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    except Exception: return None

def self_correct_days(tree):
    """Remove published rows the pipeline can now prove wrong:
    a) cumulative platform numbers that duplicate the season-numbered episode (offset known);
    b) an old episode listed as newly released by a platform-list glitch (number lower than an earlier episode);
    c) a released platform episode numbered above the platform's current latest (e.g. a preview counted as released);
    d) future rows the current tracker no longer schedules, when the tracker's schedule for that series is present."""
    src = load(SRC, {}) or {}
    teps = src.get("episodes", []) if isinstance(src, dict) else []
    if len(teps) < 50: return []          # tracker output missing/broken: do not correct anything
    nowu = datetime.datetime.now(datetime.timezone.utc)
    offs = known_offsets()
    rows = _all_day_rows(tree)
    by_series = {}
    for d, e in rows:
        if isinstance(e.get("anilist_id"), int) and isinstance(e.get("episode"), int):
            by_series.setdefault(e["anilist_id"], []).append(e)
    tkeys = {(e.get("anilist_id"), e.get("episode")) for e in teps}
    tseries = {e.get("anilist_id") for e in teps}
    tfuture = {}
    for e in teps:
        t = _utc(e.get("air_time_utc"))
        if t and t > nowu: tfuture.setdefault(e.get("anilist_id"), 0); tfuture[e["anilist_id"]] += 1
    n_future = sum(tfuture.values())
    dst = load(os.path.join(_pipeline_root(), "state", "donghua_state.json"), {}) or {}
    drop = {}
    for aid, eps in by_series.items():
        nums = {e["episode"] for e in eps}
        off = offs.get(aid)
        # a) candidate offsets: the known one, plus differences seen between two numbers at the same air time
        cand = {off} if off else set()
        byslot0 = {}
        for e in eps: byslot0.setdefault(e.get("air_time_utc"), []).append(e["episode"])
        for group in byslot0.values():
            if len(group) > 1 and max(group) - min(group) >= 20: cand.add(max(group) - min(group))
        for e in eps:
            for o in sorted(cand):
                if e["episode"] > o and e["episode"] - o in nums and e["episode"] - o < e["episode"] - 19:
                    drop[e["id"]] = "cumulative duplicate of season episode %d" % (e["episode"] - o)
                    break
        # a2) same air slot, one number far above the other = cumulative duplicate (offset unknown or changed)
        byslot = {}
        for e in eps: byslot.setdefault(e.get("air_time_utc"), []).append(e)
        for sl, group in byslot.items():
            lo = min(x["episode"] for x in group)
            for e in group:
                if e["episode"] - lo >= 20 and e["id"] not in drop:
                    drop[e["id"]] = "cumulative duplicate of episode %d at the same time" % lo
        # b) only strictly later than the earlier higher-numbered episode (episodes released together share a time)
        if not off:
            mx = None; mx_t = None
            for e in sorted(eps, key=lambda x: str(x.get("air_time_utc"))):
                if e["id"] in drop: continue
                if mx is not None and e["episode"] < mx and str(e.get("air_time_utc")) > str(mx_t) and (aid, e["episode"]) not in tkeys:
                    drop[e["id"]] = "old episode listed after episode %d" % mx
                    continue
                if mx is None or e["episode"] > mx: mx = e["episode"]; mx_t = e.get("air_time_utc")
        # c)
        st = dst.get(str(aid)) or {}
        pe = st.get("platform_episode")
        if isinstance(pe, int):
            for e in eps:
                t = _utc(e.get("air_time_utc"))
                if e["id"] in drop or not t or t > nowu: continue
                if e["episode"] > pe and (aid, e["episode"]) not in tkeys and (not off or e["episode"] > pe):
                    drop[e["id"]] = "episode above the platform latest %d" % pe
    # d)
    if n_future >= 50:
        for d, e in rows:
            aid, ep = e.get("anilist_id"), e.get("episode")
            t = _utc(e.get("air_time_utc"))
            if e.get("id") in drop or not t or t <= nowu or (aid, ep) in tkeys: continue
            if tfuture.get(aid):
                drop[e["id"]] = "future episode no longer scheduled"
            elif aid not in tseries:
                st = dst.get(str(aid)) or {}
                sa = _utc(st.get("air_utc"))
                if sa and sa < nowu - datetime.timedelta(days=int((load(os.path.join(_pipeline_root(), "config.json"), {}) or {}).get("keep_days_back", 7))):
                    drop[e["id"]] = "future episode of a series whose platform latest aired earlier"
    if drop:
        for k, v in sorted(drop.items()): print("[self-correct] remove %s: %s" % (k, v))
    return _rewrite_days(tree, drop)

def sync_archive_removals(tree, removed, moved):
    """Series archive never deletes on its own; follow rows the publisher removed or moved.
    Also drop archive rows that lost their air time and are no longer in any day file (leftovers of removed rows),
    and future archive rows of a stale series that are no longer published on any day."""
    changed = []
    if not os.path.isdir(SERIES_STATE): return changed
    src = load(SRC, {}) or {}
    teps = src.get("episodes", []) if isinstance(src, dict) else []
    tmap = {(e.get("anilist_id"), e.get("episode")): e.get("air_time_utc") for e in teps}
    tseries = {e.get("anilist_id") for e in teps}
    day_keys = set(); day_series_future = set()
    nowu = datetime.datetime.now(datetime.timezone.utc)
    for d, e in _all_day_rows(tree):
        day_keys.add((e.get("anilist_id"), e.get("episode")))
    dst = load(os.path.join(_pipeline_root(), "state", "donghua_state.json"), {}) or {}
    keep_days = int((load(os.path.join(_pipeline_root(), "config.json"), {}) or {}).get("keep_days_back", 7))
    n_future = sum(1 for e in teps if (_utc(e.get("air_time_utc")) or nowu) > nowu)
    aids = set()
    for fn in os.listdir(SERIES_STATE):
        if fn.endswith(".json") and fn[:-5].isdigit(): aids.add(int(fn[:-5]))
    for aid in sorted(aids):
        p = os.path.join(SERIES_STATE, "%s.json" % aid)
        a = load(p, None)
        if not isinstance(a, dict): continue
        eps = a.get("episodes") or {}
        ch = False
        for (ra, rep), rair in list(removed.items()):
            if ra == aid and str(rep) in eps and eps[str(rep)].get("air_time_utc") in (rair, None):
                del eps[str(rep)]; ch = True
        for i in moved:
            if i.startswith("al%s-e" % aid):
                ep = i.split("-e", 1)[1]
                if ep.isdigit() and (aid, int(ep)) in tmap and str(int(ep)) in eps:
                    eps[str(int(ep))]["air_time_utc"] = tmap[(aid, int(ep))]; ch = True
        st = dst.get(str(aid)) or {}
        sa = _utc(st.get("air_utc"))
        stale_series = n_future >= 50 and aid not in tseries and sa is not None and sa < nowu - datetime.timedelta(days=keep_days)
        sched = None
        try:
            si = (load_enrich()[0] or {}).get(str(aid)) or {}
            if si.get("airing_schedule"):
                sched = {int(x["episode"]) for x in si["airing_schedule"] if isinstance(x, dict) and str(x.get("episode", "")).isdigit()}
        except Exception:
            sched = None
        for k in list(eps):
            e = eps[k]
            try: epn = int(k)
            except Exception: continue
            if (aid, epn) in day_keys: continue
            t = _utc(e.get("air_time_utc"))
            if not e.get("air_time_utc"):
                del eps[k]; ch = True; continue
            if stale_series and t and t > nowu and (aid, epn) not in tmap:
                del eps[k]; ch = True
            # projected future row that is on no day file, not in the tracker, and not in the series' current schedule
            if sched and n_future >= 50 and t and t > nowu and epn not in sched and (aid, epn) not in tmap:
                del eps[k]; ch = True
        if ch:
            cj(p, a)
            out = os.path.join(tree, "data", "series", "%s.json" % aid)
            pub = load(out, None)
            if isinstance(pub, dict):
                pub["episodes"] = [x for x in pub.get("episodes", []) if str(x.get("episode")) in eps]
                for x in pub["episodes"]:
                    k = str(x.get("episode"))
                    if eps.get(k, {}).get("air_time_utc") and x.get("air_time_utc") != eps[k]["air_time_utc"]:
                        x["air_time_utc"] = eps[k]["air_time_utc"]
                cj(out, pub); changed.append("data/series/%s.json" % aid)
    if changed: print("[self-correct] series archive updated:", changed)
    return changed

def main():
    dry = "--dry-run" in sys.argv; build_only = "--build-only" in sys.argv
    force = "--force" in sys.argv
    sig = current_signature(); prev = load(HASH_STATE, {})
    if not force and not build_only and not dry and prev.get("sig") == sig and prev.get("ok"):
        print("no-change: inputs/site unchanged; skipped build and git")
        return 0
    data = normalize()
    cfg = load(CFG, {"github_owner": "Abu3safeer", "gitlab_owner": "", "repo": "rusumi", "branch": "main"})
    tree = TREE; os.makedirs(tree, exist_ok=True)
    blocked = adult_ids(cfg)
    pub_data = dict(data)
    rr = rerun_keys(cfg)
    pub_data["episodes"] = [e for e in data["episodes"] if str(e.get("anilist_id")) not in blocked and not _is_rerun_ep(e, rr)]
    try:
        import covers; covers.run()      # local webp cover thumbnails -> site/c (cheap: downloads only missing ones)
    except Exception as ex: print("[covers] skipped:", str(ex)[:150])
    files = sync_site(tree) + merge_days(tree, pub_data)
    try:
        sch = self_correct_days(tree); files += [f for f in sch if f not in files]
    except Exception as ex: print("[self-correct] skipped:", str(ex)[:200])
    try:
        dch = dedupe_days(tree, upstream_slots()); files += [f for f in dch if f not in files]
    except Exception as ex: print("[dedupe] skipped:", str(ex)[:200])
    try:
        rch, rrem = purge_rerun_days(tree, rr)
        files += [f for f in rch if f not in files]
        print("[rerun] excluded episode keys: %d | removed from published day files: %d" % (len(rr), rrem))
    except Exception as ex: print("[rerun] purge skipped:", str(ex)[:200])          # published day files never receive adult episodes
    try: files += fill_day_seasons(tree)
    except Exception as ex: print("[season] fill skipped:", str(ex)[:200])
    try: add_catalog_series(blocked)
    except Exception as ex: print("[catalog] skipped:", str(ex)[:200])
    try: files += update_series_archive(tree, data, load_enrich()[0], blocked, rr)   # archive (state/) keeps everything except reruns; tree skips blocked
    except Exception as ex: print("[series] skipped:", str(ex)[:200])
    try:
        files += sync_archive_removals(tree, REMOVED_ROWS, MOVED_IDS)   # after the archive update, which would re-add schedule rows
    except Exception as ex: print("[self-correct] archive sync skipped:", str(ex)[:200])
    try:
        fch, rem = filter_published(tree, blocked)
        files += fch
        if blocked: print("[adult] excluded ids: %s | episodes removed from day files: %d" % (sorted(blocked), rem))
    except Exception as ex: print("[adult] filter skipped:", str(ex)[:200])
    try:
        for f in LF.sanitize_tree(tree, datetime.datetime.now(RIYADH).isoformat(timespec="seconds")):
            if f not in files: files.append(f)
    except Exception as ex:
        import traceback; traceback.print_exc(); print("[linkfix] tree pass skipped:", str(ex)[:200])
    try:
        for f in apply_attribution(tree, cfg):
            if f not in files: files.append(f)
    except Exception as ex: print("[attribution] skipped:", str(ex)[:150])
    print("episodes in source: %d | changed files: %d %s" % (len(data["episodes"]), len(files), files[:6]))
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "changed.txt"), "w") as f: f.write("\n".join(files))
    if build_only or dry: return 0
    gh, gl = tokens(); rc = 0
    # GitLab is only a mirror of what GitHub produced: pushed separately by pipeline/gitlab_mirror.py, throttled
    # (at most once per gitlab_mirror.min_interval_hours, only when the site content changed).
    kinds = ("github",) if PIPE_CFG.get("gitlab_mirror", {}).get("enabled", False) else ("github", "gitlab")
    for kind, tok in ((k, gh if k == "github" else gl) for k in kinds):
        if not tok: print("[%s] SKIPPED: no token (see README)" % kind); rc = rc or 3; continue
        if kind == "gitlab":
            owner = cfg.get("gitlab_owner") or ""
            if "<" in owner or not owner:
                try:
                    req = urllib.request.Request("https://gitlab.com/api/v4/user", headers={"PRIVATE-TOKEN": tok})
                    cfg["gitlab_owner"] = json.load(urllib.request.urlopen(req, timeout=30))["username"]
                    print("[gitlab] username:", cfg["gitlab_owner"])
                except Exception as e:
                    print("[gitlab] FAILED to read /api/v4/user: %s" % str(e).replace(tok, "***")[:200]); rc = 4; continue
        if kind == "github":
            st, _ = api("https://api.github.com/repos/%s/%s" % (cfg["github_owner"], cfg["repo"]), tok)
            if st == 404:
                print("[github] FAILED: repository %s/%s does not exist. The token cannot create repositories "
                      "(needs Administration / Repository creation: write) -> create it manually (public, empty) once." % (cfg["github_owner"], cfg["repo"])); rc = 4; continue
        try: push_remote(kind, tok, cfg, tree, files)
        except subprocess.CalledProcessError as e:
            print("[%s] FAILED: %s" % (kind, (e.stderr or "").replace(tok, "***").strip()[:300])); rc = 4
        except Exception as e:
            print("[%s] FAILED: %s" % (kind, str(e).replace(tok, "***")[:300])); rc = 4
    if not build_only and not dry:
        cj(HASH_STATE, {"sig": sig, "ok": rc == 0, "at": datetime.datetime.now(RIYADH).isoformat(timespec="seconds")})
    return rc

if __name__ == "__main__":
    sys.exit(main())

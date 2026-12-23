#!/usr/bin/env python3
"""Match newly released anime episodes (AniList/AniChart numbering) to AniDB, TVDB and TMDB.

Input : /workspace/anime-tracker/episodes.json   (schema 1, produced by the reviewer bot)
Output: /workspace/anime-matching/matches.json
Cache : /workspace/anime-matching/cache/         (HTTP pages + mapping lists, reused between runs)

Re-run incrementally:  python3 /workspace/anime-matching/match.py
  --full           re-match every entry (ignore previous matches.json)
  --retry-partial  also re-match entries that are not fully matched (default: on)
  --no-retry       only match keys that are new
"""
import datetime
import argparse, datetime as dt, gzip, hashlib, html, json, os, re, sys, time, unicodedata
import urllib.request, urllib.parse, urllib.error
import xml.etree.ElementTree as ET

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(BASE, "cache")
HTTPC = os.path.join(CACHE, "http")
SRC = "/workspace/anime-tracker/episodes.json"
OUT = os.path.join(BASE, "matches.json")
STATE = os.path.join(BASE, "state.json")
PREV_PUB = []  # full internal records (richer than matches.json)
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
RIYADH = dt.timezone(dt.timedelta(hours=3))
JST = dt.timezone(dt.timedelta(hours=9))
FRIBB_URL = "https://raw.githubusercontent.com/Fribb/anime-lists/master/anime-list-full.json"
ALM_URL = "https://raw.githubusercontent.com/Anime-Lists/anime-lists/master/anime-list-master.xml"
ANIDB_TITLES_URL = "https://anidb.net/api/anime-titles.dat.gz"  # AniDB allows max 1 download/day
H = 3600
_last_hit = {}
STATUS = {}          # url -> last HTTP code
BREAKER = {}         # host -> (consecutive 403s, until_ts)

def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- API keys (loaded at runtime; never written anywhere)
KEYS_FILE = "/workspace/anime-secrets/keys.env"
KEYS = {}
def load_keys():
    if os.path.exists(KEYS_FILE):
        for line in open(KEYS_FILE):
            line = line.strip()
            if line.startswith("export "): line = line[7:]
            if not line or line.startswith("#") or "=" not in line: continue
            k, v = line.split("=", 1)
            KEYS[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("TMDB_API_KEY", "TVDB_API_KEY"):
        if not KEYS.get(k) and os.environ.get(k):
            KEYS[k] = os.environ[k]

APIC = os.path.join(CACHE, "api")   # cached by label (no secrets in file names)
NET = {"calls": 0}
_TVDB_TOKEN = None

def api_get(label, url, headers=None, ttl=12 * H, method="GET", body=None, cache=True):
    """JSON API call via urllib (key never appears on a command line). label = cache name, must not contain secrets."""
    os.makedirs(APIC, exist_ok=True)
    path = os.path.join(APIC, hashlib.sha1(label.encode()).hexdigest() + ".json")
    if cache and os.path.exists(path) and time.time() - os.path.getmtime(path) < ttl:
        return json.load(open(path))
    hdr = {"User-Agent": "anime-matching/1.0", "Accept": "application/json"}
    hdr.update(headers or {})
    NET["calls"] += 1
    data = json.dumps(body).encode() if body is not None else None
    if data is not None: hdr["Content-Type"] = "application/json"
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=data, headers=hdr, method=method)
            with urllib.request.urlopen(req, timeout=60) as r:
                out = json.loads(r.read())
            if cache:
                json.dump(out, open(path, "w"))
            return out
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code == 429:
                time.sleep(int(e.headers.get("Retry-After", "5") or 5) + 1); continue
            if attempt == 2:
                log("API HTTP", e.code, label); return None
            time.sleep(2)
        except Exception as ex:
            if attempt == 2:
                log("API ERR", type(ex).__name__, label); return None
            time.sleep(2)

def tmdb_api(path, params=None, ttl=12 * H):
    if not KEYS.get("TMDB_API_KEY"): return None
    p = {"api_key": KEYS["TMDB_API_KEY"]}
    p.update(params or {})
    return api_get("tmdb:" + path + "?" + urllib.parse.urlencode(params or {}),
                   "https://api.themoviedb.org/3" + path + "?" + urllib.parse.urlencode(p), ttl=ttl)

def tvdb_token():
    global _TVDB_TOKEN
    if _TVDB_TOKEN is None and KEYS.get("TVDB_API_KEY"):
        d = api_get("tvdb:login", "https://api4.thetvdb.com/v4/login", method="POST",
                    body={"apikey": KEYS["TVDB_API_KEY"]}, cache=False)
        _TVDB_TOKEN = ((d or {}).get("data") or {}).get("token") or ""
    return _TVDB_TOKEN or None

def tvdb_api(path, ttl=12 * H):
    tok = tvdb_token()
    if not tok: return None
    d = api_get("tvdb:" + path, "https://api4.thetvdb.com/v4" + path, headers={"Authorization": "Bearer " + tok}, ttl=ttl)
    return (d or {}).get("data") if d is not None else None

# ---------------------------------------------------------------- HTTP with cache
def fetch(url, ttl, data=None, headers=None, min_gap=1.5, binary=False):
    os.makedirs(HTTPC, exist_ok=True)
    key = hashlib.sha1((url + (data.decode() if data else "")).encode()).hexdigest()
    path = os.path.join(HTTPC, key)
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < ttl:
        with open(path, "rb") as f:
            b = f.read()
        return b if binary else b.decode("utf-8", "replace")
    host = urllib.parse.urlparse(url).netloc
    n403, until = BREAKER.get(host, (0, 0))
    if time.time() < until:
        STATUS[url] = 403
        return None
    if "themoviedb" in host:
        min_gap = max(min_gap, 5)
    gap = time.time() - _last_hit.get(host, 0)
    if gap < min_gap:
        time.sleep(min_gap - gap)
    hdr = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.8"}
    hdr.update(headers or {})
    import subprocess
    cmd = ["curl", "-sSL", "--compressed", "--max-time", "90", "-w", "\n%{http_code}"]
    for k, v in hdr.items():
        cmd += ["-H", "%s: %s" % (k, v)]
    if data is not None:
        cmd += ["--data-binary", "@-"]
    cmd.append(url)
    b = None
    for attempt in range(3):
        p = subprocess.run(cmd, input=data, capture_output=True)
        _last_hit[host] = time.time()
        body, _, code = p.stdout.rpartition(b"\n")
        code = int(code or 0) if code.strip().isdigit() else 0
        STATUS[url] = code
        if code == 200:
            BREAKER[host] = (0, 0)
            b = body; break
        if code == 403:
            n403 += 1
            BREAKER[host] = (n403, time.time() + 900 if n403 >= 4 else 0)
            log("HTTP 403 (blocked)", url); return None
        if code == 429:
            time.sleep(30); continue
        if code == 404:
            return None
        if attempt == 2:
            log("HTTP", code, url); return None
        time.sleep(3)
    with open(path, "wb") as f:
        f.write(b)
    return b if binary else b.decode("utf-8", "replace")

def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s or ""))).strip()

def norm(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    return re.sub(r"[^\w]+", "", s)

def parse_date(s):
    s = clean(s).replace("  ", " ")
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None

# ---------------------------------------------------------------- mapping lists
def load_mappings():
    lf = os.path.join(MIRRORS, "Fribb-anime-lists", "anime-list-full.json")
    la = os.path.join(MIRRORS, "Anime-Lists-anime-lists", "anime-list-master.xml")
    if os.path.exists(lf) and os.path.exists(la):   # local mirrors: no network
        fribb_txt, alm_txt = open(lf, encoding="utf-8").read(), open(la, encoding="utf-8").read()
    else:
        fribb_txt, alm_txt = fetch(FRIBB_URL, 24 * H, min_gap=0), fetch(ALM_URL, 24 * H, min_gap=0)
    fr = fribb_txt
    fribb = {x["anilist_id"]: x for x in json.loads(fr) if x.get("anilist_id")}
    fribb_by_anidb = {x["anidb_id"]: x for x in json.loads(fr) if x.get("anidb_id")}
    root = ET.fromstring(alm_txt.encode())
    alm = {a.get("anidbid"): a for a in root}
    titles = {}
    tpath = os.path.join(CACHE, "anime-titles.dat.gz")
    if not os.path.exists(tpath):
        b = fetch(ANIDB_TITLES_URL, 36 * H, binary=True, min_gap=0)
        if b and b[:2] == b"\x1f\x8b":
            open(tpath, "wb").write(b)
    if os.path.exists(tpath):
        for line in gzip.open(tpath, "rt", encoding="utf-8"):
            if line.startswith("#"):
                continue
            p = line.rstrip("\n").split("|", 3)
            if len(p) == 4:
                titles.setdefault(int(p[0]), []).append((p[1], p[2], p[3]))
    return fribb, fribb_by_anidb, alm, titles

def anidb_name(titles, aid):
    t = titles.get(aid) or []
    main = next((x[2] for x in t if x[0] == "1"), None)
    en = next((x[2] for x in t if x[0] == "4" and x[1] == "en"), None)
    ja = next((x[2] for x in t if x[0] == "4" and x[1] == "ja"), None)
    return main, en, ja

def anidb_lookup_by_title(titles, cands):
    want = {norm(c) for c in cands if c}
    hits = {aid for aid, ts in titles.items() for (ty, lang, t) in ts if ty in ("1", "4") and norm(t) in want}
    return hits.pop() if len(hits) == 1 else None

def map_episode(a, ep, kind):
    """Translate AniDB episode (season 1) -> (season, episode, how) for kind tvdb|tmdb using anime-list-master."""
    if a is None:
        return None
    sattr = "tvdbseason" if kind == "tvdb" else "tmdbseason"
    for m in a.iter("mapping"):
        if m.get("anidbseason") != "1" or m.get(sattr) is None:
            continue
        txt = (m.text or "").strip()
        if txt:
            for pair in txt.strip(";").split(";"):
                if "-" in pair:
                    x, y = pair.split("-", 1)
                    if x.isdigit() and int(x) == ep:
                        y = [int(v) for v in y.split("+") if v.isdigit()]
                        if y and y[0] > 0:
                            return (int(m.get(sattr)), y[0], "mapping-list explicit")
        st, en = m.get("start"), m.get("end")
        if st and int(st) <= ep and (not en or ep <= int(en)):
            return (int(m.get(sattr)), ep + int(m.get("offset") or 0), "mapping-list range")
    dflt = a.get("defaulttvdbseason") if kind == "tvdb" else a.get("tmdbseason")
    off = a.get("episodeoffset") if kind == "tvdb" else a.get("tmdboffset")
    off = int(off) if off and off.lstrip("-").isdigit() else 0
    if dflt == "a":
        return ("a", ep + off, "absolute")
    if dflt and dflt.isdigit():
        return (int(dflt), ep + off, "default season + offset %d" % off if off else "default season")
    return None


# ---------------------------------------------------------------- AniDB episode ids from public mirrors (no anidb.net)
MIRRORS = "/workspace/anime-data-mirrors"
_LK = None
def mirror_lookup(anilist_id, episode, anidb_id=None):
    global _LK
    if _LK is None:
        try:
            sys.path.insert(0, MIRRORS)
            from anidb_eid_lookup import Lookup
            _LK = Lookup()
        except Exception as ex:
            log("mirror lookup unavailable:", type(ex).__name__)
            _LK = False
    if not _LK:
        return None
    try:
        return _LK.lookup(anilist_id, episode, anidb_id)
    except Exception:
        return None

MIRROR_STATUS_TEXT = {
    "episode_listed_but_no_eid": "AniDB episode is listed in the mirrors but has no eid yet",
    "episode_not_listed_in_anidb_yet": "episode not yet listed in the mirror's AniDB episode list",
    "anidb_anime_not_in_animap": "AniDB anime not in the animap mirror",
    "no_anidb_mapping": "no AniList->AniDB mapping in any mirror",
}

def apply_mirror_anidb(rec):
    """Fill AniDB eid (and aid if missing) from mirrors; set url/url_level. Returns True if something changed."""
    a = rec["anidb"]
    r = mirror_lookup(rec["anilist_id"], rec["episode"], a.get("series_id"))
    changed = False
    if r:
        if not a.get("series_id") and r.get("anidb_id"):
            a["series_id"] = r["anidb_id"]; a["id_source"] = "anime-data-mirrors"; changed = True
            a.setdefault("episode_number", r.get("anidb_episode_no") or rec["episode"])
            a.setdefault("match_confidence", "medium")
        if r.get("eid") and a.get("episode_id") != r["eid"]:
            a["episode_id"] = r["eid"]; a["eid_source"] = "anime-data-mirrors/" + (r.get("eid_source") or "")
            if r.get("anidb_episode_no"):
                a["episode_number"] = r["anidb_episode_no"]
            changed = True
        a["mirror_status"] = r.get("status")
    aid, eid = a.get("series_id"), a.get("episode_id")
    if eid:
        a["reason"] = None
    elif aid:
        a["reason"] = ("no registered AniDB API client; eid not in the public mirrors (%s), so url is the AniDB series page; "
                       "episode_no assumed equal to AniList" % MIRROR_STATUS_TEXT.get(a.get("mirror_status"), a.get("mirror_status")))
    else:
        a["reason"] = "no AniDB id in episodes.json, the community mappings or the public mirrors"
    return changed


TVDB_EP_INDEX = None
def tvdb_episode_index(tvdb_id, slug):
    """episode_id -> episode dict (official S/E, date) for a TVDB series, from series_cache."""
    global TVDB_EP_INDEX
    if TVDB_EP_INDEX is None:
        TVDB_EP_INDEX = {}
    if tvdb_id not in TVDB_EP_INDEX:
        lst = tvdb_list(("api", tvdb_id, slug), "official")
        TVDB_EP_INDEX[tvdb_id] = {x["id"]: x for x in lst}
    return TVDB_EP_INDEX[tvdb_id]

def apply_mirror_tvdb(rec):
    """If TVDB episode link is missing, use tvdbEpisodeId from the public mirrors (verified against the cached official list)."""
    t = rec["tvdb"]
    if t.get("episode_id"):
        return
    r = mirror_lookup(rec["anilist_id"], rec["episode"], rec["anidb"].get("series_id"))
    teid = (r or {}).get("tvdb_episode_id")
    if not teid:
        return
    tvdb_id = t.get("series_id")
    if not tvdb_id:
        return
    info = tvdb_series(tvdb_id) or {}
    x = tvdb_episode_index(tvdb_id, info.get("slug")).get(teid)
    if not x:
        return
    tl = _tvdb_api_episode_titles(teid)
    t.update({"season_number": x["season"], "episode_number": x["episode"], "episode_id": teid,
              "episode_title": tl.get("eng") or x["title"], "episode_title_original": tl.get("jpn") or x["title"],
              "episode_url": ("https://thetvdb.com/series/%s/episodes/%s" % (info["slug"], teid)) if info.get("slug") else "https://thetvdb.com/dereferrer/episode/%s" % teid,
              "air_date": iso(x["date"]), "match_confidence": "medium",
              "id_source": "tvdbEpisodeId from anime-data-mirrors"})
    t.pop("reason", None)
    rec["notes"].append("TVDB episode id taken from public mirrors (tvdbEpisodeId)")


# ---------------------------------------------------------------- cross-checks, overrides
OVERRIDES = os.path.join(BASE, "overrides.json")

def _placeholder(t):
    t = (t or "").strip()
    return (not t) or t.upper() == "TBA" or bool(re.fullmatch(r"(Episode|第?\d+話?)\s*\d*", t))

def _tn(t):
    return norm(t) if t and not _placeholder(t) else None

def cross_check(rec, notes):
    """Sanity checks that do not trust database air dates:
    - TVDB vs TMDB titles at the chosen numbers (same number, different title => flag)
    - mapped number missing from the DB while an air-date candidate exists => flag, don't guess."""
    t, d = rec["tvdb"], rec["tmdb"]
    if t.get("episode_id") and d.get("episode_url") and t.get("season_number") == d.get("season_number") \
            and t.get("episode_number") == d.get("episode_number"):
        a = {_tn(t.get("episode_title")), _tn(t.get("episode_title_original"))} - {None}
        b = {_tn(d.get("episode_title"))} - {None}
        if a and b and not (a & b):
            notes.append("TVDB and TMDB titles differ for the same S%sE%s ('%s' vs '%s'); check manually" % (
                t.get("season_number"), t.get("episode_number"), t.get("episode_title"), d.get("episode_title")))
    # stale links: chosen episode aired long before this AniList entry started (wrong series / wrong numbering era)
    jst = dt.date.fromisoformat(rec["anilist"]["air_date_jst"])
    for name, x, urlk in (("TVDB", t, "episode_url"), ("TMDB", d, "episode_url")):
        ad = x.get("air_date")
        if x.get(urlk) and ad:
            gap = (jst - dt.date.fromisoformat(ad)).days
            if gap > 365:
                notes.append("%s link removed: chosen episode is dated %s, more than a year before this release (%s)" % (name, ad, jst))
                x[urlk] = None
                if name == "TVDB":
                    x["episode_id"] = None
                x["match_confidence"] = "low"
                x["reason"] = "matched episode belongs to an older run/numbering (air date %s); no reliable episode link" % ad

def apply_overrides(rec):
    if not os.path.exists(OVERRIDES):
        return
    try:
        ovs = json.load(open(OVERRIDES))
    except Exception:
        return
    for ov in ovs.get("overrides", []):
        if ov.get("anilist_id") == rec["anilist_id"] and ov.get("episode") == rec["episode"]:
            for db in ("anidb", "tvdb", "tmdb"):
                if db in ov:
                    rec[db].update(ov[db])
            if ov.get("note"):
                rec["notes"] = [n for n in rec["notes"] if not n.startswith("manual override")]
                rec["notes"].insert(0, "manual override: " + ov["note"])
            # recompute numbering + status
            ep = rec["episode"]
            nums = {"anilist": "E%s" % ep}
            if rec["anidb"].get("series_id"):
                nums["anidb"] = "E%s" % rec["anidb"].get("episode_number", ep)
            for k in ("tvdb", "tmdb"):
                x = rec[k]
                if x.get("episode_number") is not None and (x.get("episode_id") if k == "tvdb" else x.get("episode_url")):
                    nums[k] = "S%sE%s" % (x.get("season_number"), x["episode_number"])
            rec["numbering"] = nums
            rec["notes"] = [n for n in rec["notes"] if not n.startswith("numbering differs")]
            diffs = ["%s %s" % (k.upper(), nums[k]) for k in ("tvdb", "tmdb")
                     if k in nums and (rec[k]["episode_number"] != ep or (rec[k].get("season_number") or 1) != 1)]
            if diffs:
                rec["notes"].insert(1 if rec["notes"] and rec["notes"][0].startswith("manual override") else 0,
                                    "numbering differs from AniList/AniDB E%s: %s" % (ep, ", ".join(diffs)))
            ok = {k: bool(rec[k].get("series_id")) and (k == "anidb" or rec[k].get("episode_url") is not None) for k in ("anidb", "tvdb", "tmdb")}
            rec["status"] = "full" if all(ok.values()) else "partial" if any(ok.values()) else "unmatched"
            rec["matched_in"] = [k for k, v in ok.items() if v]

# ---------------------------------------------------------------- per-series cache
SERIES_CACHE = os.path.join(BASE, "series_cache.json")
SC = {"series": {}}
def load_series_cache():
    global SC
    if os.path.exists(SERIES_CACHE):
        try:
            SC = json.load(open(SERIES_CACHE))
        except Exception:
            SC = {"series": {}}
    SC.setdefault("series", {})

def save_series_cache():
    SC["updated_at_riyadh"] = dt.datetime.now(RIYADH).isoformat(timespec="seconds")
    atomic_json(SERIES_CACHE, SC)

def update_series_cache(rec):
    s = SC["series"].setdefault(str(rec["anilist_id"]), {})
    s["series_romaji"] = rec["series"]["romaji"]
    a, t, d = rec["anidb"], rec["tvdb"], rec["tmdb"]
    if a.get("series_id"): s["anidb_aid"] = a["series_id"]
    if t.get("series_id"):
        s["tvdb_series_id"] = t["series_id"]
        u = t.get("episode_url") or ""
        mm = re.search(r"thetvdb\.com/series/([^/]+)/episodes/", u)
        if mm: s["tvdb_slug"] = mm.group(1)
    if d.get("series_id"): s["tmdb_tv_id"] = d["series_id"]
    ep = rec["episode"]
    for k, x, okk in (("tvdb", t, t.get("episode_id")), ("tmdb", d, d.get("episode_url"))):
        if okk and x.get("season_number") is not None and x.get("episode_number") is not None and isinstance(x.get("season_number"), int):
            s.setdefault("numbering", {})[k] = {"season": x["season_number"],
                                                "offset": x["episode_number"] - ep,
                                                "from_anilist_episode": ep,
                                                "mapping": x.get("mapping")}

# ---------------------------------------------------------------- AniList
def anilist(query, variables):
    body = json.dumps({"query": query, "variables": variables}).encode()
    t = fetch("https://graphql.anilist.co", 2 * H, data=body,
              headers={"Content-Type": "application/json", "Accept": "application/json"}, min_gap=2.2)
    return json.loads(t)["data"] if t else None

def anilist_info(ids, eps):
    media = {}
    cached = SC.setdefault("anilist_media", {})
    missing = [i for i in ids if str(i) not in cached]
    for i in ids:
        if str(i) in cached:
            media[i] = cached[str(i)]
    ids = missing
    q = """query($ids:[Int],$p:Int){Page(page:$p,perPage:50){pageInfo{hasNextPage}
      media(id_in:$ids){id title{romaji english native} synonyms format episodes status siteUrl
        relations{edges{relationType node{id title{romaji}}}}}}}"""
    for i in range(0, len(ids), 50):
        p = 1
        while True:
            d = anilist(q, {"ids": ids[i:i + 50], "p": p})
            if not d: break
            for m in d["Page"]["media"]:
                media[m["id"]] = m
                cached[str(m["id"])] = m
            if not d["Page"]["pageInfo"]["hasNextPage"]: break
            p += 1
    sched = {}
    sc_cache = SC.setdefault("anilist_schedule", {})
    for e in eps:
        k = "%s:%s" % (e["anilist_id"], e["episode"])
        if k in sc_cache:
            sched[(e["anilist_id"], e["episode"])] = sc_cache[k]
    eps_net = [e for e in eps if (e["anilist_id"], e["episode"]) not in sched]
    ids = sorted({e["anilist_id"] for e in eps_net if e.get("anilist_id") is not None})
    qs = """query($m:Int,$e:Int){AiringSchedule(mediaId:$m,episode:$e){id airingAt episode mediaId}}"""
    qb = """query($ids:[Int],$a:Int,$b:Int,$p:Int){Page(page:$p,perPage:50){pageInfo{hasNextPage}
      airingSchedules(mediaId_in:$ids,airingAt_greater:$a,airingAt_lesser:$b){id airingAt episode mediaId}}}"""
    ts = [int(dt.datetime.fromisoformat(e["air_time_utc"].replace("Z", "+00:00")).timestamp()) for e in eps]
    a, b = min(ts) - 3 * 86400, max(ts) + 3 * 86400
    for i in range(0, len(ids), 50):
        p = 1
        while True:
            d = anilist(qb, {"ids": ids[i:i + 50], "a": a, "b": b, "p": p})
            if not d: break
            for s in d["Page"]["airingSchedules"]:
                sched[(s["mediaId"], s["episode"])] = s
            if not d["Page"]["pageInfo"]["hasNextPage"]: break
            p += 1
    for e in eps_net:
        k = (e["anilist_id"], e["episode"])
        if k not in sched:
            d = anilist(qs, {"m": k[0], "e": k[1]})
            if d and d.get("AiringSchedule"):
                sched[k] = d["AiringSchedule"]
    for (mid, epn), v in sched.items():
        sc_cache["%s:%s" % (mid, epn)] = v
    return media, sched

# ---------------------------------------------------------------- TVDB (public pages; API needs key)
def tvdb_series_page(tvdb_id):
    t = fetch("https://thetvdb.com/dereferrer/series/%s" % tvdb_id, 7 * 24 * H)
    if not t: return None
    m = re.search(r'href="https://thetvdb\.com/series/([^"/]+)"', t) or re.search(r'/series/([a-z0-9-]+)/(?:seasons|allseasons|people|artwork)', t)
    slug = m.group(1) if m else None
    orig = re.search(r'id="series_title">\s*([^<]+)<', t)
    en = re.search(r'data-language="eng" data-title="([^"]*)"', t)
    return {"slug": slug, "name_original": clean(orig.group(1)) if orig else None,
            "name_en": clean(en.group(1)) if en else None}

def tvdb_list_page(slug, order):
    t = fetch("https://thetvdb.com/series/%s/allseasons/%s" % (slug, order), 12 * H)
    eps = []
    if not t: return eps
    for blk in t.split('<li class="list-group-item">')[1:]:
        lab = re.search(r'episode-label">\s*S(\d+)E(\d+)', blk)
        a = re.search(r'href="/series/[^"]+/episodes/(\d+)">\s*([\s\S]*?)</a>', blk)
        d = re.search(r'<ul class="list-inline text-muted">\s*<li>([^<]+)</li>', blk)
        if lab and a:
            eps.append({"season": int(lab.group(1)), "episode": int(lab.group(2)), "id": int(a.group(1)),
                        "title": clean(a.group(2)) or None, "date": parse_date(d.group(1)) if d else None})
    return eps

def tvdb_season_page(slug, sn):
    t = fetch("https://thetvdb.com/series/%s/seasons/official/%s" % (slug, sn), 12 * H)
    eps = []
    if not t: return eps
    for row in re.findall(r"<tr>([\s\S]*?)</tr>", t):
        lab = re.search(r"<td>\s*S(\d+)E(\d+)\s*</td>", row)
        a = re.search(r'href="/series/[^"]+/episodes/(\d+)">\s*([\s\S]*?)</a>', row)
        d = re.search(r"<td>\s*<div>([^<]+)</div>", row)
        if lab and a:
            eps.append({"season": int(lab.group(1)), "episode": int(lab.group(2)), "id": int(a.group(1)),
                        "title": clean(a.group(2)) or None, "date": parse_date(d.group(1)) if d else None})
    return eps

def tvdb_episode_titles(slug, eid):
    t = fetch("https://thetvdb.com/series/%s/episodes/%s" % (slug, eid), 3 * 24 * H)
    if not t: return {}
    return {l: clean(v) for l, v in re.findall(r'data-language="([a-z]+)" data-title="([^"]*)"', t)}

# ---------------------------------------------------------------- TMDB (public pages; API needs key)
def tmdb_seasons_page(tv):
    t = fetch("https://www.themoviedb.org/tv/%s/seasons?language=en-US" % tv, 12 * H)
    if not t: return None
    name = re.search(r"<title>(.*?) \(TV Series", t)
    seasons = []
    for blk in t.split('class="season_wrapper"')[1:]:
        s = re.search(r'/season/(\d+)\?language', blk)
        c = re.search(r'(\d+) Episodes?', blk)
        if s:
            seasons.append((int(s.group(1)), int(c.group(1)) if c else 0))
    return {"name": clean(name.group(1)) if name else None, "seasons": seasons}

def tmdb_season_page(tv, sn):
    t = fetch("https://www.themoviedb.org/tv/%s/season/%s?language=en-US" % (tv, sn), 12 * H)
    eps = []
    if not t: return eps
    for m in re.finditer(r'<h3><a class="no_click open" data-episode-id="([^"]+)" data-episode-number="(\d+)" data-season-number="(\d+)" href="([^"]+)"[^>]*>([\s\S]*?)</a></h3>', t):
        tail = t[m.end():m.end() + 1500]
        d = re.search(r'<span class="date">([^<]+)</span>', t[max(0, m.start() - 1500):m.start()] ) 
        eps.append({"season": int(m.group(3)), "episode": int(m.group(2)), "object_id": m.group(1),
                    "url": "https://www.themoviedb.org" + m.group(4).split("?")[0], "title": clean(m.group(5)) or None,
                    "date": None})
    # dates appear after the title inside each card
    cards = t.split('<div class="card" data-object-id=')[1:]
    for c in cards:
        n = re.search(r'data-episode-number="(\d+)" data-season-number="(\d+)"', c)
        d = re.search(r'<span class="date">([^<]+)</span>', c)
        if n and d:
            for e in eps:
                if e["episode"] == int(n.group(1)) and e["season"] == int(n.group(2)):
                    e["date"] = parse_date(d.group(1))
    return eps

def tmdb_search_page(query):
    t = fetch("https://www.themoviedb.org/search/tv?query=%s&language=en-US" % urllib.parse.quote(query), 7 * 24 * H)
    if not t: return []
    out = []
    for m in re.finditer(r'href="/tv/(\d+)[^"]*"[^>]*>\s*<h2[^>]*>(?:<span>)?([^<]+)', t):
        if int(m.group(1)) not in [x[0] for x in out]:
            out.append((int(m.group(1)), clean(m.group(2))))
    return out[:3]


def _cached_list(key, sub, max_age):
    c = SC.get("episode_lists", {}).get(key, {}).get(sub)
    if c and time.time() - c.get("fetched_at", 0) < max_age:
        out = []
        for e in c["episodes"]:
            e = dict(e)
            e["date"] = parse_date(e["date"]) if e.get("date") else None
            out.append(e)
        return out
    return None

def _tvdb_api_episodes(tvdb_id, order):
    c = _cached_list("tvdb:%s" % tvdb_id, order, 12 * H)
    if c is not None:
        return c
    out, page = [], 0
    while True:
        d = tvdb_api("/series/%s/episodes/%s?page=%d" % (tvdb_id, order, page))
        if not d: break
        for e in d.get("episodes") or []:
            num = e.get("absoluteNumber") if order == "absolute" and e.get("absoluteNumber") else e.get("number")
            out.append({"season": e.get("seasonNumber"), "episode": num, "id": e.get("id"), "title": e.get("name") or None,
                        "date": parse_date(e.get("aired") or ""), "official_season": e.get("seasonNumber"),
                        "official_number": e.get("number"), "name_translations": e.get("nameTranslations") or []})
        page += 1
        if page >= 10 or len(d.get("episodes") or []) < 500: break
    if out:
        lst = SC.setdefault("episode_lists", {}).setdefault("tvdb:%s" % tvdb_id, {})
        lst[order] = {"fetched_at": time.time(), "episodes": [
            {k: (iso(v) if k == "date" else v) for k, v in e.items() if k != "name_translations"} for e in out]}
    return out

def _tvdb_api_series(tvdb_id):
    d = tvdb_api("/series/%s/extended?short=true" % tvdb_id, ttl=3 * 24 * H)
    if not d: return None
    eng = tvdb_api("/series/%s/translations/eng" % tvdb_id, ttl=7 * 24 * H) or {}
    return {"slug": d.get("slug"), "name_original": d.get("name"), "name_en": eng.get("name")}

def _tvdb_api_episode_titles(eid):
    d = tvdb_api("/episodes/%s/extended" % eid, ttl=3 * 24 * H)
    if not d: return {}
    out = {}
    for lang in [l for l in (d.get("nameTranslations") or []) if l in ("eng", "jpn", "zho", "ara")]:
        t = tvdb_api("/episodes/%s/translations/%s" % (eid, lang), ttl=7 * 24 * H)
        if t and t.get("name"):
            out[lang] = t["name"]
    return out

def _tmdb_api_seasons(tv):
    d = tmdb_api("/tv/%s" % tv, {"language": "en-US"})
    if not d or not d.get("id"): return None
    return {"name": d.get("name"), "seasons": [(x["season_number"], x.get("episode_count") or 0) for x in d.get("seasons") or []]}

def _tmdb_api_season(tv, sn):
    c = _cached_list("tmdb:%s" % tv, str(sn), 12 * H)
    if c is not None:
        return c
    d = tmdb_api("/tv/%s/season/%s" % (tv, sn), {"language": "en-US"})
    if not d: return []
    res = [{"season": e.get("season_number", sn), "episode": e.get("episode_number"), "id": e.get("id"),
             "url": "https://www.themoviedb.org/tv/%s/season/%s/episode/%s" % (tv, e.get("season_number", sn), e.get("episode_number")),
             "title": e.get("name") or None, "date": parse_date(e.get("air_date") or "")} for e in d.get("episodes") or []]
    SC.setdefault("episode_lists", {}).setdefault("tmdb:%s" % tv, {})[str(sn)] = {"fetched_at": time.time(), "episodes": [
        {k: (iso(v) if k == "date" else v) for k, v in e.items()} for e in res]}
    return res

def _tmdb_api_search(query):
    d = tmdb_api("/search/tv", {"query": query, "language": "en-US"}, ttl=3 * 24 * H)
    if not d: return []
    return [(x["id"], x.get("name") or "", x.get("original_name") or "") for x in d.get("results") or []][:5]

def _tvdb_api_search(query):
    d = tvdb_api("/search?" + urllib.parse.urlencode({"query": query, "type": "series"}), ttl=3 * 24 * H)
    out = []
    for x in d or []:
        names = [x.get("name") or ""] + list(x.get("aliases") or []) + list((x.get("translations") or {}).values())
        if str(x.get("tvdb_id") or "").isdigit():
            out.append((int(x["tvdb_id"]), names))
    return out[:8]


def tvdb_series(tvdb_id):
    return _tvdb_api_series(tvdb_id) or tvdb_series_page(tvdb_id)

def tvdb_list(ref, order):
    if isinstance(ref, tuple) and ref[0] == "api":
        lst = _tvdb_api_episodes(ref[1], order)
        if lst or KEYS.get("TVDB_API_KEY"): return lst
        return tvdb_list_page(ref[2], order) if ref[2] else []
    return tvdb_list_page(ref, order)

def tmdb_seasons(tv):
    r = _tmdb_api_seasons(tv)
    return r if r or KEYS.get("TMDB_API_KEY") else tmdb_seasons_page(tv)

def tmdb_season(tv, sn):
    r = _tmdb_api_season(tv, sn)
    return r if r or KEYS.get("TMDB_API_KEY") else tmdb_season_page(tv, sn)

def tmdb_search(query):
    r = _tmdb_api_search(query)
    if r: return [(i, n) for i, n, o in r]
    return tmdb_search_page(query)

# ---------------------------------------------------------------- matching helpers
def pick(eps, season, epno, jst_date, allow_date_search=True):
    """Return (episode, how, date_ok).
    Priority: number + offset (mapped numbering). TVDB/TMDB air dates are often the delayed TV broadcast
    (streaming is ~1 week earlier), so they must NOT override the mapped number. Air date is only a
    tiebreaker when there is no mapped candidate at all."""
    def dok(e):
        return None if not (e and e["date"] and jst_date) else abs((e["date"] - jst_date).days) <= 1
    cand = next((e for e in eps if (season is None or e["season"] == season) and e["episode"] == epno), None)
    if cand and cand["date"] and jst_date and (jst_date - cand["date"]).days > 365:
        cand = None   # the mapped number lands on an episode from years ago (different numbering era) -> not usable
    if cand:
        return cand, ("mapped" if dok(cand) is not False else "mapped-date-conflict"), dok(cand)
    if allow_date_search and jst_date:
        dm = [e for e in eps if e["date"] and abs((e["date"] - jst_date).days) <= 1 and e["season"] != 0]
        if dm:
            dm.sort(key=lambda e: (abs((e["date"] - jst_date).days), abs(e["episode"] - epno)))
            return dm[0], "air-date", True
    return None, None, None

DATE_RULE_TVDB = {}

def pick_by_date(eps, season, riyadh_date, utc_date):
    """Series rule 'match_by: air_date': choose the episode whose air date equals the row's air date
    (Asia/Riyadh first, then UTC). Never falls back to an episode number."""
    for d in (riyadh_date, utc_date):
        if not d:
            continue
        c = [e for e in eps if e.get("date") == d and e.get("season") != 0 and (season is None or e.get("season") == season)]
        if len(c) == 1:
            return c[0], "air-date (series rule)", True
        if len(c) > 1:
            return None, None, None   # ambiguous: do not guess
    return None, None, None

def iso(d):
    return d.isoformat() if d else None

def match_one(e, ctx):
    fribb, fribb_anidb, alm, titles, media, sched = ctx
    aid_l, ep = e["anilist_id"], e["episode"]
    m = media.get(aid_l) or {}
    s = sched.get((aid_l, ep))
    air_api = dt.datetime.fromtimestamp(s["airingAt"], dt.timezone.utc) if s else None
    air_src = dt.datetime.fromisoformat(e["air_time_utc"].replace("Z", "+00:00"))
    air = air_api or air_src
    _sr0 = load_series_rules().get(aid_l)
    if _sr0 and _sr0.get("use_reviewer_episode_number"):
        # AniList numbering is not trusted for this series, so its schedule time for "episode N" is not either
        air = air_src
        s = None
    jst_date = air.astimezone(JST).date()
    if _sr0 and _sr0.get("match_by") == "air_date":
        jst_date = air_src.astimezone(RIYADH).date()   # row's air date in Asia/Riyadh
    notes = []
    tt = m.get("title") or {}
    rec = {
        "key": "%s:%s" % (aid_l, ep), "anilist_id": aid_l, "episode": ep,
        "series": {"romaji": tt.get("romaji") or e.get("title"), "english": tt.get("english") or e.get("title_en"),
                   "native": tt.get("native")},
        "anilist": {"url": "https://anilist.co/anime/%s" % aid_l, "format": m.get("format") or e.get("type"),
                    "episodes_total": m.get("episodes"), "air_time_utc": air.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "air_time_riyadh": air.astimezone(RIYADH).isoformat(), "air_date_jst": jst_date.isoformat(),
                    "airing_schedule_id": s["id"] if s else None,
                    "confirmed_by_airingSchedule": bool(s) and abs((air_api - air_src).total_seconds()) < 60,
                    "source_air_time_utc": e["air_time_utc"]},
        "mal_id": e.get("mal_id"),
    }
    if s and abs((air_api - air_src).total_seconds()) >= 60:
        notes.append("AniList airingSchedule time %s differs from episodes.json %s" % (rec["anilist"]["air_time_utc"], e["air_time_utc"]))
    if not s:
        notes.append("episode not found in AniList airingSchedule; using episodes.json time")

    # ---- AniDB
    aid = e.get("anidb_id")
    anidb_conf = "high"
    how_aid = "episodes.json"
    if not aid and fribb.get(aid_l, {}).get("anidb_id"):
        aid, how_aid = fribb[aid_l]["anidb_id"], "Fribb/anime-lists"
    if not aid:
        cands = [tt.get("romaji"), tt.get("english"), tt.get("native"), e.get("title"), e.get("title_en")] + (m.get("synonyms") or [])
        aid = anidb_lookup_by_title(titles, cands)
        if aid:
            how_aid, anidb_conf = "unique exact title match in AniDB titles dump", "medium"
    if aid:
        main, en, ja = anidb_name(titles, aid)
        rec["anidb"] = {"series_id": aid, "series_url": "https://anidb.net/anime/%s" % aid,
                        "series_name": main, "series_name_en": en, "series_name_ja": ja,
                        "season_number": 1, "episode_number": ep, "episode_title": None,
                        "episode_id": None, "episode_url": None,
                        "id_source": how_aid, "match_confidence": anidb_conf,
                        "reason": "AniDB needs a registered HTTP API client (not available yet), so eid and episode title are null and url is the AniDB series page; "
                                  "episode number assumed equal to AniList (AniDB numbers each entry/cour from 1, like AniList)."}
    else:
        rec["anidb"] = {"series_id": None, "reason": "no AniDB id in episodes.json, Fribb mapping, or unique exact title match in AniDB titles dump",
                        "match_confidence": None}
    a = alm.get(str(aid)) if aid else None

    # ---- TVDB
    fr = fribb.get(aid_l) or (fribb_anidb.get(aid) if aid else None) or {}
    tvdb_id = (a.get("tvdbid") if a is not None else None) or fr.get("tvdb_id")
    tvdb_id = int(tvdb_id) if tvdb_id and str(tvdb_id).isdigit() else None
    alt_tvdb = fr.get("tvdb_id")
    if tvdb_id and alt_tvdb and str(alt_tvdb).isdigit() and int(alt_tvdb) != tvdb_id and KEYS.get("TVDB_API_KEY"):
        # mapping sources disagree: prefer the id that exists on TVDB
        if tvdb_api("/series/%s/extended?short=true" % tvdb_id, ttl=7 * 24 * H) is None \
                and tvdb_api("/series/%s/extended?short=true" % int(alt_tvdb), ttl=7 * 24 * H) is not None:
            tvdb_id = int(alt_tvdb)
    tvdb_search_used = None
    title_cands = [x for x in dict.fromkeys([tt.get("romaji"), tt.get("english"), e.get("title"), e.get("title_en"), tt.get("native")] + (m.get("synonyms") or [])) if x]
    _sr = load_series_rules().get(aid_l)
    if _sr and (_sr.get("tvdb") or {}).get("series_id"):
        tvdb_id = int(_sr["tvdb"]["series_id"])
    if not tvdb_id:
        for q in title_cands:
            for tid, names in _tvdb_api_search(q):
                if {norm(n) for n in names} & {norm(c) for c in title_cands}:
                    lst = _tvdb_api_episodes(tid, "official")
                    h_, how_, dok_ = pick(lst, None, ep, jst_date, allow_date_search=True)
                    if h_ and (dok_ or h_["episode"] == ep or True):
                        tvdb_id, tvdb_search_used = tid, q
                        break
            if tvdb_id: break
    if tvdb_id:
        r = {"series_id": tvdb_id, "id_source": ("TVDB v4 search '%s' + title/air-date check" % tvdb_search_used) if tvdb_search_used else "Anime-Lists/Fribb mapping"}
        info = tvdb_series(tvdb_id) or {"slug": None}
        mp = map_episode(a, ep, "tvdb") if (a is not None and not tvdb_search_used) else None
        if mp is None and not tvdb_search_used and fr.get("season", {}).get("tvdb") is not None:
            mp = (fr["season"]["tvdb"], ep, "Fribb season (no offset info)")
        if info.get("slug"):
            r["series_url"] = "https://thetvdb.com/series/%s" % info["slug"]
        r.update({"series_name": info.get("name_en") or info.get("name_original"), "series_name_original": info.get("name_original")})
        ref = ("api", tvdb_id, info.get("slug"))
        order = "absolute" if mp and mp[0] == "a" else "official"
        want_s = None if order == "absolute" else (mp[0] if mp else None)
        want_e = mp[1] if mp else ep
        hit = how = dok = None
        sr = load_series_rules().get(aid_l)
        if sr and sr.get("tvdb"):
            mp = (sr["tvdb"]["season"], ep + sr["tvdb"].get("offset", 0), "series rule: reviewer's episode number")
            order, want_s, want_e = "official", mp[0], mp[1]
        date_rule = bool(sr and sr.get("match_by") == "air_date")
        lst_official = tvdb_list(ref, "official")
        if order == "absolute":
            lst_abs = tvdb_list(ref, "absolute")
            hit, how, dok = pick(lst_abs, None, want_e, jst_date)
            if hit is None:
                hit, how, dok = pick(lst_official, -1, -1, jst_date)
                if hit: how = "air-date (no TVDB absolute number yet)"
            elif True:
                r["absolute_number"] = hit["episode"]
                o = next((x for x in lst_official if x["id"] == hit["id"]), None)
                if o and o.get("official_number") is not None:
                    hit = dict(hit, season=o.get("official_season", o["season"]), episode=o.get("official_number", o["episode"]), date=o["date"] or hit["date"])
        else:
            hit, how, dok = pick(lst_official, want_s, want_e, jst_date)
        if date_rule:
            hit, how, dok = pick_by_date(lst_official, want_s, jst_date, air_src.astimezone(dt.timezone.utc).date())
            DATE_RULE_TVDB[(aid_l, ep)] = (hit["season"], hit["episode"]) if hit else None
        if hit:
            tl = _tvdb_api_episode_titles(hit["id"]) or (tvdb_episode_titles(info["slug"], hit["id"]) if info.get("slug") else {})
            eurl = ("https://thetvdb.com/series/%s/episodes/%s" % (info["slug"], hit["id"])) if info.get("slug") else ("https://thetvdb.com/dereferrer/episode/%s" % hit["id"])
            r.update({"season_number": hit["season"], "episode_number": hit["episode"],
                      "episode_title": tl.get("eng") or hit["title"], "episode_title_original": tl.get("jpn") or tl.get("zho") or hit["title"],
                      "episode_title_ar": tl.get("ara"), "episode_id": hit["id"], "episode_url": eurl,
                      "air_date": iso(hit["date"]), "air_date_matches": dok,
                      "mapping": (mp[2] if mp else "none") + ("; resolved by " + how if how else "")})
            conf = "high" if how == "mapped" and dok else "medium" if (how or "").startswith(("mapped", "air-date")) else "low"
            if tvdb_search_used and conf == "high": conf = "medium"
            if (how or "").startswith("air-date") and mp:
                notes.append("TVDB: mapping predicted %s but the episode airing %s is S%sE%s (used air date)" % (
                    ("abs %s" % mp[1]) if mp[0] == "a" else "S%sE%s" % mp[:2], jst_date, hit["season"], hit["episode"]))
            if how == "mapped-date-conflict":
                notes.append("TVDB: mapped episode has air date %s, AniList JST date %s" % (iso(hit["date"]), jst_date))
            if (r.get("episode_title") or "").strip().upper() == "TBA":
                r["episode_title"] = None
                notes.append("TVDB episode title is 'TBA' (not set yet)")
            elif not tl.get("eng") and r["episode_title"]:
                notes.append("TVDB has no English episode title; episode_title is TVDB's original-language title")
            r["match_confidence"] = conf
        else:
            r.update({"season_number": mp[0] if mp and mp[0] != "a" else None, "episode_number": mp[1] if mp and mp[0] != "a" else None,
                      "episode_title": None, "episode_id": None, "episode_url": None,
                      "mapping": mp[2] if mp else "none", "match_confidence": "low" if mp else None,
                      "reason": ("episode not (yet) listed in TVDB; season/episode shown are the predicted mapping" if mp else
                                 "episode not listed in TVDB (no episode with that number or air date)") + ("" if lst_official else "; TVDB episode list empty/unavailable")})
        rec["tvdb"] = r
    else:
        rec["tvdb"] = {"series_id": None, "match_confidence": None,
                       "reason": "no TVDB id in Anime-Lists/Fribb mappings, and TVDB v4 search found no series with a matching title that lists this episode"}

    # ---- TMDB
    tm = fr.get("themoviedb_id") or {}
    tmdb_tv = (a.get("tmdbtv") if a is not None else None) or (tm.get("tv") if isinstance(tm, dict) else None)
    tmdb_tv = int(tmdb_tv) if tmdb_tv and str(tmdb_tv).isdigit() else None
    how_tm = "Anime-Lists/Fribb mapping"
    found_by_search = False
    if _sr and (_sr.get("tmdb") or {}).get("tv_id"):
        tmdb_tv, how_tm = int(_sr["tmdb"]["tv_id"]), "series rule (overrides.json series_rules)"
    if not tmdb_tv and not (isinstance(tm, dict) and tm.get("movie")):
        for q in title_cands:
            for tid, tname, torig in _tmdb_api_search(q) or ([] if KEYS.get("TMDB_API_KEY") else [(i, n, "") for i, n in tmdb_search_page(q)]):
                ss = tmdb_seasons(tid)
                if not ss or not ss["seasons"]: continue
                allep = []
                for sn, c in ss["seasons"]:
                    if sn > 0: allep += tmdb_season(tid, sn)
                h_, how_, dok_ = pick(allep, None, ep, jst_date)
                titles_ok = {norm(tname), norm(torig)} & {norm(c) for c in title_cands} != set()
                # series identity: exact title match is enough (DB air dates are often the delayed TV broadcast)
                if h_ and (titles_ok or (dok_ and h_["episode"] == ep)):
                    tmdb_tv, how_tm, found_by_search = tid, "TMDB title search '%s' + title/air-date check" % q, True
                    break
            if tmdb_tv: break
    if tmdb_tv:
        r = {"series_id": tmdb_tv, "id_source": how_tm}
        ss = tmdb_seasons(tmdb_tv) or {"name": None, "seasons": []}
        r["series_name"] = ss["name"]
        mp = map_episode(a, ep, "tmdb") if (a is not None and not found_by_search) else None
        if mp is None and not found_by_search and fr.get("season", {}).get("tmdb") is not None:
            mp = (fr["season"]["tmdb"], ep, "Fribb season (no offset info)")
        regular = [sn for sn, c in ss["seasons"] if sn > 0]
        if mp and mp[0] == "a":
            n, left, target = mp[1], mp[1], None
            for sn, c in sorted((sn, c) for sn, c in ss["seasons"] if sn > 0):
                if left <= c: target = (sn, left); break
                left -= c
            mp = (target[0], target[1], "absolute -> cumulative TMDB season counts") if target else None
        if mp and isinstance(mp[0], int) and mp[0] > 1 and mp[0] not in regular and regular == [1] and tvdb_id:
            # TMDB keeps all seasons in one season while TVDB splits them: offset = TVDB episodes in seasons before mp[0]
            try:
                tv_eps = tvdb_list(("api", tvdb_id, None), "official")
            except Exception:
                tv_eps = []
            prior = [x for x in tv_eps if isinstance(x.get("season"), int) and 1 <= x["season"] < mp[0]]
            seasons_before = {x["season"] for x in prior}
            if prior and seasons_before == set(range(1, mp[0])):
                mp = (1, len(prior) + mp[1], "%s; TMDB has one combined season -> +%d (TVDB seasons 1-%d)" % (mp[2], len(prior), mp[0] - 1))
        sr = load_series_rules().get(aid_l)
        if sr and sr.get("tmdb"):
            mp = (sr["tmdb"]["season"], ep + sr["tmdb"].get("offset", 0), "series rule: reviewer's episode number")
        date_rule_tm = bool(sr and sr.get("match_by") == "air_date")
        seasons_to_scan = []
        if mp: seasons_to_scan.append(mp[0])
        if regular and regular[-1] not in seasons_to_scan: seasons_to_scan.append(regular[-1])
        for sn in sorted(regular, reverse=True):
            if sn not in seasons_to_scan and len(seasons_to_scan) < 4: seasons_to_scan.append(sn)
        hit = how = dok = None
        rank = lambda h: 0 if h is None else (2 if h[1] == "mapped" else 1 if h[1] == "mapped-date-conflict" else 0)
        for sn in seasons_to_scan:
            lst = tmdb_season(tmdb_tv, sn)
            h_, how_, dok_ = pick(lst, mp[0] if mp else None, mp[1] if mp else ep, jst_date)
            if h_ and (hit is None or rank((h_, how_)) > rank(hit)):
                hit = (h_, how_, dok_)
            if how_ == "mapped":
                break
        if hit:
            hit, how, dok = hit
        if date_rule_tm:
            tsn = sr["tmdb"].get("season") if sr.get("tmdb") else None
            allt = []
            for sn in ([tsn] if tsn else regular):
                allt += tmdb_season(tmdb_tv, sn)
            hit, how, dok = pick_by_date(allt, tsn, jst_date, air_src.astimezone(dt.timezone.utc).date())
            if hit is None and DATE_RULE_TVDB.get((aid_l, ep)):
                # TMDB often has no air dates for upcoming episodes: use the TVDB episode chosen by date (same season/episode)
                ts_, te_ = DATE_RULE_TVDB[(aid_l, ep)]
                c_ = next((x for x in allt if x["season"] == ts_ and x["episode"] == te_), None)
                if c_:
                    hit, how, dok = c_, "same-as-tvdb-by-date", None
        if hit:
            r.update({"season_number": hit["season"], "episode_number": hit["episode"], "episode_title": hit["title"],
                      "episode_id": hit.get("id"), "episode_url": hit["url"], "air_date": iso(hit["date"]), "air_date_matches": dok,
                      "mapping": (mp[2] if mp else "none") + "; resolved by " + how})
            if hit["title"] and re.fullmatch(r"Episode \d+", hit["title"]):
                notes.append("TMDB title is a placeholder ('%s')" % hit["title"])
            conf = "high" if how == "mapped" and dok else "medium" if how in ("mapped", "air-date") else "low"
            if found_by_search: conf = "medium" if dok else "low"
            if how == "air-date" and mp:
                notes.append("TMDB: mapping predicted S%sE%s but the episode airing %s is S%sE%s (used air date)" % (mp[0], mp[1], jst_date, hit["season"], hit["episode"]))
            if how == "mapped-date-conflict":
                notes.append("TMDB: mapped episode has air date %s, AniList JST date %s" % (iso(hit["date"]), jst_date))
            r["match_confidence"] = conf
        else:
            r.update({"season_number": mp[0] if mp else None, "episode_number": mp[1] if mp else None, "episode_title": None,
                      "episode_id": None, "episode_url": None, "mapping": mp[2] if mp else "none",
                      "match_confidence": "low" if mp else None,
                      "reason": "episode not (yet) listed on TMDB (no episode with the mapped number or the AniList air date)"})
        rec["tmdb"] = r
    elif isinstance(tm, dict) and tm.get("movie"):
        mid = tm["movie"][0]
        rec["tmdb"] = {"series_id": None, "movie_id": mid,
                       "match_confidence": "low", "reason": "mapping lists this entry as a TMDB movie (%s), so there is no TV episode page" % mid}
    else:
        rec["tmdb"] = {"series_id": None, "match_confidence": None,
                       "reason": "no TMDB id in mappings, and TMDB search found no TV series with a matching title that lists an episode airing on this date"}

    # ---- companion shorts without own ids: look in the parent series' Specials (season 0) by air date
    parents = [ed["node"]["id"] for ed in ((m.get("relations") or {}).get("edges") or []) if ed.get("relationType") == "PARENT"]
    if parents and not rec["tvdb"].get("episode_id") and not rec["tmdb"].get("episode_url"):
        for pid in parents:
            pa = fribb.get(pid) or {}
            p_tvdb = pa.get("tvdb_id")
            p_tmdb = (pa.get("themoviedb_id") or {}).get("tv") if isinstance(pa.get("themoviedb_id"), dict) else None
            if not rec["tvdb"].get("episode_id") and p_tvdb:
                sp = [x for x in tvdb_list(("api", int(p_tvdb), None), "official") if x["season"] == 0 and x["date"] and abs((x["date"] - jst_date).days) <= 1]
                if len(sp) == 1:
                    x = sp[0]
                    info = tvdb_series(int(p_tvdb)) or {}
                    tl = _tvdb_api_episode_titles(x["id"])
                    rec["tvdb"] = {"series_id": int(p_tvdb), "series_name": info.get("name_en") or info.get("name_original"),
                                   "season_number": 0, "episode_number": x["episode"], "episode_title": tl.get("eng") or x["title"],
                                   "episode_title_original": tl.get("jpn") or x["title"], "episode_id": x["id"],
                                   "episode_url": ("https://thetvdb.com/series/%s/episodes/%s" % (info["slug"], x["id"])) if info.get("slug") else "https://thetvdb.com/dereferrer/episode/%s" % x["id"],
                                   "air_date": iso(x["date"]), "air_date_matches": True, "match_confidence": "medium",
                                   "id_source": "parent series (AniList PARENT relation %s), Specials by air date" % pid}
                    notes.append("companion short: TVDB lists it under the parent series as Special S0E%s" % x["episode"])
            if not rec["tmdb"].get("episode_url") and p_tmdb:
                sp = [x for x in tmdb_season(int(p_tmdb), 0) if x["date"] and abs((x["date"] - jst_date).days) <= 1]
                if len(sp) == 1:
                    x = sp[0]
                    rec["tmdb"] = {"series_id": int(p_tmdb), "series_name": (tmdb_seasons(int(p_tmdb)) or {}).get("name"),
                                   "season_number": 0, "episode_number": x["episode"], "episode_title": x["title"], "episode_id": x.get("id"),
                                   "episode_url": x["url"], "air_date": iso(x["date"]), "air_date_matches": True, "match_confidence": "medium",
                                   "id_source": "parent series (AniList PARENT relation %s), Specials by air date" % pid}
                    notes.append("companion short: TMDB lists it under the parent series as Special S0E%s" % x["episode"])

    apply_mirror_anidb(rec)
    apply_mirror_tvdb(rec)
    # ---- numbering comparison
    nums = {"anilist": "E%s" % ep}
    if rec["anidb"].get("series_id"): nums["anidb"] = "E%s" % rec["anidb"].get("episode_number", ep)
    for k in ("tvdb", "tmdb"):
        if rec[k].get("episode_number") is not None:
            nums[k] = "S%sE%s" % (rec[k].get("season_number"), rec[k]["episode_number"])
    rec["numbering"] = nums
    diffs = []
    for k in ("tvdb", "tmdb"):
        if rec[k].get("episode_number") is not None and (rec[k]["episode_number"] != ep or (rec[k].get("season_number") or 1) != 1):
            diffs.append("%s %s" % (k.upper(), nums[k]))
    if diffs:
        notes.insert(0, "numbering differs from AniList/AniDB E%s: %s" % (ep, ", ".join(diffs)))
    if rec["tvdb"].get("absolute_number"):
        notes.append("TVDB absolute number %s" % rec["tvdb"]["absolute_number"])
    rec["notes"] = notes

    ok = {k: bool(rec[k].get("series_id")) and (k == "anidb" or rec[k].get("episode_url") is not None) for k in ("anidb", "tvdb", "tmdb")}
    rec["status"] = "full" if all(ok.values()) else "partial" if any(ok.values()) else "unmatched"
    rec["matched_in"] = [k for k, v in ok.items() if v]
    rec["matched_at_riyadh"] = dt.datetime.now(RIYADH).isoformat(timespec="seconds")
    cross_check(rec, rec["notes"])
    ok = {k: bool(rec[k].get("series_id")) and (k == "anidb" or rec[k].get("episode_url") is not None) for k in ("anidb", "tvdb", "tmdb")}
    rec["status"] = "full" if all(ok.values()) else "partial" if any(ok.values()) else "unmatched"
    apply_overrides(rec)
    return rec


def _http_download(url, dest, timeout=600):
    """Download url to dest (atomic). Public GitHub only, no login."""
    import subprocess
    tmp = dest + ".part"
    p = subprocess.run(["curl", "-fsSL", "--retry", "3", "--retry-delay", "5", "-A", "anime-matching-mirror-refresh",
                        "-o", tmp, url], capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise RuntimeError("curl failed (%s): %s" % (p.returncode, (p.stderr or "").strip()[-200:]))
    os.replace(tmp, dest)

def _gh_latest_release(repo):
    import subprocess
    p = subprocess.run(["curl", "-fsSL", "-H", "Accept: application/vnd.github+json",
                        "https://api.github.com/repos/%s/releases/latest" % repo], capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        raise RuntimeError("GitHub API failed for %s: %s" % (repo, (p.stderr or "").strip()[-200:]))
    return json.loads(p.stdout)

def _asset(rel, pattern):
    for a in rel.get("assets", []):
        if re.fullmatch(pattern, a["name"]):
            return a
    return None

def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def _mv(src, dst):
    import shutil
    shutil.move(src, dst)   # works across filesystems (/tmp -> /workspace)

def refresh_mirrors():
    """Weekly refresh of the public mirrors WITHOUT gh / login: GitHub releases API + browser_download_url via curl,
    raw.githubusercontent.com for repos without releases. Downloads go to a temp dir, are validated, then moved
    into place atomically. Then re-extracts eiryui_episode_ids.json and updates AniDB eids locally (no API keys)."""
    import tempfile, glob, lzma
    results = {}
    work = tempfile.mkdtemp(prefix=".mirror-refresh-", dir=MIRRORS)  # same filesystem as the mirrors

    # 1) cplieger/animap: animap.json (+ .sha256)
    try:
        rel = _gh_latest_release("cplieger/animap")
        a = _asset(rel, r"animap\.json")
        d = os.path.join(MIRRORS, "cplieger-animap")
        dst = os.path.join(d, "animap.json")
        tmp = os.path.join(work, "animap.json")
        _http_download(a["browser_download_url"], tmp)
        sha_a = _asset(rel, r"animap\.json\.sha256")
        if sha_a:
            st = os.path.join(work, "animap.json.sha256")
            _http_download(sha_a["browser_download_url"], st)
            want = open(st).read().split()[0].lower()
            if _sha256(tmp) != want:
                raise RuntimeError("sha256 mismatch for animap.json")
        json.load(open(tmp))  # valid JSON?
        changed = not os.path.exists(dst) or _sha256(dst) != _sha256(tmp)
        _mv(tmp, dst)
        for extra in (r"animap\.json\.sha256", r"animap\.json\.sigstore\.json"):
            ea = _asset(rel, extra)
            if ea:
                _http_download(ea["browser_download_url"], os.path.join(work, ea["name"]))
                _mv(os.path.join(work, ea["name"]), os.path.join(d, ea["name"]))
        results["animap"] = "ok %s (%s)" % (rel.get("tag_name"), "updated" if changed else "unchanged")
    except Exception as ex:
        results["animap"] = "FAILED: %s" % ex

    # 2) eiryui/Anime-ID-Mapping-Dump: .duckdb -> extract eiryui_episode_ids.json
    try:
        rel = _gh_latest_release("eiryui/Anime-ID-Mapping-Dump")
        tag = rel.get("tag_name")
        a = _asset(rel, r".*\.duckdb")
        d = os.path.join(MIRRORS, "eiryui-Anime-ID-Mapping-Dump")
        dst = os.path.join(d, a["name"])
        if os.path.exists(dst) and os.path.getsize(dst) == a.get("size"):
            db = dst
            dl = "already present"
        else:
            db = os.path.join(work, a["name"])
            _http_download(a["browser_download_url"], db)
            dl = "downloaded"
        sys.path.insert(0, os.path.join(BASE, "tools"))
        from extract_eiryui import extract
        out_tmp = os.path.join(work, "eiryui_episode_ids.json")
        na, nl = extract(db, out_tmp, tag)
        if na < 1000 or nl < 1000:
            raise RuntimeError("extraction looks incomplete (%d/%d)" % (na, nl))
        if db != dst:
            _mv(db, dst)
            for old in glob.glob(os.path.join(d, "*.duckdb")):
                if old != dst:
                    os.remove(old)
        man = _asset(rel, r"MANIFEST.*\.json")
        if man:
            _http_download(man["browser_download_url"], os.path.join(work, man["name"]))
            _mv(os.path.join(work, man["name"]), os.path.join(d, man["name"]))
        _mv(out_tmp, os.path.join(d, "eiryui_episode_ids.json"))
        results["eiryui"] = "ok %s (%s; extracted by_anidb=%d by_anilist=%d)" % (tag, dl, na, nl)
    except Exception as ex:
        results["eiryui"] = "FAILED: %s" % ex

    # 3) repos without releases: latest file on the default branch via raw.githubusercontent.com
    raw = [
        ("Anime-Lists/anime-lists", "master", "anime-list-master.xml", "Anime-Lists-anime-lists"),
        ("Fribb/anime-lists", "master", "anime-list-full.json", "Fribb-anime-lists"),
        ("Kometa-Team/Anime-IDs", "master", "anime_ids.json", "Kometa-Team-Anime-IDs"),
    ]
    for repo, br, fn, folder in raw:
        try:
            tmp = os.path.join(work, fn)
            _http_download("https://raw.githubusercontent.com/%s/%s/%s" % (repo, br, fn), tmp)
            if fn.endswith(".json"):
                json.load(open(tmp))
            else:
                ET.parse(tmp)
            dst = os.path.join(MIRRORS, folder, fn)
            changed = not os.path.exists(dst) or _sha256(dst) != _sha256(tmp)
            _mv(tmp, dst)
            results[repo] = "ok (%s)" % ("updated" if changed else "unchanged")
        except Exception as ex:
            results[repo] = "FAILED: %s" % ex

    # 4) anibridge (release asset) and Kanso (xz release assets)
    try:
        rel = _gh_latest_release("anibridge/anibridge-mappings")
        a = _asset(rel, r"mappings\.json")
        tmp = os.path.join(work, "mappings.json")
        _http_download(a["browser_download_url"], tmp)
        json.load(open(tmp))
        dst = os.path.join(MIRRORS, "anibridge-anibridge-mappings", "mappings.json")
        changed = not os.path.exists(dst) or _sha256(dst) != _sha256(tmp)
        _mv(tmp, dst)
        results["anibridge"] = "ok %s (%s)" % (rel.get("tag_name"), "updated" if changed else "unchanged")
    except Exception as ex:
        results["anibridge"] = "FAILED: %s" % ex
    try:
        rel = _gh_latest_release("Kanso-Project/database.anime.kanso")
        d = os.path.join(MIRRORS, "Kanso-Project-database.anime.kanso")
        n = 0
        for name, out in (("anime_mappings.db.xz", "anime_mappings.db"), ("anime_metadata.db.xz", "anime_metadata.db")):
            a = _asset(rel, re.escape(name))
            if not a:
                continue
            tmp = os.path.join(work, name)
            _http_download(a["browser_download_url"], tmp)
            data = lzma.open(tmp).read()
            with open(tmp + ".out", "wb") as f:
                f.write(data)
            _mv(tmp + ".out", os.path.join(d, out))
            n += 1
        results["kanso"] = "ok %s (%d files)" % (rel.get("tag_name"), n)
    except Exception as ex:
        results["kanso"] = "FAILED: %s" % ex
    try:
        rel = _gh_latest_release("cedya77/anime-offline-database")
        a = _asset(rel, r"anime-offline-database-minified\.json")
        tmp = os.path.join(work, a["name"])
        _http_download(a["browser_download_url"], tmp)
        json.load(open(tmp))
        _mv(tmp, os.path.join(MIRRORS, "cedya77-anime-offline-database", a["name"]))
        results["anime-offline-database"] = "ok %s" % rel.get("tag_name")
    except Exception as ex:
        results["anime-offline-database"] = "FAILED: %s" % ex

    for k, v in results.items():
        print("mirror %-28s %s" % (k, v))

    # local eid update (+ overrides last, via write)
    if os.path.exists(STATE):
        st = json.load(open(STATE))
        n = 0
        for m in st["matches"]:
            if apply_mirror_anidb(m):
                n += 1
        src = json.load(open(SRC))
        global PREV_PUB
        PREV_PUB = json.load(open(OUT)) if os.path.exists(OUT) else []
        write(OUT, src, {m["key"]: m for m in st["matches"]}, filter_source_episodes(src["episodes"])[0])
        print("AniDB eid updated locally for %d entries" % n)
    import shutil
    shutil.rmtree(work, ignore_errors=True)
    return results

def _apply_overrides_local(out_path):
    """Fast path (no network): still apply overrides.json to state.json and matches.json if anything changes."""
    if not os.path.exists(STATE) or not os.path.exists(OVERRIDES):
        return
    try:
        ovs = json.load(open(OVERRIDES)).get("overrides", [])
    except Exception:
        return
    keys = {(o.get("anilist_id"), o.get("episode")) for o in ovs}
    if not keys:
        return
    st = json.load(open(STATE))
    before = json.dumps(st["matches"], ensure_ascii=False, sort_keys=True)
    for m in st["matches"]:
        if (m["anilist_id"], m["episode"]) in keys:
            apply_overrides(m)
    if json.dumps(st["matches"], ensure_ascii=False, sort_keys=True) != before:
        global PREV_PUB
        PREV_PUB = json.load(open(out_path)) if os.path.exists(out_path) else []
        src = json.load(open(SRC))
        write(out_path, src, {m["key"]: m for m in st["matches"]}, filter_source_episodes(src["episodes"])[0])
        print("overrides applied to state.json / %s (local, no network)" % os.path.basename(out_path))

# ---------------------------------------------------------------- source filtering (null ids / rerun marathons)
# Coordinator rule: skip source records with anilist_id None, and rerun marathons (is_rerun true),
# except entries confirmed as first airings.
FORCE_INCLUDE = {(165524, 401), (117168, 716)}

def load_series_rules():
    try:
        return {int(r["anilist_id"]): r for r in json.load(open(OVERRIDES)).get("series_rules", [])}
    except Exception:
        return {}

MATCH_AHEAD_DAYS = float(os.environ.get("MATCH_AHEAD_DAYS", "14"))

def filter_source_episodes(eps):
    kept, skipped = [], []
    for e in eps:
        key = (e.get("anilist_id"), e.get("episode"))
        if key in FORCE_INCLUDE:
            kept.append(e); continue
        if e.get("anilist_id") is None:
            skipped.append((e, "no anilist_id")); continue
        if e.get("is_rerun") is True or str(e.get("new_or_rerun") or "").startswith("rerun"):
            skipped.append((e, "rerun")); continue
        if not isinstance(e.get("episode"), int):
            skipped.append((e, "episode is not a single number (%r)" % (e.get("episode"),))); continue
        # far-future scheduled episodes (the tracker lists the whole next season) are matched later, once they are
        # within MATCH_AHEAD_DAYS; otherwise the first run after a season listing would match 1000+ episodes at once
        t = e.get("air_time_utc")
        if t and e.get("release_status") is None:
            try:
                at = datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00"))
                if at.tzinfo is None: at = at.replace(tzinfo=datetime.timezone.utc)
                if at > datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=MATCH_AHEAD_DAYS):
                    skipped.append((e, "scheduled more than %d days ahead" % MATCH_AHEAD_DAYS)); continue
            except Exception:
                pass
        kept.append(e)
    # release_status: skip records that have the field with a value other than "released" (even FORCE_INCLUDE ones)
    kept2 = []
    for e in kept:
        if "release_status" in e and e.get("release_status") != "released":
            skipped.append((e, "release_status=%r (not released)" % (e.get("release_status"),)))
        else:
            kept2.append(e)
    return kept2, skipped

def _id_sort_key(i):
    return (i is None, i if isinstance(i, int) else 0, str(i))

def _drop_retired_local(out_path, src):
    """Fast path (no network): remove published rows that are retired / skipped as not released, from matches.json and state.json."""
    global PREV_PUB
    pub = json.load(open(out_path)) if os.path.exists(out_path) else []
    PREV_PUB = pub
    retired = retired_keys(src)
    if not retired:
        return
    hit = [x for x in pub if isinstance(x, dict) and (x.get("anilist_id"), x.get("episode")) in retired]
    st = json.load(open(STATE)) if os.path.exists(STATE) else {"matches": []}
    st_hit = [m for m in st.get("matches", []) if (m.get("anilist_id"), m.get("episode")) in retired]
    if not hit and not st_hit:
        return
    st["matches"] = [m for m in st.get("matches", []) if (m.get("anilist_id"), m.get("episode")) not in retired]
    kept_eps = filter_source_episodes(src["episodes"])[0]
    write(out_path, src, {m["key"]: m for m in st["matches"]}, kept_eps)
    log("dropped %d published row(s) skipped as not released/retired: %s" % (
        len(hit), ", ".join("%s:%s" % (x.get("anilist_id"), x.get("episode")) for x in hit)))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--no-retry", action="store_true", help="do not re-try partial/unmatched entries")
    ap.add_argument("--src", default=SRC)
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--retry-incomplete", action="store_true", help="also retry entries that are missing a TVDB/TMDB episode link")
    ap.add_argument("--refresh-mirrors", action="store_true", help="weekly: refresh the public mirrors (README commands) and update AniDB eids locally")
    args = ap.parse_args()
    if args.refresh_mirrors:
        refresh_mirrors()
        return
    src = json.load(open(args.src))
    eps, skipped = filter_source_episodes(src["episodes"])
    if skipped:
        log("skipped %d source records (null anilist_id / rerun / non-numeric episode / not released): %s" % (
            len(skipped), "; ".join("%s [%s]" % (e.get("title_en") or e.get("title"), why) for e, why in skipped)))
    # ---- fast path: no network if nothing is new (and, with --retry-incomplete, nothing incomplete)
    have = {}
    if os.path.exists(args.out):
        try:
            have = {(x["anilist_id"], x["episode"]): x for x in json.load(open(args.out)) if isinstance(x, dict)}
        except Exception:
            have = {}
    new_keys = [e for e in eps if (e["anilist_id"], e["episode"]) not in have]
    incomplete = [k for k, x in have.items() if x.get("status") != "full"]
    if not args.full and not new_keys and (args.no_retry or not incomplete):
        _drop_retired_local(args.out, src)
        _apply_overrides_local(args.out)
        print("nothing to do: %d episodes in source, all present in matches.json%s; exit (no network)" % (
            len(eps), "" if args.no_retry else ", none incomplete"))
        return
    load_keys()
    log("keys loaded: TMDB=%s TVDB=%s" % (bool(KEYS.get("TMDB_API_KEY")), bool(KEYS.get("TVDB_API_KEY"))))
    old = {}
    global PREV_PUB
    PREV_PUB = json.load(open(args.out)) if os.path.exists(args.out) else []
    if os.path.exists(STATE) and not args.full:
        old = {m["key"]: m for m in json.load(open(STATE)).get("matches", [])}
    todo = []
    for e in eps:
        k = "%s:%s" % (e["anilist_id"], e["episode"])
        o = old.get(k)
        if o is None or args.full or (not args.no_retry and o["status"] != "full") \
                or o["anilist"]["source_air_time_utc"] != e["air_time_utc"]:
            todo.append(e)
    now = dt.datetime.now(dt.timezone.utc)
    def prio(e):
        t = dt.datetime.fromisoformat(e["air_time_utc"].replace("Z", "+00:00"))
        if t <= now:
            today = t.astimezone(RIYADH).date() == now.astimezone(RIYADH).date()
            return (0 if today else 1, -t.timestamp())
        return (2, t.timestamp())
    todo.sort(key=prio)
    log("episodes: %d, to (re)match: %d" % (len(eps), len(todo)))
    results = dict(old)
    load_series_cache()
    if todo:
        fribb, fribb_anidb, alm, titles = load_mappings()
        media, sched = anilist_info(sorted({e["anilist_id"] for e in todo if e.get("anilist_id") is not None}), todo)
        ctx = (fribb, fribb_anidb, alm, titles, media, sched)
        for i, e in enumerate(todo, 1):
            k = "%s:%s" % (e["anilist_id"], e["episode"])
            try:
                results[k] = match_one(e, ctx)
            except Exception as ex:
                import traceback; traceback.print_exc()
                log("FAILED", k, ex)
                continue
            update_series_cache(results[k])
            log("[%d/%d] %s %s -> %s" % (i, len(todo), k, results[k]["series"]["romaji"], results[k]["status"]))
            write(args.out, src, results, eps)  # checkpoint
    # local (no network) AniDB eid enrichment from mirrors for all known entries
    for k, m in results.items():
        apply_mirror_anidb(m)
        apply_mirror_tvdb(m)
    write(args.out, src, results, eps)
    save_series_cache()
    ms = [results[k] for k in ("%s:%s" % (e["anilist_id"], e["episode"]) for e in eps) if k in results]
    c = {s: sum(1 for m in ms if m["status"] == s) for s in ("full", "partial", "unmatched")}
    log("total %d | full %d | partial %d | unmatched %d" % (len(ms), c["full"], c["partial"], c["unmatched"]))

def atomic_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)

def export(m):
    """Convert an internal record to the site schema (plain list item)."""
    a, t, d = m["anidb"], m["tvdb"], m["tmdb"]
    notes = list(m["notes"])
    for k, x in (("AniDB", a), ("TVDB", t), ("TMDB", d)):
        if x.get("reason"):
            notes.append("%s: %s" % (k, x["reason"]))
    return {
        "anilist_id": m["anilist_id"], "episode": m["episode"],
        "anidb": {"aid": a.get("series_id"), "eid": a.get("episode_id"), "episode_no": a.get("episode_number") if a.get("series_id") else None,
                  "title": a.get("episode_title"), "url": ("https://anidb.net/episode/%s" % a["episode_id"]) if a.get("episode_id") else (("https://anidb.net/anime/%s" % a["series_id"]) if a.get("series_id") else None),
                  "url_level": "episode" if a.get("episode_id") else ("series" if a.get("series_id") else None),
                  "series_name": a.get("series_name"), "match_confidence": a.get("match_confidence")},
        "tvdb": {"series_id": t.get("series_id"), "episode_id": t.get("episode_id"), "season": t.get("season_number") if t.get("episode_id") else None,
                 "episode": t.get("episode_number") if t.get("episode_id") else None, "title": None if (t.get("episode_title") or "").strip().upper() == "TBA" else t.get("episode_title"),
                 "title_original": t.get("episode_title_original"), "url": t.get("episode_url"),
                 "series_name": t.get("series_name"), "air_date": t.get("air_date"), "match_confidence": t.get("match_confidence"),
                 "predicted_season": t.get("season_number") if not t.get("episode_id") else None,
                 "predicted_episode": t.get("episode_number") if not t.get("episode_id") else None},
        "tmdb": {"tv_id": d.get("series_id"), "season": d.get("season_number") if d.get("episode_url") else None,
                 "episode": d.get("episode_number") if d.get("episode_url") else None, "title": d.get("episode_title"),
                 "url": d.get("episode_url"), "series_name": d.get("series_name"), "air_date": d.get("air_date"),
                 "match_confidence": d.get("match_confidence"), "movie_id": d.get("movie_id"),
                 "predicted_season": d.get("season_number") if not d.get("episode_url") else None,
                 "predicted_episode": d.get("episode_number") if not d.get("episode_url") else None},
        "notes": "; ".join(notes) or None,
        "series_romaji": m["series"]["romaji"], "series_english": m["series"]["english"],
        "air_time_utc": m["anilist"]["air_time_utc"], "air_time_riyadh": m["anilist"]["air_time_riyadh"],
        "air_time_confirmed_by_anilist": m["anilist"]["confirmed_by_airingSchedule"],
        "numbering": m["numbering"], "status": m["status"], "matched_at_riyadh": m["matched_at_riyadh"],
    }

def retired_keys(src):
    """Published entries to drop: explicit 'retired' list in overrides.json, plus entries of a series that has a
    series rule whose (anilist_id, episode) is no longer in the reviewer's list (e.g. a corrected episode number)."""
    out = set()
    try:
        ov = json.load(open(OVERRIDES))
    except Exception:
        return out
    for r in ov.get("retired", []):
        out.add((r.get("anilist_id"), r.get("episode")))
    # records skipped as not released: drop their published rows
    try:
        _, skipped = filter_source_episodes(src["episodes"])
        for e, why in skipped:
            if why.startswith("release_status="):
                out.add((e.get("anilist_id"), e.get("episode")))
    except Exception:
        pass
    ruled = {int(r["anilist_id"]) for r in ov.get("series_rules", []) if r.get("retire_missing", True)}
    if ruled:
        kept, _ = filter_source_episodes(src["episodes"])
        present = {(e.get("anilist_id"), e.get("episode")) for e in kept}
        for x in PREV_PUB:
            k = (x.get("anilist_id"), x.get("episode")) if isinstance(x, dict) else None
            if k and k[0] in ruled and k not in present:
                out.add(k)
    return out

def apply_series_rule_note(rec):
    sr = load_series_rules().get(rec.get("anilist_id"))
    if not sr or not sr.get("note"):
        return
    note = "series rule: " + sr["note"]
    rec["notes"] = [n for n in rec["notes"] if not n.startswith("series rule:")]
    rec["notes"].append(note)

def write(path, src, results, eps):
    retired = retired_keys(src)
    keys = ["%s:%s" % (e["anilist_id"], e["episode"]) for e in eps]
    ms = [results[k] for k in keys if k in results]
    for m in ms:
        apply_series_rule_note(m)
        apply_overrides(m)   # manual overrides are always applied last, right before writing
    ms.sort(key=lambda m: (m["anilist"]["air_time_utc"], m["key"]))
    atomic_json(STATE, {"schema": 1, "generated_at_riyadh": dt.datetime.now(RIYADH).isoformat(timespec="seconds"),
                        "source_generated_at": src.get("generated_at_riyadh"),
                        "counts": {"total": len(ms), **{s: sum(1 for m in ms if m["status"] == s) for s in ("full", "partial", "unmatched")}},
                        "matches": ms})
    out = [export(m) for m in ms]
    have = {(x["anilist_id"], x["episode"]) for x in out}
    # never drop previously published entries while a full re-match is in progress
    retired = retired_keys(src)
    out += [x for x in PREV_PUB if isinstance(x, dict) and (x.get("anilist_id"), x.get("episode")) not in have
            and (x.get("anilist_id"), x.get("episode")) not in retired]
    out.sort(key=lambda x: (x.get("air_time_utc") or "",) + _id_sort_key(x.get("anilist_id")) + (str(x.get("episode")),))
    atomic_json(path, out)

if __name__ == "__main__":
    main()

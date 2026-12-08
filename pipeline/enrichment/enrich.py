#!/usr/bin/env python3
"""Incremental anime metadata enrichment for the Arabic info-only site.

Reads  /workspace/anime-tracker/episodes.json   (read-only)
Writes /workspace/anime-enrichment/enrich.json  (atomic temp+rename)
       /workspace/anime-enrichment/pending_translations.json
See README.md for the workflow.
"""
import argparse, datetime as dt, fcntl, hashlib, html, json, logging, os, re, sys, time
import requests

import external_eps as X
import renumber as R

BASE = os.path.dirname(os.path.abspath(__file__))
INPUT = "/workspace/anime-tracker/episodes.json"
OUT = os.path.join(BASE, "enrich.json")
PENDING = os.path.join(BASE, "pending_translations.json")
CACHE = os.path.join(BASE, "cache")
TRANS = os.path.join(CACHE, "translations.json")
STATUS = os.path.join(CACHE, "status.json")
LOGDIR = os.path.join(BASE, "logs")
KEYS_FILE = "/workspace/anime-secrets/keys.env"
MATCHES = "/workspace/anime-matching/matches.json"   # read-only
FRIBB = "/workspace/anime-matching/cache/fribb.json"  # read-only id mapping lists
ALM = "/workspace/anime-matching/cache/alm.xml"       # read-only (Anime-Lists)
EXT_EP = os.path.join(CACHE, "external_episodes.json")
IDS_CACHE = os.path.join(CACHE, "external_ids.json")
TMDB_IMG = "https://image.tmdb.org/t/p/original"
UA = {"User-Agent": "anime-enrichment/1.0 (info-only Arabic anime site)", "Accept": "application/json"}
RIYADH = dt.timezone(dt.timedelta(hours=3))
SERIES_TTL = 24 * 3600
EP_RETRY = 6 * 3600
log = logging.getLogger("enrich")

# ---- secrets: loaded at runtime, kept in memory only, redacted from every log record
_SECRETS = set()


def load_keys():
    keys = {}
    try:
        with open(KEYS_FILE, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("export "):
                    line = line[7:]
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    v = v.strip().strip('"').strip("'")
                    if v:
                        keys[k.strip()] = v
                        if len(v) >= 6:
                            _SECRETS.add(v)
    except FileNotFoundError:
        pass
    return keys


def redact(text):
    text = str(text)
    for s in _SECRETS:
        text = text.replace(s, "<redacted>")
    text = re.sub(r"(api_key=)[^&\s]+", r"\1<redacted>", text)
    return text


class RedactFilter(logging.Filter):
    def filter(self, record):
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


def now_utc():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=False)
        f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)


def tkey(kind, text):
    return hashlib.sha1((kind + "\n" + text).encode("utf-8")).hexdigest()[:20]


def clean_synopsis(s):
    if not s:
        return None
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    s = re.sub(r"\[Written by MAL Rewrite\]", "", s, flags=re.I)
    s = re.sub(r"\((?:Source|Sources)\s*:[^)]*\)", "", s, flags=re.I)
    s = re.split(r"^\s*Notes?\s*:", s, maxsplit=1, flags=re.I | re.M)[0]
    s = re.sub(r"^\s*Source\s*:.*$", "", s, flags=re.I | re.M)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return s or None


# ---------------------------------------------------------------- AniList
class AniList:
    URL = "https://graphql.anilist.co"
    Q = """query($ids:[Int],$page:Int){Page(page:$page,perPage:25){media(id_in:$ids){
 id isAdult title{romaji english native} description(asHtml:false) format season seasonYear status episodes duration
 averageScore popularity source genres coverImage{extraLarge large} bannerImage trailer{id site}
 studios(isMain:true){nodes{name}} tags{name isGeneralSpoiler isMediaSpoiler}
 streamingEpisodes{title thumbnail site url}
 airingSchedule(perPage:50,page:1){pageInfo{hasNextPage} nodes{episode airingAt}}
 characters(role:MAIN,perPage:12,sort:[ROLE,RELEVANCE]){edges{node{name{full}image{large}} voiceActors(language:JAPANESE,sort:RELEVANCE){name{full native}}}}
}}}"""

    def __init__(self, per_min=28):
        self.gap = 60.0 / per_min
        self.last = 0.0
        self.ok = 0; self.fail = 0

    def adult_flags(self, ids):
        out = {}
        q = "query($ids:[Int]){Page(page:1,perPage:50){media(id_in:$ids){id isAdult}}}"
        for i in range(0, len(ids), 50):
            d = self._post({"query": q, "variables": {"ids": ids[i:i + 50]}})
            for m in ((d or {}).get("data") or {}).get("Page", {}).get("media", []) or []:
                out[m["id"]] = m.get("isAdult")
        return out

    QS = """query($id:Int,$page:Int){Media(id:$id){airingSchedule(perPage:50,page:$page){pageInfo{hasNextPage} nodes{episode airingAt}}}}"""

    def fetch(self, ids):
        out = self._fetch(ids)
        for m in out.values():  # paginate long airing schedules
            sch = m.get("airingSchedule") or {}
            page = 1
            while (sch.get("pageInfo") or {}).get("hasNextPage") and page < 60:
                page += 1
                d = self._post({"query": self.QS, "variables": {"id": m["id"], "page": page}})
                if d is None:
                    m["_schedule_incomplete"] = True
                    break
                nxt = d["data"]["Media"]["airingSchedule"]
                sch["nodes"] = (sch.get("nodes") or []) + (nxt.get("nodes") or [])
                sch["pageInfo"] = nxt.get("pageInfo")
            m["airingSchedule"] = sch
        return out

    def _fetch(self, ids):
        out = {}
        for i in range(0, len(ids), 25):
            chunk = ids[i:i + 25]
            data = self._post({"query": self.Q, "variables": {"ids": chunk, "page": 1}})
            if data is None:
                continue
            for m in data["data"]["Page"]["media"]:
                out[m["id"]] = m
        return out

    def _post(self, body):
        for attempt in range(5):
            wait = self.gap - (time.time() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.time()
            try:
                r = requests.post(self.URL, json=body, headers=UA, timeout=40)
            except requests.RequestException as e:
                log.warning("AniList network error: %s", e); time.sleep(5 * (attempt + 1)); continue
            rem = r.headers.get("X-RateLimit-Remaining")
            if r.status_code == 429:
                ra = int(r.headers.get("Retry-After", "60")); log.warning("AniList 429, sleeping %ss", ra)
                time.sleep(ra + 1); continue
            if r.status_code >= 500:
                time.sleep(10 * (attempt + 1)); continue
            if r.status_code != 200:
                log.error("AniList HTTP %s: %s", r.status_code, r.text[:300]); self.fail += 1; return None
            if rem is not None and int(rem) < 3:
                time.sleep(20)
            self.ok += 1
            return r.json()
        self.fail += 1
        return None


# ---------------------------------------------------------------- Jikan
class Jikan:
    URL = "https://api.jikan.moe/v4"

    def __init__(self):
        self.last = 0.0
        self.window = []
        self.conn_fail = 0
        self.ok = 0; self.fail = 0
        self.dead = False

    def get(self, path):
        """Returns (status, json|None). status: 'ok' | 'notfound' | 'error'."""
        if self.dead:
            return "error", None
        for attempt in range(4):
            t = time.time()
            self.window = [x for x in self.window if t - x < 60]
            if len(self.window) >= 55:
                time.sleep(60 - (t - self.window[0]) + 0.5)
            wait = 1.05 - (time.time() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.time(); self.window.append(self.last)
            try:
                r = requests.get(self.URL + path, headers=UA, timeout=25)
            except requests.RequestException as e:
                self.conn_fail += 1
                log.warning("Jikan network error on %s: %s", path, type(e).__name__)
                if self.conn_fail >= 3:
                    log.error("Jikan unreachable (3 network failures) - skipping Jikan for this run")
                    self.dead = True
                    return "error", None
                time.sleep(3); continue
            self.conn_fail = 0
            if r.status_code == 429:
                time.sleep(2 * (attempt + 1) + 1); continue
            if r.status_code == 404:
                self.ok += 1; return "notfound", None
            if r.status_code >= 500:
                time.sleep(4 * (attempt + 1)); continue
            if r.status_code != 200:
                self.fail += 1; return "error", None
            self.ok += 1
            return "ok", r.json().get("data")
        self.fail += 1
        return "error", None


# ---------------------------------------------------------------- building
EP_RE = re.compile(r"^\s*(?:Episode|EP\.?)\s*(\d+)\s*[-:–]\s*(.+?)\s*$", re.I)


def streaming_ep(media, ep):
    ep = X.episode_number(ep)
    if ep is None:
        return None, None
    for s in media.get("streamingEpisodes") or []:
        m = EP_RE.match(s.get("title") or "")
        if m and int(m.group(1)) == ep:
            return m.group(2), s.get("thumbnail")
    return None, None


def airing_schedule(media):
    nodes = (media.get("airingSchedule") or {}).get("nodes") or []
    seen = {}
    for n in nodes:
        if n.get("episode") is None or not n.get("airingAt"):
            continue
        seen[n["episode"]] = iso(dt.datetime.fromtimestamp(n["airingAt"], dt.timezone.utc))
    return [{"episode": e, "air_time_utc": seen[e]} for e in sorted(seen)]


# fields whose null/empty value justifies one refetch per 24h
REFETCH_IF_MISSING = ("synopsis_en", "studios", "genres", "format", "season", "year", "episode_total",
                      "score_anilist", "cover_url", "trailer_url", "voice_cast")


def trailer_url(t):
    if not t or not t.get("id"):
        return None
    if t.get("site") == "youtube":
        return "https://www.youtube.com/watch?v=" + t["id"]
    if t.get("site") == "dailymotion":
        return "https://www.dailymotion.com/video/" + t["id"]
    return None


class Translator:
    def __init__(self):
        self.cache = load(TRANS, {})
        self.pending = {}

    def get(self, kind, text, context=None):
        if not text:
            return None
        k = tkey(kind, text)
        ent = self.cache.get(k)
        if ent is not None:
            return ent.get("ar")  # may be null = translator chose to leave it empty
        self.pending[k] = {"key": k, "kind": kind, "text": text, "context": context}
        return None


def build_series(aid, media, jikan_anime, tr):
    t = media["title"]
    disp = t.get("english") or t.get("romaji") or t.get("native")
    syn_en = clean_synopsis(media.get("description"))
    title_src = " | ".join(x for x in [t.get("romaji"), t.get("english"), t.get("native")] if x)
    cast = []
    for e in (media.get("characters") or {}).get("edges") or []:
        n = e.get("node") or {}
        vas = e.get("voiceActors") or []
        va = None
        if vas:
            va = vas[0]["name"].get("full") or vas[0]["name"].get("native")
        cast.append({"character": (n.get("name") or {}).get("full"),
                     "character_image": (n.get("image") or {}).get("large"),
                     "va_ja": va})
    score_mal = None
    if jikan_anime:
        score_mal = jikan_anime.get("score")
    return {
        "is_adult": bool(media.get("isAdult")),
        "title_ar": tr.get("series_title", title_src, context=disp),
        "synopsis_ar": tr.get("series_synopsis", syn_en, context=disp) if syn_en else None,
        "synopsis_en": syn_en,
        "studios": [s["name"] for s in (media.get("studios") or {}).get("nodes") or []],
        "genres": media.get("genres") or [],
        "tags": [x["name"] for x in media.get("tags") or [] if not x.get("isGeneralSpoiler") and not x.get("isMediaSpoiler")],
        "format": media.get("format"),
        "season": media.get("season"),
        "year": media.get("seasonYear"),
        "status": media.get("status"),
        "episode_total": media.get("episodes"),
        "score_anilist": media.get("averageScore"),
        "score_mal": score_mal,
        "popularity": media.get("popularity"),
        "cover_url": (media.get("coverImage") or {}).get("extraLarge") or (media.get("coverImage") or {}).get("large"),
        "banner_url": media.get("bannerImage"),
        "trailer_url": trailer_url(media.get("trailer")),
        "source_material": media.get("source"),
        "voice_cast": cast,
        "airing_schedule": airing_schedule(media),
        "episode_numbering_source": "anilist",
    }


def crunchyroll_ar_titles(doc, items):
    """Official Arabic episode titles from the tracker's Crunchyroll ar-SA feed items.
    Match only on exact series name (+ season label when not Season 1) and episode number."""
    out = {}
    names = {}
    for i in items:
        for n in (i.get("title_en"), i.get("title")):
            if n:
                names.setdefault(n.strip().lower(), set()).add(i["anilist_id"])
    for f in doc.get("crunchyroll_ar_feed_items") or []:
        t = re.sub(r"[\u200e\u200f\u202a-\u202e]", "", f.get("arabic_episode_title") or "").strip()
        if not t or re.fullmatch(r"الحلقة\s*\d+", t) or f.get("episode") is None:
            continue
        ser = (f.get("series") or "").strip().lower()
        season = (f.get("season") or "").strip().lower()
        cands = [f"{ser} {season}"] if season and season != "season 1" else [ser, f"{ser} {season}".strip()]
        ids = set()
        for c in cands:
            ids |= names.get(c, set())
        if len(ids) == 1:
            out.setdefault(f"{ids.pop()}:{f['episode']}", t)
    return out


SERIES_FIELDS = ["is_adult", "title_ar", "synopsis_ar", "synopsis_en", "studios", "genres", "tags", "format",
                 "season", "year", "status", "episode_total", "score_anilist", "score_mal", "popularity",
                 "cover_url", "banner_url", "trailer_url", "source_material", "voice_cast", "airing_schedule",
                 "episode_numbering_source", "schedule_status"]
EPISODE_FIELDS = ["title_ar", "title_en", "title_ja", "synopsis_ar", "thumbnail_url", "runtime_min"]


def minimal(fields, is_adult=None):
    d = {f: ([] if f in ("studios", "genres", "tags", "voice_cast", "airing_schedule") else None) for f in fields}
    if "is_adult" in d:
        d["is_adult"] = is_adult
    return d


def ext_title_en(ext):
    return X.real_title((ext or {}).get("title_en"))


def build_episode(item, media, jep, tr, official_ar=None, ext=None):
    ep = item["episode"]
    disp = (media or {}).get("title", {}).get("english") or item.get("title_en") or item.get("title")
    s_title, s_thumb = streaming_ep(media or {}, ep)
    ext = ext or {}
    title_en = X.real_title((jep or {}).get("title")) or X.real_title(s_title) or ext_title_en(ext)
    title_ja = X.real_title((jep or {}).get("title_japanese")) or X.real_title(ext.get("title_ja"))
    syn = clean_synopsis((jep or {}).get("synopsis")) or clean_synopsis(ext.get("synopsis_en"))
    runtime = None
    if jep and jep.get("duration"):
        runtime = round(jep["duration"] / 60)
    elif ext.get("runtime_min"):
        runtime = ext["runtime_min"]
    elif media and media.get("duration"):
        runtime = media["duration"]
    thumb = ext.get("thumbnail_url") or s_thumb
    ctx = f"{disp} - episode {ep}"
    return {
        "title_ar": official_ar or (tr.get("episode_title", title_en, context=ctx) if title_en else None),
        "title_en": title_en,
        "title_ja": title_ja,
        "synopsis_ar": tr.get("episode_synopsis", syn, context=ctx) if syn else None,
        "thumbnail_url": thumb,
        "runtime_min": runtime,
    }



# ---------------------------------------------------------------- TMDB / TVDB episodes
def _matches_candidates(mx, kind):
    d = (mx or {}).get(kind) or {}
    if d.get("season") is None or d.get("episode") is None:
        return []
    if d.get("match_confidence") not in ("high", "medium"):
        return []
    return [((d["season"], d["episode"]), f"matches.json {kind} ({d.get('match_confidence')})")]



def remerge_external(rec, air_time_utc):
    """Recompute merged fields from stored per-source data (no network)."""
    order = ["tmdb", "tvdb"]
    t, v = rec.get("tmdb") or {}, rec.get("tvdb") or {}
    if t.get("status") == "ok" and v.get("status") == "ok" and t.get("air_date") and v.get("air_date") \
            and t["air_date"] != v["air_date"]:
        dtk = X.date_distance(air_time_utc, t["air_date"])
        dvk = X.date_distance(air_time_utc, v["air_date"])
        order = ["tvdb"] if dvk is not None and (dtk is None or dvk < dtk) else ["tmdb"]
        note = f"tmdb/tvdb air dates differ ({t['air_date']} vs {v['air_date']}); used {order[0]} only"
        if note not in rec.setdefault("notes", []):
            rec["notes"].append(note)
    for f in ("title_en", "title_ja", "synopsis_en", "thumbnail_url", "runtime_min"):
        rec.pop(f, None)
        rec.pop("src_" + f, None)
    for f in ("title_en", "title_ja", "synopsis_en", "thumbnail_url", "runtime_min"):
        for kind in order:
            val = (rec.get(kind) or {}).get(f) if (rec.get(kind) or {}).get("status") == "ok" else None
            if val:
                rec[f] = val
                rec["src_" + f] = kind
                break

def enrich_external(items, adult_known, keys, status, allow_network, ts, force=False):
    """Resolve each input episode to TMDB/TVDB and return {key: {...}} from cache/external_episodes.json.
    An episode whose external record has title/synopsis/thumbnail is not re-resolved; nulls retried every 6h."""
    store = load(EXT_EP, {})
    ids_cache = load(IDS_CACHE, {})
    m_eps, m_series = X.load_matches(MATCHES)
    fribb = X.load_fribb(FRIBB)
    alm = X.load_alm(ALM)
    http = X.Http(os.path.join(CACHE, "ext_http"), keys, allow_network)
    lists = {}

    def get_list(kind, sid):
        k = (kind, sid)
        if k not in lists:
            lists[k] = X.tmdb_list(http, sid) if kind == "tmdb" else X.tvdb_list(http, sid)
        return lists[k]

    def series_ids(a, anidb_id):
        rec = ids_cache.get(str(a))
        if rec and (rec.get("tmdb") or rec.get("tvdb")):
            return rec
        ms = m_series.get(a) or {}
        if ms.get("tmdb") or ms.get("tvdb"):
            rec = {"tmdb": ms.get("tmdb"), "tvdb": ms.get("tvdb"), "source": "matches.json"}
            # fill the other id from local mapping lists if matches lacks it
            fr = fribb.get(a) or {}
            for k in ("tmdb", "tvdb"):
                if not rec.get(k) and fr.get(k):
                    rec[k] = fr[k]
            ids_cache[str(a)] = rec
            return rec
        fr = fribb.get(a) or {}
        al = alm.get(str(fr.get("anidb") or anidb_id)) if (fr.get("anidb") or anidb_id) else None
        t = fr.get("tmdb") or (X._int(al.get("tmdbtv")) if al is not None else None)
        v = fr.get("tvdb") or (X._int(al.get("tvdbid")) if al is not None else None)
        if t or v:
            rec = {"tmdb": t, "tvdb": v, "source": "mapping-lists"}
            ids_cache[str(a)] = rec
            return rec
        # search fallback (cached; retried at most daily)
        if rec and ts - rec.get("searched", 0) < SEARCH_RETRY_IDS:
            return rec
        return None  # search handled by caller

    results = {}
    for i in items:
        a, ep = i["anilist_id"], i["episode"]
        key = f"{a}:{ep}"
        if str(a) in adult_known:
            store.pop(key, None)
            continue
        if X.episode_number(ep) is None:
            # range ('1-12') or unknown episode: no per-episode external lookup
            results[key] = {"skipped": f"episode is {X.episode_kind(ep)}"}
            continue
        try:
            prev = store.get(key)
            if prev and prev.get("resolver_version") != RESOLVER_VERSION:
                prev = None  # resolver logic changed -> re-resolve from cached HTTP responses
            if prev:
                remerge_external(prev, i.get("air_time_utc"))
            if prev and not force:
                complete = prev.get("title_en") and prev.get("synopsis_en") and prev.get("thumbnail_url")
                if complete or ts - prev.get("attempt", 0) < EP_RETRY:
                    results[key] = prev
                    continue
            if not allow_network and prev:
                results[key] = prev
                continue
            ids = series_ids(a, i.get("anidb_id"))
            if ids is None and allow_network:
                ids = search_ids(http, a, i, ids_cache, ts)
            ids = ids or {}
            mx = m_eps.get((a, ep))
            fr = fribb.get(a) or {}
            al = alm.get(str(fr.get("anidb") or i.get("anidb_id"))) if (fr.get("anidb") or i.get("anidb_id")) else None
            rec = {"attempt": ts, "resolver_version": RESOLVER_VERSION, "id_source": ids.get("source"), "tmdb": None, "tvdb": None, "notes": []}
            for kind in ("tmdb", "tvdb"):
                sid = ids.get(kind)
                if not sid:
                    continue
                lst = get_list(kind, sid)
                if not lst:
                    rec["notes"].append(f"{kind}: no episode list")
                    continue
                cands = _matches_candidates(mx, kind)
                for mp, lab in ((X.alm_map(al, ep, kind), "anime-lists"), (X.fribb_map(fr, ep, kind), "fribb")):
                    if mp and all(mp != c[0] for c in cands):
                        cands.append((mp, lab))
                if not cands:
                    cands.append(((1, ep), "same-number S1"))
                e, how, notes = X.resolve(lst, cands, i.get("air_time_utc"))
                rec["notes"] += [f"{kind}: {n}" for n in notes]
                if e is None:
                    rec[kind] = {"status": how}
                    continue
                info = {"status": "ok", "how": how, "series_id": sid, "season": e.get("season"),
                        "episode": e.get("episode"), "air_date": e.get("air_date")}
                if kind == "tmdb":
                    det = http.tmdb(f"/tv/{sid}/season/{e['season']}/episode/{e['episode']}",
                                    {"append_to_response": "translations"}, ttl=X.DETAIL_TTL) or {}
                    trs = {t.get("iso_639_1"): (t.get("data") or {}) for t in (det.get("translations") or {}).get("translations", [])}
                    info["title_en"] = X.real_title((trs.get("en") or {}).get("name")) or X.real_title(e.get("name"))
                    info["title_ja"] = X.real_title((trs.get("ja") or {}).get("name"))
                    info["synopsis_en"] = ((trs.get("en") or {}).get("overview") or e.get("overview") or "").strip() or None
                    info["runtime_min"] = det.get("runtime") or e.get("runtime")
                    still = det.get("still_path") or e.get("image")
                    info["thumbnail_url"] = (TMDB_IMG + still) if still else None
                else:
                    info["title_en"] = X.real_title(e.get("name")) if not _is_cjk(e.get("name")) else None
                    info["title_ja"] = X.real_title(e.get("name_ja")) or (X.real_title(e.get("name")) if _is_cjk(e.get("name")) else None)
                    info["synopsis_en"] = (e.get("overview") or "").strip() or None
                    info["runtime_min"] = e.get("runtime")
                    img = e.get("image")
                    info["thumbnail_url"] = img if img and img.startswith("https://artworks.thetvdb.com/") else None
                rec[kind] = info
            # merge TMDB preferred, TVDB fallback. If both resolved but point to episodes with
            # different air dates, keep only the one closer to the AniList air time (tie -> TMDB).
            order = ["tmdb", "tvdb"]
            t, v = rec.get("tmdb") or {}, rec.get("tvdb") or {}
            if t.get("status") == "ok" and v.get("status") == "ok" and t.get("air_date") and v.get("air_date") \
                    and t["air_date"] != v["air_date"]:
                dtk = X.date_distance(i.get("air_time_utc"), t["air_date"])
                dvk = X.date_distance(i.get("air_time_utc"), v["air_date"])
                if dvk is not None and (dtk is None or dvk < dtk):
                    order = ["tvdb"]
                else:
                    order = ["tmdb"]
                rec["notes"].append(f"tmdb/tvdb air dates differ ({t['air_date']} vs {v['air_date']}); used {order[0]} only")
            merged = {}
            for f in ("title_en", "title_ja", "synopsis_en", "thumbnail_url", "runtime_min"):
                for kind in order:
                    v = (rec.get(kind) or {}).get(f) if (rec.get(kind) or {}).get("status") == "ok" else None
                    if v:
                        merged[f] = v
                        merged.setdefault("src_" + f, kind)
                        break
            rec.update(merged)
            store[key] = rec
            results[key] = rec
        except Exception:
            log.exception("external: error on %s; continuing", key)
    save(EXT_EP, store)
    save(IDS_CACHE, ids_cache)
    log.info("external: tmdb/tvdb http calls=%d, episodes with ext data=%d", http.calls,
             sum(1 for r in results.values() if any(r.get(f) for f in ("title_en", "title_ja", "synopsis_en", "thumbnail_url"))))
    return results


SEARCH_RETRY_IDS = 24 * 3600
RESOLVER_VERSION = 2


def _is_cjk(t):
    return bool(t) and bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff]", t))


def search_ids(http, a, item, ids_cache, ts):
    """TMDB/TVDB title search for shows missing from matches.json and the mapping lists.
    Accepted only if exactly one result's name equals one of the AniList titles (normalised)."""
    media = load(os.path.join(CACHE, "anilist", f"{a}.json"), None) or {}
    t = media.get("title") or {}
    names = [n for n in (t.get("english"), t.get("romaji"), item.get("title_en"), item.get("title")) if n]
    norm = lambda s: re.sub(r"[^\w]+", "", (s or "").lower())
    want = {norm(n) for n in names}
    rec = {"tmdb": None, "tvdb": None, "source": "search", "searched": ts}
    for q in names[:2]:
        if not rec["tmdb"]:
            d = http.tmdb("/search/tv", {"query": q}) or {}
            hits = {r["id"] for r in d.get("results") or []
                    if norm(r.get("name")) in want or norm(r.get("original_name")) in want}
            if len(hits) == 1:
                rec["tmdb"] = hits.pop()
        if not rec["tvdb"]:
            d = http.tvdb("/search", {"query": q, "type": "series"}) or {}
            hits = set()
            for r in d.get("data") or []:
                cand = [r.get("name")] + list((r.get("aliases") or []))
                if any(norm(c) in want for c in cand if isinstance(c, str)):
                    hits.add(X._int(r.get("tvdb_id") or r.get("id")))
            hits.discard(None)
            if len(hits) == 1:
                rec["tvdb"] = hits.pop()
        if rec["tmdb"] and rec["tvdb"]:
            break
    ids_cache[str(a)] = rec
    return rec



def tmdb_poster(a, keys):
    """Fallback cover from TMDB (official image base) when AniList has no cover. Uses cached IDs only."""
    try:
        ids = load(IDS_CACHE, {}).get(str(a)) or {}
        tv = ids.get("tmdb")
        if not tv or not keys.get("TMDB_API_KEY"):
            return None
        http = X.Http(os.path.join(CACHE, "ext_http"), keys, True)
        d = http.tmdb(f"/tv/{tv}", ttl=7 * 86400) or {}
        return (TMDB_IMG + d["poster_path"]) if d.get("poster_path") else None
    except Exception:
        log.exception("tmdb poster fallback failed for %s", a)
        return None

def riyadh_date(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(RIYADH).date()


def _numbering_fields(aid, base, tracker_items, status, adult_known=None):
    anchored, tol = R.load_config()
    holds = R.load_holds()
    hold_status = status.setdefault("hold_status", {})
    return R.compute(aid, base, tracker_items, anchored, tol, holds, hold_status), anchored, holds


def apply_renumbering(out, status, tracker_items, adult_known, upd):
    """Local (no network) schedule post-processing for every series in enrich.json:
    * renumber.json anchor_to_tracker: keep AniList air times, replace episode numbers so the slot matching the
      tracker's latest single-integer episode gets the tracker's number (later +1, earlier -1, drop < 1).
    * renumber.json hold_upcoming: while held, keep slots up to and including the slot numbered last_official and drop everything after it; set schedule_status="delayed";
      released automatically when the tracker has a new row (not in tracker_rows_at_hold) with int episode > last_official.
    * series no longer listed revert to AniList numbering / schedule_status null.
    Records applied anchor + hold state in status (cache/status.json)."""
    anchored, tol = R.load_config()
    holds = R.load_holds()
    applied = status.setdefault("renumber_applied", {})
    hold_status = status.setdefault("hold_status", {})
    for aid in list(applied):
        if aid not in anchored and aid not in holds:
            applied.pop(aid, None)
    for aid in list(hold_status):
        if aid not in holds:
            hold_status.pop(aid, None)
    for aid, rec in list(out["series"].items()):
        if not isinstance(rec, dict) or str(aid) in adult_known:
            continue
        try:
            m = load(os.path.join(CACHE, "anilist", f"{aid}.json"), None)
            if m is None:
                if aid in anchored or aid in holds:
                    log.warning("renumber %s: no cached AniList data; schedule left unchanged", aid)
                continue
            base = airing_schedule(m)
            r = R.compute(aid, base, tracker_items, anchored, tol, holds, hold_status)
            info = r["renum_info"]
            mode = info.get("mode")
            anchor = r["anchor"]
            if aid in anchored and r["hold"] != "held":
                if mode == "no_anchor":
                    log.warning("renumber %s: no usable tracker anchor (single-integer episode with air time); "
                                "keeping AniList numbering", aid)
                elif mode == "after_anchor":
                    log.warning("renumber %s: no schedule slot within %sh of anchor %s @ %s; anchor number given "
                                "to first slot after it (%s)", aid, tol, anchor["episode"], anchor["air_time_utc"],
                                info.get("slot_air_time_utc"))
                elif mode == "no_slot_after_anchor":
                    log.warning("renumber %s: no schedule slot matches or follows anchor %s @ %s; keeping AniList "
                                "numbering", aid, anchor["episode"], anchor["air_time_utc"])
            if aid in anchored or aid in holds:
                arec = R.applied_record(anchor, info, r["schedule"])
                arec["hold"] = r["hold"]
                arec["schedule_status"] = r["schedule_status"]
                applied[aid] = arec
            if aid in holds:
                sig = R.hold_signature(holds[aid])
                prev = hold_status.get(aid) or {}
                if r["hold"] == "released":
                    if not prev.get("released") or prev.get("signature") != sig:
                        log.info("hold %s: released by tracker row %s; restoring AniList times with tracker numbering",
                                 aid, r["hold_release_row"])
                    hold_status[aid] = {"signature": sig, "released": True, "released_by": r["hold_release_row"]}
                else:
                    if prev.get("released") or prev.get("signature") != sig:
                        log.info("hold %s: upcoming schedule on hold (delayed); slots after episode %s removed",
                                 aid, holds[aid].get("last_official"))
                    hold_status[aid] = {"signature": sig, "released": False, "released_by": None}
            newrec = {k: v for k, v in rec.items() if k != "updated_at_utc"}
            if aid in anchored or aid in holds or rec.get("episode_numbering_source") == "tracker":
                newrec["airing_schedule"] = r["schedule"]
            newrec["episode_numbering_source"] = r["numbering_source"]
            newrec["schedule_status"] = r["schedule_status"]
            if upd(out["series"], aid, newrec):
                log.info("schedule %s: updated (numbering=%s hold=%s schedule_status=%s slots=%d)", aid,
                         r["numbering_source"], r["hold"], r["schedule_status"], len(newrec["airing_schedule"]))
        except Exception:
            log.exception("schedule post-processing %s: error; continuing", aid)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scope", choices=["recent", "all"], default="all",
                    help="recent = only episodes airing today/yesterday (Asia/Riyadh)")
    ap.add_argument("--no-network", action="store_true", help="only re-merge cached data + translations")
    ap.add_argument("--force", action="store_true", help="ignore TTLs")
    args = ap.parse_args()

    os.makedirs(CACHE, exist_ok=True); os.makedirs(LOGDIR, exist_ok=True)
    os.makedirs(os.path.join(CACHE, "anilist"), exist_ok=True)
    os.makedirs(os.path.join(CACHE, "jikan"), exist_ok=True)
    logfile = os.path.join(LOGDIR, "enrich-" + dt.datetime.now(RIYADH).strftime("%Y-%m-%d") + ".log")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(logfile, encoding="utf-8"), logging.StreamHandler(sys.stdout)])
    for h in logging.getLogger().handlers:
        h.addFilter(RedactFilter())

    lockf = open(os.path.join(BASE, ".enrich.lock"), "w")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.info("another run holds the lock; exiting"); return 0

    start = now_utc(); ts = start.timestamp()
    doc = load(INPUT, {})
    items = doc.get("episodes") or []
    today = dt.datetime.now(RIYADH).date()
    recent = {today, today - dt.timedelta(days=1)}
    skipped_no_id = [i for i in items if not i.get("anilist_id")]
    if skipped_no_id:
        log.warning("skipping %d input rows without anilist_id (cannot be keyed): %s", len(skipped_no_id),
                    [(i.get("title_en") or i.get("title"), i.get("episode")) for i in skipped_no_id])
    items = [i for i in items if i.get("anilist_id") and i.get("episode") is not None]
    def _sort_key(i):
        try:
            return (riyadh_date(i.get("air_time_utc") or "") not in recent, i.get("air_time_utc") or "")
        except (ValueError, TypeError):
            return (True, "")
    items.sort(key=_sort_key)
    if args.scope == "recent":
        items = [i for i in items if _sort_key(i)[0] is False]
    log.info("run start scope=%s items=%d", args.scope, len(items))

    out = load(OUT, {"series": {}, "episodes": {}})
    out.setdefault("series", {}); out.setdefault("episodes", {})
    status = load(STATUS, {"series": {}, "episodes": {}, "jikan_anime": {}})
    for k in ("series", "episodes", "jikan_anime"):
        status.setdefault(k, {})
    tr = Translator()
    al, jk = AniList(), Jikan()
    if not args.force and ts - status.get("jikan_down_at", 0) < EP_RETRY:
        log.info("Jikan marked unreachable at last attempt; skipping it until 6h have passed")
        jk.dead = True

    # ---- AniList series (stale = never fetched or >24h)
    aids = sorted({i["anilist_id"] for i in items}, key=lambda a: [x["anilist_id"] for x in items].index(a))
    # Fetch once; afterwards refetch (max 1x/24h) only if fields are missing or the
    # cached airing schedule lacks an episode that now appears in episodes.json.
    eps_by_series = {}
    for i in items:
        eps_by_series.setdefault(i["anilist_id"], set()).add(i["episode"])

    def needs_fetch(a):
        if str(a) in adult_known:
            return False
        st = status["series"].get(str(a))
        m = load(os.path.join(CACHE, "anilist", f"{a}.json"), None)
        if args.force or not st or m is None:
            return True
        if "isAdult" not in m:
            return True
        if ts - st.get("fetched", 0) < SERIES_TTL:
            return False
        cur = out["series"].get(str(a)) or {}
        if any(cur.get(f) in (None, []) for f in REFETCH_IF_MISSING):
            return True
        known = {x["episode"] for x in airing_schedule(m)}
        wanted = {X.episode_number(e) for e in eps_by_series.get(a, set())} - {None}
        return bool(wanted - known) or bool(m.get("_schedule_incomplete"))

    adult_known = set(status.get("adult") or [])
    missing_flag = [a for a in aids if str(a) not in adult_known and "isAdult" not in
                    (load(os.path.join(CACHE, "anilist", f"{a}.json"), None) or {})]
    if missing_flag and not args.no_network:
        flags = al.adult_flags(missing_flag)
        for a, fl in flags.items():
            p = os.path.join(CACHE, "anilist", f"{a}.json")
            m = load(p, None)
            if m is not None:
                m["isAdult"] = fl
                save(p, m)
    for a in aids:
        m = load(os.path.join(CACHE, "anilist", f"{a}.json"), None) or {}
        if m.get("isAdult") is True:
            adult_known.add(str(a))
    status["adult"] = sorted(adult_known, key=int)
    stale = [a for a in aids if needs_fetch(a)]
    if stale and not args.no_network:
        log.info("AniList: fetching %d series", len(stale))
        got = al.fetch(stale)
        for a, m in got.items():
            save(os.path.join(CACHE, "anilist", f"{a}.json"), m)
            status["series"][str(a)] = {"fetched": ts}
        missing = set(stale) - set(got)
        if missing:
            log.warning("AniList returned nothing for %s", sorted(missing))

    # ---- Jikan anime (score) per mal_id, refresh 24h, retry failures 6h
    malmap = {}
    for i in items:
        if i.get("mal_id"):
            malmap.setdefault(i["anilist_id"], i["mal_id"])
    if not args.no_network:
        for a in aids:
            mid = malmap.get(a)
            if not mid or str(a) in adult_known:
                continue
            st = status["jikan_anime"].get(str(mid), {})
            if not args.force and st.get("ok"):
                cached = load(os.path.join(CACHE, "jikan", f"anime_{mid}.json"), None)
                if cached is None or cached.get("score") is not None or ts - st.get("attempt", 0) < SERIES_TTL:
                    continue
            elif not args.force and ts - st.get("attempt", 0) < EP_RETRY:
                continue
            code, data = jk.get(f"/anime/{mid}")
            if jk.dead and code == "error":
                break
            status["jikan_anime"][str(mid)] = {"attempt": ts, "ok": code != "error"}
            if code == "ok":
                save(os.path.join(CACHE, "jikan", f"anime_{mid}.json"), data)

    # ---- Jikan per-episode
    if not args.no_network and not jk.dead:
        for i in items:
            mid = i.get("mal_id")
            if not mid or str(i["anilist_id"]) in adult_known or X.episode_number(i["episode"]) is None:
                continue
            key = f"{i['anilist_id']}:{i['episode']}"
            st = status["episodes"].get(key, {})
            if st.get("complete") and not args.force:
                continue
            if not args.force and ts - st.get("attempt", 0) < EP_RETRY:
                continue
            code, data = jk.get(f"/anime/{mid}/episodes/{i['episode']}")
            if jk.dead:
                break
            st = {"attempt": ts}
            if code == "ok" and data:
                save(os.path.join(CACHE, "jikan", f"ep_{mid}_{i['episode']}.json"), data)
                st["complete"] = bool(data.get("title") and data.get("title_japanese") and data.get("synopsis"))
            status["episodes"][key] = st

    # ---- TMDB / TVDB episode metadata
    keys = load_keys()
    try:
        ext_results = enrich_external(items, adult_known, keys, status, not args.no_network, ts, args.force)
    except Exception:
        log.exception("external: enrichment step failed; continuing with cached external data")
        ext_results = load(EXT_EP, {})

    # ---- build / merge
    def upd(dst, key, new):
        old = dst.get(key)
        cmp_old = {k: v for k, v in (old or {}).items() if k != "updated_at_utc"}
        if old is None or cmp_old != new:
            new["updated_at_utc"] = iso(now_utc())
            dst[key] = new
            return True
        return False

    renum_ids, renum_tol = R.load_config()
    hold_ids = R.load_holds()
    cr_ar = crunchyroll_ar_titles(doc, items)
    changed_s = changed_e = 0
    medias = {}
    for a in aids:
        try:
            if str(a) in adult_known:
                changed_s += upd(out["series"], str(a), minimal(SERIES_FIELDS, True))
                continue
            m = load(os.path.join(CACHE, "anilist", f"{a}.json"), None)
            if m is None:
                continue
            medias[a] = m
            mid = malmap.get(a)
            ja = load(os.path.join(CACHE, "jikan", f"anime_{mid}.json"), None) if mid else None
            rec = build_series(a, m, ja, tr)
            if str(a) in renum_ids or str(a) in hold_ids:  # before the change comparison (no updated_at flip-flop)
                try:
                    r = R.compute(a, rec["airing_schedule"], doc.get("episodes") or [], renum_ids, renum_tol,
                                  hold_ids, status.get("hold_status") or {})
                    rec["airing_schedule"] = r["schedule"]
                    rec["episode_numbering_source"] = r["numbering_source"]
                    rec["schedule_status"] = r["schedule_status"]
                except Exception:
                    log.exception("renumber/hold %s: error in build step; AniList schedule kept", a)
            else:
                rec["schedule_status"] = None
            if not rec.get("cover_url"):
                rec["cover_url"] = tmdb_poster(a, keys)
            changed_s += upd(out["series"], str(a), rec)
        except Exception:
            log.exception("series %s: error while building; continuing", a)
    for i in items:
        key = f"{i['anilist_id']}:{i['episode']}"
        try:
            if str(i["anilist_id"]) in adult_known:
                changed_e += upd(out["episodes"], key, minimal(EPISODE_FIELDS))
                continue
            mid = i.get("mal_id")
            jep = None
            if mid and X.episode_number(i["episode"]) is not None:
                jep = load(os.path.join(CACHE, "jikan", f"ep_{mid}_{i['episode']}.json"), None)
            m = medias.get(i["anilist_id"])
            ext = ext_results.get(key)
            if ext and ext.get("skipped"):
                ext = None
            changed_e += upd(out["episodes"], key,
                             build_episode(i, m, jep, tr, cr_ar.get(key), ext))
        except Exception:
            log.exception("episode %s: error while building; continuing", key)

    # ---- episode renumbering for series in renumber.json (local, from cache + tracker; every run)
    try:
        apply_renumbering(out, status, doc.get("episodes") or [], adult_known, upd)
    except Exception:
        log.exception("renumbering step failed; continuing with schedules as built")

    # strip stored data of adult series everywhere (cache + translation cache)
    for a in adult_known:
        p = os.path.join(CACHE, "anilist", f"{a}.json")
        if os.path.exists(p):
            os.remove(p)
        status["series"].pop(a, None)
    if adult_known:
        adult_titles = set()
        for a in adult_known:
            for i in items:
                if str(i["anilist_id"]) == a:
                    adult_titles.update(x for x in (i.get("title"), i.get("title_en")) if x)
        for k in [k for k, v in tr.cache.items() if any(t in (v.get("src") or "") for t in adult_titles)]:
            del tr.cache[k]
        save(TRANS, tr.cache)

    if jk.conn_fail >= 3 or (jk.dead and jk.ok == 0 and jk.conn_fail):
        status["jikan_down_at"] = ts
    save(OUT, out)
    save(STATUS, status)
    pend = sorted(tr.pending.values(), key=lambda x: (x["kind"], x["context"] or ""))
    save(PENDING, {"generated_at_utc": iso(now_utc()), "count": len(pend),
                   "instructions": "Fill cache/translations.json as {key: {\"ar\": <natural Arabic, no spoilers, or null>, \"kind\":..., \"src\":...}} then rerun enrich.py --no-network",
                   "items": pend})
    log.info("done: series=%d (changed %d) episodes=%d (changed %d) pending_translations=%d "
             "anilist ok/fail=%d/%d jikan ok/fail=%d/%d jikan_unreachable=%s",
             len(out["series"]), changed_s, len(out["episodes"]), changed_e, len(pend),
             al.ok, al.fail, jk.ok, jk.fail, jk.dead)
    return 0


if __name__ == "__main__":
    sys.exit(main())

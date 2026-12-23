#!/usr/bin/env python3
"""
crosscheck.py - multi-source episode-number cross-check for the anime tracker.

Pulls episode airings in a Riyadh (UTC+3) time window from every keyless source that
works from this box, maps them onto AniList ids (via Fribb / ARM mapping DBs, ids found
on AnimeSchedule pages, and strict title matching), compares episode numbers against the
AniList/AniChart baseline, and reports agreement counts and conflicts with explanations
(season vs absolute numbering, streaming one week ahead of JP TV, delayed dubs, reruns,
Syoboi/LiveChart franchise numbering...).

Usage:
  python3 crosscheck.py --date 2026-12-07                 # one Riyadh day
  python3 crosscheck.py --days 7                          # today + next 6 days (Riyadh)
  python3 crosscheck.py --from 2026-12-07T00:00 --to 2026-12-08T00:00
  python3 crosscheck.py --since-hours 1                   # hourly routine: episodes aired in the last hour
  optional: --update-record  (write results into episodes.json)
            --no-youtube     (skip per-show YouTube playlist feeds)
            --json-only      (don't print the text table)

Outputs: reports/crosscheck_<window>.json (+ printed summary). Never invents data: a source
that fails is reported in "source_status" and simply doesn't vote.
"""
import argparse, concurrent.futures as cf, gzip, html, json, os, re, sys, time, unicodedata
import urllib.request, urllib.error, urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone, date
from email.utils import parsedate_to_datetime

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(BASE, "cache")
REPORTS = os.path.join(BASE, "reports")
RECORD = os.path.join(BASE, "episodes.json")
RIYADH = timezone(timedelta(hours=3))
JST = timezone(timedelta(hours=9))
UTC = timezone.utc
UA = "Mozilla/5.0 (X11; Linux x86_64) anime-tracker-crosscheck/1.0"

SOURCE_INFO = {
    "anilist":       {"name": "AniList GraphQL (AniChart uses the same data)", "independent": False},
    "livechart":     {"name": "LiveChart.me schedule page", "independent": True},
    "syoboi":        {"name": "Syoboi Calendar (しょぼいカレンダー) JP TV/streaming", "independent": True},
    "crunchyroll":   {"name": "Crunchyroll RSS (crrss.netlify.app, ar-SA + en-US)", "independent": True},
    "simkl":         {"name": "Simkl calendar data file (data.simkl.in)", "independent": True},
    "tvmaze":        {"name": "TVmaze schedule (JP TV + web channels)", "independent": True},
    "animeschedule": {"name": "AnimeSchedule.net weekly timetable (HTML)", "independent": True},
    "bangumi":       {"name": "Bangumi (bgm.tv) v0 API episode lists", "independent": True},
    "youtube":       {"name": "YouTube playlist RSS (official / Ani-One / Muse playlists linked on AniList)", "independent": True},
    "hikka":         {"name": "Hikka (Ukrainian anime DB) schedule", "independent": True},
    "shikimori":     {"name": "Shikimori calendar", "independent": True},
}

# ----------------------------------------------------------------------------- http
import threading
_DL = threading.local()  # per-thread deadline for the current source fetch (set by build_tracker.run_cc)

def set_deadline(t):
    _DL.t = t

class SourceDeadline(Exception):
    pass

def check_deadline():
    """Raise SourceDeadline once the current source has used its time budget, so one slow source cannot stall the tracker."""
    t = getattr(_DL, "t", None)
    if t is not None and time.monotonic() > t:
        raise SourceDeadline("source time budget exhausted")

def http(url, data=None, headers=None, timeout=40, retries=2, method=None):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    last = None
    for i in range(retries + 1):
        check_deadline()
        try:
            req = urllib.request.Request(url, data=data, headers=h, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                chunks = []
                while True:  # read in pieces so the deadline is checked while a slow body arrives
                    check_deadline()
                    c = r.read1(65536)
                    if not c:
                        break
                    chunks.append(c)
                return b"".join(chunks)
        except SourceDeadline:
            raise
        except Exception as e:  # noqa
            last = e
            time.sleep(1.5 * (i + 1))
    raise last

def cached_download(url, path, max_age_days=7):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path) and (time.time() - os.path.getmtime(path)) < max_age_days * 86400:
        return path
    try:
        b = http(url, timeout=120)
        with open(path, "wb") as f:
            f.write(b)
    except Exception as e:
        if not os.path.exists(path):
            raise
        sys.stderr.write(f"[cache] refresh failed for {url}: {e}; using old copy\n")
    return path

# ----------------------------------------------------------------------------- text utils
_KANJI_NUM = {"〇": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}

def jp_num(s):
    s = unicodedata.normalize("NFKC", s)
    if s.isdigit():
        return int(s)
    # simple kanji numerals up to 99
    if "十" in s:
        a, _, b = s.partition("十")
        tens = _KANJI_NUM.get(a, 1) if a else 1
        ones = _KANJI_NUM.get(b, 0) if b else 0
        return tens * 10 + ones
    if len(s) == 1 and s in _KANJI_NUM:
        return _KANJI_NUM[s]
    return None

def norm(s):
    s = unicodedata.normalize("NFKC", html.unescape(s or "")).lower()
    return re.sub(r"[\W_]+", "", s)

SEASON_WORDS = re.compile(r"(season|第?\d+期|part|cour|クール|\d+(st|nd|rd|th))")

OFFICIAL_CHECKS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "official_checks.json")

def load_official_checks():
    try:
        return json.load(open(OFFICIAL_CHECKS_FILE))
    except Exception:
        return []

OFFICIAL_CHECKS = load_official_checks()

def official_hit(al, air, num):
    """Manually verified official-site numbering: cache/official_checks.json
    [{"anilist_id":..,"date_riyadh":"YYYY-MM-DD","official_episode":N,"note":"..."}]
    If a source shows the official number while the baseline differs, it is 'explained'."""
    if not air or not isinstance(num, int):
        return None
    d = air.astimezone(RIYADH).date().isoformat()
    for c in OFFICIAL_CHECKS:
        if c.get("anilist_id") == al and c.get("date_riyadh") == d and c.get("official_episode") == num:
            return f"يطابق الموقع الرسمي: {c.get('note', '')}"
    return None

def title_compatible(a, b):
    """strict-ish: equal after normalization, or one contains the other and the extra part is season-ish."""
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    short, long_ = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) >= 6 and long_.startswith(short):
        rest = long_[len(short):]
        return bool(SEASON_WORDS.search(rest)) or rest.isdigit()
    return False

def parse_ep_label(s):
    """'EP10' -> (10,10); 'EP19–20' -> (19,20); returns (None,None) if no number."""
    if s is None:
        return None, None
    s = unicodedata.normalize("NFKC", str(s))
    m = re.search(r"(\d+)\s*[–\-~〜]\s*(\d+)", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d+)(?:\.5)?", s)
    if m:
        n = int(m.group(1))
        return n, n
    return None, None

EP_PATTERNS = [
    re.compile(r"第\s*([0-9〇一二三四五六七八九十]+)\s*[話话]"),
    re.compile(r"#\s*(\d+)"),
    re.compile(r"\b(?:Episode|Ep\.?)\s*(\d+)", re.I),
    re.compile(r"\bS\d+E(\d+)\b", re.I),
]
NON_EPISODE_WORDS = re.compile(r"(予告|PV|preview|trailer|精華|highlight|shorts|#shorts|アフタートーク|ノンクレジット|CM|ティザー|teaser|lyric|ノンテロップ|振り返|総集編|マラソン|marathon|reaction|リアクション|同時視聴|live)", re.I)

def episode_from_video_title(t):
    t2 = unicodedata.normalize("NFKC", t or "")
    if NON_EPISODE_WORDS.search(t2):
        return None
    for p in EP_PATTERNS:
        m = p.search(t2)
        if m:
            return jp_num(m.group(1))
    return None

def iso(dt):
    return dt.astimezone(RIYADH).isoformat(timespec="minutes") if dt else None

# ----------------------------------------------------------------------------- mappings
class Maps:
    def __init__(self):
        fribb = json.load(open(cached_download(
            "https://raw.githubusercontent.com/Fribb/anime-lists/master/anime-list-full.json",
            os.path.join(CACHE, "fribb.json"))))
        arm = json.load(open(cached_download(
            "https://raw.githubusercontent.com/kawaiioverflow/arm/master/arm.json",
            os.path.join(CACHE, "arm.json"))))
        self.by_anilist = {}
        self.lc2al, self.mal2al, self.simkl2al, self.tvdb2al, self.kitsu2al, self.anidb2al = {}, {}, {}, {}, {}, {}
        self.syo2al = {}
        self.fribb_offset = {}
        for e in fribb:
            al = e.get("anilist_id")
            if not al:
                continue
            self.by_anilist[al] = e
            if e.get("livechart_id"):
                self.lc2al.setdefault(e["livechart_id"], set()).add(al)
            if e.get("mal_id"):
                self.mal2al.setdefault(e["mal_id"], set()).add(al)
            if e.get("simkl_id"):
                self.simkl2al.setdefault(e["simkl_id"], set()).add(al)
            if e.get("tvdb_id"):
                self.tvdb2al.setdefault(e["tvdb_id"], set()).add(al)
            if e.get("kitsu_id"):
                self.kitsu2al.setdefault(e["kitsu_id"], set()).add(al)
            if e.get("anidb_id"):
                self.anidb2al.setdefault(e["anidb_id"], set()).add(al)
            eo = e.get("episode_offset") or {}
            if isinstance(eo, dict):
                vals = {v for v in eo.values() if isinstance(v, int) and v > 0}
                if len(vals) == 1:
                    self.fribb_offset[al] = next(iter(vals))
        for e in arm:
            tid = e.get("syobocal_tid")
            if not tid:
                continue
            al = e.get("anilist_id")
            if not al and e.get("mal_id"):
                s = self.mal2al.get(e["mal_id"])
                al = next(iter(s)) if s and len(s) == 1 else None
            if al:
                self.syo2al.setdefault(int(tid), set()).add(al)
        # manual / learned caches
        self.lc_override = self._load("livechart_to_anilist.json")
        self.as_routes = self._load("animeschedule_routes.json")
        self.bgm_subjects = self._load("bangumi_subjects.json")
        self.cr_series = self._load("crunchyroll_series.json")

    @staticmethod
    def _load(name):
        p = os.path.join(CACHE, name)
        if os.path.exists(p):
            return json.load(open(p))
        return {}

    @staticmethod
    def save(name, obj):
        os.makedirs(CACHE, exist_ok=True)
        json.dump(obj, open(os.path.join(CACHE, name), "w"), ensure_ascii=False, indent=1)

    def one(self, s):
        return next(iter(s)) if s and len(s) == 1 else None

# ----------------------------------------------------------------------------- observation model
def obs(source, title, ep_lo, ep_hi=None, air=None, air_date=None, release="unknown",
        ids=None, **extra):
    o = {"source": source, "title": title, "ep": ep_lo, "ep_hi": ep_hi if ep_hi is not None else ep_lo,
         "air": air, "air_date": air_date, "release": release, "ids": ids or {}}
    o.update(extra)
    return o

# ----------------------------------------------------------------------------- sources
AL_QUERY = """query($p:Int,$a:Int,$b:Int){Page(page:$p,perPage:50){pageInfo{hasNextPage}
 airingSchedules(airingAt_greater:$a,airingAt_lesser:$b,sort:TIME){airingAt episode
  media{id idMal title{romaji english native} synonyms format countryOfOrigin episodes status
   startDate{year month day} externalLinks{site url}}}}}"""

def fetch_anilist(start, end):
    out = []
    p = 1
    while True:
        body = json.dumps({"query": AL_QUERY, "variables": {"p": p, "a": int(start.timestamp()) - 1,
                                                            "b": int(end.timestamp())}}).encode()
        j = json.loads(http("https://graphql.anilist.co", body, {"Content-Type": "application/json"}))
        if "errors" in j:
            raise RuntimeError(str(j["errors"])[:300])
        pg = j["data"]["Page"]
        for x in pg["airingSchedules"]:
            m = x["media"]
            yt = []
            for l in m.get("externalLinks") or []:
                u = l.get("url") or ""
                mm = re.search(r"youtube\.com/playlist\?list=([A-Za-z0-9_-]+)", u)
                if mm:
                    yt.append(mm.group(1))
            out.append(obs("anilist", m["title"]["romaji"], x["episode"],
                           air=datetime.fromtimestamp(x["airingAt"], UTC), release="original",
                           ids={"anilist": m["id"], "mal": m.get("idMal")},
                           titles=[t for t in [m["title"]["romaji"], m["title"]["english"], m["title"]["native"]] + (m.get("synonyms") or []) if t],
                           format=m.get("format"), country=m.get("countryOfOrigin"),
                           episode_total=m.get("episodes"), youtube_playlists=yt,
                           start_date=m.get("startDate")))
        if not pg["pageInfo"]["hasNextPage"]:
            break
        p += 1
        time.sleep(1)
    return out

def fetch_livechart(start, end):
    out = []
    d = start.astimezone(RIYADH).date() - timedelta(days=1)
    last = end.astimezone(RIYADH).date()
    seen = set()
    while d <= last:
        h = http(f"https://www.livechart.me/schedule?date={d.isoformat()}", timeout=60).decode("utf-8", "ignore")
        parts = re.split(r'(?=<time datetime="[^"]+" data-timeslot-target="time")', h)
        for p in parts[1:]:
            dt = re.search(r'<time datetime="([^"]+)"', p)
            if not dt:
                continue
            t = datetime.fromisoformat(dt.group(1))
            for a in re.finditer(r'data-anime-item-id="(\d+)" data-anime-item-romanized-native-title="([^"]*)"', p):
                seg = p[a.start():a.start() + 8000]
                lab = re.search(r'lc-timetable-anime-block__label[^>]*>\s*<strong>([^<]*)</strong>\s*·?\s*([^<]*)<', seg)
                eplab = html.unescape(lab.group(1)).strip() if lab else ""
                kind = html.unescape(lab.group(2)).strip() if lab else ""
                lo, hi = parse_ep_label(eplab)
                key = (int(a.group(1)), t.isoformat(), eplab)
                if key in seen:
                    continue
                seen.add(key)
                rel = "dub" if re.search(r"\bdub\b", kind, re.I) and not re.search(r"\bsub\b", kind, re.I) else "original"
                out.append(obs("livechart", html.unescape(a.group(2)), lo, hi, air=t, release=rel,
                               ids={"livechart": int(a.group(1))}, label=kind, ep_label=eplab))
        d += timedelta(days=7)
        time.sleep(1)
    return out

def fetch_syoboi(start, end):
    s = (start.astimezone(JST) - timedelta(hours=6)).strftime("%Y%m%d_%H%M%S")
    e = (end.astimezone(JST) + timedelta(hours=6)).strftime("%Y%m%d_%H%M%S")
    r = ET.fromstring(http(f"https://cal.syoboi.jp/db.php?Command=ProgLookup&Range={s}-{e}&JOIN=SubTitles", timeout=60))
    progs = []
    for it in r.iter("ProgItem"):
        progs.append({k: (it.findtext(k) or "") for k in ["PID", "TID", "ChID", "StTime", "EdTime", "Count", "SubTitle", "STSubTitle", "ProgComment", "Flag"]})
    tids = sorted({p["TID"] for p in progs}, key=int)
    T = {}
    for k in range(0, len(tids), 40):
        x = ET.fromstring(http("https://cal.syoboi.jp/db.php?Command=TitleLookup&TID=" + ",".join(tids[k:k + 40]), timeout=60))
        for it in x.iter("TitleItem"):
            subs = {}
            for line in (it.findtext("SubTitles") or "").split("\n"):
                m = re.match(r"\*(\d+)\*(.*)", line.strip())
                if m:
                    subs[int(m.group(1))] = m.group(2).strip()
            T[it.findtext("TID")] = {"title": it.findtext("Title"), "title_en": it.findtext("TitleEN"),
                                     "cat": it.findtext("Cat"), "subtitles": subs}
        time.sleep(0.5)
    c = ET.fromstring(http("https://cal.syoboi.jp/db.php?Command=ChLookup", timeout=60))
    C = {it.findtext("ChID"): it.findtext("ChName") for it in c.iter("ChItem")}
    out = []
    for p in progs:
        st = datetime.strptime(p["StTime"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=JST)
        t = T.get(p["TID"], {})
        flag = int(p["Flag"] or 0)
        cnt = p["Count"].strip()
        lo = hi = None
        rng = None
        if cnt.isdigit():
            lo = hi = int(cnt)
        else:
            lo, hi = parse_ep_label(p["SubTitle"])
            if lo is not None and hi is not None and hi > lo:
                rng = f"{lo}-{hi}"
        ep_title = p["STSubTitle"] or (t.get("subtitles", {}).get(lo) if lo is not None else "")
        rerun = bool(flag & 0x8) and bool(cnt.isdigit())
        marathon_block = bool(flag & 0x8) and not cnt.isdigit()
        out.append(obs("syoboi", t.get("title") or f"TID {p['TID']}", lo, hi, air=st,
                       release="rerun" if rerun else ("marathon_block" if marathon_block else "original"),
                       ids={"syoboi": int(p["TID"])},
                       channel=C.get(p["ChID"]), episode_title=ep_title, marathon=rng,
                       flag=flag, syoboi_first_broadcast=bool(flag & 0x2)))
    return out

CR_NS = {"cr": "https://www.crunchyroll.com/rss"}

def fetch_crunchyroll(start, end):
    out = []
    for loc in ("ar-SA", "en-US"):
        r = ET.fromstring(http(f"https://crrss.netlify.app/{loc}.xml"))
        for it in r.find("channel").findall("item"):
            pub = parsedate_to_datetime(it.findtext("pubDate"))
            epn = it.findtext("cr:episodeNumber", namespaces=CR_NS)
            lo, hi = parse_ep_label(epn)
            dubbed = (it.findtext("cr:isDubbed", namespaces=CR_NS) or "").lower() == "true"
            link = it.findtext("link") or ""
            m = re.search(r"/watch/([A-Z0-9]+)", link)
            eid = m.group(1) if m else link
            audio = eid[-4:] if len(eid) > 4 else ""
            out.append(obs("crunchyroll", it.findtext("cr:seriesTitle", namespaces=CR_NS), lo, hi, air=pub,
                           release="dub" if dubbed else "original",
                           ids={"cr_series": it.findtext("cr:seriesId", namespaces=CR_NS)},
                           season_title=it.findtext("cr:seasonTitle", namespaces=CR_NS),
                           episode_title=it.findtext("cr:episodeTitle", namespaces=CR_NS),
                           episode_title_locale=loc, audio=audio, link=link, feed_locale=loc,
                           cr_episode_id=eid))
    # dedupe ar/en duplicates of the same episode id
    ded = {}
    for o in out:
        k = o["cr_episode_id"]
        if k not in ded:
            ded[k] = o
        elif o["feed_locale"] == "en-US":
            ded[k]["episode_title_en"] = o["episode_title"]
    res = list(ded.values())
    for o in res:
        if o["feed_locale"] == "ar-SA" and "episode_title_en" not in o:
            o["episode_title_en"] = None
    return res

def fetch_simkl(start, end):
    months = set()
    d = start.astimezone(JST).date() - timedelta(days=1)
    while d <= end.astimezone(JST).date() + timedelta(days=1):
        months.add((d.year, d.month))
        d += timedelta(days=1)
    items = []
    today = datetime.now(RIYADH).date()
    # rolling file covers yesterday..+33 days; monthly archives cover whole months
    try:
        items += json.loads(http("https://data.simkl.in/calendar/anime.json", headers={"User-Agent": "anime-tracker-crosscheck/1.0"}))
    except Exception:
        pass
    for (y, m) in sorted(months):
        try:
            items += json.loads(http(f"https://data.simkl.in/calendar/{y}/{m:02d}/anime.json"))
        except Exception:
            pass
    out, seen = [], set()
    for x in items:
        ep = (x.get("episode") or {}).get("episode")
        key = (x["ids"].get("simkl_id"), x["date"], ep)
        if key in seen:
            continue
        seen.add(key)
        t = datetime.fromisoformat(x["date"])
        ids = {"simkl": x["ids"].get("simkl_id")}
        if x["ids"].get("mal"):
            ids["mal"] = int(x["ids"]["mal"])
        out.append(obs("simkl", x["title"], ep, air=t, release="original", ids=ids, anime_type=x.get("anime_type")))
    return out

def fetch_tvmaze(maps, baseline, start, end):
    out = []
    days = set()
    d = start.astimezone(UTC).date() - timedelta(days=1)
    while d <= end.astimezone(UTC).date() + timedelta(days=1):
        days.add(d)
        d += timedelta(days=1)
    for dd in sorted(days):
        for kind, url in (("jp", f"https://api.tvmaze.com/schedule?country=JP&date={dd}"),
                          ("web", f"https://api.tvmaze.com/schedule/web?date={dd}")):
            try:
                arr = json.loads(http(url))
            except Exception:
                continue
            for x in arr:
                sh = x.get("show") or (x.get("_embedded") or {}).get("show") or {}
                if not (sh.get("language") in ("Japanese", "Chinese") or "Anime" in (sh.get("genres") or [])):
                    continue
                t = datetime.fromisoformat(x["airstamp"]) if x.get("airstamp") else None
                tvdb = (sh.get("externals") or {}).get("thetvdb")
                out.append(obs("tvmaze", sh.get("name"), x.get("number"), air=t, release="original",
                               ids={"tvmaze_show": sh.get("id"), "tvdb": tvdb}, season=x.get("season"),
                               network=(sh.get("network") or {}).get("name") or (sh.get("webChannel") or {}).get("name"),
                               episode_title=x.get("name"), schedule_kind=kind))
    # Per-show episode lists (by TVDB id) for baseline titles: catches web/donghua entries not on the daily lists
    have = {(o["ids"].get("tvmaze_show"), o["air"], o["ep"]) for o in out}
    for b in baseline:
        tvdb = (maps.by_anilist.get(b["ids"]["anilist"]) or {}).get("tvdb_id")
        if not tvdb:
            continue
        try:
            show = json.loads(http(f"https://api.tvmaze.com/lookup/shows?thetvdb={tvdb}"))
            eps = json.loads(http(f"https://api.tvmaze.com/shows/{show['id']}/episodes"))
        except Exception:
            continue
        for x in eps:
            if not x.get("airstamp"):
                continue
            t = datetime.fromisoformat(x["airstamp"])
            if not (start - timedelta(days=2) <= t <= end + timedelta(days=2)):
                continue
            k = (show["id"], t, x.get("number"))
            if k in have:
                continue
            have.add(k)
            out.append(obs("tvmaze", show.get("name"), x.get("number"), air=t, release="original",
                           ids={"tvmaze_show": show["id"], "tvdb": tvdb, "anilist": b["ids"]["anilist"]},
                           season=x.get("season"), episode_title=x.get("name"), schedule_kind="show_episodes",
                           network=(show.get("network") or {}).get("name") or (show.get("webChannel") or {}).get("name")))
    return out

def _parse_as_page(h):
    res = []
    for b in re.split(r'(?=<div data-show-id=")', h)[1:]:
        m = re.match(r'<div data-show-id="([^"]+)" data-route="([^"]+)" data-episodes="([^"]*)" data-aired-episode="([^"]*)" data-aired-episode-low="([^"]*)"', b)
        if not m:
            continue
        t = re.search(r'<time datetime="([^"]+)"', b)
        ep = re.search(r'<span class="show-episode">([^<]*)</span>', b)
        at = re.search(r'data-air-type="([^"]*)"', b)
        title = re.search(r'<h2 class="show-title-bar">([^<]*)</h2>', b)
        tkey = re.search(r'data-title-key="([^"]*)"', b)
        streams = re.findall(r'aria-label="([^"]*?) stream page', b)
        dt = datetime.fromisoformat(t.group(1).replace("&#43;", "+")) if t else None
        lo, hi = parse_ep_label(ep.group(1) if ep else None)
        if lo is None and m.group(4).isdigit():
            lo = hi = int(m.group(4))
        air_type = (at.group(1) if at else "").lower()
        res.append(obs("animeschedule", html.unescape(title.group(1)) if title else html.unescape(tkey.group(1)) if tkey else m.group(2),
                       lo, hi, air=dt, release={"dub": "dub", "sub": "sub", "raw": "original"}.get(air_type, "unknown"),
                       ids={"animeschedule_route": m.group(2)}, air_type=air_type, streams=streams,
                       low_ep=int(m.group(5)) if m.group(5).isdigit() and int(m.group(5)) > 0 else None))
    return res

def fetch_animeschedule(maps, start, end):
    weeks = set()
    d = start.astimezone(RIYADH).date()
    while d <= end.astimezone(RIYADH).date():
        ic = d.isocalendar()
        weeks.add((ic[0], ic[1]))
        d += timedelta(days=1)
    out = []
    for (y, w) in sorted(weeks):
        h = http(f"https://animeschedule.net/?year={y}&week={w}", timeout=60).decode("utf-8", "ignore")
        wk = re.search(r'data-week="(\d+)"', h)
        if wk and int(wk.group(1)) != w:
            continue  # site redirected to current week -> requested week not available
        out += _parse_as_page(h)
    # resolve routes -> anilist ids using cached map, fetching show pages for unknown routes
    routes = sorted({o["ids"]["animeschedule_route"] for o in out})
    changed = False
    for r in routes:
        if r in maps.as_routes:
            continue
        try:
            h = http(f"https://animeschedule.net/anime/{r}", timeout=40).decode("utf-8", "ignore")
        except Exception:
            continue
        al = re.search(r'anilist\.co/anime/(\d+)', h)
        mal = re.search(r'myanimelist\.net/anime/(\d+)', h)
        adb = re.search(r'anidb\.net/anime/(\d+)', h)
        maps.as_routes[r] = {"anilist": int(al.group(1)) if al else None,
                             "mal": int(mal.group(1)) if mal else None,
                             "anidb": int(adb.group(1)) if adb else None}
        changed = True
        time.sleep(0.7)
    if changed:
        maps.save("animeschedule_routes.json", maps.as_routes)
    for o in out:
        m = maps.as_routes.get(o["ids"]["animeschedule_route"]) or {}
        if m.get("anilist"):
            o["ids"]["anilist"] = m["anilist"]
        if m.get("mal"):
            o["ids"]["mal"] = m["mal"]
    return out

def _bgm_search(q):
    body = json.dumps({"keyword": q, "filter": {"type": [2]}, "limit": 10}).encode()
    j = json.loads(http("https://api.bgm.tv/v0/search/subjects", body,
                        {"Content-Type": "application/json", "User-Agent": "abdulaziz/anime-tracker-crosscheck"}))
    return j.get("data") or []

_BGM_EP_CACHE = os.path.join(CACHE, "bangumi_episodes.json")
_BGM_EP_TTL = 6 * 3600   # episode lists change at most weekly; re-reading every subject on every run made Bangumi take >20 min
_bgm_ep_mem = None

def _bgm_episodes(sid):
    global _bgm_ep_mem
    if _bgm_ep_mem is None:
        try:
            _bgm_ep_mem = json.load(open(_BGM_EP_CACHE))
        except Exception:
            _bgm_ep_mem = {}
    c = _bgm_ep_mem.get(str(sid))
    if c and time.time() - c.get("t", 0) < _BGM_EP_TTL:
        return c["eps"]
    try:
        j = json.loads(http(f"https://api.bgm.tv/v0/episodes?subject_id={sid}&limit=1000",
                            headers={"User-Agent": "abdulaziz/anime-tracker-crosscheck"}))
    except SourceDeadline:
        if c:
            return c["eps"]   # budget exhausted: an older copy is better than nothing
        raise
    except Exception:
        if c:
            return c["eps"]
        raise
    eps = [e for e in j.get("data") or [] if e.get("type") == 0]
    _bgm_ep_mem[str(sid)] = {"t": time.time(), "eps": eps}
    return eps

def save_bgm_episode_cache():
    if _bgm_ep_mem is None:
        return
    keep = {k: v for k, v in _bgm_ep_mem.items() if time.time() - v.get("t", 0) < 3 * 86400}
    try:
        os.makedirs(CACHE, exist_ok=True)
        json.dump(keep, open(_BGM_EP_CACHE + ".tmp", "w"))
        os.replace(_BGM_EP_CACHE + ".tmp", _BGM_EP_CACHE)
    except Exception:
        pass

def fetch_bangumi(maps, baseline, start, end):
    out = []
    changed = False
    d0 = (start.astimezone(JST) - timedelta(days=1)).date()
    d1 = (end.astimezone(JST) + timedelta(days=1)).date()
    partial = False
    for b in baseline:
        try:
            al = b["ids"]["anilist"]
            sid = maps.bgm_subjects.get(str(al))
            titles = b.get("titles") or [b["title"]]
            if not sid:
                cands = []
                for q in [t for t in titles if t][:3]:
                    try:
                        cands += _bgm_search(q)
                    except Exception as _e:
                        if isinstance(_e, SourceDeadline):
                            raise
                        pass
                def covers(c):
                    try:
                        eps = _bgm_episodes(c["id"])
                    except Exception as _e:
                        if isinstance(_e, SourceDeadline):
                            raise
                        return False
                    for e in eps:
                        ad = e.get("airdate") or ""
                        if len(ad) == 10 and d0.isoformat() <= ad <= d1.isoformat():
                            return True
                    return False
                best = None
                tset = {norm(t) for t in titles}
                seen_ids = set()
                uniq = []
                for c in cands:
                    if c["id"] not in seen_ids:
                        seen_ids.add(c["id"])
                        uniq.append(c)
                exact = [c for c in uniq if norm(c.get("name")) in tset or norm(c.get("name_cn")) in tset]
                for c in exact:
                    if covers(c):
                        best = c
                        break
                if not best:
                    # franchise split on Bangumi (e.g. 仙逆 -> 仙逆 年番3): subject whose episodes
                    # carry ep or 'sort' (absolute) equal to the baseline episode on a nearby date
                    for c in uniq[:10]:
                        try:
                            eps = _bgm_episodes(c["id"])
                        except Exception as _e:
                            if isinstance(_e, SourceDeadline):
                                raise
                            continue
                        for e in eps:
                            ad = e.get("airdate") or ""
                            if len(ad) == 10 and d0.isoformat() <= ad <= d1.isoformat() and b["ep"] in (e.get("ep"), e.get("sort")):
                                best = c
                                break
                        if best:
                            break
                if not best and exact:
                    best = exact[0]
                if best:
                    sid = best["id"]
                    maps.bgm_subjects[str(al)] = sid
                    changed = True
            if not sid:
                continue
            try:
                eps = _bgm_episodes(sid)
            except Exception as _e:
                if isinstance(_e, SourceDeadline):
                    raise
                continue
            for e in eps:
                ad = e.get("airdate") or ""
                if len(ad) != 10:
                    continue
                if not (d0.isoformat() <= ad <= d1.isoformat()):
                    continue
                out.append(obs("bangumi", b["title"], e.get("ep"), air=None, air_date=ad, release="original",
                               ids={"anilist": al, "bangumi": sid}, sort=e.get("sort"),
                               episode_title=e.get("name")))
        except SourceDeadline:
            partial = True
            break
    if changed:
        maps.save("bangumi_subjects.json", maps.bgm_subjects)
    save_bgm_episode_cache()
    if partial:
        sys.stderr.write("[bangumi] time budget exhausted; returning partial result (%d observations)\n" % len(out))
    return out

YT_NS = {"a": "http://www.w3.org/2005/Atom"}

def fetch_youtube(baseline, start, end):
    out = []
    for b in baseline:
        for pl in b.get("youtube_playlists") or []:
            try:
                r = ET.fromstring(http(f"https://www.youtube.com/feeds/videos.xml?playlist_id={pl}"))
            except Exception:
                continue
            pl_title = r.findtext("a:title", namespaces=YT_NS)
            for e in r.findall("a:entry", namespaces=YT_NS):
                t = e.findtext("a:title", namespaces=YT_NS) or ""
                pub = datetime.fromisoformat(e.findtext("a:published", namespaces=YT_NS))
                n = episode_from_video_title(t)
                if n is None:
                    continue
                out.append(obs("youtube", pl_title or b["title"], n, air=pub, release="original",
                               ids={"anilist": b["ids"]["anilist"], "playlist": pl}, video_title=t))
    return out

def fetch_hikka(start, end):
    out = []
    for p in range(1, 8):
        j = json.loads(http(f"https://api.hikka.io/schedule/anime?page={p}&size=100", b"{}",
                            {"Content-Type": "application/json"}, method="POST"))
        for x in j.get("list") or []:
            a = x.get("anime") or {}
            t = datetime.fromtimestamp(x["airing_at"], UTC)
            ids = {}
            if a.get("mal_id"):
                ids["mal"] = a["mal_id"]
            out.append(obs("hikka", a.get("title_en") or a.get("title_ja") or a.get("title_native"), x.get("episode"),
                           air=t, release="original", ids=ids, native=a.get("title_native")))
        if p >= (j.get("pagination") or {}).get("pages", 1):
            break
    return out

def fetch_shikimori(start, end):
    arr = json.loads(http("https://shikimori.io/api/calendar"))
    out = []
    for x in arr:
        a = x.get("anime") or {}
        nxt = datetime.fromisoformat(x["next_episode_at"]) if x.get("next_episode_at") else None
        ne = x.get("next_episode")
        aired = a.get("episodes_aired")
        ids = {"mal": a["id"]} if a.get("id") else {}
        # the calendar's "next" entry
        if nxt:
            out.append(obs("shikimori", a.get("name"), ne, air=nxt, release="original", ids=ids, kind="next"))
        # implied previous weekly airing (only if consecutive numbering and ~weekly)
    return out

# ----------------------------------------------------------------------------- matching
def resolve_ids(o, maps, baseline):
    """attach anilist id to an observation using ids and strict title matching"""
    ids = o["ids"]
    if ids.get("anilist"):
        return ids["anilist"], "id"
    if o["source"] == "livechart" and str(ids.get("livechart")) in maps.lc_override:
        al_l = maps.lc_override[str(ids["livechart"])]
        # validate the learned link by title (a wrong link was learned once: "He Does a Body Good" -> Zhen Hun Jie 5)
        bts = []
        for b in baseline:
            if b["ids"]["anilist"] == al_l:
                bts = b.get("titles") or [b["title"]]
        if bts and any(title_compatible(o.get("title") or "", bt) for bt in bts):
            return al_l, "learned_livechart_map"
    if ids.get("livechart") and maps.one(maps.lc2al.get(ids["livechart"])):
        return maps.one(maps.lc2al[ids["livechart"]]), "fribb_livechart"
    if ids.get("syoboi") and maps.one(maps.syo2al.get(ids["syoboi"])):
        return maps.one(maps.syo2al[ids["syoboi"]]), "arm_syobocal"
    if ids.get("simkl") and maps.one(maps.simkl2al.get(ids["simkl"])):
        return maps.one(maps.simkl2al[ids["simkl"]]), "fribb_simkl"
    if ids.get("mal") and maps.one(maps.mal2al.get(int(ids["mal"]))):
        return maps.one(maps.mal2al[int(ids["mal"])]), "mal_id"
    if ids.get("tvdb") and maps.one(maps.tvdb2al.get(ids["tvdb"])):
        return maps.one(maps.tvdb2al[ids["tvdb"]]), "fribb_tvdb"
    # title matching against baseline titles
    names = [o.get("title")] + ([o.get("native")] if o.get("native") else [])
    hits = set()
    for b in baseline:
        for bt in b.get("titles") or [b["title"]]:
            for n in names:
                if n and bt and title_compatible(n, bt):
                    hits.add(b["ids"]["anilist"])
    if len(hits) == 1:
        return next(iter(hits)), "title"
    return None, None

def in_window(o, start, end):
    if o.get("air"):
        return start <= o["air"] < end
    if o.get("air_date"):
        d = date.fromisoformat(o["air_date"])
        # date-only (Bangumi, JST dates): include if the JST date overlaps the window
        js = datetime(d.year, d.month, d.day, tzinfo=JST)
        return js < end and js + timedelta(days=1) > start
    return False

def near(o, b, before_h=30, after_h=8):
    """observation is 'about' the baseline airing if it lies within [baseline-before_h, baseline+after_h].
    Asymmetric on purpose: regional/delayed TV broadcasts of the SAME episode happen days later, while
    the next episode is ~7 days later. Reruns / marathon blocks never match."""
    if o.get("release") in ("rerun", "marathon_block"):
        return False
    if o.get("air") and b.get("air"):
        dt = (o["air"] - b["air"]).total_seconds() / 3600
        return -before_h <= dt <= after_h
    if o.get("air_date") and b.get("air"):
        d = date.fromisoformat(o["air_date"])
        bd = b["air"].astimezone(JST).date()
        return -1 <= (d - bd).days <= 0 or (d - bd).days == 1 and b["air"].astimezone(JST).hour >= 18
    return False

# ----------------------------------------------------------------------------- comparison
def compare(baseline, observations, maps, start, end):
    results = []
    learned_lc = {}
    # group observations by anilist id
    by_al = {}
    unresolved = []
    for o in observations:
        al, how = resolve_ids(o, maps, baseline)
        o["match_method"] = how
        if al is None:
            unresolved.append(o)
            continue
        o["anilist_id"] = al
        by_al.setdefault(al, []).append(o)

    for b in baseline:
        al = b["ids"]["anilist"]
        base_ep = b["ep"]
        cand = [o for o in by_al.get(al, []) if near(o, b)]
        # Drop neighbouring instalments: an observation on an earlier day whose number is lower than the
        # baseline (previous episode), or on a later day with a higher number (next episode).
        # Same-episode observations on an earlier day (donghua time-zone differences) are kept.
        def _obs_dt(o):
            if o.get("air"):
                return o["air"]
            if o.get("air_date"):
                d = date.fromisoformat(o["air_date"])
                return datetime(d.year, d.month, d.day, 12, 0, tzinfo=JST)
            return None
        kept = []
        for o in cand:
            odt = _obs_dt(o)
            if odt and b.get("air") and isinstance(o.get("ep"), int) and o["release"] != "dub":
                dh = (odt - b["air"]).total_seconds() / 3600
                nums = {o["ep"], o.get("ep_hi")} | ({o["sort"]} if o.get("sort") is not None else set())
                if dh < -14 and all(n is not None and n < base_ep for n in nums):
                    o["dropped_reason"] = "previous_instalment"
                    continue
                if dh > 14 and all(n is not None and n > base_ep for n in nums):
                    o["dropped_reason"] = "next_instalment"
                    continue
            kept.append(o)
        cand = kept
        # learned livechart mapping: LiveChart lists some sequels under the first season's page
        if not any(o["source"] == "livechart" for o in cand):
            for o in observations:
                if o["source"] != "livechart" or o.get("anilist_id") == al:
                    continue
                if o.get("anilist_id") is not None and o.get("match_method") in ("fribb_livechart",):
                    # mapped to another AniList entry: accept only if titles are franchise-compatible
                    other = o.get("title")
                    if not any(title_compatible(other, bt) for bt in (b.get("titles") or [])):
                        continue
                elif o.get("anilist_id") is not None:
                    continue
                # a shared episode number alone is not enough: the titles must be franchise-compatible
                if near(o, b, 24) and any(title_compatible(o["title"], bt) for bt in (b.get("titles") or [])):
                    oo = dict(o)
                    oo["anilist_id"] = al
                    oo["match_method"] = "learned_livechart_franchise"
                    cand.append(oo)
                    learned_lc[str(o["ids"]["livechart"])] = al
        # bangumi numbering offset (season vs absolute)
        fribb_offset = maps.fribb_offset.get(al) if hasattr(maps, "fribb_offset") else None
        bg = [o for o in cand if o["source"] == "bangumi"]
        abs_equiv = set()
        season_equiv = set()
        bg_info = None
        bg_offset = None
        for o in bg:
            if o.get("sort") is not None and o["ep"] is not None and o["sort"] != o["ep"]:
                bg_offset = o["sort"] - o["ep"]
        for o in bg:
            if o.get("sort") is not None and o["ep"] is not None and o["sort"] != o["ep"]:
                if o["ep"] == base_ep:
                    abs_equiv.add(o["sort"])
                    bg_info = f"Bangumi: الموسم الحلقة {o['ep']} = الترقيم التراكمي {o['sort']}"
                elif o["sort"] == base_ep:
                    season_equiv.add(o["ep"])
                    bg_info = f"Bangumi: الترقيم التراكمي {o['sort']} = داخل الموسم الحلقة {o['ep']}"

        per_source = {}
        for o in cand:
            per_source.setdefault(o["source"], []).append(o)

        src_report = {}
        agree_sources, conflict_sources, explained_sources = [], [], []
        notes = []

        for src, lst in per_source.items():
            originals = [o for o in lst if o["release"] != "dub"]
            dubs = [o for o in lst if o["release"] == "dub"]
            entry = {"observations": []}
            verdicts = set()
            # merge duplicate observations (same episode / release / channel / air type)
            merged = {}
            for o in lst:
                k = (o["ep"], o["ep_hi"], o["release"], o.get("channel"), o.get("air_type"), o.get("kind"))
                if k in merged:
                    if o.get("audio") and o["audio"] not in merged[k].setdefault("_audios", [merged[k].get("audio")] if merged[k].get("audio") else []):
                        merged[k]["_audios"].append(o["audio"])
                    continue
                merged[k] = dict(o)
            lst = list(merged.values())
            for o in lst:
                e_lo, e_hi = o["ep"], o["ep_hi"]
                v = None
                expl = None
                in_range = e_lo is not None and e_lo <= base_ep <= (e_hi or e_lo)
                if o.get("marathon"):
                    v = "info"
                    expl = f"بث مجمع لحلقات {o['marathon']}"
                elif in_range:
                    v = "agree"
                elif e_lo is None:
                    v = "no_number"
                elif o["release"] == "dub":
                    v = "dub_different"
                    expl = f"نسخة مدبلجة متأخرة (الحلقة {e_lo})"
                elif o["release"] == "rerun":
                    v = "rerun_different"
                    expl = f"إعادة بث للحلقة {e_lo}"
                elif e_lo in abs_equiv:
                    v = "explained"
                    expl = f"ترقيم تراكمي: {e_lo} = الحلقة {base_ep} داخل الموسم"
                elif e_lo in season_equiv:
                    v = "explained"
                    expl = f"ترقيم داخل الموسم: {e_lo} = التراكمي {base_ep}"
                elif bg_offset and e_lo is not None and e_lo - bg_offset == base_ep and o["source"] != "bangumi":
                    v = "explained"
                    expl = f"ترقيم تراكمي: {e_lo} − {bg_offset} = الحلقة {base_ep} داخل الموسم (حسب Bangumi)"
                elif bg_offset and e_lo is not None and e_lo + bg_offset == base_ep and o["source"] != "bangumi":
                    v = "explained"
                    expl = f"ترقيم داخل الموسم: {e_lo} + {bg_offset} = التراكمي {base_ep} (حسب Bangumi)"
                elif fribb_offset and e_lo is not None and (e_lo - fribb_offset == base_ep or e_lo + fribb_offset == base_ep):
                    v = "explained"
                    if e_lo > base_ep:
                        expl = f"ترقيم تراكمي: {e_lo} − {fribb_offset} = الحلقة {base_ep} داخل الجزء/الموسم (حسب Fribb episode_offset)"
                    else:
                        expl = f"ترقيم داخل الجزء: {e_lo} + {fribb_offset} = التراكمي {base_ep} (حسب Fribb episode_offset)"
                elif official_hit(al, b.get("air"), e_lo):
                    oc_ = [c for c in OFFICIAL_CHECKS if c.get("anilist_id") == al and e_lo == c.get("official_episode")]
                    eq_ = oc_[0].get("baseline_equivalent", oc_[0].get("official_episode")) if oc_ else None
                    if eq_ == base_ep:
                        v = "explained"
                    else:
                        v = "conflict_official_confirms_source"
                    expl = official_hit(al, b.get("air"), e_lo)
                elif o["source"] == "shikimori":
                    v = "unreliable"
                    expl = f"Shikimori يعرض الحلقة القادمة فقط في تقويمه، فرقمها غير موثوق للمطابقة (الحلقة {e_lo}) — لا يُحتسب"
                elif o["source"] == "bangumi" and o.get("sort") is not None and o["sort"] in abs_equiv:
                    v = "explained"
                    expl = f"Bangumi: داخل الموسم {e_lo} / تراكمي {o['sort']} — {o['sort']} يطابق الترقيم التراكمي المقابل للحلقة {base_ep} (الفرق بين ترقيم التلفزيون والمنصات)"
                elif o["source"] == "livechart" and o.get("match_method", "").startswith("learned_livechart") and \
                        not any(norm(o.get("title") or "") == norm(bt) for bt in (b.get("titles") or [b["title"]])) and \
                        e_lo is not None and e_lo > base_ep:
                    v = "franchise_cumulative"
                    expl = (f"LiveChart يدرج السلسلة كاملة في صفحة واحدة ({o.get('title')}) ويرقّم تراكمياً: {e_lo} "
                            f"مقابل {base_ep} داخل الموسم — لا يوجد مصدر يعطي فرق الترقيم، فلا يُحتسب كتعارض ولا كتأييد")
                elif o["source"] == "tvmaze" and (o.get("season") or 1) > 1 and e_lo is not None and e_lo != base_ep:
                    v = "tvmaze_season_numbering"
                    expl = f"TVmaze يستخدم ترقيم المواسم: S{o.get('season')}E{e_lo} (لا يُحتسب كتعارض ولا كتأييد لأن التحويل غير مؤكد)"
                elif o["source"] == "bangumi" and o.get("sort") == base_ep:
                    v = "explained"
                    expl = f"Bangumi ep {e_lo} / sort {o.get('sort')} (تراكمي)"
                else:
                    v = "conflict"
                if o["source"] == "hikka":
                    pass
                od = {"ep": e_lo if e_lo == e_hi else f"{e_lo}-{e_hi}", "verdict": v, "release": o["release"],
                      "air_riyadh": iso(o.get("air")) if o.get("air") else o.get("air_date"),
                      "title": o.get("title")}
                for k in ("channel", "episode_title", "episode_title_en", "air_type", "label", "network", "season",
                          "sort", "kind", "video_title", "marathon", "match_method", "audio", "_audios"):
                    if o.get(k) not in (None, "", []):
                        od[k] = o[k]
                if expl:
                    od["explanation"] = expl
                entry["observations"].append(od)
                verdicts.add((v, o["release"]))
            # source-level verdict
            vs = [x[0] for x in verdicts if x[1] != "dub"]
            if "agree" in vs:
                sv = "agree"
                if "conflict" in vs:
                    sv = "agree_with_other_numbers"
            elif "explained" in vs:
                sv = "explained"
            elif "conflict" in vs or "conflict_official_confirms_source" in vs:
                sv = "conflict"
            elif vs:
                sv = vs[0]
            else:
                sv = "dub_only"
            # minority rule: if this source shows the baseline number AND a different one, while >=2 other
            # independent sources agree with the baseline and none agrees with the other number,
            # the other number is the source's own inconsistency (data error / different schedule).
            if sv == "agree_with_other_numbers" and src != "syoboi":
                others = set()
                for o2 in lst:
                    if isinstance(o2["ep"], int) and o2["release"] == "original" and not (o2["ep"] <= base_ep <= (o2["ep_hi"] or o2["ep"])):
                        others.add(o2["ep"])
                supporters = 1  # baseline
                other_support = {}
                for s2, l2 in per_source.items():
                    if s2 == src or not SOURCE_INFO.get(s2, {}).get("independent", True):
                        continue
                    nums2 = set()
                    for o2 in l2:
                        if o2["release"] == "original" and isinstance(o2["ep"], int):
                            nums2.add(o2["ep"])
                            if o2.get("sort") is not None:
                                nums2.add(o2["sort"])
                    if base_ep in nums2:
                        supporters += 1
                    for n2 in others & nums2:
                        other_support[n2] = other_support.get(n2, 0) + 1
                if supporters >= 3 and all(other_support.get(n2, 0) == 0 for n2 in others):
                    sv = "agree_minor_inconsistency"
                    entry["minor_inconsistency"] = sorted(others)
            entry["verdict"] = sv
            src_report[src] = entry
            if SOURCE_INFO.get(src, {}).get("independent", True):
                if sv in ("agree", "agree_with_other_numbers", "agree_minor_inconsistency"):
                    agree_sources.append(src)
                if sv == "explained":
                    explained_sources.append(src)
                if sv in ("conflict", "agree_with_other_numbers", "conflict_official_confirms_source"):
                    conflict_sources.append(src)
        if bg_info:
            notes.append(bg_info)
        total_agree = 1 + len(agree_sources) + len(explained_sources)  # +1 = AniList baseline
        results.append({
            "anilist_id": al, "mal_id": b["ids"].get("mal"), "title": b["title"],
            "air_riyadh": iso(b["air"]), "episode_anilist": base_ep,
            "agreement_count": total_agree,
            "agreeing_sources": ["anilist"] + sorted(agree_sources),
            "explained_numbering_sources": sorted(explained_sources),
            "conflicting_sources": sorted(conflict_sources),
            "sources": src_report,
            "notes": notes,
        })
    if learned_lc:
        cur = maps.lc_override
        cur.update(learned_lc)
        maps.save("livechart_to_anilist.json", cur)
    return results, unresolved

def classify(r):
    """overall status of one episode after the multi-source check"""
    oc = r.get("official_check") or {}
    if oc.get("result") == "baseline_wrong":
        return "baseline_number_wrong_per_official_site"
    if r.get("majority_against_baseline"):
        return "majority_of_sources_disagree_needs_review"
    if r["conflicting_sources"]:
        if r["agreement_count"] >= 3:
            return "verified_3plus_with_explained_or_minor_conflict"
        return "conflict_needs_review"
    if r["agreement_count"] >= 3:
        return "verified_3plus_sources"
    if r["agreement_count"] == 2:
        return "verified_2_sources"
    return "single_source_only"

# ----------------------------------------------------------------------------- record update
def update_record(results, window_label):
    if not os.path.exists(RECORD):
        return 0
    d = json.load(open(RECORD))
    n = 0
    now = datetime.now(RIYADH).isoformat(timespec="minutes")
    for e in d["episodes"]:
        t = datetime.fromisoformat(e["air_time_utc"].replace("Z", "+00:00"))
        for r in results:
            rt = datetime.fromisoformat(r["air_riyadh"])
            if e["anilist_id"] == r["anilist_id"] and abs((t - rt).total_seconds()) < 6 * 3600:
                e["multi_source_check"] = {
                    "checked_at_riyadh": now,
                    "agreement_count": r["agreement_count"],
                    "agreeing_sources": r["agreeing_sources"],
                    "explained_numbering_sources": r["explained_numbering_sources"],
                    "conflicting_sources": r["conflicting_sources"],
                    "per_source": {s: {"verdict": v["verdict"],
                                       "episodes": sorted({str(o["ep"]) + ("" if o["release"] == "original" else f" ({o['release']})") + (f" [{o['channel']}]" if o.get("channel") else "") for o in v["observations"]})}
                                   for s, v in r["sources"].items()},
                    "notes": r["notes"] + r.get("explanations", []),
                }
                if r.get("official_check"):
                    e["multi_source_check"]["official_check"] = r["official_check"]
                e["multi_source_check"]["status"] = classify(r)
                n += 1
    srcs = d.setdefault("sources", {})
    srcs["multi_source_crosscheck"] = "crosscheck.py: LiveChart, Syoboi, Crunchyroll RSS, Simkl, TVmaze, AnimeSchedule.net, Bangumi, YouTube playlists, Hikka, Shikimori (+ AniList baseline). See SOURCES.md"
    tmp = RECORD + ".tmp"
    json.dump(d, open(tmp, "w"), ensure_ascii=False, indent=1)
    os.replace(tmp, RECORD)
    return n

# ----------------------------------------------------------------------------- explanations
def add_explanations(results):
    for r in results:
        ex = []
        for src, v in r["sources"].items():
            for o in v["observations"]:
                if o["verdict"] in ("conflict",) or (o["verdict"] == "agree" and v["verdict"] == "agree_with_other_numbers"):
                    pass
                if o.get("explanation"):
                    t = f"{src}: {o['explanation']}"
                    if t not in ex:
                        ex.append(t)
        # pattern: Syoboi lists two different counts on different channels on the same day.
        # If the higher one equals the baseline and streaming platforms agree with it, the lower one is
        # the Japanese TV broadcast running behind the streaming release.
        sy = r["sources"].get("syoboi")
        streaming_srcs = {"crunchyroll", "youtube", "animeschedule", "livechart", "simkl", "tvmaze"}
        if sy:
            counts = {}
            for o in sy["observations"]:
                if isinstance(o["ep"], int):
                    counts.setdefault(o["ep"], set()).add(o.get("channel") or "?")
            if len(counts) > 1:
                parts = [f"الحلقة {k}: {' / '.join(sorted(c))}" for k, c in sorted(counts.items())]
                msg = "Syoboi يعرض أكثر من رقم لنفس اليوم على قنوات مختلفة (" + "؛ ".join(parts) + ")"
                base = r["episode_anilist"]
                lower = [k for k in counts if k < base]
                stream_agree = [s for s in r["agreeing_sources"] if s in streaming_srcs]
                if base in counts and lower and stream_agree:
                    tv_ch = sorted(set().union(*[counts[k] for k in lower]))
                    st_ch = sorted(counts[base])
                    diff = base - max(lower)
                    msg += (f". التفسير المرجّح: القنوات ({' / '.join(tv_ch)}) تبث الحلقة {max(lower)} "
                            f"بينما القنوات ({' / '.join(st_ch)}) تبث الحلقة {base} في نفس اليوم (فرق {diff} حلقة؛ غالباً بث أرضي/فضائي "
                            f"متأخر عن بث المنصات أو قناة أخرى)؛ المصادر المستقلة ({', '.join(stream_agree)}) تعرض الحلقة {base}")
                ex.append(msg)
        bg = r["sources"].get("bangumi")
        if bg and bg["verdict"] == "conflict":
            beps = sorted({o["ep"] for o in bg["observations"] if isinstance(o["ep"], int)})
            sy_lower = []
            if sy:
                sy_lower = [o for o in sy["observations"] if isinstance(o["ep"], int) and o["ep"] in beps and o["ep"] != r["episode_anilist"]]
            if sy_lower:
                ex.append(f"Bangumi يعرض الحلقة {beps} في هذا التاريخ، وهو نفس رقم البث التلفزيوني في Syoboi "
                          f"({' / '.join(sorted({o.get('channel') or '?' for o in sy_lower}))}) → Bangumi يتبع جدول التلفزيون وليس المنصات")
        # drop the generic Bangumi numbering note when the per-source explanation already says it
        r["notes"] = [n for n in r["notes"] if not (n.startswith("Bangumi:") and any(e.startswith("bangumi: ترقيم") or e.startswith("livechart: ترقيم") for e in ex))]
        # sources that disagree with the baseline but agree with EACH OTHER (majority against the baseline)
        base = r["episode_anilist"]
        against = {}
        for src in r["conflicting_sources"]:
            v = r["sources"][src]
            if v["verdict"] != "conflict":
                continue  # source also lists the baseline number (e.g. Syoboi: streaming channel vs TV channel)
            for o in v["observations"]:
                if o["release"] != "original" or not isinstance(o["ep"], int) or o["ep"] == base:
                    continue
                against.setdefault(o["ep"], set()).add(src)
        r["sources_against_baseline"] = {str(k): sorted(v) for k, v in sorted(against.items())}
        maj = [(k, v) for k, v in against.items() if len(v) >= 2]
        if maj:
            k, v = max(maj, key=lambda kv: len(kv[1]))
            ex.append(f"تنبيه: {len(v)} مصادر مستقلة ({', '.join(sorted(v))}) تعرض الحلقة {k} بدل {base} — "
                      f"قد يكون رقم AniList نفسه غير دقيق؛ يحتاج مراجعة يدوية")
        r["majority_against_baseline"] = bool(maj)
        oc = [c for c in OFFICIAL_CHECKS if c.get("anilist_id") == r["anilist_id"]
              and c.get("date_riyadh") == r["air_riyadh"][:10]]
        if oc:
            c = oc[0]
            eq = c.get("baseline_equivalent", c.get("official_episode"))
            r["official_check"] = {"official_episode": c["official_episode"],
                                   "baseline_equivalent": eq,
                                   "result": "baseline_confirmed" if eq == base else "baseline_wrong",
                                   "source": c.get("official_source"),
                                   "checked_at_riyadh": c.get("checked_at_riyadh")}
            if eq == base:
                ex.append(f"تحقق يدوي من الموقع الرسمي: رقم AniList {base} صحيح — {c.get('note','')}")
            else:
                ex.append(f"تحقق يدوي من الموقع الرسمي: الحلقة الصحيحة {eq} وليس {base} — {c.get('note','')}")
        r["explanations"] = ex

# ----------------------------------------------------------------------------- main
def parse_args():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="Riyadh day YYYY-MM-DD")
    ap.add_argument("--days", type=int, help="number of days starting from --date (or today)")
    ap.add_argument("--from", dest="frm", help="Riyadh datetime YYYY-MM-DDTHH:MM")
    ap.add_argument("--to", help="Riyadh datetime YYYY-MM-DDTHH:MM")
    ap.add_argument("--since-hours", type=float, help="window = now - N hours .. now (hourly routine)")
    ap.add_argument("--update-record", action="store_true")
    ap.add_argument("--no-youtube", action="store_true")
    ap.add_argument("--json-only", action="store_true")
    ap.add_argument("--sources", help="comma list to limit sources")
    return ap.parse_args()

def main():
    a = parse_args()
    now = datetime.now(RIYADH)
    if a.since_hours:
        end = now
        start = now - timedelta(hours=a.since_hours)
    elif a.frm or a.to:
        start = datetime.fromisoformat(a.frm).replace(tzinfo=RIYADH)
        end = datetime.fromisoformat(a.to).replace(tzinfo=RIYADH)
    else:
        d = date.fromisoformat(a.date) if a.date else now.date()
        start = datetime(d.year, d.month, d.day, tzinfo=RIYADH)
        end = start + timedelta(days=a.days or 1)
    window_label = f"{start.strftime('%Y%m%d_%H%M')}-{end.strftime('%Y%m%d_%H%M')}"
    maps = Maps()
    status = {}
    try:
        baseline = fetch_anilist(start, end)
        status["anilist"] = {"ok": True, "observations": len(baseline)}
    except Exception as e:
        baseline = []
        status["anilist"] = {"ok": False, "error": str(e)[:200]}

    jobs = {
        "livechart": lambda: fetch_livechart(start, end),
        "syoboi": lambda: fetch_syoboi(start, end),
        "crunchyroll": lambda: fetch_crunchyroll(start, end),
        "simkl": lambda: fetch_simkl(start, end),
        "tvmaze": lambda: fetch_tvmaze(maps, baseline, start, end),
        "animeschedule": lambda: fetch_animeschedule(maps, start, end),
        "bangumi": lambda: fetch_bangumi(maps, baseline, start, end),
        "hikka": lambda: fetch_hikka(start, end),
        "shikimori": lambda: fetch_shikimori(start, end),
    }
    if not a.no_youtube:
        jobs["youtube"] = lambda: fetch_youtube(baseline, start, end)
    if a.sources:
        keep = set(a.sources.split(","))
        jobs = {k: v for k, v in jobs.items() if k in keep}
    observations = []
    with cf.ThreadPoolExecutor(max_workers=5) as ex:
        futs = {ex.submit(fn): name for name, fn in jobs.items()}
        for f in cf.as_completed(futs):
            name = futs[f]
            try:
                r = f.result()
                status[name] = {"ok": True, "observations": len(r)}
                observations += r
            except Exception as e:
                status[name] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}

    results, unresolved = compare(baseline, observations, maps, start, end)
    add_explanations(results)

    # observations inside the window that did not match any baseline episode (reruns, other shows)
    base_ids = {b["ids"]["anilist"] for b in baseline}
    extras = []
    for o in observations + unresolved:
        if not in_window(o, start, end):
            continue
        al = o.get("anilist_id")
        if al in base_ids:
            # matched show; is it near a baseline airing?
            if any(b["ids"]["anilist"] == al and near(o, b) for b in baseline):
                continue
        extras.append({"source": o["source"], "title": o.get("title"), "ep": o["ep"] if o["ep"] == o["ep_hi"] else f"{o['ep']}-{o['ep_hi']}",
                       "air_riyadh": iso(o.get("air")) if o.get("air") else o.get("air_date"),
                       "release": o["release"], "anilist_id": al,
                       **{k: o[k] for k in ("channel", "air_type", "label", "marathon", "episode_title") if o.get(k)}})

    report = {
        "generated_at_riyadh": now.isoformat(timespec="minutes"),
        "window_riyadh": {"start": iso(start), "end": iso(end)},
        "source_status": status,
        "baseline_episodes": len(baseline),
        "results": results,
        "other_airings_in_window_not_in_anilist_baseline": extras,
    }
    os.makedirs(REPORTS, exist_ok=True)
    outp = os.path.join(REPORTS, f"crosscheck_{window_label}.json")
    json.dump(report, open(outp, "w"), ensure_ascii=False, indent=1)
    if a.update_record:
        n = update_record(results, window_label)
        report["record_updated_entries"] = n

    if not a.json_only:
        print(f"Window (Riyadh): {iso(start)} -> {iso(end)}")
        print("Sources:", ", ".join(f"{k}={'ok(' + str(v.get('observations')) + ')' if v.get('ok') else 'FAIL'}" for k, v in sorted(status.items())))
        for r in results:
            print(f"\n{r['air_riyadh'][5:16]}  {r['title']}  EP {r['episode_anilist']}  | agree={r['agreement_count']} {r['agreeing_sources']}"
                  + (f" explained={r['explained_numbering_sources']}" if r['explained_numbering_sources'] else "")
                  + (f" CONFLICT={r['conflicting_sources']}" if r['conflicting_sources'] else ""))
            for s, v in sorted(r["sources"].items()):
                obs_s = "; ".join(f"{o['ep']}{'/' + o['release'] if o['release'] != 'original' else ''}"
                                  f"{' [' + o['channel'] + ']' if o.get('channel') else ''}"
                                  f"{' [' + o['air_type'] + ']' if o.get('air_type') else ''}"
                                  f"{' sort=' + str(o['sort']) if o.get('sort') is not None else ''}"
                                  for o in v["observations"])
                print(f"    {s:14s} {v['verdict']:24s} {obs_s}")
            for n in r["notes"] + r.get("explanations", []):
                print(f"    note: {n}")
        print(f"\nReport: {outp}")
    else:
        print(json.dumps(report, ensure_ascii=False))

if __name__ == "__main__":
    main()

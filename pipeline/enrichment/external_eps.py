"""TMDB / TVDB episode metadata + AniList->external episode mapping.

Keys are passed in memory by enrich.py (loaded from /workspace/anime-secrets/keys.env).
Nothing secret is written to cache: cache files are keyed by API path only.
"""
import datetime as dt
import hashlib
import json
import logging
import os
import re
import time
import xml.etree.ElementTree as ET

import requests

log = logging.getLogger("enrich")
TMDB = "https://api.themoviedb.org/3"
TVDB = "https://api4.thetvdb.com/v4"
LIST_TTL = 6 * 3600          # season/episode lists: refresh at most every 6h (new episodes get listed late)
DETAIL_TTL = 30 * 86400      # per-episode details/translations of aired episodes
SEARCH_RETRY = 24 * 3600


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


class Http:
    def __init__(self, cache_dir, keys, allow_network=True):
        self.dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        self.keys = keys
        self.allow_network = allow_network
        self._tvdb_token = None
        self.last = 0.0
        self.calls = 0

    def _cached(self, name, ttl):
        p = os.path.join(self.dir, hashlib.sha1(name.encode()).hexdigest()[:24] + ".json")
        if os.path.exists(p) and (time.time() - os.path.getmtime(p) < ttl or not self.allow_network):
            return p, load(p, None)
        return p, None

    def _throttle(self):
        wait = 0.3 - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.time()

    # ---------------- TMDB (v3 api_key query param)
    def tmdb(self, path, params=None, ttl=LIST_TTL):
        params = dict(params or {})
        name = "tmdb:" + path + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        p, hit = self._cached(name, ttl)
        if hit is not None:
            return hit.get("data")
        if not self.allow_network or not self.keys.get("TMDB_API_KEY"):
            return None
        for attempt in range(3):
            self._throttle()
            try:
                r = requests.get(TMDB + path, params={**params, "api_key": self.keys["TMDB_API_KEY"]},
                                 headers={"Accept": "application/json"}, timeout=30)
            except requests.RequestException as e:
                log.warning("TMDB network error on %s: %s", path, type(e).__name__)
                time.sleep(3)
                continue
            self.calls += 1
            if r.status_code == 429:
                time.sleep(int(r.headers.get("Retry-After", "5")) + 1)
                continue
            if r.status_code == 404:
                save(p, {"data": None})
                return None
            if r.status_code != 200:
                log.warning("TMDB HTTP %s on %s", r.status_code, path)
                return None
            save(p, {"data": r.json()})
            return r.json()
        return None

    # ---------------- TVDB (v4 login -> bearer, in memory)
    def _tvdb_headers(self):
        if self._tvdb_token is None:
            if not self.keys.get("TVDB_API_KEY"):
                return None
            try:
                r = requests.post(TVDB + "/login", json={"apikey": self.keys["TVDB_API_KEY"]}, timeout=30)
                self._tvdb_token = ((r.json() or {}).get("data") or {}).get("token") if r.status_code == 200 else None
            except (requests.RequestException, ValueError):
                self._tvdb_token = None
            if not self._tvdb_token:
                log.warning("TVDB login failed")
                self._tvdb_token = False
        return {"Authorization": "Bearer " + self._tvdb_token, "Accept": "application/json"} if self._tvdb_token else None

    def tvdb(self, path, params=None, ttl=LIST_TTL):
        params = dict(params or {})
        name = "tvdb:" + path + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        p, hit = self._cached(name, ttl)
        if hit is not None:
            return hit.get("data")
        if not self.allow_network:
            return None
        for attempt in range(3):
            h = self._tvdb_headers()
            if not h:
                return None
            self._throttle()
            try:
                r = requests.get(TVDB + path, params=params, headers=h, timeout=30)
            except requests.RequestException as e:
                log.warning("TVDB network error on %s: %s", path, type(e).__name__)
                time.sleep(3)
                continue
            self.calls += 1
            if r.status_code == 401:
                self._tvdb_token = None
                continue
            if r.status_code == 429:
                time.sleep(5)
                continue
            if r.status_code == 404:
                save(p, {"data": None})
                return None
            if r.status_code != 200:
                log.warning("TVDB HTTP %s on %s", r.status_code, path)
                return None
            try:
                data = r.json()
            except ValueError:
                return None
            save(p, {"data": data})
            return data
        return None

    def tvdb_episodes(self, series_id, lang):
        out = []
        for page in range(0, 20):
            d = self.tvdb(f"/series/{series_id}/episodes/official/{lang}", {"page": page})
            if not d:
                break
            out += ((d.get("data") or {}).get("episodes") or [])
            if not (d.get("links") or {}).get("next"):
                break
        return out

    def tmdb_season(self, tv_id, season):
        d = self.tmdb(f"/tv/{tv_id}/season/{season}")
        return (d or {}).get("episodes") or []


# ------------------------------------------------------------ id + mapping sources
def _int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def load_matches(path):
    m = load(path, [])
    eps, series = {}, {}
    for x in m if isinstance(m, list) else []:
        a, e = x.get("anilist_id"), x.get("episode")
        if a is None or e is None:
            continue
        eps[(a, e)] = x
        s = series.setdefault(a, {"tmdb": None, "tvdb": None})
        t = x.get("tmdb") or {}
        v = x.get("tvdb") or {}
        if t.get("tv_id") and not s["tmdb"]:
            s["tmdb"] = t["tv_id"]
        if v.get("series_id") and not s["tvdb"]:
            s["tvdb"] = v["series_id"]
    return eps, series


def load_fribb(path):
    out = {}
    for r in load(path, []) or []:
        if r.get("anilist_id"):
            t = r.get("themoviedb_id") or {}
            out[r["anilist_id"]] = {
                "anidb": r.get("anidb_id"),
                "tmdb": t.get("tv") if isinstance(t, dict) else None,
                "tmdb_movie": (t.get("movie") if isinstance(t, dict) else None),
                "tvdb": r.get("tvdb_id"),
                "season": r.get("season") or {},
                "offset": r.get("episode_offset") or {},
            }
    return out


def load_alm(path):
    try:
        return {a.get("anidbid"): a for a in ET.parse(path).getroot()}
    except (OSError, ET.ParseError):
        return {}


def episode_number(ep):
    """Single episode number as int (int, numeric string), else None (range 'a-b', unknown text, ...)."""
    if isinstance(ep, bool) or ep is None:
        return None
    if isinstance(ep, int):
        return ep
    if isinstance(ep, float):
        return int(ep) if ep.is_integer() else None
    s = str(ep).strip()
    return int(s) if s.isdigit() else None


def episode_kind(ep):
    """'single' | 'range' | 'unknown'."""
    if episode_number(ep) is not None:
        return "single"
    if isinstance(ep, str) and re.fullmatch(r"\s*\d+\s*[-\u2013\u2014~\uff5e]\s*\d+\s*", ep):
        return "range"
    return "unknown"


def alm_map(a, ep, kind):
    """AniDB episode (season 1) -> (season|'a', episode) for tvdb|tmdb using Anime-Lists."""
    ep = episode_number(ep)
    if a is None or ep is None:
        return None
    sattr = "tvdbseason" if kind == "tvdb" else "tmdbseason"
    for m in a.iter("mapping"):
        if m.get("anidbseason") != "1" or m.get(sattr) is None:
            continue
        txt = (m.text or "").strip()
        for pair in txt.strip(";").split(";"):
            if "-" in pair:
                x, y = pair.split("-", 1)
                if x.isdigit() and int(x) == ep:
                    ys = [int(v) for v in y.split("+") if v.isdigit()]
                    if ys and ys[0] > 0:
                        return (int(m.get(sattr)), ys[0])
        st, en = m.get("start"), m.get("end")
        if st and st.isdigit() and int(st) <= ep and (not en or (en.isdigit() and ep <= int(en))):
            return (int(m.get(sattr)), ep + int(m.get("offset") or 0))
    dflt = a.get("defaulttvdbseason") if kind == "tvdb" else a.get("tmdbseason")
    off = _int(a.get("episodeoffset") if kind == "tvdb" else a.get("tmdboffset")) or 0
    if dflt == "a":
        return ("a", ep + off)
    if dflt and dflt.isdigit():
        return (int(dflt), ep + off)
    return None


def fribb_map(fr, ep, kind):
    ep = episode_number(ep)
    if not fr or ep is None:
        return None
    season = (fr.get("season") or {}).get(kind)
    off = _int((fr.get("offset") or {}).get(kind)) or 0
    if season is None:
        return None
    if season == "a":
        return ("a", ep + off)
    s = _int(season)
    return (s, ep + off) if s is not None else None


# ------------------------------------------------------------ date helpers
def date_distance(air_time_utc, ext_date):
    """Days between external air date and the AniList air date, best of UTC / JST calendars."""
    if not ext_date or not air_time_utc:
        return None
    try:
        d = dt.date.fromisoformat(ext_date[:10])
    except ValueError:
        return None
    t = dt.datetime.fromisoformat(air_time_utc.replace("Z", "+00:00"))
    return min(abs((t.date() - d).days), abs(((t + dt.timedelta(hours=9)).date() - d).days))


PLACEHOLDER = re.compile(
    r"^\s*(?:(?:episode|episodio|ep)\.?\s*#?\s*\d+|tba|tbd|untitled|第\s*\d+\s*(?:話|集))\s*$", re.I)


def real_title(t):
    if not t:
        return None
    t = re.sub(r"\s+", " ", t).strip()
    if not t or PLACEHOLDER.fullmatch(t) or t.upper() in ("TBA", "TBD"):
        return None
    return t


# ------------------------------------------------------------ episode lists (normalized)
def tmdb_list(http, tv_id):
    show = http.tmdb(f"/tv/{tv_id}")
    if not show:
        return []
    out = []
    absolute = 0
    for s in sorted(show.get("seasons") or [], key=lambda s: s.get("season_number", 0)):
        sn = s.get("season_number")
        if sn is None or sn == 0:
            continue
        for e in http.tmdb_season(tv_id, sn):
            absolute += 1
            out.append({"season": sn, "episode": e.get("episode_number"), "abs": absolute,
                        "air_date": e.get("air_date"), "id": e.get("id"),
                        "name": e.get("name"), "overview": e.get("overview"),
                        "runtime": e.get("runtime"), "image": e.get("still_path")})
    # specials (season 0) - used only when explicitly mapped
    for e in http.tmdb_season(tv_id, 0) if any(s.get("season_number") == 0 for s in show.get("seasons") or []) else []:
        out.append({"season": 0, "episode": e.get("episode_number"), "abs": None,
                    "air_date": e.get("air_date"), "id": e.get("id"),
                    "name": e.get("name"), "overview": e.get("overview"),
                    "runtime": e.get("runtime"), "image": e.get("still_path")})
    return out


def tvdb_list(http, series_id):
    eng = http.tvdb_episodes(series_id, "eng")
    jpn = {e.get("id"): e for e in http.tvdb_episodes(series_id, "jpn")}
    out = []
    cum = {}
    for e in eng:
        sn = e.get("seasonNumber")
        j = jpn.get(e.get("id")) or {}
        out.append({"season": sn, "episode": e.get("number"), "abs": e.get("absoluteNumber"),
                    "air_date": e.get("aired"), "id": e.get("id"),
                    "name": e.get("name"), "overview": e.get("overview"),
                    "name_ja": j.get("name"), "overview_ja": j.get("overview"),
                    "runtime": e.get("runtime"), "image": e.get("image")})
    return out


def find_mapped(lst, mp):
    if not mp:
        return []
    season, num = mp
    if season == "a":
        return [e for e in lst if e.get("abs") == num and e.get("season") != 0]
    return [e for e in lst if e.get("season") == season and e.get("episode") == num]


def resolve(lst, candidates, air_time_utc):
    """candidates: list of (mapping, source_label) in priority order.
    Returns (episode_dict|None, how, note)."""
    notes = []
    for mp, label in candidates:
        hits = find_mapped(lst, mp)
        if len(hits) != 1:
            if len(hits) > 1:
                notes.append(f"{label}: mapped S{mp[0]}E{mp[1]} ambiguous ({len(hits)} entries)")
            continue
        e = hits[0]
        dist = date_distance(air_time_utc, e.get("air_date"))
        if dist is not None and dist <= 1:
            return e, label + " (date ok)", notes
        if dist is None and not label.startswith("same-number"):
            return e, label + " (no ext date)", notes
        if dist is None:
            notes.append(f"{label}: S{mp[0]}E{mp[1]} has no air date to confirm")
            continue
        notes.append(f"{label}: mapped S{mp[0]}E{mp[1]} air date {e.get('air_date')} disagrees")
    # air-date fallback: unique non-special episode within +-1 day
    near = [e for e in lst if e.get("season") != 0 and date_distance(air_time_utc, e.get("air_date")) is not None
             and date_distance(air_time_utc, e.get("air_date")) <= 1]
    same_day = [e for e in near if date_distance(air_time_utc, e.get("air_date")) == 0]
    pool = same_day or near
    if len(pool) == 1:
        return pool[0], "air-date", notes
    if len(pool) > 1:
        notes.append(f"air-date ambiguous ({len(pool)} episodes)")
        return None, "ambiguous", notes
    return None, "not-found", notes

#!/usr/bin/env python3
"""Link hygiene for the published data (no AI). Used by publisher/publish.py (every run, every show) and telegram.py.

For every episode (data/days/*.json and data/series/*.json) it builds
  e["btn"] = platform pills  [{"name","url","level":"episode"|"series","type":<Arabic type label>}]
  e["db"]  = database chips  [{"n","u","x"}]  AniList, MyAnimeList, AniDB, TVDB, TMDB (show/season pages; "x" = number text)
and removes the legacy e["platforms"] / e["platform_links"].
Pills are dropped when: empty/missing href, placeholder (bare platform home page, example.com, '#', ...), malformed URL,
dead (HTTP 404/410 on a live check). 403 / 429 / 5xx / timeouts / bot blocks are NOT dead: those pills are kept.
Duplicates are removed by normalized URL and by platform+type. Empty AniList-known URLs are filled from AniList externalLinks.
Link checks are cached in state/linkcheck.json with a TTL (ok 3 d, dead 1 d, inconclusive 12 h) so runs stay fast.
"""
import concurrent.futures as cf, json, os, re, threading, time, urllib.error, urllib.parse, urllib.request
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__)); STATE = os.path.join(HERE, "state")
CHECK_P = os.path.join(STATE, "linkcheck.json"); EXT_P = os.path.join(STATE, "extlinks.json"); REPORT_P = os.path.join(STATE, "linkfix_report.json")
NOW = lambda: int(time.time())
TTL_OK, TTL_DEAD, TTL_UNK, TTL_EXT = 3 * 86400, 86400, 12 * 3600, 7 * 86400
CHECK_BUDGET_S = int(os.environ.get("LINKFIX_BUDGET_S", "240"))
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
# hosts that always bot-block / never answer plain fetches: not probed (kept, treated as inconclusive)
NO_PROBE = ("x.com", "twitter.com", "instagram.com", "facebook.com", "tiktok.com", "weibo.com", "weibo.cn", "netflix.com",
            "primevideo.com", "amazon.com", "anidb.net", "bilibili.com", "bilibili.tv", "iq.com", "iqiyi.com", "qq.com", "youku.com", "youku.tv")
PLACEHOLDER_HOSTS = ("example.com", "example.org", "localhost", "127.0.0.1", "test.com", "placeholder")
PLACEHOLDER_WORDS = re.compile(r"(^|[/=?&.])(undefined|null|none|todo|tbd|placeholder|example)([/=?&.]|$)", re.I)
SOCIAL = {"twitter": "حساب رسمي", "x": "حساب رسمي", "instagram": "حساب رسمي", "facebook": "حساب رسمي", "tiktok": "حساب رسمي",
          "weibo": "حساب رسمي", "youtube": "قناة"}
T_EP, T_SERIES, T_SITE, T_STREAM, T_CHANNEL, T_PLAYLIST, T_VIDEO, T_ACCOUNT = "الحلقة", "المسلسل", "الموقع الرسمي", "منصة بث", "قناة", "قائمة تشغيل", "فيديو", "حساب رسمي"
STREAMERS = ("crunchyroll", "netflix", "prime", "amazon", "hidive", "hulu", "disney", "tubi", "crackle", "bilibili", "iq", "iqiyi",
             "tencent", "wetv", "youku", "oceanveil", "abema", "u-next", "muse", "shahid")
_lock = threading.Lock()

def _load(p, d):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return d
def _save(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(o, open(p + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":")); os.replace(p + ".tmp", p)

# ---------------------------------------------------------------- URL helpers
def host_of(u):
    try: return (urllib.parse.urlsplit(u).hostname or "").lower()
    except Exception: return ""

def syntax(u):
    """None when the URL is acceptable, else a reason: empty | malformed | placeholder."""
    if not isinstance(u, str) or not u.strip(): return "empty"
    u = u.strip()
    if re.search(r"\s", u) or len(u) > 1800 or not re.match(r"^https?://", u, re.I): return "malformed"
    try: sp = urllib.parse.urlsplit(u); h = (sp.hostname or "").lower()
    except Exception: return "malformed"
    if not h or "." not in h or h.startswith(".") or h.endswith(".") or ".." in h or not re.match(r"^[a-z0-9.\-\u00a1-\uffff]+$", h): return "malformed"
    if any(h == x or h.endswith("." + x) for x in PLACEHOLDER_HOSTS): return "placeholder"
    if PLACEHOLDER_WORDS.search(sp.path + "?" + sp.query): return "placeholder"
    if not sp.path.strip("/") and not sp.query and not sp.fragment.strip("/"): return "placeholder"   # bare site home page (generic, not about this show)
    if sp.fragment in ("#", "") and u.endswith("#"): return "placeholder"
    return None

def norm_url(u):
    sp = urllib.parse.urlsplit(u.strip()); h = (sp.hostname or "").lower()
    h = re.sub(r"^(www\.|m\.|mobile\.)", "", h); h = {"twitter.com": "x.com"}.get(h, h)
    q = urllib.parse.urlencode(sorted((k, v) for k, v in urllib.parse.parse_qsl(sp.query) if not k.lower().startswith("utm_") and k.lower() not in ("si", "feature", "fbclid")))
    return "%s%s?%s" % (h, re.sub(r"/+$", "", sp.path) or "", q) if q else "%s%s" % (h, re.sub(r"/+$", "", sp.path) or "")

def platform_type(name, url, level):
    """Proper Arabic type label for a platform pill."""
    n = (name or "").lower().strip(); h = host_of(url or ""); p = urllib.parse.urlsplit(url or "").path.lower(); q = (urllib.parse.urlsplit(url or "").query or "").lower()
    if level == "episode": return T_EP
    if n == "official site" or n.endswith("official site") or n in ("website", "official website"): return T_SITE
    if n == "youtube" or "youtube.com" in h or h == "youtu.be":
        if "list=" in q or p.startswith("/playlist"): return T_PLAYLIST
        if p.startswith("/watch") or h == "youtu.be" or p.startswith("/shorts") or p.startswith("/live"): return T_VIDEO
        return T_CHANNEL
    if n in SOCIAL or any(h.endswith(x) for x in ("x.com", "twitter.com", "instagram.com", "facebook.com", "tiktok.com", "weibo.com")): return T_ACCOUNT
    if any(s in n for s in STREAMERS): return T_STREAM
    return T_SERIES

def old_label(level, url):
    """What the previous front end printed in the pill (for the 'labels fixed' counter)."""
    if level == "episode": return "الحلقة"
    if level == "series": return "المسلسل"
    return "المسلسل" if (url and urllib.parse.urlsplit(url).path.strip("/")) else "الموقع"

# ---------------------------------------------------------------- link checker (cache + TTL)
class Checker:
    def __init__(self):
        self.c = _load(CHECK_P, {}); self.need = set(); self.dirty = False; self.probed = 0; self.budget_hit = False
        self.sem = {}
    def fresh(self, u):
        r = self.c.get(u)
        if not r: return None
        age = NOW() - r["t"]; code = r["c"]
        ttl = TTL_DEAD if code in (404, 410) else (TTL_OK if 0 < code < 400 else TTL_UNK)
        return r if age < ttl else None
    def status(self, u):
        """'dead' | 'ok' | 'unk' (unknown/inconclusive = keep). Records the URL for a later flush when not cached."""
        h = host_of(u)
        if any(h == x or h.endswith("." + x) for x in NO_PROBE): return "unk"
        r = self.fresh(u)
        if r is None: self.need.add(u); return "unk"
        return "dead" if r["c"] in (404, 410) else ("ok" if 0 < r["c"] < 400 else "unk")
    def _probe(self, u):
        h = host_of(u); sem = self.sem.setdefault(h, threading.Semaphore(3))
        with sem:
            code = 0
            for method in ("HEAD", "GET"):
                try:
                    req = urllib.request.Request(u, method=method, headers={"User-Agent": UA, "Accept": "text/html,*/*;q=0.8", "Accept-Language": "en,ar;q=0.8"})
                    with urllib.request.urlopen(req, timeout=9) as r:
                        code = r.status
                        if method == "GET": r.read(2048)
                except urllib.error.HTTPError as e: code = e.code
                except Exception: code = 0
                if 0 < code < 400: break
                if method == "HEAD" and code in (404, 410, 405, 501, 403, 400, 0): continue    # confirm with GET (HEAD is often wrong)
                break
            return code
    def flush(self):
        todo = sorted(self.need); self.need = set()
        if not todo: return
        t0 = time.time(); done = 0
        def job(u):
            if time.time() - t0 > CHECK_BUDGET_S: return u, None
            return u, self._probe(u)
        with cf.ThreadPoolExecutor(max_workers=12) as ex:
            for u, code in ex.map(job, todo):
                if code is None: self.budget_hit = True; continue
                with _lock: self.c[u] = {"c": code, "t": NOW()}; self.dirty = True; done += 1
        self.probed += done
        print("[linkfix] probed %d urls in %.0fs (budget_hit=%s)" % (done, time.time() - t0, self.budget_hit))
    def save(self):
        cut = NOW() - 14 * 86400
        self.c = {u: r for u, r in self.c.items() if r["t"] > cut}
        _save(CHECK_P, self.c)

# ---------------------------------------------------------------- AniList externalLinks / idMal
EXT_Q = "query($ids:[Int]){Page(perPage:50){media(id_in:$ids){id idMal externalLinks{site url type language isDisabled}}}}"
def anilist_ext(ids, ext):
    ids = [i for i in ids if i]; out = {}
    for i in range(0, len(ids), 50):
        batch = ids[i:i + 50]
        for attempt in range(3):
            try:
                req = urllib.request.Request("https://graphql.anilist.co", data=json.dumps({"query": EXT_Q, "variables": {"ids": batch}}).encode(),
                                             headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "rusumi-pipeline"})
                with urllib.request.urlopen(req, timeout=30) as r: j = json.loads(r.read())
                for m in (((j.get("data") or {}).get("Page") or {}).get("media") or []):
                    out[str(m["id"])] = {"mal": m.get("idMal"), "t": NOW(),
                                         "links": [{"site": l.get("site"), "url": l.get("url"), "type": l.get("type"), "lang": l.get("language")}
                                                   for l in (m.get("externalLinks") or []) if l.get("url") and not l.get("isDisabled")]}
                break
            except urllib.error.HTTPError as e:
                if e.code == 429: time.sleep(int(e.headers.get("Retry-After", "20")) + 1); continue
                break
            except Exception: time.sleep(3)
        time.sleep(1)
    return out

# ---------------------------------------------------------------- main object
class LinkFix:
    def __init__(self):
        self.chk = Checker(); self.ext = _load(EXT_P, {}); self.mal = {}; self.stats = Counter(); self.counted = set(); self.cur = None

    def prefetch_ext(self, aids):
        want = [a for a in dict.fromkeys(str(x) for x in aids if x) if a.isdigit() and (a not in self.ext or NOW() - self.ext[a].get("t", 0) > TTL_EXT)]
        if not want: return
        got = anilist_ext([int(a) for a in want], self.ext)
        for k, v in got.items(): self.ext[k] = v
        _save(EXT_P, self.ext); print("[linkfix] AniList externalLinks refreshed for %d/%d series" % (len(got), len(want)))

    def mal_id(self, aid, e=None):
        v = (e or {}).get("mal_id") or self.mal.get(str(aid)) or (self.ext.get(str(aid)) or {}).get("mal")
        try: return int(v) if v else None
        except Exception: return None

    # -- platform pills
    def _ext_queue(self, aid):
        q = {}
        for l in (self.ext.get(str(aid)) or {}).get("links", []):
            q.setdefault((l.get("site") or "").lower(), []).append(l["url"])
        return q

    def fix_pills(self, e, aid, count):
        cands = []   # (name, url, level)
        if isinstance(e.get("btn"), list) and e["btn"]:
            for b in e["btn"]: cands.append((b.get("name"), b.get("url"), b.get("level") or "series"))
        else:
            seen = set()
            for p in e.get("platform_links") or []:
                if isinstance(p, dict) and p.get("name"):
                    cands.append((p["name"], p.get("url"), "episode" if str(p.get("level", "")).lower() == "episode" else "series")); seen.add(str(p["name"]).lower())
            for p in e.get("platforms") or []:
                if isinstance(p, str): p = {"name": p}
                if isinstance(p, dict) and p.get("name") and str(p["name"]).lower() not in seen:
                    cands.append((p["name"], p.get("url"), "episode" if str(p.get("level", "")).lower() == "episode" else "series"))
        st = self.stats if count else Counter()
        extq = self._ext_queue(aid)
        used = {norm_url(u) for _, u, _ in cands if u and not syntax(u)}
        out = []; seen_url = set(); seen_label = set(); rank = {"episode": 0, "series": 1}
        for name, url, level in sorted(cands, key=lambda c: rank.get(c[2], 1)):
            name = str(name).strip(); reason = syntax(url) if url is not None else "empty"
            lbl_old = old_label(level, url if not reason else None)
            if reason in ("empty", "placeholder"):
                # AniList lists the real official/social/streaming page for this platform: use it
                repl = None
                for u2 in extq.get(name.lower(), []):
                    if not syntax(u2) and norm_url(u2) not in used: repl = u2; break
                if repl:
                    used.add(norm_url(repl)); url = repl; reason = None; st["filled_from_anilist"] += 1; level = "series"
                else:
                    st["removed_" + reason] += 1; continue
            elif reason == "malformed":
                st["removed_malformed"] += 1; continue
            if self.chk.status(url) == "dead":
                st["removed_dead_404_410"] += 1; continue
            nu = norm_url(url)
            if nu in seen_url: st["removed_duplicate_url"] += 1; continue
            ty = platform_type(name, url, level)
            lk = (name.lower(), ty)
            if lk in seen_label: st["removed_duplicate_platform_label"] += 1; continue
            seen_url.add(nu); seen_label.add(lk)
            if lbl_old != ty: st["labels_fixed"] += 1
            out.append({"name": name, "url": url.strip(), "level": level, "type": ty})
        return out

    # -- database chips
    def fix_db(self, e, aid, count):
        st = self.stats if count else Counter(); chips = []
        a, t, m = (e.get("anidb") or {}), (e.get("tvdb") or {}), (e.get("tmdb") or {})
        def num(v): return v if v not in (None, "") else None
        def keep(n, u, x, existed):
            if u and self.chk.status(u) == "dead": st["removed_chip_dead"] += 1; return None
            return {"n": n, "u": u, **({"x": x} if x else {})}
        if aid and str(aid).isdigit() and e.get("anilist_id") is not None:     # day episodes only; series files carry ids{} once per show
            chips.append({"n": "AniList", "u": "https://anilist.co/anime/%s" % aid}); st["anilist_chip"] += 1
        mal = self.mal_id(aid, e)
        if mal and e.get("anilist_id") is not None: chips.append({"n": "MyAnimeList", "u": "https://myanimelist.net/anime/%s" % mal}); st["mal_chip"] += 1
        ad = num(a.get("aid")) or num(e.get("anidb_id"))
        if ad and str(ad).isdigit():
            c = keep("AniDB", "https://anidb.net/anime/%s" % ad, ("#%s" % a["episode_no"]) if num(a.get("episode_no")) is not None else "", bool(a))
            if c: chips.append(c)
        elif a: st["removed_chip_no_id"] += 1
        sid = num(t.get("series_id")) or num(e.get("tvdb_id"))
        if sid and str(sid).isdigit():
            mm = re.match(r"^https?://(?:www\.)?thetvdb\.com/series/([a-z0-9\-]+)", t.get("url") or "")
            u = "https://thetvdb.com/series/%s" % mm.group(1) if mm else "https://thetvdb.com/dereferrer/series/%s" % sid
            s_, e_ = (t.get("season") if num(t.get("season")) is not None else t.get("predicted_season")), (t.get("episode") if num(t.get("episode")) is not None else t.get("predicted_episode"))
            x = ("S%02d" % int(s_) if num(s_) is not None else "") + ("E%02d" % int(e_) if num(e_) is not None else "")
            c = keep("TVDB", u, x, bool(t))
            if c: chips.append(c)
        elif t: st["removed_chip_no_id"] += 1
        tv = num(m.get("tv_id")) or num(e.get("tmdb_id")); mv = num(m.get("movie_id"))
        if tv and str(tv).isdigit():
            s_ = m.get("season") if num(m.get("season")) is not None else m.get("predicted_season")
            u = "https://www.themoviedb.org/tv/%s" % tv + ("/season/%d" % int(s_) if num(s_) is not None and str(s_).lstrip("-").isdigit() and int(s_) >= 0 else "")
            e_ = m.get("episode") if num(m.get("episode")) is not None else m.get("predicted_episode")
            x = ("S%02d" % int(s_) if num(s_) is not None else "") + ("E%02d" % int(e_) if num(e_) is not None else "")
            c = keep("TMDB", u, x, bool(m))
            if c: chips.append(c)
        elif mv and str(mv).isdigit():
            c = keep("TMDB", "https://www.themoviedb.org/movie/%s" % mv, "", bool(m))
            if c: chips.append(c)
        elif m: st["removed_chip_no_id"] += 1
        return chips

    def fix_episode(self, e, aid=None, count=True):
        aid = str(aid or e.get("anilist_id") or "")
        if count:
            k = (aid, str(e.get("episode")))
            if k in self.counted: count = False
            else: self.counted.add(k)
        btn = self.fix_pills(e, aid, count); db = self.fix_db(e, aid, count)
        for k in ("platforms", "platform_links", "btn", "db"): e.pop(k, None)
        if btn: e["btn"] = btn
        if db: e["db"] = db
        # keep the id objects consistent with the chips (no dead / unmatched urls left behind)
        urls = {c["n"]: c["u"] for c in db}
        for k, n in (("anidb", "AniDB"), ("tvdb", "TVDB"), ("tmdb", "TMDB")):
            if isinstance(e.get(k), dict):
                if n in urls: e[k]["url"] = urls[n]
                else: e[k].pop("url", None)
        if not e.get("mal_id") and self.mal_id(aid, e) and e.get("anilist_id") is not None: e["mal_id"] = self.mal_id(aid, e)
        return e

    def run_episodes(self, items, count=True):
        """items: list of (episode_dict, anilist_id). Two passes: plan (collect urls) -> flush checks -> apply."""
        import copy
        self.prefetch_ext([a for _, a in items])
        for e, a in items: self.fix_episode(copy.deepcopy(e), a, count=False)
        self.chk.flush()
        for e, a in items: self.fix_episode(e, a, count=count)

    def finish(self):
        if self.chk.dirty: self.chk.save()

    # -- whole published tree
    def sanitize_tree(self, tree, now_iso):
        ddir, sdir = os.path.join(tree, "data", "days"), os.path.join(tree, "data", "series")
        days = {}; series = {}
        for fn in sorted(os.listdir(ddir)) if os.path.isdir(ddir) else []:
            if fn.endswith(".json"): days[fn] = _load(os.path.join(ddir, fn), None)
        for fn in sorted(os.listdir(sdir)) if os.path.isdir(sdir) else []:
            if fn.endswith(".json") and fn != "index.json": series[fn] = _load(os.path.join(sdir, fn), None)
        before = {("d", k): json.dumps(v, ensure_ascii=False, sort_keys=True) for k, v in days.items() if v}
        before.update({("s", k): json.dumps(v, ensure_ascii=False, sort_keys=True) for k, v in series.items() if v})
        for j in days.values():
            for e in (j or {}).get("episodes", []):
                if e.get("anilist_id") is not None and e.get("mal_id"): self.mal[str(e["anilist_id"])] = e["mal_id"]
        items = []
        for k, j in days.items():
            for e in (j or {}).get("episodes", []): items.append((e, e.get("anilist_id")))
        for k, j in series.items():
            for e in (j or {}).get("episodes", []): items.append((e, k[:-5]))
        self.run_episodes(items)
        for k, j in series.items():
            if j is not None:
                aid = k[:-5]; ids = {"anilist": int(aid) if aid.isdigit() else aid}
                if self.mal_id(aid): ids["mal"] = self.mal_id(aid)
                j["ids"] = ids
        changed = []
        for (kind, fn), old in before.items():
            j = (days if kind == "d" else series)[fn]
            if json.dumps(j, ensure_ascii=False, sort_keys=True) != old:
                if kind == "d": j["u"] = now_iso
                _save_json_compact(os.path.join(ddir if kind == "d" else sdir, fn), j); changed.append("data/%s/%s" % ("days" if kind == "d" else "series", fn))
        if any(c.startswith("data/days/") for c in changed):
            ip = os.path.join(tree, "data", "index.json"); idx = _load(ip, {}) or {}
            idx["days"] = sorted(({"d": fn[:-5], "n": len(j["episodes"]), "u": j.get("u")} for fn, j in days.items() if j and j.get("episodes")), key=lambda x: x["d"], reverse=True)
            idx["updated"] = now_iso; _save_json_compact(ip, idx); changed.append("data/index.json")
        # report: totals over the published tree
        tot = Counter()
        for e, a in items:
            tot["episodes"] += 1; tot["pills"] += len(e.get("btn") or [])
            for c in e.get("db") or []: tot["chip_" + c["n"]] += 1
        shows = {str(a) for _, a in items}
        rep = {"run_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "this_run": dict(self.stats), "published_totals": dict(tot), "series": len(shows),
               "series_with_mal_id": sum(1 for a in shows if self.mal_id(a)), "urls_probed_this_run": self.chk.probed, "check_budget_hit": self.chk.budget_hit,
               "cache_entries": len(self.chk.c), "dead_cached": sum(1 for r in self.chk.c.values() if r["c"] in (404, 410))}
        _save(REPORT_P, rep); self.finish()
        print("[linkfix] this run: %s | tree: %s" % (dict(self.stats), dict(tot)))
        return changed

def _save_json_compact(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f: json.dump(o, f, ensure_ascii=False, separators=(",", ":"))

# -- Telegram helper: button rows from a sanitized episode (same rules; Telegram rejects the whole message on one bad url)
def tg_rows(e, site_url, max_platforms=3):
    seen = set(); r1 = []
    for b in sorted(e.get("btn") or [], key=lambda b: 0 if b.get("level") == "episode" else 1):
        u = b.get("url")
        if not u or syntax(u) or len(u) > 1000 or norm_url(u) in seen: continue
        seen.add(norm_url(u)); r1.append({"text": "▶️ " + b["name"].replace("Amazon ", ""), "url": u})
        if len(r1) >= max_platforms: break
    db = {c["n"]: c for c in e.get("db") or []}
    r2 = [{"text": n + ((" " + db[n]["x"]) if db[n].get("x") else ""), "url": db[n]["u"]} for n in ("AniDB", "TVDB", "TMDB") if n in db]
    r3 = [{"text": n if n == "AniList" else "MAL", "url": db[n]["u"]} for n in ("AniList", "MyAnimeList") if n in db]
    if e.get("anilist_id") is not None: r3.append({"text": "📄 صفحة العمل", "url": site_url + "#/series/%s" % e["anilist_id"]})
    return [r for r in (r1, r2, r3) if r]

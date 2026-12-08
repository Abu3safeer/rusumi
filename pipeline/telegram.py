#!/usr/bin/env python3
"""Telegram channel publisher (no AI). Posts each newly RELEASED, confirmed episode once (no reruns / held / delayed / adult).
Runs only when config deploy == "live" and telegram.enabled, or with --dry-run (prints, sends nothing).
Env: TELEGRAM_BOT_TOKEN (never printed). State: state/telegram_posted.json. Health: state/health.json["telegram"].
Usage: telegram.py [--dry-run] [--test-one]   (--test-one: post+delete one sample marked as test)"""
import argparse, html, json, os, re, sys, time, urllib.request, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import linkfix   # same link rules as the site (validated pills/chips, dedupe, AniList + MAL)
from datetime import datetime, timedelta, timezone
HERE = os.path.dirname(os.path.abspath(__file__)); CFG = json.load(open(os.path.join(HERE, "config.json")))
TG = CFG.get("telegram", {}); UTC = timezone.utc; RIY = timezone(timedelta(hours=3))
SITE = TG.get("site_url", "https://abu3safeer.github.io/rusumi/")
DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
def load(p, d):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return d
def save(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True); json.dump(o, open(p + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(p + ".tmp", p)

def api(method, payload):
    tok = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    req = urllib.request.Request("https://api.telegram.org/bot%s/%s" % (tok, method), data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read())
        except urllib.error.HTTPError as e:
            j = json.loads(e.read() or b"{}")
            ra = (j.get("parameters") or {}).get("retry_after")
            if e.code == 429 and ra: time.sleep(int(ra) + 1); continue
            return j
        except Exception as e:
            err = {"ok": False, "description": type(e).__name__}; time.sleep(3)
    return err

def esc(s): return html.escape(s, quote=False)

def hashtag(s):
    import unicodedata
    s = "".join(c for c in unicodedata.normalize("NFC", s or "") if unicodedata.category(c) != "Mn")
    t = re.sub(r"[^\w]+", "_", s, flags=re.UNICODE).strip("_")
    return ("#" + t[:32].rstrip("_")) if t else ""

def fmt_time(iso):
    t = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(RIY)
    h = t.hour % 12 or 12; ampm = "ص" if t.hour < 12 else "م"
    return "%s %d %s · %d:%02d %s (بتوقيت الرياض)" % (DAYS[t.weekday()], t.day, MONTHS[t.month - 1], h, t.minute, ampm)

GENRES_AR = {"Action": "أكشن", "Adventure": "مغامرة", "Comedy": "كوميديا", "Drama": "دراما", "Ecchi": "إيتشي", "Fantasy": "فانتازيا",
             "Horror": "رعب", "Mahou Shoujo": "فتيات سحريات", "Mecha": "ميكا", "Music": "موسيقى", "Mystery": "غموض", "Psychological": "نفسي",
             "Romance": "رومانسي", "Sci-Fi": "خيال علمي", "Slice of Life": "شريحة من الحياة", "Sports": "رياضة", "Supernatural": "خارق للطبيعة",
             "Thriller": "إثارة"}
STATUS_AR = {"RELEASING": "يُعرض الآن", "FINISHED": "مكتمل", "NOT_YET_RELEASED": "لم يبدأ", "HIATUS": "متوقف مؤقتًا", "CANCELLED": "ملغي"}
CN_PLAT = {"Tencent Video", "iQIYI", "Youku", "Youku TV", "Bilibili"}   # mainland platforms (exact names)

def short_date(iso):
    t = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(RIY)
    h = t.hour % 12 or 12
    return "%s %d %s %d:%02d %s" % (DAYS[t.weekday()], t.day, MONTHS[t.month - 1], h, t.minute, "ص" if t.hour < 12 else "م")

def shorten_title(orig, limit=80):
    """Long romaji titles: prefer the main title before a subtitle separator (": " / " - "), else cut at a word boundary.
    Never leaves dangling punctuation before the ellipsis (e.g. "…:" / ".:…")."""
    if not orig or len(orig) <= limit: return orig
    for sep in (": ", " - ", " – ", " — "):
        i = orig.find(sep)
        if i >= 25 and i <= limit:
            left = orig[:i].rstrip(" \t:：;,-–—")
            if len(left) >= 25: return left
    cut = orig[:limit - 1]
    if " " in cut: cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" \t:：;,-–—.…") + "…"

def u16len(s):
    """Telegram counts caption length in UTF-16 code units."""
    return len((s or "").encode("utf-16-le")) // 2

CAPTION_LIMIT = 1024
def fit_caption(cap, limit=CAPTION_LIMIT):
    """Shorten a caption to <= limit UTF-16 units by dropping whole lines (never breaks HTML tags/entities).
    Drops optional lines first (platforms, scores, studio, genres), keeps title + episode + time + hashtags."""
    if u16len(cap) <= limit: return cap
    lines = cap.split("\n")
    # priority: higher = dropped earlier
    def prio(l):
        t = l.strip()
        if t.startswith("▶️"): return 5
        if t.startswith("⭐"): return 4
        if t.startswith("📺"): return 3
        if t.startswith("🏷"): return 2
        if t.startswith("📅"): return 1
        return 0
    while u16len("\n".join(lines)) > limit:
        cand = [(prio(l), -i) for i, l in enumerate(lines) if prio(l) > 0]
        if not cand: break
        lines.pop(-max(cand)[1])
    cap = "\n".join(lines)
    while u16len(cap) > limit and len(lines) > 1:   # still too long: drop from the bottom but keep the hashtag line
        j = len(lines) - 2 if lines[-1].strip().startswith("#") else len(lines) - 1
        if j <= 0: break
        lines.pop(j); cap = "\n".join(lines)
    if u16len(cap) > limit:   # last resort: trim plain text on a word boundary, strip tags
        plain = html.unescape(re.sub(r"<[^>]+>", "", cap))
        while u16len(plain) > limit - 1: plain = plain[:len(plain) - 10].rsplit(" ", 1)[0]
        cap = esc(plain.rstrip()) + "…"
    return cap

def build(e, idx, test=False):
    """e = an episode as published on the site (data/days). Returns (cover_url|None, caption_html, reply_markup)."""
    aid = str(e["anilist_id"]); si = e.get("series_info") or {}; ix = idx.get(aid) or {}
    name = e.get("title_ar") or si.get("title_ar") or ix.get("title_ar") or e.get("title_en") or e.get("title") or ""
    orig = e.get("title") if e.get("title") and e.get("title") != name else (e.get("title_en") if e.get("title_en") != name else "")
    orig = shorten_title(orig)
    total = e.get("episode_total") or si.get("episode_total") or ix.get("episode_total")
    ep_line = "🎬 الحلقة %s%s" % (e["episode"], (" / %s" % total) if total else "")
    if e.get("season"): ep_line += " · " + str(e["season"])
    pl = []; seen = set()   # platform pills already validated/deduped by linkfix (episode-level first)
    for p in sorted(e.get("btn") or [], key=lambda b: 0 if b.get("level") == "episode" else 1):
        if p.get("url") and not linkfix.syntax(p["url"]) and p["name"] not in seen: seen.add(p["name"]); pl.append(p)
    fmt = si.get("format") or e.get("format") or ""
    is_cn = any(p["name"] in CN_PLAT for p in pl) or si.get("country") == "CN"
    kind = "دونغهوا (%s)" % fmt if is_cn and fmt else ("دونغهوا" if is_cn else fmt)
    lines = ["<b>%s</b>" % esc(name)] + (["<i>%s</i>" % esc(orig)] if orig else []) + ["", esc(ep_line), "🕒 " + esc(fmt_time(e["air_time_utc"]))]
    studios = ", ".join((si.get("studios") or [])[:2])
    if kind or studios: lines.append("📺 " + esc(" · ".join(x for x in (kind, studios) if x)))
    g = [GENRES_AR.get(x, x) for x in (si.get("genres") or []) if x.lower() != "hentai"][:4]
    if g: lines.append("🏷 " + esc("، ".join(g)))
    sc = []
    if si.get("score_anilist"): sc.append("AniList %s%%" % si["score_anilist"])
    if si.get("score_mal"): sc.append("MAL %s" % si["score_mal"])
    if sc: lines.append("⭐ " + esc(" · ".join(sc)))
    st = STATUS_AR.get(si.get("status") or ix.get("status") or "")
    nxt = ""
    if ix.get("next_episode") and ix.get("next_air_time_utc") and isinstance(ix["next_episode"], int) and ix["next_episode"] > e["episode"]:
        nxt = "الحلقة %s: %s" % (ix["next_episode"], short_date(ix["next_air_time_utc"]))
    if st or nxt: lines.append("📅 " + esc(" · ".join(x for x in (st, ("القادمة " + nxt) if nxt else "") if x)))
    if pl: lines.append("▶️ " + esc("، ".join(p["name"] for p in pl[:4])))
    tags = " ".join(dict.fromkeys(x for x in (hashtag(name), hashtag(e.get("title_en") or e.get("title") or "")) if x))
    lines += ["", esc(tags)]
    cap = ("🧪 <b>رسالة تجريبية — ستُحذف</b>\n" if test else "") + "\n".join(lines)
    cap = fit_caption(cap)
    # buttons (same rules as the site): row1 platforms, row2 AniDB/TVDB/TMDB, row3 AniList / MAL / site page
    rows = linkfix.tg_rows(e, SITE)
    ecchi = is_ecchi(aid, si, ix)
    cover = None if ecchi else (show_cover(aid, si, ix) or DEFAULT_URL)
    return cover, cap, {"inline_keyboard": rows}

# ---------------- photos: every non-ecchi post must carry an image ----------------
# Order: the show's cover (by URL) -> a resized copy of the show's cover uploaded as a file -> the default Rusumi logo.
# Text-only is used ONLY for ecchi shows. Why each fallback happened is logged in health.json["telegram"]["photo_fallbacks"].
ROOT = os.path.dirname(HERE)
DEFAULT_URL = SITE + "c/default.jpg"
UA = {"User-Agent": "Mozilla/5.0 (rusumi-telegram)"}
PHOTO_EVENTS = []          # per-run log of photo fallbacks (written to health.json)
SERIES_SI = {}             # aid -> series_info from data/series/<aid>.json (fallback when a day episode has no series_info)
ECCHI_IDS = set()          # from c/idx.json "e" (site's ecchi list)

def _first_file(paths):
    for p in paths:
        if p and os.path.exists(p): return p
    return None

def default_logo_path():
    return _first_file([os.path.join(ROOT, "c", "default.jpg"), os.path.join(HERE, "publisher/tree/c/default.jpg"),
                        os.path.join(HERE, "publisher/site/c/default.jpg")])

def load_series_meta(root):
    import glob
    SERIES_SI.clear()
    for f in glob.glob(os.path.join(root, "series", "[0-9]*.json")):
        aid = os.path.basename(f)[:-5]; j = load(f, {}) or {}
        if isinstance(j.get("series_info"), dict): SERIES_SI[aid] = j["series_info"]
    ECCHI_IDS.clear()
    for p in (os.path.join(ROOT, "c", "idx.json"), os.path.join(HERE, "publisher/tree/c/idx.json")):
        j = load(p, None)
        if isinstance(j, dict) and isinstance(j.get("e"), list): ECCHI_IDS.update(str(x) for x in j["e"]); break

def is_ecchi(aid, si, ix):
    g = list(si.get("genres") or []) + list((SERIES_SI.get(aid) or {}).get("genres") or [])
    return str(aid) in ECCHI_IDS or any(str(x).lower() == "ecchi" for x in g)

def show_cover(aid, si, ix):
    """Stored cover URL as published by the data sources. NOTE: do NOT rewrite /cover/medium/ -> /cover/large/:
    for some AniList entries the 'large' file does not exist (HTTP 404) although 'medium' works."""
    for src in (si, SERIES_SI.get(aid) or {}, ix):
        u = (src or {}).get("cover_url")
        if u and str(u).startswith("http"): return u
    return anilist_cover(aid)

AL_COVERS = None   # state/telegram_covers.json: aid -> {"cover": url|None, "at": utc} (AniList lookup for shows with no stored cover)
def anilist_cover(aid):
    """Show cover from AniList when the site data has none (cached 7 days; failures cached 1 day)."""
    global AL_COVERS
    import requests
    p = os.path.join(HERE, "state/telegram_covers.json")
    if AL_COVERS is None: AL_COVERS = load(p, {})
    if not str(aid).isdigit(): return None
    c = AL_COVERS.get(str(aid))
    if c:
        age = time.time() - c.get("ts", 0)
        if c.get("cover") and age < 7 * 86400: return c["cover"]
        if not c.get("cover") and age < 86400: return None
    url = None
    try:
        r = requests.post("https://graphql.anilist.co", json={"query": "query($id:Int){Media(id:$id,type:ANIME){coverImage{extraLarge large}}}",
                                                              "variables": {"id": int(aid)}}, timeout=20, headers=UA)
        ci = (((r.json() or {}).get("data") or {}).get("Media") or {}).get("coverImage") or {}
        url = ci.get("extraLarge") or ci.get("large")
    except Exception:
        return (c or {}).get("cover")
    AL_COVERS[str(aid)] = {"cover": url, "ts": time.time(), "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
    save(p, AL_COVERS)
    return url

def _variants(url):
    """Cover URL candidates: the stored one first, then the other AniList size (large<->medium)."""
    out = [url] if url else []
    if url and "/cover/medium/" in url: out.append(url.replace("/cover/medium/", "/cover/large/"))
    elif url and "/cover/large/" in url: out.append(url.replace("/cover/large/", "/cover/medium/"))
    return out

def download(url):
    import requests
    try:
        r = requests.get(url, timeout=25, headers=UA)
        if r.status_code == 200 and r.content and (r.headers.get("Content-Type", "").startswith("image/") or r.content[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0", b"RIFF")):
            return r.content, None
        return None, "HTTP %s %s" % (r.status_code, r.headers.get("Content-Type", "")[:30])
    except Exception as ex:
        return None, type(ex).__name__

def to_jpeg(data=None, path=None, max_side=1280):
    """Resized JPEG copy (Telegram photos: <= 10 MB uploaded, width+height <= 10000)."""
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(data) if data is not None else path)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA"); bg = Image.new("RGB", im.size, (255, 255, 255)); bg.paste(im, mask=im.split()[-1]); im = bg
    else: im = im.convert("RGB")
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=88, optimize=True); return buf.getvalue()

def api_upload(method, fields, file_bytes, filename="cover.jpg"):
    import requests
    tok = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    data = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in fields.items()}
    for i in range(3):
        try:
            r = requests.post("https://api.telegram.org/bot%s/%s" % (tok, method), data=data,
                              files={"photo": (filename, file_bytes, "image/jpeg")}, timeout=60)
            j = r.json()
            ra = (j.get("parameters") or {}).get("retry_after")
            if r.status_code == 429 and ra: time.sleep(int(ra) + 1); continue
            return j
        except Exception as e:
            err = {"ok": False, "description": type(e).__name__}; time.sleep(3)
    return err

def _fatal(desc):
    d = (desc or "").lower()
    return any(x in d for x in ("chat not found", "unauthorized", "kicked", "not enough rights", "bot is not a member", "have no rights"))

def _caption_err(desc):
    d = (desc or "").lower()
    return "caption is too long" in d or "message is too long" in d

def send(chat, cover, cap, kb, ecchi=False, aid=None, key=None):
    """Send one post. Non-ecchi: always a photo (cover URL -> uploaded resized cover -> default logo), never text-only.
    Returns the API response; response["_photo"] = "cover_url" | "cover_upload" | "default_logo" | None (ecchi text)."""
    r = _send(chat, cover, cap, kb, ecchi, aid, key)
    if not r.get("ok") and "BUTTON" in (r.get("description") or "").upper():      # one bad button url must never lose the post: keep only the site button
        kb = {"inline_keyboard": [[b for b in row if "#/series/" in b["url"]] for row in kb["inline_keyboard"]]}
        kb["inline_keyboard"] = [r_ for r_ in kb["inline_keyboard"] if r_]
        r = _send(chat, cover, cap, kb, ecchi, aid, key)
    return r

def _send(chat, cover, cap, kb, ecchi=False, aid=None, key=None):
    cap = fit_caption(cap)
    if ecchi:
        r = api("sendMessage", {"chat_id": chat, "text": cap, "parse_mode": "HTML", "reply_markup": kb, "disable_web_page_preview": True})
        r["_photo"] = None; return r
    reasons = []
    base = {"chat_id": chat, "parse_mode": "HTML", "reply_markup": kb}
    def photo_url(u):
        nonlocal cap
        r = api("sendPhoto", dict(base, photo=u, caption=cap))
        if not r.get("ok") and _caption_err(r.get("description")):
            cap = fit_caption(cap, 900); r = api("sendPhoto", dict(base, photo=u, caption=cap))
        return r
    def photo_file(b):
        nonlocal cap
        r = api_upload("sendPhoto", dict(base, caption=cap), b)
        if not r.get("ok") and _caption_err(r.get("description")):
            cap = fit_caption(cap, 900); r = api_upload("sendPhoto", dict(base, caption=cap), b)
        return r
    # 1) the show's cover by URL
    for u in _variants(cover) if cover and cover != DEFAULT_URL else []:
        r = photo_url(u)
        if r.get("ok"):
            r["_photo"] = "cover_url"
            if reasons: PHOTO_EVENTS.append({"key": key, "used": "cover_url", "reasons": reasons})
            return r
        reasons.append("cover url %s: %s" % (u.rsplit("/", 1)[-1], r.get("description")))
        if _fatal(r.get("description")): return r
    # 2) resized local copy of the show's cover, uploaded as a file
    data = None
    for u in _variants(cover) if cover and cover != DEFAULT_URL else []:
        data, err = download(u)
        if data: break
        reasons.append("download %s: %s" % (u.rsplit("/", 1)[-1], err))
    if not data and aid:
        lp = _first_file([os.path.join(ROOT, "c", "%s.webp" % aid), os.path.join(HERE, "publisher/tree/c/%s.webp" % aid)])
        if lp:
            try: data = open(lp, "rb").read()
            except Exception: data = None
    if data:
        try:
            r = photo_file(to_jpeg(data=data))
            if r.get("ok"):
                r["_photo"] = "cover_upload"; PHOTO_EVENTS.append({"key": key, "used": "cover_upload", "reasons": reasons}); return r
            reasons.append("cover upload: %s" % r.get("description"))
            if _fatal(r.get("description")): return r
        except Exception as ex:
            reasons.append("cover resize: %s" % type(ex).__name__)
    elif not cover or cover == DEFAULT_URL:
        reasons.append("no cover stored for this show")
    # 3) default Rusumi logo (uploaded local file first, then its site URL)
    lp = default_logo_path()
    if lp:
        try:
            r = photo_file(to_jpeg(path=lp))
            if r.get("ok"):
                r["_photo"] = "default_logo"; PHOTO_EVENTS.append({"key": key, "used": "default_logo", "reasons": reasons}); return r
            reasons.append("default logo upload: %s" % r.get("description"))
        except Exception as ex:
            reasons.append("default logo: %s" % type(ex).__name__)
    r = photo_url(DEFAULT_URL)
    if r.get("ok"):
        r["_photo"] = "default_logo"; PHOTO_EVENTS.append({"key": key, "used": "default_logo", "reasons": reasons}); return r
    reasons.append("default logo url: %s" % r.get("description"))
    PHOTO_EVENTS.append({"key": key, "used": None, "reasons": reasons})
    r = dict(r); r["ok"] = False; r["_photo"] = None
    r["description"] = "photo failed (not posted, will retry next run): " + "; ".join(reasons)[-400:]
    return r

def channel_message_kind(chat, mid):
    """'photo' | 'text' | 'deleted' | 'unknown' for a public channel post, via the public embed page (Bot API cannot read channel history)."""
    name = str(chat).lstrip("@")
    if not mid or name.lstrip("-").isdigit(): return "unknown"
    try:
        req = urllib.request.Request("https://t.me/%s/%s?embed=1&mode=tme" % (name, mid), headers=UA)
        with urllib.request.urlopen(req, timeout=25) as r: h = r.read().decode("utf-8", "replace")
    except Exception:
        return "unknown"
    if "tgme_widget_message_photo_wrap" in h: return "photo"
    if "Post not found" in h or "tgme_widget_message_error" in h: return "deleted"
    if 'class="tgme_widget_message_text' in h: return "text"
    return "unknown"

def site_episodes(now_s):
    """Episodes as they are on the site: tree/data built this run (live) else the published repo data (shadow)."""
    import glob
    root = os.path.join(HERE, "publisher/tree/data") if CFG.get("deploy") == "live" and os.path.isdir(os.path.join(HERE, "publisher/tree/data/days")) \
        else os.path.join(os.path.dirname(HERE), "data")
    out = []
    for f in sorted(glob.glob(os.path.join(root, "days", "*.json"))):
        out += load(f, {}).get("episodes", [])
    idx = {str(x.get("anilist_id")): x for x in load(os.path.join(root, "series", "index.json"), [])}
    load_series_meta(root)
    return out, idx

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--test-one", action="store_true"); a = ap.parse_args()
    now = datetime.now(UTC); NOW = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    if not TG.get("enabled", True) and not (a.dry_run or a.test_one): print("telegram: disabled in config"); return
    if not os.environ.get("TELEGRAM_BOT_TOKEN") and not a.dry_run: print("telegram: no token"); return
    chat = TG.get("chat_id") or "@rusumi_channel"
    site, idx = site_episodes(NOW)
    by_key = {"%s:%s" % (e.get("anilist_id"), e.get("episode")): e for e in site}
    blocked = {str(x) for x in load(os.path.join(HERE, "publisher/config.json"), {}).get("blocked_anilist_ids", [])}
    sp = os.path.join(HERE, "state/telegram_posted.json"); S = load(sp, {}); S.setdefault("posted", {})
    # format upgrade: posts made with an older caption format (v < format_version) are deleted and re-queued, so they
    # come back in the current format through the normal oldest-first queue. Entries without "v" count as version 1.
    fv = int(TG.get("format_version", 1)); redo = 0
    if not (a.dry_run or a.test_one):
        for k, v in sorted(S["posted"].items(), key=lambda kv: kv[1].get("at", "")):
            if int(v.get("v", 1)) >= fv: continue
            r = api("deleteMessage", {"chat_id": chat, "message_id": v.get("msg")}) if v.get("msg") else {"ok": True}
            d = (r.get("description") or "")
            if r.get("ok") or "not found" in d or "can't be deleted" in d:
                S.setdefault("reformatted", {})[k] = {"old_msg": v.get("msg"), "deleted": bool(r.get("ok")), "at": NOW}
                del S["posted"][k]; redo += 1; time.sleep(1)
            else:
                print("telegram: could not delete old-format", k, d); break
        if redo: save(sp, S); print("telegram: deleted %d old-format posts for re-posting" % redo)
    # button upgrade: posts made with an older button version get their caption + inline keyboard edited in place (no delete/repost)
    bv = int(TG.get("button_version", 1)); fixed = 0
    if not (a.dry_run or a.test_one):
        for k, v in sorted(S["posted"].items(), key=lambda kv: kv[1].get("at", "")):
            if int(v.get("bv", 1)) >= bv or not v.get("msg") or k not in by_key: continue
            if fixed >= int(TG.get("max_button_fixes_per_run", 30)): break
            _, cap, kb = build(by_key[k], idx)
            r = api("editMessageCaption", {"chat_id": chat, "message_id": v["msg"], "caption": cap, "parse_mode": "HTML", "reply_markup": kb})
            d = r.get("description") or ""
            if not r.get("ok") and "no caption" in d: r = api("editMessageText", {"chat_id": chat, "message_id": v["msg"], "text": cap, "parse_mode": "HTML", "reply_markup": kb, "disable_web_page_preview": True}); d = r.get("description") or ""
            if r.get("ok") or "not modified" in d or "not found" in d or "can't be edited" in d: v["bv"] = bv; fixed += 1
            else: print("telegram: button fix failed", k, d)
            time.sleep(2)
        if fixed: save(sp, S); print("telegram: upgraded buttons on %d existing posts" % fixed)
    # photo repair: non-ecchi posts that went out as TEXT (e.g. the cover URL was rejected by Telegram) are deleted and
    # re-queued, so the normal queue re-posts them with a photo. Telegram cannot turn a text message into a photo message.
    repaired = 0; photo_checked = 0
    if not (a.dry_run or a.test_one) and TG.get("photo_repair", True):
        import concurrent.futures as cf
        todo_chk = [(k, v) for k, v in S["posted"].items() if v.get("msg") and not v.get("photo")]
        kinds = {}
        if todo_chk:
            with cf.ThreadPoolExecutor(6) as ex:
                for (k, v), kind in zip(todo_chk, ex.map(lambda kv: channel_message_kind(chat, kv[1].get("msg")), todo_chk)): kinds[k] = kind
        for k, v in sorted(todo_chk, key=lambda kv: kv[1].get("msg") or 0):
            kind = kinds.get(k); e = by_key.get(k)
            if kind == "photo": v["photo"] = "present"; photo_checked += 1; continue
            if kind != "text" or e is None: continue
            aid = k.split(":")[0]; si = e.get("series_info") or {}
            if is_ecchi(aid, si, idx.get(aid) or {}): v["photo"] = "ecchi_text"; continue
            if repaired >= int(TG.get("max_photo_repairs_per_run", 15)): break
            r = api("deleteMessage", {"chat_id": chat, "message_id": v.get("msg")})
            d = (r.get("description") or "")
            if r.get("ok") or "not found" in d:
                S.setdefault("photo_repairs", {})[k] = {"old_msg": v.get("msg"), "deleted": bool(r.get("ok")), "at": NOW}
                del S["posted"][k]; repaired += 1; time.sleep(1)
            else:
                print("telegram: could not delete text-only post", k, d)
        save(sp, S)
        if repaired: print("telegram: deleted %d text-only non-ecchi posts for re-posting with a photo" % repaired)
    q = {}
    for e in site:
        if not e.get("anilist_id") or not isinstance(e.get("episode"), int): continue
        if e.get("is_rerun") or e.get("release_status") not in (None, "released") or e.get("air_time_utc", "9") > NOW: continue
        aid = str(e["anilist_id"]); si = e.get("series_info") or {}
        if aid in blocked or si.get("is_adult") or any(str(g).lower() == "hentai" for g in si.get("genres") or []): continue
        k = "%s:%s" % (aid, e["episode"])
        if k not in S["posted"]: q[k] = e
    todo = sorted(q.values(), key=lambda e: (e["air_time_utc"], e["anilist_id"], e["episode"]))
    def prep(e, test=False):
        return build(e, idx, test=test)
    def ecchi_of(e):
        aid = str(e["anilist_id"]); return is_ecchi(aid, e.get("series_info") or {}, idx.get(aid) or {})
    H_p = os.path.join(HERE, "state/health.json"); H = load(H_p, {})
    if a.test_one:
        e = todo[-1] if todo else sorted(site, key=lambda x: x.get("air_time_utc", ""))[-1]
        pick = os.environ.get("TG_TEST_PICK")
        if pick: e = [x for x in site if x.get("id") == pick][0]
        cover, cap, kb = prep(e, test=True); r = send(chat, cover, cap, kb, ecchi=ecchi_of(e), aid=str(e["anilist_id"]))
        print("test send ok=%s desc=%s photo=%s" % (r.get("ok"), r.get("description"), bool((r.get("result") or {}).get("photo"))))
        print(cap); print(json.dumps(kb, ensure_ascii=False, indent=0)); print("cover:", cover)
        if r.get("ok"):
            time.sleep(int(os.environ.get("TG_TEST_HOLD", "20"))); print("deleted:", api("deleteMessage", {"chat_id": chat, "message_id": r["result"]["message_id"]}).get("ok"))
        return
    maxn = int(TG.get("max_posts_per_run", 60)); gap = float(TG.get("seconds_between_posts", 4)); sent = 0; err = None
    budget = time.time() + float(TG.get("max_seconds_per_run", 420))
    for e in todo[:maxn]:
        if time.time() > budget: break
        cover, cap, kb = prep(e)
        if a.dry_run: print("----", "text-only (ecchi)" if ecchi_of(e) else "photo:", cover, u16len(cap)); print(cap); print(json.dumps(kb, ensure_ascii=False)); continue
        k = "%s:%s" % (e["anilist_id"], e["episode"])
        r = send(chat, cover, cap, kb, ecchi=ecchi_of(e), aid=str(e["anilist_id"]), key=k)
        if not r.get("ok"):
            err = r.get("description"); print("telegram: send failed:", err)
            if any(x in (err or "") for x in ("rights", "not found", "Unauthorized", "kicked", "administrator")): break
            time.sleep(gap); continue
        ent = {"at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "msg": r["result"]["message_id"], "v": fv, "bv": bv,
               "photo": r.get("_photo") or ("ecchi_text" if ecchi_of(e) else None)}
        S["posted"][k] = ent
        if k in S.get("photo_repairs", {}): S["photo_repairs"][k].update({"new_msg": ent["msg"], "new_photo": ent["photo"], "reposted_at": ent["at"]})
        sent += 1; save(sp, S); time.sleep(gap)
    if not a.dry_run:
        S["updated_utc"] = NOW; save(sp, S)
        prev_fb = (H.get("telegram") or {}).get("photo_fallbacks") or []
        pend = [k for k, x in (S.get("photo_repairs") or {}).items() if not x.get("new_msg")]
        H["telegram"] = {"run_utc": NOW, "sent": sent, "queue_left": max(0, len(todo) - sent), "ok": err is None, "error": err,
                         "posted_total": len(S["posted"]), "reformatted": redo, "buttons_fixed": fixed, "format_version": fv, "chat": chat,
                         "photo_repairs_deleted": repaired, "photo_repairs_pending": pend,
                         "photo_fallbacks": (PHOTO_EVENTS + prev_fb)[:30]}
        save(H_p, H)
    print("telegram: queue=%d sent=%d left=%d err=%s" % (len(todo), sent, max(0, len(todo) - sent), err))

if __name__ == "__main__":
    main()

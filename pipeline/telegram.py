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

def build(e, idx, test=False):
    """e = an episode as published on the site (data/days). Returns (cover_url|None, caption_html, reply_markup)."""
    aid = str(e["anilist_id"]); si = e.get("series_info") or {}; ix = idx.get(aid) or {}
    name = e.get("title_ar") or si.get("title_ar") or ix.get("title_ar") or e.get("title_en") or e.get("title") or ""
    orig = e.get("title") if e.get("title") and e.get("title") != name else (e.get("title_en") if e.get("title_en") != name else "")
    if orig and len(orig) > 80: orig = orig[:78].rsplit(" ", 1)[0] + "…"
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
    if len(cap) > 1020: cap = cap[:1000].rsplit("\n", 1)[0]
    # buttons (same rules as the site): row1 platforms, row2 AniDB/TVDB/TMDB, row3 AniList / MAL / site page
    rows = linkfix.tg_rows(e, SITE)
    ecchi = any(str(x).lower() == "ecchi" for x in si.get("genres") or [])
    cover = None if ecchi else ((si.get("cover_url") or ix.get("cover_url") or "").replace("/cover/medium/", "/cover/large/") or (SITE + "c/default.jpg"))
    return cover, cap, {"inline_keyboard": rows}

def send(chat, cover, cap, kb):
    r = _send(chat, cover, cap, kb)
    if not r.get("ok") and "BUTTON" in (r.get("description") or "").upper():      # one bad button url must never lose the post: keep only the site button
        kb = {"inline_keyboard": [[b for b in row if "#/series/" in b["url"]] for row in kb["inline_keyboard"]]}
        kb["inline_keyboard"] = [r_ for r_ in kb["inline_keyboard"] if r_]
        r = _send(chat, cover, cap, kb)
    return r

def _send(chat, cover, cap, kb):
    if cover:
        r = api("sendPhoto", {"chat_id": chat, "photo": cover, "caption": cap, "parse_mode": "HTML", "reply_markup": kb})
        if r.get("ok") or "rights" in (r.get("description") or "") or "not found" in (r.get("description") or ""): return r
    return api("sendMessage", {"chat_id": chat, "text": cap, "parse_mode": "HTML", "reply_markup": kb, "disable_web_page_preview": True})

def site_episodes(now_s):
    """Episodes as they are on the site: tree/data built this run (live) else the published repo data (shadow)."""
    import glob
    root = os.path.join(HERE, "publisher/tree/data") if CFG.get("deploy") == "live" and os.path.isdir(os.path.join(HERE, "publisher/tree/data/days")) \
        else os.path.join(os.path.dirname(HERE), "data")
    out = []
    for f in sorted(glob.glob(os.path.join(root, "days", "*.json"))):
        out += load(f, {}).get("episodes", [])
    idx = {str(x.get("anilist_id")): x for x in load(os.path.join(root, "series", "index.json"), [])}
    return out, idx

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--test-one", action="store_true"); a = ap.parse_args()
    now = datetime.now(UTC); NOW = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    if not TG.get("enabled", True) and not (a.dry_run or a.test_one): print("telegram: disabled in config"); return
    if not os.environ.get("TELEGRAM_BOT_TOKEN") and not a.dry_run: print("telegram: no token"); return
    chat = TG.get("chat_id") or "@rusumi_channel"
    site, idx = site_episodes(NOW)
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
        by_key = {"%s:%s" % (e.get("anilist_id"), e.get("episode")): e for e in site}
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
    # queue = every released, already-aired, non-rerun, non-adult episode on the site that was never posted (oldest first)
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
    H_p = os.path.join(HERE, "state/health.json"); H = load(H_p, {})
    if a.test_one:
        e = todo[-1] if todo else sorted(site, key=lambda x: x.get("air_time_utc", ""))[-1]
        pick = os.environ.get("TG_TEST_PICK")
        if pick: e = [x for x in site if x.get("id") == pick][0]
        cover, cap, kb = prep(e, test=True); r = send(chat, cover, cap, kb)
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
        if a.dry_run: print("----", "photo:" if cover else "text-only", cover, len(cap)); print(cap); print(json.dumps(kb, ensure_ascii=False)); continue
        r = send(chat, cover, cap, kb)
        if not r.get("ok"):
            err = r.get("description"); print("telegram: send failed:", err)
            if any(x in (err or "") for x in ("rights", "not found", "Unauthorized", "kicked", "administrator")): break
            time.sleep(gap); continue
        S["posted"]["%s:%s" % (e["anilist_id"], e["episode"])] = {"at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "msg": r["result"]["message_id"], "v": fv, "bv": bv}
        sent += 1; save(sp, S); time.sleep(gap)
    if not a.dry_run:
        S["updated_utc"] = NOW; save(sp, S)
        H["telegram"] = {"run_utc": NOW, "sent": sent, "queue_left": max(0, len(todo) - sent), "ok": err is None, "error": err,
                         "posted_total": len(S["posted"]), "reformatted": redo, "buttons_fixed": fixed, "format_version": fv, "chat": chat}
        save(H_p, H)
    print("telegram: queue=%d sent=%d left=%d err=%s" % (len(todo), sent, max(0, len(todo) - sent), err))

if __name__ == "__main__":
    main()

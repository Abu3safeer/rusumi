#!/usr/bin/env python3
"""Telegram channel publisher (no AI). Posts each newly RELEASED, confirmed episode once (no reruns / held / delayed / adult).
Runs only when config deploy == "live" and telegram.enabled, or with --dry-run (prints, sends nothing).
Env: TELEGRAM_BOT_TOKEN (never printed). State: state/telegram_posted.json. Health: state/health.json["telegram"].
Usage: telegram.py [--dry-run] [--test-one]   (--test-one: post+delete one sample marked as test)"""
import argparse, html, json, os, re, sys, time, urllib.request, urllib.parse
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
    return "#" + t[:40] if t else ""

def fmt_time(iso):
    t = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(RIY)
    h = t.hour % 12 or 12; ampm = "ص" if t.hour < 12 else "م"
    return "%s %d %s · %d:%02d %s (بتوقيت الرياض)" % (DAYS[t.weekday()], t.day, MONTHS[t.month - 1], h, t.minute, ampm)

def build(e, ctx, test=False):
    aid = str(e["anilist_id"]); si = ctx["series"].get(aid) or {}; meta = (ctx["pub"].get(aid) or {}).get("meta") or {}
    idx = ctx["index"].get(aid) or {}
    name = e.get("title_ar") or si.get("title_ar") or meta.get("title_ar") or idx.get("title_ar") or e.get("title_en") or e["title"]
    orig = e["title"] if e["title"] != name else (e.get("title_en") or "")
    k = "%s:%s" % (aid, e["episode"]); lk = ctx["links"].get(k) or {}
    btn = []; seen = set()
    for p in lk.get("platforms") or []:
        if p.get("level") == "episode" and p.get("url") and p["url"] not in seen:
            btn.append({"text": "▶️ " + p["name"], "url": p["url"]}); seen.add(p["url"])
    if e.get("platform_episode_url") and e["platform_episode_url"] not in seen:
        pl = ((e.get("cross_check") or {}).get("official_platform") or {}).get("platform") or "المنصة الرسمية"
        btn.append({"text": "▶️ " + pl, "url": e["platform_episode_url"]})
    plats = list(dict.fromkeys(b["text"][3:] for b in btn)) or [p for p in (e.get("platform") or [])][:3]
    rows = [btn[i:i + 2] for i in range(0, min(len(btn), 4), 2)] + [[{"text": "📄 صفحة العمل", "url": SITE + "#/anime/" + aid}]]
    tags = " ".join(dict.fromkeys(x for x in (hashtag(name), hashtag(e.get("title_en") or ""), hashtag(e["title"])) if x))
    cap = ("🧪 <b>رسالة تجريبية — سيتم حذفها</b>\n\n" if test else "") + \
          "<b>%s</b>%s\n\n🎬 الحلقة %s\n🕒 %s\n📺 %s\n\n%s" % (
        esc(name), ("\n<i>%s</i>" % esc(orig)) if orig else "", e["episode"], fmt_time(e["air_time_utc"]),
        esc("، ".join(plats) if plats else "—"), esc(tags))
    ecchi = e.get("is_ecchi") or any(g.lower() == "ecchi" for g in (si.get("genres") or e.get("genres") or []))
    cover = None if ecchi else (si.get("cover_url") or "").replace("/cover/medium/", "/cover/large/") or None
    return cover, cap, {"inline_keyboard": rows}

def send(chat, cover, cap, kb):
    if cover:
        r = api("sendPhoto", {"chat_id": chat, "photo": cover, "caption": cap, "parse_mode": "HTML", "reply_markup": kb})
        if r.get("ok") or "rights" in (r.get("description") or "") or "not found" in (r.get("description") or ""): return r
    return api("sendMessage", {"chat_id": chat, "text": cap, "parse_mode": "HTML", "reply_markup": kb, "disable_web_page_preview": True})

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--test-one", action="store_true"); a = ap.parse_args()
    now = datetime.now(UTC); NOW = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    live = CFG.get("deploy") == "live" and TG.get("enabled", True)
    if not (live or a.dry_run or a.test_one): print("telegram: shadow mode, nothing to do"); return
    chat = TG.get("chat_id") or "@rusumi_channel"
    eps = load(os.path.join(HERE, "tracker/episodes.json"), {}).get("episodes", [])
    ctx = {"series": load(os.path.join(HERE, "enrichment/enrich.json"), {}).get("series", {}),
           "links": {"%s:%s" % (l.get("anilist_id"), l.get("episode")): l for l in load(os.path.join(HERE, "links/links.json"), [])},
           "pub": {}, "index": {str(x.get("anilist_id")): x for x in load(os.path.join(os.path.dirname(HERE), "data/series/index.json"), [])}}
    pdir = os.path.join(HERE, "publisher/state/series")
    blocked = {str(x) for x in load(os.path.join(HERE, "publisher/config.json"), {}).get("blocked_anilist_ids", [])}
    sp = os.path.join(HERE, "state/telegram_posted.json"); S = load(sp, {})
    elig = []
    for e in eps:
        if e.get("release_status") != "released" or e.get("is_rerun") or not isinstance(e.get("episode"), int) or not e.get("anilist_id"): continue
        aid = str(e["anilist_id"]); si = ctx["series"].get(aid) or {}
        if aid in blocked or si.get("is_adult") or any(g.lower() == "hentai" for g in (si.get("genres") or e.get("genres") or [])): continue
        if e["air_time_utc"] > NOW: continue
        elig.append(e)
    for e in elig:
        aid = str(e["anilist_id"])
        if aid not in ctx["pub"]: ctx["pub"][aid] = load(os.path.join(pdir, aid + ".json"), {})
    H_p = os.path.join(HERE, "state/health.json"); H = load(H_p, {})
    if a.test_one:
        pick = os.environ.get("TG_TEST_PICK")
        e = [x for x in elig if "%s:%s" % (x["anilist_id"], x["episode"]) == pick][0] if pick else sorted(elig, key=lambda x: x["air_time_utc"])[-1]
        cover, cap, kb = build(e, ctx, test=True); r = send(chat, cover, cap, kb)
        print("test send ok=%s desc=%s msg=%s" % (r.get("ok"), r.get("description"), (r.get("result") or {}).get("message_id")))
        print(cap); print(json.dumps(kb, ensure_ascii=False)); print("photo:", cover)
        if r.get("ok") and "--keep" not in sys.argv:
            time.sleep(int(os.environ.get("TG_TEST_HOLD", "20")))
            d = api("deleteMessage", {"chat_id": chat, "message_id": r["result"]["message_id"]}); print("deleted:", d.get("ok"))
        return
    if not S.get("since_utc"):   # first live run: no backfill
        S = {"since_utc": NOW, "posted": {}}
        if not a.dry_run: save(sp, S); print("telegram: first run, cutover at", NOW, "- nothing backfilled"); return
    since = S["since_utc"] if not a.dry_run else (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    def fresh(e):   # confirmed (first marked released) after cutover, and confirmed within 24h of airing (no old floods)
        rel = e.get("released_at_utc")
        if not rel or rel < since: return False
        p = lambda x: datetime.fromisoformat(x.replace("Z", "+00:00"))
        return p(rel) - p(e["air_time_utc"]) <= timedelta(hours=int(TG.get("max_confirm_delay_hours", 24)))
    todo = [e for e in sorted(elig, key=lambda x: x.get("released_at_utc") or "") if fresh(e) and "%s:%s" % (e["anilist_id"], e["episode"]) not in S.get("posted", {})]
    maxn = int(TG.get("max_posts_per_run", 15)); gap = float(TG.get("seconds_between_posts", 4)); sent = 0; err = None
    for e in todo[:maxn]:
        cover, cap, kb = build(e, ctx)
        if a.dry_run: print("----", "photo:" if cover else "text-only", cover); print(cap); print(json.dumps(kb, ensure_ascii=False)); continue
        r = send(chat, cover, cap, kb)
        if not r.get("ok"):
            err = r.get("description"); print("telegram: send failed:", err)
            if any(x in (err or "") for x in ("rights", "not found", "Unauthorized", "kicked", "administrator")): break
            continue
        S.setdefault("posted", {})["%s:%s" % (e["anilist_id"], e["episode"])] = {"at": NOW, "msg": r["result"]["message_id"]}
        sent += 1; save(sp, S); time.sleep(gap)
    if not a.dry_run:
        cut = (now - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        S["posted"] = {k: v for k, v in S.get("posted", {}).items() if v.get("at", NOW) >= cut}; save(sp, S)
        H["telegram"] = {"run_utc": NOW, "sent": sent, "pending": max(0, len(todo) - sent), "ok": err is None, "error": err}; save(H_p, H)
    print("telegram: eligible=%d todo=%d sent=%d err=%s" % (len(elig), len(todo), sent, err))

if __name__ == "__main__":
    main()

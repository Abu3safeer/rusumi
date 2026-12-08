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
        aid = str(e["anilist_id"]); si = dict(e.get("series_info") or {})
        if not si.get("cover_url") and (idx.get(aid) or {}).get("cover_url"): si["cover_url"] = idx[aid]["cover_url"]
        rec = {"anilist_id": e["anilist_id"], "episode": e["episode"], "title": e.get("title") or e.get("title_en") or "", "title_en": e.get("title_en"),
               "title_ar": e.get("title_ar") or si.get("title_ar"), "air_time_utc": e["air_time_utc"], "platform": [], "genres": si.get("genres") or []}
        ctx = {"series": {aid: si}, "pub": {}, "index": idx,
               "links": {"%s:%s" % (aid, e["episode"]): {"platforms": [p for p in e.get("platform_links") or [] if p.get("url")]}}}
        return build(rec, ctx, test=test)
    H_p = os.path.join(HERE, "state/health.json"); H = load(H_p, {})
    if a.test_one:
        e = todo[-1] if todo else sorted(site, key=lambda x: x.get("air_time_utc", ""))[-1]
        cover, cap, kb = prep(e, test=True); r = send(chat, cover, cap, kb)
        print("test send ok=%s desc=%s" % (r.get("ok"), r.get("description"))); print(cap)
        if r.get("ok"):
            time.sleep(int(os.environ.get("TG_TEST_HOLD", "20"))); print("deleted:", api("deleteMessage", {"chat_id": chat, "message_id": r["result"]["message_id"]}).get("ok"))
        return
    maxn = int(TG.get("max_posts_per_run", 60)); gap = float(TG.get("seconds_between_posts", 4)); sent = 0; err = None
    budget = time.time() + float(TG.get("max_seconds_per_run", 420))
    for e in todo[:maxn]:
        if time.time() > budget: break
        cover, cap, kb = prep(e)
        if a.dry_run: print("----", "photo:" if cover else "text-only", cover); print(cap); continue
        r = send(chat, cover, cap, kb)
        if not r.get("ok"):
            err = r.get("description"); print("telegram: send failed:", err)
            if any(x in (err or "") for x in ("rights", "not found", "Unauthorized", "kicked", "administrator")): break
            time.sleep(gap); continue
        S["posted"]["%s:%s" % (e["anilist_id"], e["episode"])] = {"at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "msg": r["result"]["message_id"]}
        sent += 1; save(sp, S); time.sleep(gap)
    if not a.dry_run:
        S["updated_utc"] = NOW; save(sp, S)
        H["telegram"] = {"run_utc": NOW, "sent": sent, "queue_left": max(0, len(todo) - sent), "ok": err is None, "error": err,
                         "posted_total": len(S["posted"]), "chat": chat}
        save(H_p, H)
    print("telegram: queue=%d sent=%d left=%d err=%s" % (len(todo), sent, max(0, len(todo) - sent), err))

if __name__ == "__main__":
    main()

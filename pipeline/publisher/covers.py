#!/usr/bin/env python3
"""Rusumi: build small local cover thumbnails site/c/<anilist_id>.webp (+ site/c/idx.json: ids that have a cover, ids tagged Ecchi) from the published tree data.
Cheap: only downloads covers that are missing. Safe to call from publish.py (never raises)."""
import json, os, glob, io, sys, concurrent.futures as cf
BASE = os.path.dirname(os.path.abspath(__file__))
TREE = os.path.join(BASE, "tree", "data"); OUT = os.path.join(BASE, "site", "c")
W, H = 150, 212

def _load(p):
    try:
        with open(p, encoding="utf-8") as f: return json.load(f)
    except Exception: return None

def collect():
    urls, ecchi = {}, set()
    def see(aid, si):
        if aid is None or not isinstance(si, dict): return
        aid = str(aid)
        if si.get("cover_url") and aid not in urls: urls[aid] = si["cover_url"]
        if any(str(g).lower() == "ecchi" for g in (si.get("genres") or [])): ecchi.add(aid)
    for x in _load(os.path.join(TREE, "series", "index.json")) or []:
        if isinstance(x, dict) and x.get("cover_url"): urls.setdefault(str(x.get("anilist_id")), x["cover_url"])
    for p in glob.glob(os.path.join(TREE, "series", "[0-9]*.json")):
        j = _load(p) or {}; see(os.path.basename(p)[:-5], j.get("series_info"))
    for p in glob.glob(os.path.join(TREE, "days", "*.json")):
        for e in (_load(p) or {}).get("episodes", []): see(e.get("anilist_id"), e.get("series_info"))
    return urls, ecchi

def fetch(aid, url):
    import requests
    from PIL import Image
    dst = os.path.join(OUT, aid + ".webp")
    try:
        r = requests.get(url, timeout=25, headers={"User-Agent": "rusumi-covers/1.0"}); r.raise_for_status()
        im = Image.open(io.BytesIO(r.content)).convert("RGB")
        im.thumbnail((W * 2, H * 2)); sc = max(W / im.width, H / im.height)
        if sc < 1: im = im.resize((max(1, round(im.width * sc)), max(1, round(im.height * sc))), Image.LANCZOS)
        l, t = max(0, (im.width - W) // 2), max(0, (im.height - H) // 2)
        im = im.crop((l, t, l + min(W, im.width), t + min(H, im.height)))
        im.save(dst, "WEBP", quality=62, method=6); return aid, True
    except Exception as ex:
        return aid, str(ex)[:80]

def run():
    os.makedirs(OUT, exist_ok=True)
    urls, ecchi = collect(); todo = [(a, u) for a, u in urls.items() if a.isdigit() and not os.path.exists(os.path.join(OUT, a + ".webp"))]
    ok = bad = 0
    if todo:
        with cf.ThreadPoolExecutor(6) as ex:
            for aid, r in ex.map(lambda t: fetch(*t), todo):
                if r is True: ok += 1
                else: bad += 1; print("[covers] fail", aid, r)
    have = sorted((fn[:-5] for fn in os.listdir(OUT) if fn.endswith(".webp")), key=int)
    p = os.path.join(OUT, "idx.json"); new = json.dumps({"c": have, "e": sorted(ecchi, key=int)}, separators=(",", ":"))
    if not os.path.exists(p) or open(p).read() != new: open(p, "w").write(new)
    print("[covers] have=%d new=%d failed=%d ecchi=%d" % (len(urls), ok, bad, len(ecchi)))
    return ok

if __name__ == "__main__":
    run()

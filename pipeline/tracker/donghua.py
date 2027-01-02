"""Donghua discovery straight from official platform episode lists (no AI).
Tencent Video (episode list API, trailers excluded), iQIYI (album avlistinfo/baseinfo), Youku (search API updateNotice), Bilibili (pgc season API).
Returns the latest RELEASED episode per show + its official episode URL. Platform numbering wins over AniList."""
import json, re, time, urllib.parse
import crosscheck as CC

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
# Since 2026-12-31 the old PageServer/GetPageData episode-list call answers with an empty module list.
# The current v.qq.com detail page loads the same public episode list through PageService/getPage.
TQ = "https://pbaccess.video.qq.com/trpc.vector_layout.page_view.PageService/getPage?video_appid=3000010&vversion_platform=2&vversion_name=8.5.96"
TQ_HEADERS = dict(UA, **{"Content-Type": "application/json", "Origin": "https://v.qq.com", "Referer": "https://v.qq.com/"})

def _tq_post(page_params, bypass):
    body = {"page_params": page_params, "page_bypass_params": bypass, "page_context": {}}
    j = json.loads(CC.http(TQ, json.dumps(body).encode(), TQ_HEADERS))
    if j.get("ret") not in (0, None): raise RuntimeError("Tencent ret=%s %s" % (j.get("ret"), str(j.get("msg"))[:80]))
    for c in (j.get("data") or {}).get("CardList") or []:
        if c.get("type") == "pc_web_episode_list": return c
    return None

def _tq_main(cid):
    return _tq_post({"req_from": "web_vsite", "page_type": "detail_operation", "id_type": "1", "cid": cid, "vid": "", "lid": "",
                     "page_num": "", "page_context": "", "detail_page_type": "1"},
                    {"params": {"caller_id": "3000010", "platform_id": "2"}, "scene": "desk_detail", "app_version": ""})

def _tq_tab(cid, page_id, ctx):
    return _tq_post({"cid": cid, "vid": "", "page_id": page_id, "page_context": ctx, "page_type": "detail_operation",
                     "new_mark_label_enabled": "1", "req_from": "", "is_pc_new_detail_page": "1", "is_from_web_flyflow": "0"},
                    {"params": {"caller_id": "3000010", "platform_id": "2", "page_type": "detail_operation", "page_id": page_id,
                      "data_mode": "default", "user_mode": "default", "new_mark_label_enabled": "1"}, "scene": "operation", "app_version": ""})

def _tq_items(card):
    """(episode, vid, is_trailer, play_title) for numbered episode entries of one episode-list card."""
    out = []
    ch = (card or {}).get("children_list") or {}
    groups = ch.values() if isinstance(ch, dict) else ch
    for g in groups:
        for x in (g.get("cards") or []) if isinstance(g, dict) else []:
            p = x.get("params") or {}
            vid = p.get("vid") or x.get("id")
            if not vid or not str(p.get("title", "")).isdigit(): continue
            out.append((int(p["title"]), vid, p.get("is_trailer") == "1", p.get("play_title")))
    return out

def _tq_released(items):
    """Released numbered episodes. The list repeats episodes in a second block flagged is_trailer=1, so an episode counts
    as released when at least one of its entries is not a trailer; previews of upcoming episodes appear only as trailers."""
    released = {}
    for n, vid, trailer, title in items:
        if not trailer and n not in released: released[n] = (vid, title)
    return released

def tencent(cid):
    card = _tq_main(cid)
    if card is None: return None
    items = _tq_items(card)
    tabs = json.loads((card.get("params") or {}).get("tabs") or "[]")
    page_id = (card.get("params") or {}).get("page_id") or "vsite_episode_list"
    # walk tabs from the last one back until a released episode is found (the last tab can hold only upcoming previews)
    i = len(tabs) - 1
    while i >= 0 and not tabs[i].get("selected"):
        tab_items = _tq_items(_tq_tab(cid, page_id, tabs[i].get("page_context") or ""))
        items += tab_items
        if _tq_released(tab_items): break
        i -= 1
        time.sleep(0.3)
    # the newest tab can start after an episode that belongs with the recent ones (e.g. tab 721-723 while 720 is on the
    # previous tab), so also read the tab before the newest released one
    if i - 1 >= 0 and i < len(tabs) and not tabs[i - 1].get("selected"):
        time.sleep(0.3)
        items += _tq_items(_tq_tab(cid, page_id, tabs[i - 1].get("page_context") or ""))
    released = _tq_released(items)
    if not released: return None
    n = max(released); vid, title = released[n]
    # recent released episodes with their platform publish time (video_checkup_time, China time), so a newly listed
    # episode gets the platform time instead of the detection time, and episodes skipped between runs can be backfilled
    recent = sorted(released)[-15:]
    times = checkup_times([released[x][0] for x in recent])
    alleps = [{"episode": x, "url": "https://v.qq.com/x/cover/%s/%s.html" % (cid, released[x][0]),
               "publish_ms": times.get(released[x][0])} for x in recent]
    return {"episode": n, "url": "https://v.qq.com/x/cover/%s/%s.html" % (cid, vid), "title": title, "platform": "Tencent Video",
            "publish_ms": times.get(vid), "episodes": alleps}

def checkup_times(vids):
    """{vid: publish time in ms} from Tencent's public video info endpoint (video_checkup_time is UTC+8)."""
    out = {}
    vids = [v for v in vids if v]
    for i in range(0, len(vids), 20):
        u = ("https://union.video.qq.com/fcgi-bin/data?otype=json&tid=682&appid=20001238&appkey=6c03bbe9658448a4&idlist="
             + ",".join(vids[i:i + 20]))
        try:
            s = CC.http(u, headers=UA).decode("utf-8", "replace")
            j = json.loads(s[s.index("{"):s.rindex("}") + 1])
        except Exception:
            continue
        for r in j.get("results") or []:
            ct = (r.get("fields") or {}).get("video_checkup_time")
            if not ct: continue
            try:
                t = datetime.datetime.fromisoformat(str(ct)).replace(tzinfo=datetime.timezone(datetime.timedelta(hours=8)))
                out[r.get("id")] = int(t.timestamp() * 1000)
            except Exception:
                pass
    return out

def iqiyi(aid):
    h = dict(UA, Referer="https://www.iqiyi.com/")
    j = json.loads(CC.http("https://pcw-api.iqiyi.com/albums/album/avlistinfo?aid=%s&page=1&size=100" % aid, headers=h))["data"]
    total = int(j.get("total") or 0); latest = int(j.get("latestOrder") or 0)
    lst = j.get("epsodelist") or []
    if total > 100:
        pg = (total + 99) // 100
        lst = json.loads(CC.http("https://pcw-api.iqiyi.com/albums/album/avlistinfo?aid=%s&page=%d&size=100" % (aid, pg), headers=h))["data"].get("epsodelist") or []
    eps = [e for e in lst if str(e.get("order", "")).isdigit() and int(e["order"]) <= latest and e.get("payMark") is not None]
    if not eps: eps = [e for e in lst if str(e.get("order", "")).isdigit()]
    if not eps: return None
    e = max(eps, key=lambda x: int(x["order"]))
    return {"episode": int(e["order"]), "url": e.get("playUrl"), "title": e.get("subtitle") or e.get("name"), "platform": "iQIYI",
            "publish_ms": e.get("publishTime")}

def youku(show_id, keyword):
    j = json.loads(CC.http("https://search.youku.com/api/search?keyword=%s&pg=1" % urllib.parse.quote(keyword), headers=UA))
    for comp in j.get("pageComponentList") or []:
        cd = comp.get("commonData") or {}
        if cd.get("showId") != show_id and cd.get("realShowId") != show_id: continue
        s = json.dumps(comp, ensure_ascii=False)
        m = re.search(r"更新至(\d+)", s)
        # finished shows show "N集全" / "全N集" instead of "更新至N"
        if not m: m = re.search(r"(\d+)集全|全(\d+)集", s)
        if not m: return None
        n = int(m.group(1) or m.group(2)); url = None
        entries = [(vid, int(disp), stage) for vid, disp, stage in
                   re.findall(r'"videoId": ?"([^"]+)".{0,200}?"displayName": ?"(\d+)", ?"showVideoStage": ?(null|"?\d+"?)', s)]
        # an entry with showVideoStage null is a preview/trailer (预告片) of an episode that is not out yet;
        # "更新至N" can already announce it, so the latest RELEASED episode is the highest staged entry below it
        listed = [d for _, d, _ in entries if d <= n]
        staged = [d for _, d, st in entries if d <= n and st not in ("null", "")]
        if n not in staged and staged:
            n = max(staged)
        for vid, disp, stage in entries:
            if disp == n and stage not in ("null", ""): url = "https://v.youku.com/v_show/id_%s.html" % vid
        out = {"episode": n, "url": url, "title": None, "platform": "Youku"}
        alleps = []
        for d in sorted({d for _, d, st in entries if d <= n and st not in ("null", "")}):
            vid = next(v for v, dd, st in entries if dd == d and st not in ("null", ""))
            alleps.append({"episode": d, "url": "https://v.youku.com/v_show/id_%s.html" % vid, "publish_ms": youku_publish_ms(vid)})
        if alleps:
            out["episodes"] = alleps[-6:]
            if alleps[-1]["episode"] == n: out["publish_ms"] = alleps[-1]["publish_ms"]
        return out

def youku_publish_ms(vid):
    """Publish time (ms) of a Youku video from the public video info endpoint; the time is China time (UTC+8)."""
    try:
        j = json.loads(CC.http("https://openapi.youku.com/v2/videos/show.json?client_id=53e6cc67237fc59a&video_id=%s" % vid, headers=UA))
        if float(j.get("duration") or 0) < 120: return None      # short clip = preview, not the episode
        t = datetime.datetime.fromisoformat(str(j.get("published"))).replace(tzinfo=datetime.timezone(datetime.timedelta(hours=8)))
        return int(t.timestamp() * 1000)
    except Exception:
        return None
    return None

def bilibili(season_id):
    j = json.loads(CC.http("https://api.bilibili.com/pgc/view/web/season?season_id=%s" % season_id, headers=UA))
    # badge 预告 = preview/trailer entry (not released yet); it carries the number of the NEXT episode
    eps = [e for e in (j.get("result") or {}).get("episodes") or [] if str(e.get("title", "")).isdigit()
           and e.get("badge") != "预告" and e.get("section_type") != 1]
    if not eps: return None
    e = max(eps, key=lambda x: int(x["title"]))
    alleps = sorted([{"episode": int(x["title"]), "url": "https://www.bilibili.com/bangumi/play/ep%s" % x["ep_id"],
                      "publish_ms": (x.get("pub_time") or 0) * 1000} for x in eps], key=lambda x: x["episode"])
    return {"episode": int(e["title"]), "url": "https://www.bilibili.com/bangumi/play/ep%s" % e["ep_id"], "title": e.get("long_title"),
            "platform": "Bilibili", "publish_ms": (e.get("pub_time") or 0) * 1000, "episodes": alleps}

PAT = {"tencent": r"v\.qq\.com/(?:x/cover|detail/[a-z]|x/page)/([a-z0-9]{15})",
       "iqiyi_url": r"iqiyi\.com/(?:a_|v_)([a-z0-9]+)\.html",
       "youku": r"youku\.(?:com|tv)/.*?[?&]s=([0-9a-f]{20})",
       # locale prefixes such as /zh-Hans/ are allowed; media/md<id> links are resolved to the season id
       "bilibili": r"bilibili\.com/(?:[a-zA-Z-]+/)?bangumi/play/ss(\d+)",
       "bilibili_md": r"bilibili\.com/(?:[a-zA-Z-]+/)?bangumi/media/md(\d+)",
       # video links (v_show/id_...) carry no show id; the show id is read from the video page
       "youku_vid": r"youku\.(?:com|tv)/(?:v/)?v_show/id_([A-Za-z0-9=]+)",
       # iQiyi international (iq.com) album pages
       "iq_album": r"iq\.com/(?:[a-z-]+/)?album/([A-Za-z0-9-]+)"}

def bilibili_season_from_media(md):
    j = json.loads(CC.http("https://api.bilibili.com/pgc/review/user?media_id=%s" % md, headers=UA))
    sid = ((j.get("result") or {}).get("media") or {}).get("season_id")
    return str(sid) if sid else None

def youku_show_from_video(vid):
    b = CC.http("https://v.youku.com/v_show/id_%s.html" % vid, headers=UA).decode("utf-8", "replace")
    m = re.search(r'"showId":\s*"([0-9a-f]{20})"', b)
    return m.group(1) if m else None

def iq_album(slug):
    """Latest released episode of an iq.com album, from the public album page data (__NEXT_DATA__)."""
    url = "https://www.iq.com/album/%s" % slug
    b = CC.http(url, headers=UA).decode("utf-8", "replace")
    m = re.search(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', b, re.S)
    if not m: return None
    alb = ((json.loads(m.group(1)).get("props") or {}).get("initialState") or {}).get("album") or {}
    info = alb.get("videoAlbumInfo") or {}
    n = info.get("maxOrder")
    if not isinstance(n, int) or n < 1: return None
    pub = None
    for lst in (alb.get("cacheAlbumList") or {}).values() if isinstance(alb.get("cacheAlbumList"), dict) else []:
        for e in lst or []:
            if isinstance(e, dict) and e.get("order") == n and e.get("contentType") in (None, 1):
                try:
                    pub = int(datetime.datetime.fromisoformat(str(e.get("publishTime"))).replace(tzinfo=datetime.timezone(datetime.timedelta(hours=8))).timestamp() * 1000)
                except Exception: pub = None
    return {"episode": n, "url": url, "title": info.get("name"), "platform": "iQIYI", "publish_ms": pub}

import datetime

def ids_from_links(links):
    out = {}
    for l in links or []:
        u = l.get("url") or ""
        for k, p in PAT.items():
            m = re.search(p, u)
            if m and k not in out:
                if k == "youku_vid":
                    if "youku" in out: continue
                    try:
                        sid = youku_show_from_video(m.group(1))
                        if sid: out["youku"] = sid
                    except Exception:
                        pass
                    continue
                if k == "iq_album":
                    if "iq_album" in out: continue
                    out["iq_album"] = m.group(1)
                    continue
                if k == "bilibili_md":
                    if "bilibili" in out: continue
                    try:
                        sid = bilibili_season_from_media(m.group(1))
                        if sid: out["bilibili"] = sid; out["bilibili_media"] = m.group(1)
                    except Exception:
                        pass
                    continue
                out[k] = m.group(1)
    return out

def latest_for(ent):
    """Try every mapped platform; return the highest released episode seen (platform numbering) + all observations."""
    obs = []; errs = []
    for k, fn in (("tencent", lambda v: tencent(v)), ("iqiyi", lambda v: iqiyi(v)),
                  ("youku", lambda v: youku(v, ent.get("youku_keyword") or ent.get("native") or ent.get("title"))), ("bilibili", lambda v: bilibili(v)),
                  ("iq_album", lambda v: iq_album(v))):
        v = ent.get(k)
        if not v: continue
        try:
            r = fn(v)
            if r: obs.append(r)
        except Exception as e:
            errs.append("%s: %s" % (k, str(e)[:120]))
        time.sleep(0.3)
    best = max(obs, key=lambda r: r["episode"]) if obs else None
    return best, obs, errs

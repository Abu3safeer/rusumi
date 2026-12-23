"""Donghua discovery straight from official platform episode lists (no AI).
Tencent Video (episode list API, trailers excluded), iQIYI (album avlistinfo/baseinfo), Youku (search API updateNotice), Bilibili (pgc season API).
Returns the latest RELEASED episode per show + its official episode URL. Platform numbering wins over AniList."""
import json, re, time, urllib.parse
import crosscheck as CC

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
TQ = "https://pbaccess.video.qq.com/trpc.universal_backend_service.page_server_rpc.PageServer/GetPageData?video_appid=3000010&vplatform=2"

def _tq_page(cid, ctx=""):
    body = {"page_params": {"req_from": "web_vsite", "page_id": "vsite_episode_list", "page_type": "detail_operation", "id_type": "1",
            "page_size": "", "cid": cid, "vid": "", "lid": "", "page_num": "", "page_context": ctx, "detail_page_type": "1"}, "has_cache": 1}
    b = CC.http(TQ, json.dumps(body).encode(), dict(UA, **{"Content-Type": "application/json", "Origin": "https://v.qq.com", "Referer": "https://v.qq.com/"}))
    return json.loads(b)["data"]["module_list_datas"][0]["module_datas"][0]

def tencent(cid):
    md = _tq_page(cid)
    tabs = json.loads((md.get("module_params") or {}).get("tabs") or "[]")
    if tabs and not tabs[-1].get("selected"): md = _tq_page(cid, tabs[-1]["page_context"])
    best = None
    for it in md["item_data_lists"]["item_datas"]:
        p = it.get("item_params") or {}
        if p.get("is_trailer") == "1" or not p.get("vid") or not str(p.get("title", "")).isdigit(): continue
        n = int(p["title"])
        if not best or n > best[0]: best = (n, "https://v.qq.com/x/cover/%s/%s.html" % (cid, p["vid"]), p.get("play_title"))
    return best and {"episode": best[0], "url": best[1], "title": best[2], "platform": "Tencent Video"}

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
        if not m: return None
        n = int(m.group(1)); url = None
        for vid, disp, stage in re.findall(r'"videoId": ?"([^"]+)".{0,200}?"displayName": ?"(\d+)", ?"showVideoStage": ?("?\d*"?|null)', s):
            if int(disp) == n and stage != "null": url = "https://v.youku.com/v_show/id_%s.html" % vid
        return {"episode": n, "url": url, "title": None, "platform": "Youku"}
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

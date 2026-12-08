#!/usr/bin/env python3
"""Find official per-episode watch-page URLs for aired episodes in
/workspace/anime-tracker/episodes.json and merge them into links.json.

Idempotent, usage-minimizing (hourly routine): exits without any network call when all aired
episodes are recorded and no capped retry is due. Series/platform ids are stored once in
state/series_map.json; AniList is queried only for titles not yet mapped. Series-level results
are retried at most 6 times (~6, 12, 18, 24, 36, 48 h after air), then left as series.
"""
import argparse, fcntl, hashlib, html, json, os, re, sys, time, traceback, urllib.parse
from datetime import datetime, timezone, timedelta
import xml.etree.ElementTree as ET

# Paths: defaults are relative to this script's own directory (a copy run from elsewhere writes next to itself,
# never into production). Override with env APL_BASE / APL_STATE_DIR / APL_LINKS / APL_INPUT or CLI flags
# --base / --state-dir / --out / --input (CLI wins over env).
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE = SCRIPT_DIR
sys.path.insert(0, SCRIPT_DIR)
import http_util
from http_util import fetch, anilist

INPUT = '/workspace/anime-tracker/episodes.json'
OUT = os.path.join(BASE, 'links.json')
STATE = os.path.join(BASE, 'state')

def configure_paths(base=None, state_dir=None, out=None, inp=None):
    global BASE, INPUT, OUT, STATE, MAP_P
    BASE = os.path.abspath(base or os.environ.get('APL_BASE') or SCRIPT_DIR)
    STATE = os.path.abspath(state_dir or os.environ.get('APL_STATE_DIR') or os.path.join(BASE, 'state'))
    OUT = os.path.abspath(out or os.environ.get('APL_LINKS') or os.path.join(BASE, 'links.json'))
    INPUT = os.path.abspath(inp or os.environ.get('APL_INPUT') or INPUT)
    MAP_P = os.path.join(STATE, 'series_map.json')
    os.makedirs(STATE, exist_ok=True)
CR_FEEDS = {'ar-SA': 'https://crrss.netlify.app/ar-SA.xml', 'en-US': 'https://crrss.netlify.app/en-US.xml'}
NOW = datetime.now(timezone.utc)
MATCH_WINDOW = timedelta(hours=36)
EARLY_LIMIT = timedelta(days=7)
DATE_MATCH_WINDOW = timedelta(hours=12)
LOG = []
MAP_P = os.path.join(STATE, 'series_map.json')
MAP = {}            # series_map: str(anilist_id) -> {title, titles, mapped_at_utc, platforms:[listing]}
HEAVY = {'v': True}
# set per listing from series_map 'episode_offset' (cumulative numbering)
EPISODE_OFFSET = 0
RETRY_HOURS = (6, 12, 24, 48)   # at most 4 retries per (episode, platform listing), at ~6, 12, 24, 48 h after air time

def listing_key(l):
    return l['site'] + '|' + (l['url'] or '')

def anilist_id_of(media):
    return str(media['id'])

def log(*a):
    msg = ' '.join(str(x) for x in a)
    LOG.append(msg); print(msg, flush=True)

def iso(dt): return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
def parse_iso(s): return datetime.fromisoformat(s.replace('Z', '+00:00'))
def now_s(): return iso(datetime.now(timezone.utc))

def load_json(p, default):
    try:
        with open(p) as f: return json.load(f)
    except Exception: return default

def save_json(p, obj):
    tmp = p + '.tmp'
    with open(tmp, 'w') as f: json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)

def num_from(text):
    """Episode numbers mentioned in a title (第10話, #10, EP10, Episode 10, E10, 第10话)."""
    pats = [r'第\s*([0-9０-９]+)\s*[話话集]', r'#\s*([0-9]+)', r'\bEP\.?\s*([0-9]+)', r'\bEpisode\s*([0-9]+)',
            r'\bE([0-9]+)\b', r'\bS[0-9]+E([0-9]+)\b', r'\bEP([0-9]+)']
    out = []
    for p in pats:
        for m in re.findall(p, text, re.I):
            m = m.translate(str.maketrans('０１２３４５６７８９', '0123456789'))
            out.append(int(m))
    return out

NON_EPISODE = re.compile(r'第\s*[0-9０-９]+\s*[話话]\s*より|より\s*[|｜]|ダイジェスト|クリップ|Shorts|#shorts|予告|PV|Trailer|Teaser|アフタートーク|線撮|告知|プレビュー|Preview|Opening|Ending|ノンクレ|Recap|総集編|CM\b|Promo|特報|切り抜き|Clip', re.I)

def url_ok(url, must=None):
    s, b, final = fetch(url, timeout=25)
    if s != 200: return False, f'HTTP {s}'
    if must and not re.search(must, b): return False, 'expected content missing'
    return True, 'HTTP 200'

def pick_by_number_or_time(cands, ep, air):
    """cands: list of dict(num, time(datetime|None), url, title, ...). Returns (cand, how) or (None, why)."""
    # a same-numbered video uploaded long before the AniList air time is from an earlier season/cour
    exact = [c for c in cands if c.get('num') == ep and not (air and c.get('time') and c['time'] < air - EARLY_LIMIT)]
    if exact:
        return exact[0], 'number'
    if air is not None:
        near = [c for c in cands if c.get('time') and abs(c['time'] - air) <= MATCH_WINDOW]
        nums = {c.get('num') for c in near}
        if len(near) >= 1 and len(nums) == 1 and None not in nums:
            # only one distinct episode released around the AniList air time
            higher = [c for c in cands if c.get('num') is not None and c['num'] > near[0]['num']]
            if not higher:
                return near[0], f"air-date (platform numbers it {near[0]['num']})"
    return None, 'no match'

# ---------------------------------------------------------------- providers
class Crunchyroll:
    name = 'Crunchyroll'
    def __init__(self):
        self.items = load_json(os.path.join(STATE, 'cr_items.json'), {})
        self.fetched = False
    def load(self):
        """Fetch the Crunchyroll RSS feeds at most once per run (only when a Crunchyroll lookup is pending)."""
        if self.fetched: return
        self.fetched = True
        ns = {'cr': 'https://www.crunchyroll.com/rss'}
        for loc, url in CR_FEEDS.items():
            s, b, _ = fetch(url)
            if s != 200:
                log('CR feed', loc, 'HTTP', s); continue
            try:
                root = ET.fromstring(b.encode())
            except ET.ParseError as e:
                log('CR feed parse error', loc, e); continue
            for it in root.iter('item'):
                g = lambda t: (it.findtext('cr:' + t, namespaces=ns) or '').strip()
                eid = g('episodeId')
                if not eid: continue
                rec = self.items.get(eid, {})
                rec.update({'id': eid, 'link': it.findtext('link'), 'series_id': g('seriesId'),
                            'series_title': g('seriesTitle'), 'season_title': g('seasonTitle'),
                            'season_id': g('seasonId'), 'num': g('episodeNumber'), 'dub': g('isDubbed') == 'true',
                            'audio': g('audioLanguage'), 'subs': g('subtitleLanguages'),
                            'pub': g('premiumPubDate') or (it.findtext('pubDate') or ''),
                            'title': it.findtext('title')})
                rec.setdefault('feeds', [])
                if loc not in rec['feeds']: rec['feeds'].append(loc)
                self.items[eid] = rec
        save_json(os.path.join(STATE, 'cr_items.json'), self.items)

    @staticmethod
    def norm(s): return re.sub(r'[^a-z0-9]', '', (s or '').lower())

    def find(self, media, ep, air, link):
        self.load()
        url = link['url']
        m = re.search(r'/series/([A-Z0-9]+)', url)
        sid = m.group(1) if m else None
        slug = url.rstrip('/').split('/')[-1]
        mp = MAP.get(anilist_id_of(media), {}).get('platforms', [])
        known = set()
        for pl in mp:
            if pl['site'] == 'Crunchyroll': known.update(pl.get('cr_series_ids') or [])
        titles = {self.norm(media['title'].get('english')), self.norm(media['title'].get('romaji')), self.norm(slug)} - {''}
        if not sid and not known:
            # learn the RSS series id(s) by title, store in series_map
            found = sorted({it['series_id'] for it in self.items.values() if self.norm(it['series_title']) in titles})
            if found:
                for pl in mp:
                    if pl['site'] == 'Crunchyroll': pl['cr_series_ids'] = found
                known.update(found)
        cands = []
        for it in self.items.values():
            if it['dub']: continue
            if (sid and it['series_id'] == sid) or (it['series_id'] in known) or (not sid and not known and self.norm(it['series_title']) in titles):
                try: t = datetime.strptime(it['pub'], '%a, %d %b %Y %H:%M:%S %Z').replace(tzinfo=timezone.utc)
                except Exception: t = None
                try: n = int(float(it['num']))
                except Exception: n = None
                cands.append({'num': n, 'time': t, 'url': it['link'], 'title': it['title'], 'it': it})
        c, how = pick_by_number_or_time(cands, ep, air)
        if not c: return None
        ok, why = url_ok(c['url'])
        if not ok:
            log('  CR url failed', c['url'], why); return None
        it = c['it']
        region = 'SA (ar-SA feed)' if 'ar-SA' in it['feeds'] else 'US (en-US feed)'
        note = f"watch page HTTP 200; episode identity from Crunchyroll RSS: {it['series_title']} {it['season_title']} ep {it['num']} audio {it['audio']}; matched by {how}"
        if 'ar-SA' in (it['subs'] or ''): note += '; Arabic subs'
        return {'url': c['url'], 'level': 'episode', 'region': region, 'note': note}

def yt_page_videos(b):
    """(videoId, title) pairs from a playlist page's ytInitialData (old and new layouts)."""
    m = re.search(r'var ytInitialData\s*=\s*(\{.*?\});</script>', b, re.S)
    if not m: return []
    try: d = json.loads(m.group(1))
    except Exception: return []
    out = []
    def walk(o):
        if isinstance(o, dict):
            if 'lockupViewModel' in o:
                l = o['lockupViewModel']
                vid = l.get('contentId'); t = (((l.get('metadata') or {}).get('lockupMetadataViewModel') or {}).get('title') or {}).get('content')
                if vid and t and l.get('contentType', 'LOCKUP_CONTENT_TYPE_VIDEO') == 'LOCKUP_CONTENT_TYPE_VIDEO': out.append((vid, t))
            if 'playlistVideoRenderer' in o:
                r = o['playlistVideoRenderer']
                t = ''.join(x.get('text', '') for x in (r.get('title') or {}).get('runs', []))
                if r.get('videoId') and t: out.append((r['videoId'], t))
            for v in o.values(): walk(v)
        elif isinstance(o, list):
            for v in o: walk(v)
    walk(d)
    return out

class YouTube:
    name = 'YouTube'
    def __init__(self):
        self.cache = {}
    def playlist(self, pl, need=None):
        """need: list of (episode, air). Start with the small playlist RSS (latest 15 with dates);
        fetch the big playlist page (first ~100 items) only if that cannot match."""
        vids = self.cache.setdefault(pl, {})
        if not vids.get('__rss__'):
            s, b, _ = fetch('https://www.youtube.com/feeds/videos.xml?playlist_id=' + pl)
            if s == 200:
                for e in re.findall(r'<entry>(.*?)</entry>', b, re.S):
                    vid = re.search(r'<yt:videoId>(.*?)</yt:videoId>', e).group(1)
                    vids[vid] = {'title': html.unescape(re.search(r'<title>(.*?)</title>', e, re.S).group(1)),
                                 'time': parse_iso(re.search(r'<published>(.*?)</published>', e).group(1))}
            vids['__rss__'] = True
        if need and not vids.get('__chan__'):
            cands = self.cands(vids)
            if not all(self.match(cands, ep, air)[0] for ep, air in need):
                # small channel-uploads RSS (latest 15 uploads of the playlist's channel), found once and stored in series_map
                vids['__chan__'] = True
                ch = self.channel_for(pl)
                if ch:
                    s, b, _ = fetch('https://www.youtube.com/feeds/videos.xml?channel_id=' + ch)
                    if s == 200:
                        for e in re.findall(r'<entry>(.*?)</entry>', b, re.S):
                            vid = re.search(r'<yt:videoId>(.*?)</yt:videoId>', e).group(1)
                            if vid not in vids:
                                vids[vid] = {'title': html.unescape(re.search(r'<title>(.*?)</title>', e, re.S).group(1)),
                                             'time': parse_iso(re.search(r'<published>(.*?)</published>', e).group(1))}
        if need and not vids.get('__page__') and HEAVY['v']:
            cands = self.cands(vids)
            if not all(self.match(cands, ep, air)[0] for ep, air in need):
                s, b, _ = fetch('https://www.youtube.com/playlist?list=' + pl, headers={'Cookie': 'CONSENT=YES+1'})
                if s == 200:
                    vids['__page__'] = True
                    for vid, t in yt_page_videos(b):
                        if vid not in vids:
                            vids[vid] = {'title': t, 'time': None}
        return vids
    @staticmethod
    def channel_for(pl):
        for m in MAP.values():
            for l in m.get('platforms', []):
                if l.get('site') == 'YouTube' and l.get('series_id') == pl and l.get('channel_id'):
                    return l['channel_id']
        s, b, _ = fetch('https://www.youtube.com/feeds/videos.xml?playlist_id=' + pl)
        m = re.search(r'<yt:channelId>(UC[\w-]{22})</yt:channelId>', b) if s == 200 else None
        if not m: return None
        ch = m.group(1)
        for mm in MAP.values():
            for l in mm.get('platforms', []):
                if l.get('site') == 'YouTube' and l.get('series_id') == pl:
                    l['channel_id'] = ch
        return ch
    @staticmethod
    def cands(vids):
        cands = []
        for vid, v in vids.items():
            if vid.startswith('__') or NON_EPISODE.search(v['title']): continue
            nums = num_from(v['title'])
            cands.append({'num': nums[0] if nums else None, 'time': v['time'], 'url': f'https://www.youtube.com/watch?v={vid}', 'title': v['title']})
        return cands
    @staticmethod
    def match(cands, ep, air):
        c, how = pick_by_number_or_time(cands, ep, air)
        if not c and EPISODE_OFFSET:
            hit = [x for x in cands if x['num'] == ep + EPISODE_OFFSET
                   and not (air and x.get('time') and x['time'] < air - EARLY_LIMIT)]
            if hit: c, how = hit[0], f'number with known season offset +{EPISODE_OFFSET} (series_map)'
        if not c:
            # season with cumulative numbering on the playlist (e.g. Ani-One "#25" for S3E1)
            ns = sorted({x['num'] for x in cands if x['num']})
            off = ns[0] - 1 if ns else 0
            # only valid for a season that starts mid-count (e.g. S3 #25..#35) AND whose videos were all
            # published around/after this air time; a playlist mixing older seasons (e.g. #9..#12 a year old) is not
            contiguous = ns and ns[0] > 1 and ns == list(range(ns[0], ns[-1] + 1))
            dated = [x['time'] for x in cands if x['time'] and x['num']]
            recent = bool(air) and bool(dated) and min(dated) >= air - timedelta(days=7 * (len(ns) + 1))
            if contiguous and recent:
                hit = [x for x in cands if x['num'] == ep + off]
                if hit: c, how = hit[0], f'number with playlist offset +{off} (playlist starts at #{ns[0]})'
        return c, how
    def find(self, media, ep, air, link):
        url = link['url']
        if 'list=' not in url: return None  # channel link: handled as series-level
        pl = re.split(r'[&#]', url.split('list=')[1])[0]
        vids = self.playlist(pl, need=[(ep, air)])
        c, how = self.match(self.cands(vids), ep, air)
        if not c: return None
        if c['time'] is None:
            s, b, _ = fetch(c['url'], headers={'Cookie': 'CONSENT=YES+1'})
            m2 = re.search(r'"(?:uploadDate|publishDate)":"([0-9T:+\-]+)"', b)
            if not m2:
                log('  YT no upload date', c['url']); return None
            up = parse_iso(m2.group(1) if 'T' in m2.group(1) else m2.group(1) + 'T00:00:00+00:00')
            if up < air - EARLY_LIMIT:
                log('  YT reject (uploaded', m2.group(1), 'before air)', c['url']); return None
        s, b, _ = fetch('https://www.youtube.com/oembed?format=json&url=' + urllib.parse.quote(c['url'], safe=''))
        if s != 200:
            log('  YT oembed failed', c['url'], s); return None
        try: o = json.loads(b)
        except Exception: return None
        au = o.get('author_name') or ''
        region = ('Asia (Ani-One Asia, geo-restricted)' if 'Ani-One' in au else
                  'South/Southeast Asia (Muse Asia, geo-restricted)' if 'Muse' in au else 'unknown (may be geo-restricted)')
        return {'url': c['url'], 'level': 'episode', 'region': region,
                'note': f"{o.get('author_name')}: {o.get('title')} — matched by {how}"}

class BilibiliTV:
    name = 'Bilibili TV'
    def find(self, media, ep, air, link):
        m = re.search(r'/(?:media|play)/(\d+)', link['url'])
        if not m: return None
        sid = m.group(1)
        s, b, _ = fetch(f'https://api.bilibili.tv/intl/gateway/web/v2/ogv/play/episodes?season_id={sid}&platform=web&s_locale=en_US')
        if s != 200: log('  BiliTV api', s); return None
        d = json.loads(b)
        cands = []
        for sec in (d.get('data') or {}).get('sections') or []:
            for e in sec.get('episodes') or []:
                nums = re.findall(r'^E(\d+)$', e.get('short_title_display') or '')
                t = None
                try: t = datetime.fromisoformat(e['publish_time'])
                except Exception: pass
                cands.append({'num': int(nums[0]) if nums else None, 'time': t,
                              'url': f"https://www.bilibili.tv/en/play/{sid}/{e['episode_id']}", 'title': e.get('title_display')})
        c, how = pick_by_number_or_time(cands, ep, air)
        if not c: return None
        if c['time'] and c['time'] > datetime.now(timezone.utc): return None  # scheduled, not yet released
        ok, why = url_ok(c['url'])
        if not ok: log('  BiliTV page', why); return None
        return {'url': c['url'], 'level': 'episode', 'region': 'Bilibili Global (region varies)', 'note': f"{c['title']} — matched by {how}"}

class BilibiliCN:
    name = 'Bilibili'
    def find(self, media, ep, air, link):
        m = re.search(r'md(\d+)', link['url'])
        if not m: return None
        ent = next((pl for pl in MAP.get(anilist_id_of(media), {}).get('platforms', []) if pl['site'] == 'Bilibili' and pl['url'] == link['url']), None)
        ssid = ent.get('season_id') if ent else None
        if not ssid:
            s, b, _ = fetch('https://api.bilibili.com/pgc/review/user?media_id=' + m.group(1))
            if s != 200: return None
            ssid = json.loads(b)['result']['media']['season_id']
            if ent is not None: ent['season_id'] = ssid
        s, b, _ = fetch(f'https://api.bilibili.com/pgc/view/web/season?season_id={ssid}')
        if s != 200: return None
        d = json.loads(b).get('result') or {}
        cands = []
        for e in d.get('episodes') or []:
            if '预告' in (e.get('badge') or '') or '预告' in (e.get('long_title') or ''): continue
            try: n = int(e.get('title'))
            except Exception: n = None
            cands.append({'num': n, 'time': datetime.fromtimestamp(e['pub_time'], timezone.utc) if e.get('pub_time') else None,
                          'url': f"https://www.bilibili.com/bangumi/play/ep{e['ep_id']}", 'title': f"{e.get('title')} {e.get('long_title')}"})
        c, how = pick_by_number_or_time(cands, ep, air)
        if not c or (c['time'] and c['time'] > datetime.now(timezone.utc)): return None
        ok, why = url_ok(c['url'])
        if not ok: return None
        return {'url': c['url'], 'level': 'episode', 'region': 'CN (mainland China)', 'note': f"第{c['title']} — matched by {how}"}

class Tencent:
    name = 'Tencent Video'
    API = 'https://pbaccess.video.qq.com/trpc.universal_backend_service.page_server_rpc.PageServer/GetPageData?video_appid=3000010&vplatform=2'
    def page(self, cid, ctx=''):
        body = {"page_params": {"req_from": "web_vsite", "page_id": "vsite_episode_list", "page_type": "detail_operation", "id_type": "1",
                "page_size": "", "cid": cid, "vid": "", "lid": "", "page_num": "", "page_context": ctx, "detail_page_type": "1"}, "has_cache": 1}
        s, b, _ = fetch(self.API, data=body, headers={'Content-Type': 'application/json', 'Origin': 'https://v.qq.com', 'Referer': 'https://v.qq.com/'})
        md = json.loads(b)['data']['module_list_datas'][0]['module_datas'][0]
        return md
    def find(self, media, ep, air, link):
        m = re.search(r'/(?:detail/[a-z]|x/cover|x/page)/([a-z0-9]{15})', link['url'])
        if not m: return None
        cid = m.group(1)
        md = self.page(cid)
        tabs = json.loads(md.get('module_params', {}).get('tabs') or '[]')
        tab = [t for t in tabs if int(t['begin']) <= ep <= int(t['end'])]
        if tab and not tab[0].get('selected'):
            md = self.page(cid, tab[0]['page_context'])
        for it in md['item_data_lists']['item_datas']:
            p = it['item_params']
            if p.get('is_trailer') == '1' or p.get('title') != str(ep) or not p.get('vid'): continue
            url = f"https://v.qq.com/x/cover/{cid}/{p['vid']}.html"
            ok, why = url_ok(url)
            if not ok: return None
            return {'url': url, 'level': 'episode', 'region': 'CN (mainland China)', 'note': f"{p.get('play_title')} (episode list API)"}
        return None

class WeTV:
    name = 'WeTV'
    def find(self, media, ep, air, link):
        m = re.search(r'/album/([a-z0-9]+)', link['url'])
        if not m: return None
        cid = m.group(1)
        s, b, _ = fetch(f'https://wetv.vip/en/album/{cid}')
        if s != 200: return None
        for path in sorted(set(re.findall(rf'/play/{cid}/[a-z0-9]+-EP(\d+)%3A[^"\\]*', b))): pass
        for vid, n, rest in re.findall(rf'/play/{cid}/([a-z0-9]+)-EP(\d+)(%3A[^"\\]*)', b):
            if int(n) == ep:
                url = f'https://wetv.vip/en/play/{cid}/{vid}-EP{n}{rest}'
                ok, why = url_ok(url)
                if not ok: return None
                return {'url': url, 'level': 'episode', 'region': 'International (outside mainland China)', 'note': f'EP{n} on album page'}
        return None

class IQIYICN:
    """iQIYI mainland: mobile album page gives albumId; public pcw-api avlistinfo lists all episodes.
    Only used when the input's numbering matches iQIYI's (series_map flag iqiyi_numbering_matches=true)."""
    name = 'iQIYI'
    MOBILE_UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1'
    def album_episodes(self, aid):
        s, b, _ = fetch(f'https://pcw-api.iqiyi.com/albums/album/avlistinfo?aid={aid}&page=1&size=100', headers={'Referer': 'https://www.iqiyi.com/'})
        if s != 200: return []
        d = json.loads(b).get('data') or {}
        lst = list(d.get('epsodelist') or [])
        total = int(d.get('total') or 0)
        for pg in range(2, (total + 99) // 100 + 1):
            s2, b2, _ = fetch(f'https://pcw-api.iqiyi.com/albums/album/avlistinfo?aid={aid}&page={pg}&size=100', headers={'Referer': 'https://www.iqiyi.com/'})
            if s2 == 200: lst += (json.loads(b2).get('data') or {}).get('epsodelist') or []
        out, seen = [], set()
        for e in lst:  # the API may ignore page numbers and repeat the list: dedupe by video
            k = e.get('tvId') or e.get('playUrl')
            if k in seen: continue
            seen.add(k)
            if e.get('effective', True) and e.get('contentType', 1) == 1:
                e = dict(e); e['_album'] = str(aid); out.append(e)
        return out

    def find(self, media, ep, air, link):
        ent = next((pl for pl in MAP.get(anilist_id_of(media), {}).get('platforms', []) if pl['site'] == 'iQIYI' and pl['url'] == link['url']), None)
        if not ent:
            return None
        by_date = ent.get('match_by') == 'date'
        if not by_date and not ent.get('iqiyi_numbering_matches'):
            return None
        aid = ent.get('album_id')
        if not aid:
            m = re.search(r'/(v_\w+)\.html', link['url'])
            if not m: return None
            s, b, _ = fetch(f'https://m.iqiyi.com/{m.group(1)}.html', headers={'User-Agent': self.MOBILE_UA})
            a = re.search(r'albumId"?:(\d{10,})', b)
            if not a: return None
            aid = a.group(1); ent['album_id'] = aid
        album_ids = [str(aid)] + [str(x) for x in (ent.get('extra_album_ids') or []) if str(x) != str(aid)]
        eps = []
        for a_id in album_ids:
            eps += self.album_episodes(a_id)
        if not eps: return None
        window = timedelta(hours=float(ent.get('date_window_hours') or DATE_MATCH_WINDOW.total_seconds() / 3600))
        offset = 0 if by_date else int(ent.get('episode_offset') or 0)  # date matching ignores any offset/number
        if offset:
            # explicit platform offset (e.g. input 27 = iQIYI 41 -> +14); sanity-check with publish date
            hit = [e for e in eps if e.get('order') == ep + offset and e.get('_album') == str(aid)]
            if not hit:
                log(f'  iQIYI: episode {ep + offset} (input {ep} + offset {offset}) not in list ({len(eps)} episodes)'); return None
            e = hit[0]
            t = datetime.fromtimestamp(int(e['publishTime']) / 1000, timezone.utc) if e.get('publishTime') else None
            if t is None or abs(t - air) > window:
                log(f'  iQIYI: episode {ep + offset} publish date {t and iso(t)} does not match air {iso(air)}; rejected'); return None
            how = f'explicit offset +{offset}; publish date {iso(t)} matches air {iso(air)}'
        elif by_date:
            # purely date-based: the single episode whose publish date (UTC) is within the window of our air time
            dated = []
            for e in eps:
                try: dated.append((e, datetime.fromtimestamp(int(e['publishTime']) / 1000, timezone.utc)))
                except Exception: pass
            hit = [(e, t) for e, t in dated if abs(t - air) <= window]
            if len(hit) != 1:
                log(f'  iQIYI date match: {len(hit)} episodes within {window} of {iso(air)} (albums {album_ids}, {len(eps)} episodes)'); return None
            e, t = hit[0]
            how = f"matched by publish date {iso(t)} vs air {iso(air)} (window {window}, album {e.get('_album')})"
        else:
            hit = [e for e in eps if e.get('order') == ep and e.get('_album') == str(aid)]
            if not hit: return None
            e = hit[0]; how = 'matched by number'
        url = (e.get('playUrl') or '').replace('http://', 'https://')
        if not url: return None
        vid = url.rstrip('/').split('/')[-1].replace('.html', '')
        s3, b3, _ = fetch(f'https://m.iqiyi.com/{vid}.html', headers={'User-Agent': self.MOBILE_UA})
        t3 = re.search(r'<title>([^<]*)', b3)
        if s3 != 200 or not t3 or not re.search(rf"第{e.get('order')}集", t3.group(1)):
            log('  iQIYI page check failed', url); return None
        return {'url': url, 'level': 'episode', 'region': 'CN (mainland China)',
                'note': f"iQIYI episode list order {e.get('order')}; mobile page title: {t3.group(1)}; {how}"}

PROVIDERS = {'Crunchyroll': Crunchyroll, 'YouTube': YouTube, 'iQIYI': IQIYICN, 'Bilibili TV': BilibiliTV, 'Bilibili': BilibiliCN,
             'Tencent Video': Tencent, 'WeTV': WeTV}
SERIES_ONLY_REGION = {'Netflix': 'varies by country', 'Hulu': 'US', 'Disney Plus': 'varies by country', 'HIDIVE': 'varies',
                      'Amazon Prime Video': 'varies by country', 'Prime Video': 'varies by country', 'iQ': 'Asia (see album regions)',
                      'iQIYI': 'CN', 'OceanVeil': 'varies', 'Youku': 'CN', 'Youku TV': 'International', 'Tubi TV': 'US', 'Crackle': 'US'}
OFFICIAL = set(PROVIDERS) | set(SERIES_ONLY_REGION)

MEDIA_Q = """query($ids:[Int]){Page(perPage:50){media(id_in:$ids){id title{romaji english} externalLinks{site url type language}}}}"""

def id_from_url(site, url):
    pats = {'Crunchyroll': r'/series/([A-Z0-9]+)', 'YouTube': r'[?&]list=([\w-]+)', 'Bilibili TV': r'/(?:media|play)/(\d+)',
            'Bilibili': r'md(\d+)', 'Tencent Video': r'/(?:detail/[a-z]|x/cover|x/page)/([a-z0-9]{15})', 'WeTV': r'/album/([a-z0-9]+)',
            'iQ': r'/album/([\w]+)', 'HIDIVE': r'/season/(\d+)', 'Netflix': r'/title/(\d+)', 'OceanVeil': r'/anime_titles/(\d+)'}
    m = re.search(pats[site], url or '') if site in pats else None
    return m.group(1) if m else None

def ensure_mapped(aid, e):
    """Query AniList ONLY if this title is not yet in series_map."""
    if str(aid) in MAP: return True
    old = load_json(os.path.join(STATE, 'anilist_media.json'), {})  # legacy v1 cache, reused without network
    m = old.get(str(aid))
    if not m:
        for x in anilist(MEDIA_Q, {'ids': [aid]})['Page']['media']:
            m = x
    if not m: return False
    plats = []
    for l in m['externalLinks']:
        if l['type'] == 'STREAMING' and l['site'] in OFFICIAL:
            plats.append({'site': l['site'], 'url': l['url'], 'series_id': id_from_url(l['site'], l['url']),
                          'episode_level_supported': l['site'] in PROVIDERS and l['site'] != 'iQIYI' and not (l['site'] == 'YouTube' and 'list=' not in l['url'])})
    if 'Crunchyroll' in (e.get('platform') or []) and not any(x['site'] == 'Crunchyroll' for x in plats):
        plats.append({'site': 'Crunchyroll', 'url': '', 'series_id': None, 'episode_level_supported': True,
                      'from': 'episodes.json platform list (title match in RSS)'})
    MAP[str(aid)] = {'title': (m['title'].get('english') or m['title'].get('romaji')), 'titles': m['title'],
                     'mapped_at_utc': now_s(), 'platforms': plats}
    log('mapped', aid, MAP[str(aid)]['title'], [x['site'] for x in plats])
    save_json(MAP_P, MAP)
    return True

def media_of(aid):
    x = MAP[str(aid)]
    return {'id': aid, 'title': x.get('titles') or {'romaji': x.get('title'), 'english': None}}

def series_check_cache():
    return load_json(os.path.join(STATE, 'series_checks.json'), {})

def ls_key(aid, ep, site, src):
    return f'{aid}|{ep}|{site}|{src or ""}'

def retry_hours_for(aid):
    m = MAP.get(str(aid)) or {}
    return tuple(m.get('retry_hours') or RETRY_HOURS)

def retry_due(st, air, aid=None):
    """Capped retry schedule: attempts at ~6, 12, 24, 48 h after air time (per-title override: series_map retry_hours)."""
    hours = retry_hours_for(aid)
    if st.get('attempts', 0) >= len(hours): return False
    base = air  # schedule is relative to the episode's air time
    if NOW > base + timedelta(hours=hours[-1]): return False
    due = [base + timedelta(hours=h) for h in hours[st['attempts']:]]
    last = parse_iso(st['last_attempt_utc']) if st.get('last_attempt_utc') else None
    if last is None: return NOW >= due[0]
    return any(last < t <= NOW for t in due)

def backfill_map(eps):
    """Build series_map entries for recorded titles from the legacy local AniList cache (no network)."""
    old = load_json(os.path.join(STATE, 'anilist_media.json'), {})
    for e in eps:
        aid = e['anilist_id']
        if not isinstance(aid, int): continue
        if str(aid) in MAP or str(aid) not in old: continue
        m = old[str(aid)]
        plats = []
        for l in m['externalLinks']:
            if l['type'] == 'STREAMING' and l['site'] in OFFICIAL:
                plats.append({'site': l['site'], 'url': l['url'], 'series_id': id_from_url(l['site'], l['url']),
                              'episode_level_supported': l['site'] in PROVIDERS and l['site'] != 'iQIYI' and not (l['site'] == 'YouTube' and 'list=' not in l['url'])})
        if 'Crunchyroll' in (e.get('platform') or []) and not any(x['site'] == 'Crunchyroll' for x in plats):
            plats.append({'site': 'Crunchyroll', 'url': '', 'series_id': None, 'episode_level_supported': True,
                          'from': 'episodes.json platform list (title match in RSS)'})
        MAP[str(aid)] = {'title': (m['title'].get('english') or m['title'].get('romaji')), 'titles': m['title'],
                         'mapped_at_utc': now_s(), 'platforms': plats, 'from': 'local v1 AniList cache'}

def not_released(e):
    """release_status present and not 'released' (e.g. 'not_released_delayed'); absent field = released."""
    rs = e.get('release_status')
    return rs is not None and str(rs).strip().lower() != 'released'

def is_excluded(e):
    """Permanent exclusion: reruns / marathons, not-released (delayed/on hold), entries without an AniList id,
    range or non-integer episodes."""
    if e.get('is_rerun') is True: return True
    if str(e.get('new_or_rerun') or '').lower().startswith('rerun'): return True
    if not_released(e): return True
    if not isinstance(e.get('anilist_id'), int): return True
    if not isinstance(e.get('episode'), int): return True
    return False

def out_is_excluded(r, excluded_keys):
    if (r.get('anilist_id'), r.get('episode')) in excluded_keys: return True
    return not isinstance(r.get('anilist_id'), int) or not isinstance(r.get('episode'), int)

def _ls_pair(k):
    parts = k.split('|', 2)
    try: aid = int(parts[0])
    except ValueError: aid = parts[0]
    try: ep = int(parts[1])
    except (ValueError, IndexError): ep = parts[1] if len(parts) > 1 else None
    return (aid, ep)

def build_work(aired, out, lstate):
    """Local-only decision: which aired episodes need (network) work."""
    work = {}
    for e in aired:
        key = (e['anilist_id'], e['episode'])
        rec = out.get(key)
        mapped = MAP.get(str(e['anilist_id']))
        if rec is None:
            work[key] = {'e': e, 'new': True, 'mode': 'full'}; continue
        if mapped is None:
            continue  # recorded before mapping existed and the map was lost: nothing to retry
        air = parse_iso(e['air_time_utc'])
        mode = None
        for l in mapped['platforms']:
            if not l.get('episode_level_supported') and l.get('match_by') != 'date': continue
            if any(p['level'] == 'episode' and p['name'] == l['site'] and (p.get('source_url') or '') == (l['url'] or '') for p in rec['platforms']):
                continue
            st = lstate.get(ls_key(e['anilist_id'], e['episode'], l['site'], l['url']))
            if st is None:
                st = {'first_seen_utc': iso(NOW), 'attempts': 0, 'last_attempt_utc': None}
                lstate[ls_key(e['anilist_id'], e['episode'], l['site'], l['url'])] = st
            if retry_due(st, air, e['anilist_id']):
                light = l['site'] in ('Crunchyroll', 'YouTube', 'iQIYI')
                mode = 'full' if (mode == 'full' or not light) else 'light'
        if mode:
            work[key] = {'e': e, 'new': False, 'mode': mode}
    return work

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--now', help='pretend current UTC time (testing), e.g. 2026-12-13T23:00:00Z')
    ap.add_argument('--out', help='links.json path (testing); env APL_LINKS')
    ap.add_argument('--base', help='output dir holding links.json and state/ (testing); env APL_BASE; default: script dir')
    ap.add_argument('--state-dir', help='state dir (testing); env APL_STATE_DIR; default: <base>/state')
    ap.add_argument('--input', help='episodes.json path (read only); env APL_INPUT')
    args = ap.parse_args()
    global NOW, OUT, MAP, EPISODE_OFFSET
    configure_paths(args.base, args.state_dir, args.out, args.input)
    if args.now: NOW = parse_iso(args.now)

    lock = open(os.path.join(STATE, 'run.lock'), 'w')
    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print('another run is in progress; exiting'); return

    src = load_json(INPUT, {})
    all_eps = src.get('episodes', [])
    excluded_keys = {(e.get('anilist_id'), e.get('episode')) for e in all_eps if is_excluded(e)}
    # if the same (title, episode) also has a released, non-rerun input record, it is not excluded
    excluded_keys -= {(e.get('anilist_id'), e.get('episode')) for e in all_eps if not is_excluded(e)}
    aired = sorted([e for e in all_eps if e.get('air_time_utc') and parse_iso(e['air_time_utc']) <= NOW and not is_excluded(e)],
                   key=lambda e: e['air_time_utc'])
    out_list = load_json(OUT, [])
    kept = [r for r in out_list if not out_is_excluded(r, excluded_keys)]
    if len(kept) != len(out_list):
        for r in out_list:
            if r not in kept: log('removed excluded entry (rerun/range/not released/no anilist_id):', r.get('anilist_id'), repr(r.get('episode')))
        save_json(OUT, kept)
    # input may renumber an episode (same title + same air time, new number): move the existing links to the new number
    in_by_air = {}
    for e in all_eps:
        if not is_excluded(e): in_by_air.setdefault((e['anilist_id'], e['air_time_utc']), []).append(e['episode'])
    in_keys = {(e.get('anilist_id'), e.get('episode')) for e in all_eps}
    moved = []
    for r in kept:
        k = (r['anilist_id'], r['episode'])
        same = in_by_air.get((r['anilist_id'], r.get('air_time_utc')), [])
        if k not in in_keys and len(same) == 1 and (r['anilist_id'], same[0]) not in {(x['anilist_id'], x['episode']) for x in kept}:
            log(f"renumbered by input: {r['anilist_id']} ep {r['episode']} -> ep {same[0]} (same air time {r.get('air_time_utc')})")
            r['renumbered_from'] = r['episode']; r['episode'] = same[0]; moved.append(r)
    if moved: save_json(OUT, kept)
    out = {(r['anilist_id'], r['episode']): r for r in kept}
    MAP = load_json(MAP_P, {})
    backfill_map([e for e in all_eps if not is_excluded(e) and (e['anilist_id'], e['episode']) in out])
    lsp = os.path.join(STATE, 'lookup_state.json')
    lstate = load_json(lsp, {})
    stale = [k for k in lstate if _ls_pair(k) in excluded_keys]
    for k in stale:
        log('cleared pending retry of excluded entry:', k)
        del lstate[k]
    if stale: save_json(lsp, lstate)
    work = build_work(aired, out, lstate)
    if not work:
        print(f'{now_s()} no-op: all {len(aired)} aired episodes are recorded and no series-level retry is due; no network calls')
        return
    save_json(lsp, lstate)  # persist first-seen times of newly tracked retries
    sc = series_check_cache()
    providers = {}
    for key, w in sorted(work.items(), key=lambda kv: kv[1]['e']['air_time_utc']):
        e = w['e']; HEAVY['v'] = (w['mode'] == 'full')
        aid = e['anilist_id']
        rec = out.get(key) or {'anilist_id': aid, 'episode': e['episode'], 'title': e.get('title'),
                               'title_en': e.get('title_en'), 'air_time_utc': e['air_time_utc'], 'platforms': []}
        try:
            if not ensure_mapped(aid, e):
                log('no AniList data for', aid); continue
        except Exception as ex:
            log('AniList error', repr(ex)); continue
        m = media_of(aid)
        air = parse_iso(e['air_time_utc'])
        log(f"[{e['air_time_utc']}] {aid} ep{e['episode']} {e.get('title_en') or e.get('title')} ({'new' if w['new'] else 'retry ' + w['mode']})")
        for l in MAP[str(aid)]['platforms']:
            site = l['site']
            same = lambda p: p['name'] == site and (p.get('source_url') or '') == (l['url'] or '')
            if any(p['level'] == 'episode' and same(p) for p in rec['platforms']):
                continue  # already have a verified episode link from this listing
            k = ls_key(aid, e['episode'], site, l['url'])
            st = None
            if l.get('episode_level_supported') or l.get('match_by') == 'date':
                st = lstate.setdefault(k, {'first_seen_utc': iso(NOW), 'attempts': 0, 'last_attempt_utc': None})
                if not w['new']:
                    if not retry_due(st, air, aid): continue
                    st['attempts'] = st.get('attempts', 0) + 1
                st['last_attempt_utc'] = iso(NOW)
            res = None
            if site in PROVIDERS and (l.get('episode_level_supported') or l.get('match_by') == 'date'):
                try:
                    if site not in providers: providers[site] = PROVIDERS[site]()
                    EPISODE_OFFSET = int(l.get('episode_offset') or 0)
                    res = providers[site].find(m, e['episode'], air, {'site': site, 'url': l['url']})
                except Exception as ex:
                    log('  ERROR', site, repr(ex)); traceback.print_exc()
            if res:
                rec['platforms'] = [p for p in rec['platforms'] if not (p['level'] == 'series' and same(p))]
                rec['platforms'].append({'name': site, 'url': res['url'], 'level': 'episode', 'region': res['region'],
                                         'checked_at_utc': now_s(), 'verified': True, 'note': res['note'], 'source_url': l['url']})
                log('  +EP', site, res['url'])
                continue
            if not l['url']: continue
            if any(same(p) for p in rec['platforms']):
                continue  # series-level already recorded
            chk = sc.get(l['url'])
            if not chk or time.time() - chk['t'] > 7 * 24 * 3600:
                ok, why = url_ok(l['url'])
                chk = {'ok': ok, 'why': why, 't': time.time()}; sc[l['url']] = chk
            kind = 'official channel' if site == 'YouTube' and 'list=' not in l['url'] else 'series page'
            rec['platforms'].append({'name': site, 'url': l['url'], 'level': 'series', 'region': SERIES_ONLY_REGION.get(site, 'unknown'),
                                     'checked_at_utc': now_s(), 'verified': chk['ok'],
                                     'note': f"{kind} from AniList; " + ('loads (' + chk['why'] + ')' if chk['ok'] else 'could not verify by plain fetch: ' + chk['why'] + ' — needs browser'),
                                     'source_url': l['url']})
            log('  +series', site, l['url'], chk['why'])
        rec['updated_at_utc'] = now_s()
        out[key] = rec
        save_json(OUT, sorted(out.values(), key=lambda r: (r.get('air_time_utc') or '', r['anilist_id'])))
        save_json(MAP_P, MAP); save_json(lsp, lstate)
    save_json(os.path.join(STATE, 'series_checks.json'), sc)
    save_json(MAP_P, MAP); save_json(lsp, lstate)
    recs = list(out.values())
    pe = sum(1 for r in recs for p in r['platforms'] if p['level'] == 'episode')
    ps = sum(1 for r in recs for p in r['platforms'] if p['level'] == 'series')
    log(f'DONE worked_on={len(work)} episodes_recorded={len(recs)} episode_links={pe} series_links={ps} network_calls={http_util.NET_CALLS}')
    with open(os.path.join(STATE, 'last_run.log'), 'w') as f: f.write(now_s() + '\n' + '\n'.join(LOG) + '\n')

if __name__ == '__main__':
    main()

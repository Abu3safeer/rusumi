"""Arabic show titles without AI: AniList synonyms (Arabic script) -> TMDB ar translations / alternative titles (owner's key)
-> Wikidata Arabic label (by AniList id P8729 or MAL id P4086). Cached in state/title_ar.json (null retried every 14 days).
Existing stored Arabic titles always win (caller passes them in `known`)."""
import json, os, re, time, urllib.parse
from datetime import datetime, timedelta, timezone
import crosscheck as CC
AR = re.compile(r"[\u0600-\u06FF]")
UA = {"User-Agent": "rusumi-pipeline/1.0 (https://abu3safeer.github.io/rusumi/)"}

def _key():
    k = os.environ.get("TMDB_API_KEY")
    if not k:
        try:
            for l in open("/workspace/anime-secrets/keys.env"):
                if l.startswith("TMDB_API_KEY="): k = l.split("=", 1)[1].strip()
        except Exception: pass
    return k

def tmdb_ar(tv_id=None, movie_id=None):
    k = _key()
    if not k or not (tv_id or movie_id): return None
    kind, i = ("tv", tv_id) if tv_id else ("movie", movie_id)
    try:
        j = json.loads(CC.http("https://api.themoviedb.org/3/%s/%s/translations?api_key=%s" % (kind, i, k)))
        for t in j.get("translations") or []:
            if t.get("iso_639_1") == "ar":
                n = (t.get("data") or {}).get("name") or (t.get("data") or {}).get("title")
                if n and AR.search(n): return n.strip()
        j = json.loads(CC.http("https://api.themoviedb.org/3/%s/%s/alternative_titles?api_key=%s" % (kind, i, k)))
        for t in (j.get("results") or j.get("titles") or []):
            n = t.get("title")
            if n and AR.search(n): return n.strip()
    except Exception: return None
    return None

def wikidata_ar(pairs):
    """pairs: list of (anilist_id, mal_id). Returns {anilist_id: label}."""
    out = {}
    for i in range(0, len(pairs), 80):
        chunk = pairs[i:i + 80]
        al = " ".join('"%s"' % a for a, _ in chunk); mal = " ".join('"%s"' % m for _, m in chunk if m)
        q = """SELECT ?al ?mal ?l WHERE { { VALUES ?al { %s } ?i wdt:P8729 ?al . } UNION { VALUES ?mal { %s } ?i wdt:P4086 ?mal . }
               ?i rdfs:label ?l FILTER(lang(?l)="ar") }""" % (al, mal or '"0"')
        try:
            j = json.loads(CC.http("https://query.wikidata.org/sparql?format=json&query=" + urllib.parse.quote(q), headers=dict(UA, Accept="application/sparql-results+json")))
        except Exception: continue
        malmap = {str(m): a for a, m in chunk if m}
        for b in j["results"]["bindings"]:
            l = b["l"]["value"]
            a = b.get("al", {}).get("value") or malmap.get(b.get("mal", {}).get("value"))
            if a and AR.search(l): out.setdefault(str(a), l)
        time.sleep(1)
    return out

def resolve(shows, state_dir, tmdb_ids, known):
    """shows: {aid: {"synonyms": [...], "mal_id": int}}; tmdb_ids: {aid: (tv_id, movie_id)}; known: {aid: stored title_ar}."""
    p = os.path.join(state_dir, "title_ar.json")
    try: C = json.load(open(p, encoding="utf-8"))
    except Exception: C = {}
    now = datetime.now(timezone.utc); stale = (now - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
    todo = []
    for aid, s in shows.items():
        aid = str(aid)
        if known.get(aid): C[aid] = {"ar": known[aid], "src": "stored", "at": C.get(aid, {}).get("at") or now.strftime("%Y-%m-%dT%H:%M:%SZ")}; continue
        c = C.get(aid)
        if c and (c.get("ar") or c.get("at", "") > stale): continue
        syn = next((x for x in s.get("synonyms") or [] if AR.search(x)), None)
        if syn: C[aid] = {"ar": syn, "src": "anilist_synonym", "at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}; continue
        tv, mv = tmdb_ids.get(aid, (None, None)); t = tmdb_ar(tv, mv)
        if t: C[aid] = {"ar": t, "src": "tmdb", "at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}; continue
        todo.append((aid, s.get("mal_id")))
    wd = wikidata_ar(todo) if todo else {}
    for aid, _ in todo:
        C[aid] = {"ar": wd.get(aid), "src": "wikidata" if wd.get(aid) else None, "at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
    os.makedirs(state_dir, exist_ok=True); json.dump(C, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return {a: v["ar"] for a, v in C.items() if v.get("ar")}

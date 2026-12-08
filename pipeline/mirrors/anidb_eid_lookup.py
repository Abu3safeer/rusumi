#!/usr/bin/env python3
"""Look up AniDB episode ids (eid) and AniList->AniDB / TVDB mappings from public GitHub mirrors.

Sources in /workspace/anime-data-mirrors/ (all downloaded from public GitHub repos/releases):
  * cplieger/animap               cplieger-animap/animap.json                     primary: AniDB episode ids
  * eiryui/Anime-ID-Mapping-Dump  eiryui-Anime-ID-Mapping-Dump/*.duckdb            secondary: per-episode anidbEpisodeId/tvdbEpisodeId
  * Kanso-Project/database.anime.kanso  Kanso-Project-database.anime.kanso/*.db   extra AniList->AniDB ids

Usage:
  python3 anidb_eid_lookup.py 137653 170                       # anilist_id episode
  python3 anidb_eid_lookup.py --tracker /workspace/anime-tracker/episodes.json   # coverage -> coverage_combined.json
"""
import json, os, sys, glob, sqlite3

BASE = os.path.dirname(os.path.abspath(__file__))
ANIMAP = os.path.join(BASE, "cplieger-animap", "animap.json")
KANSO = os.path.join(BASE, "Kanso-Project-database.anime.kanso", "anime_mappings.db")


def _eiryui_path():
    fs = sorted(glob.glob(os.path.join(BASE, "eiryui-Anime-ID-Mapping-Dump", "*.duckdb")))
    return fs[-1] if fs else None


class Lookup:
    def __init__(self, use_eiryui=True):
        d = json.load(open(ANIMAP, encoding="utf-8"))
        self.generated_at = d.get("generated_at")
        self.anime = {a["anidb_id"]: a for a in d["anime"]}
        self.entries = {e["anilist_id"]: e for e in d["entries"]}
        self.kanso = {}
        if os.path.exists(KANSO):
            k = sqlite3.connect(KANSO)
            for al, aid in k.execute("select anilist_id, anidb_id from anime where anilist_id is not null and anidb_id is not null"):
                self.kanso.setdefault(al, aid)
        self.eir_by_aid, self.eir_by_al = {}, {}
        ej = os.path.join(BASE, "eiryui-Anime-ID-Mapping-Dump", "eiryui_episode_ids.json")
        if use_eiryui and os.path.exists(ej):
            d = json.load(open(ej, encoding="utf-8"))
            conv = lambda m: {int(k): {"eid": v[0], "tvdb_episode_id": v[1], "aired": v[2]} for k, v in m.items()}
            self.eir_by_aid = {int(k): conv(v) for k, v in d["by_anidb"].items()}
            self.eir_by_al = {int(k): conv(v) for k, v in d["by_anilist"].items()}

    # ---- AniList -> AniDB anime id(s) ----
    def anidb_ids_for_anilist(self, anilist_id):
        ids = []
        e = self.entries.get(anilist_id) or {}
        for v in (e.get("ids") or {}).get("anidb") or []:
            if v not in ids:
                ids.append(v)
        for p in e.get("parts") or []:
            if p.get("anidb_id") and p["anidb_id"] not in ids:
                ids.append(p["anidb_id"])
        if anilist_id in self.kanso and self.kanso[anilist_id] not in ids:
            ids.append(self.kanso[anilist_id])
        return ids

    def _anidb_episode_no(self, anilist_id, episode, anidb_id):
        """Translate an AniList-relative episode number into (anidb_id, AniDB episode number, kind) using entries.parts."""
        parts = list((self.entries.get(anilist_id) or {}).get("parts") or [])
        if not parts:
            return (anidb_id, episode, "regular") if anidb_id else (None, None, None)
        remaining = episode
        for p in parts:
            if "start" in p:
                length = p.get("end", p["start"]) - p["start"] + 1
                if remaining <= length:
                    return p["anidb_id"], p["start"] + remaining - 1, p.get("kind", "regular")
                remaining -= length
            else:
                return p["anidb_id"], remaining, p.get("kind", "regular")
        p = parts[-1]
        return p["anidb_id"], remaining, p.get("kind", "regular")

    def lookup(self, anilist_id=None, episode=None, anidb_id=None):
        out = {"anilist_id": anilist_id, "episode": episode, "anidb_id": None, "anidb_episode_no": None,
               "eid": None, "eid_source": None, "anidb_episode_url": None, "tvdb_episode_id": None, "status": None}
        cands = self.anidb_ids_for_anilist(anilist_id) if anilist_id is not None else []
        if anidb_id and anidb_id not in cands:
            cands.insert(0, anidb_id)
        aid, n, kind = self._anidb_episode_no(anilist_id, episode, cands[0] if cands else None)
        if aid is None and cands:
            aid, n, kind = cands[0], episode, "regular"
        out.update(anidb_id=aid, anidb_episode_no=n)
        if aid is None:
            out["status"] = "no_anidb_mapping"
            return out
        listed = False
        a = self.anime.get(aid)
        if a:
            for r in a.get("episodes") or []:
                if r.get("kind") != kind or not (r.get("start", 0) <= n <= r.get("end", r.get("start", 0))):
                    continue
                listed = True
                ids = r.get("anidb_episode_ids") or []
                if len(ids) == r["end"] - r["start"] + 1:
                    out["eid"], out["eid_source"] = ids[n - r["start"]], "animap"
                for t in r.get("tvdb") or []:
                    tids = t.get("episode_ids") or []
                    i = n - r["start"]
                    if i < len(tids) and not out["tvdb_episode_id"]:
                        out["tvdb_episode_id"] = tids[i]
        ei = (self.eir_by_aid.get(aid) or {}).get(n) or (self.eir_by_al.get(anilist_id) or {}).get(episode)
        if ei:
            if not out["eid"] and ei.get("eid"):
                out["eid"], out["eid_source"] = ei["eid"], "eiryui"
            if not out["tvdb_episode_id"] and ei.get("tvdb_episode_id"):
                out["tvdb_episode_id"] = ei["tvdb_episode_id"]
        if out["eid"]:
            out["status"] = "eid_found"
            out["anidb_episode_url"] = f"https://anidb.net/episode/{out['eid']}"
        elif a is None:
            out["status"] = "anidb_anime_not_in_animap"
        elif listed:
            out["status"] = "episode_listed_but_no_eid"
        else:
            out["status"] = "episode_not_listed_in_anidb_yet"
        return out


def tracker_report(path):
    lk = Lookup()
    trk = json.load(open(path, encoding="utf-8"))["episodes"]
    from collections import Counter
    c = Counter(); rows = []
    for x in trk:
        r = lk.lookup(x.get("anilist_id"), x["episode"], x.get("anidb_id"))
        today = (x.get("air_time_utc") or "")[:10] == "2026-12-07"
        c["total"] += 1; c[r["status"]] += 1
        if r["anidb_id"]: c["has_anidb_aid"] += 1
        if today:
            c["today_total"] += 1; c["today_" + r["status"]] += 1
        rows.append({"title": x["title"], "air_day_utc": (x.get("air_time_utc") or "")[:10], **r})
    return c, rows


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--tracker":
        c, rows = tracker_report(sys.argv[2])
        print(json.dumps(c, indent=1))
        json.dump(rows, open(os.path.join(BASE, "coverage_combined.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    elif len(sys.argv) >= 3:
        print(json.dumps(Lookup().lookup(int(sys.argv[1]), int(sys.argv[2])), ensure_ascii=False, indent=1))
    else:
        print(__doc__)

#!/usr/bin/env python3
"""Rebuild eiryui_episode_ids.json from an eiryui duckdb dump (needs the vendored duckdb in this folder)."""
import json, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import duckdb

def extract(db_path, out_path, tag):
    c = duckdb.connect(db_path, read_only=True)
    by_anidb, by_anilist = {}, {}
    for anidb_id, anilist_id, data in c.sql("select anidb_id, anilist_id, data from public.anime").fetchall():
        try:
            d = json.loads(data)
        except Exception:
            continue
        for e in d.get("episodes") or []:
            if e.get("season") == 0:
                continue
            n = e.get("number")
            if n is None or not str(n).isdigit() or int(n) < 1:
                continue
            row = [e.get("anidbEpisodeId"), e.get("tvdbEpisodeId"), e.get("aired")]
            if anidb_id is not None:
                by_anidb.setdefault(str(anidb_id), {})[str(n)] = row
            if anilist_id is not None:
                by_anilist.setdefault(str(anilist_id), {})[str(n)] = row
    out = {"by_anidb": by_anidb, "by_anilist": by_anilist,
           "_schema": "key -> episode number (season-relative 'number', specials season 0 excluded) -> [anidbEpisodeId, tvdbEpisodeId, aired]",
           "_source": "eiryui/Anime-ID-Mapping-Dump %s (ODbL)" % tag}
    tmp = out_path + ".tmp"
    json.dump(out, open(tmp, "w"), ensure_ascii=False)
    os.replace(tmp, out_path)
    return len(by_anidb), len(by_anilist)

if __name__ == "__main__":
    print(extract(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ""))

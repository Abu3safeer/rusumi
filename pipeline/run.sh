#!/bin/bash
# Deterministic rusumi pipeline (no AI). Runs in GitHub Actions; recreates the box layout so the proven scripts run unchanged.
# Env: TMDB_API_KEY TVDB_API_KEY OMDB_API_KEY (secrets), GITHUB_TOKEN, GITLAB_TOKEN (live mode only), REPO_DIR.
set -u
export TZ=UTC
P="${REPO_DIR:-$PWD}/pipeline"; ROOT="${REPO_DIR:-$PWD}"
MODE=$(python3 -c "import json;print(json.load(open('$P/config.json'))['deploy'])")
step(){ python3 -c "import json,sys;print(json.load(open('$P/config.json'))['steps'].get(sys.argv[1],True))" "$1"; }
sudo mkdir -p /workspace && sudo chown "$(id -u)" /workspace
for pair in tracker:anime-tracker matching:anime-matching links:anime-platform-links enrichment:anime-enrichment publisher:anime-site-publisher; do
  ln -sfn "$P/${pair%%:*}" "/workspace/${pair##*:}"; done
mkdir -p "$HOME/mirrors" && (cd "$HOME/mirrors" && mkdir -p cplieger-animap eiryui-Anime-ID-Mapping-Dump Anime-Lists-anime-lists Fribb-anime-lists Kometa-Team-Anime-IDs anibridge-anibridge-mappings Kanso-Project-database.anime.kanso cedya77-anime-offline-database) && ln -sfn "$HOME/mirrors" /workspace/anime-data-mirrors && cp "$P/mirrors/anidb_eid_lookup.py" "$HOME/mirrors/"
mkdir -p /workspace/anime-secrets && umask 077 && printf 'TMDB_API_KEY=%s\nTVDB_API_KEY=%s\nOMDB_API_KEY=%s\n' "${TMDB_API_KEY:-}" "${TVDB_API_KEY:-}" "${OMDB_API_KEY:-}" > /workspace/anime-secrets/keys.env; umask 022
# front end + current published data as the publisher's site/ and tree/
rm -rf "$P/publisher/site" "$P/publisher/tree"; mkdir -p "$P/publisher/site" "$P/publisher/tree"
( cd "$ROOT" && for f in * .nojekyll .gitlab-ci.yml; do [ -e "$f" ] || continue; case "$f" in pipeline) ;; *) cp -r "$f" "$P/publisher/tree/"; cp -r "$f" "$P/publisher/site/";; esac; done )
rm -f /tmp/rusumi_steps; declare -A RC; T0=$(date +%s)
run(){ local name=$1; shift; local t=$(date +%s); echo "::group::$name"; timeout "${STEP_TIMEOUT:-1200}" python3 -u "${@:2}"; RC[$name]=$?; echo "::endgroup::"; echo "$name rc=${RC[$name]} $(( $(date +%s)-t ))s"; echo "$name ${RC[$name]} $(( $(date +%s)-t ))" >> /tmp/rusumi_steps; }
[ "$(step tracker)" = True ] && run tracker python3 "$P/tracker/build_tracker.py"
eval "$(python3 "$P/gaps.py" | tail -1)"; echo "gaps: match=$MATCH_RETRY links=$LINKS_RETRY enrich=$ENRICH_FORCE"
if [ "$(step match)" = True ]; then
  # mirrors: when missing (cold cache) or weekly (Monday 03h UTC)
  if [ ! -f "$HOME/mirrors/Fribb-anime-lists/anime-list-full.json" ] || { [ "$(date -u +%u%H)" = "103" ] && [ "$(date -u +%M)" -lt 30 ]; }; then
    (cd "$P/matching" && run mirrors python3 match.py --refresh-mirrors); fi
  if [ "$MATCH_RETRY" = 1 ]; then (cd "$P/matching" && run match python3 match.py --retry-incomplete)
  else (cd "$P/matching" && run match python3 match.py --no-retry); fi
fi
[ "$(step links)" = True ] && (cd "$P/links" && run links python3 update_links.py)
# AI-made Arabic translations from the old enricher bot are kept in the repo (enrichment/translations.json); enrich.py reads cache/translations.json
mkdir -p "$P/enrichment/cache" && ln -sfn ../translations.json "$P/enrichment/cache/translations.json"
if [ "$(step enrich)" = True ]; then
  if [ "$ENRICH_FORCE" = 1 ]; then (cd "$P/enrichment" && run enrich python3 enrich.py --scope recent --force)
  else (cd "$P/enrichment" && run enrich python3 enrich.py --scope recent); fi
fi
if [ "$(step publish)" = True ]; then
  if [ "$MODE" = live ]; then (cd "$P/publisher" && run publish python3 publish.py)
    gh api -X POST "repos/${GITHUB_REPOSITORY}/pages/builds" >/dev/null 2>&1 || true
    # GitLab = mirror only: push at most every gitlab_mirror.min_interval_hours and only if the site content changed,
    # with ci.skip (the scheduled GitLab "pages" job deploys it).
    export GITLAB_MIRROR_FORCE="${GITLAB_MIRROR_FORCE:-false}"; [ "$GITLAB_MIRROR_FORCE" = true ] && export GITLAB_MIRROR_FORCE=1
    run gitlab-mirror python3 "$P/gitlab_mirror.py"
  else (cd "$P/publisher" && run publish python3 publish.py --build-only); fi
fi
# Telegram channel: posts every released episode on the site not posted yet (queue drains ~60/run), then only new ones
STEP_TIMEOUT=600 run telegram python3 "$P/telegram.py"
python3 - "$P" "$MODE" "$T0" <<'PY'
import json,os,sys,time,glob
P,mode,t0=sys.argv[1],sys.argv[2],int(sys.argv[3]); hp=os.path.join(P,"state","health.json")
try: H=json.load(open(hp))
except Exception: H={}
H.update({"run_at_utc":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),"mode":mode,"run_secs":int(time.time())-t0,
          "run_url":"%s/%s/actions/runs/%s"%(os.environ.get("GITHUB_SERVER_URL",""),os.environ.get("GITHUB_REPOSITORY",""),os.environ.get("GITHUB_RUN_ID",""))})
H["steps"]={l.split()[0]:{"rc":int(l.split()[1]),"secs":int(l.split()[2])} for l in open("/tmp/rusumi_steps")} if os.path.exists("/tmp/rusumi_steps") else {}
H["ok"]=all(v["rc"]==0 for v in H["steps"].values())
os.makedirs(os.path.dirname(hp),exist_ok=True); json.dump(H,open(hp,"w"),ensure_ascii=False,indent=1)
PY
# A failed or timed-out step (e.g. tracker rc=124) must make the workflow run fail visibly instead of reporting success.
# State written above is still committed by the workflow (the commit step runs with if: always()).
FAILED=""
for k in "${!RC[@]}"; do [ "${RC[${k}]}" = 0 ] || FAILED="${FAILED} ${k}=${RC[${k}]}"; done
if [ -n "${FAILED}" ]; then echo "::error::pipeline steps failed:${FAILED}"; exit 1; fi
exit 0

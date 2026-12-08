#!/usr/bin/env python3
"""Mirror the site that GitHub already produced to GitLab (GitLab never processes data itself).
Pushes at most once per gitlab_mirror.min_interval_hours and only when the site content changed since the last
GitLab push. The push uses the GitLab push option ci.skip, so it starts no GitLab pipeline: the GitLab scheduled
"pages" job deploys whatever is on GitLab main (and doubles as the backup trigger for the GitHub pipeline).
State: pipeline/state/gitlab_mirror.json (content hash of the last pushed site). Health: health.json["gitlab_mirror"].
Content hash ignores pure bookkeeping timestamps (updated, u, src_generated_at, *_checked_at, updated_at*).
Env: GITLAB_TOKEN (never printed)."""
import datetime, hashlib, json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
CFG = json.load(open(os.path.join(HERE, "config.json"))).get("gitlab_mirror", {})
STATE = os.path.join(HERE, "state", "gitlab_mirror.json"); HEALTH = os.path.join(HERE, "state", "health.json")
TREE = os.path.join(HERE, "publisher", "tree")
SKIP_TOP = {"pipeline", ".git", ".github", "public"}
VOLATILE = {"updated", "u", "src_generated_at", "updated_at", "updated_at_utc", "checked_at_utc", "generated_at_utc"}
UTC = datetime.timezone.utc

def load(p, d):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return d
def save(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(o, open(p + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(p + ".tmp", p)
def git(*a, cwd=None, check=True):
    return subprocess.run(["git", *a], cwd=cwd, check=check, capture_output=True, text=True)

def strip(o):
    if isinstance(o, dict): return {k: strip(v) for k, v in o.items() if k not in VOLATILE}
    if isinstance(o, list): return [strip(v) for v in o]
    return o

def site_files(src):
    out = []
    for root, dirs, fns in os.walk(src):
        rel_root = os.path.relpath(root, src)
        if rel_root == ".": dirs[:] = [d for d in dirs if d not in SKIP_TOP]
        for fn in fns:
            rel = os.path.normpath(os.path.join(rel_root, fn))
            out.append(rel)
    return sorted(out)

def content_hash(src):
    h = hashlib.sha256()
    for rel in site_files(src):
        p = os.path.join(src, rel); h.update(rel.encode() + b"\0")
        if rel.endswith(".json"):
            try:
                h.update(json.dumps(strip(json.load(open(p, encoding="utf-8"))), sort_keys=True, ensure_ascii=False).encode()); continue
            except Exception: pass
        h.update(open(p, "rb").read())
    return h.hexdigest()

def main():
    now = datetime.datetime.now(UTC); NOW = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    S = load(STATE, {}); H = load(HEALTH, {})
    res = {"checked_utc": NOW}
    if not CFG.get("enabled", False):
        print("gitlab-mirror: disabled"); return 0
    # On GitHub the checkout ROOT is what was just pushed to GitHub (publish pushes from its own clone);
    # publisher/tree can be stale when publish skips an unchanged build.
    src = ROOT
    cur = content_hash(src); res["site_hash"] = cur[:16]
    interval = float(CFG.get("min_interval_hours", 3))
    last = S.get("pushed_at_utc")
    age_h = None
    if last:
        age_h = (now - datetime.datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)).total_seconds() / 3600
    changed = cur != S.get("site_hash")
    force = os.environ.get("GITLAB_MIRROR_FORCE") == "1"
    if not changed and not force:
        res["result"] = "unchanged"
    elif not force and age_h is not None and age_h < interval:
        res["result"] = "throttled"; res["next_allowed_utc"] = (datetime.datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) + datetime.timedelta(hours=interval)).strftime("%Y-%m-%dT%H:%M:%SZ")
    elif "--dry-run" in sys.argv:
        res["result"] = "would_push"
    else:
        tok = os.environ.get("GITLAB_TOKEN") or os.environ.get("GL_TOKEN")
        if not tok: res["result"] = "no_token"
        else:
            owner = CFG.get("gitlab_owner", "Abu3safeer"); repo = CFG.get("repo", "rusumi"); br = CFG.get("branch", "main")
            clone = os.path.join(HERE, "publisher", "clone-gitlab"); url = "https://oauth2:%s@gitlab.com/%s/%s.git" % (tok, owner, repo)
            try:
                if not os.path.isdir(os.path.join(clone, ".git")): git("clone", "--quiet", url, clone)
                git("remote", "set-url", "origin", url, cwd=clone)
                git("fetch", "--quiet", "origin", br, cwd=clone); git("reset", "--quiet", "--hard", "origin/" + br, cwd=clone)
                want = set(site_files(src))
                for rel in want:
                    dst = os.path.join(clone, rel); os.makedirs(os.path.dirname(dst), exist_ok=True)
                    data = open(os.path.join(src, rel), "rb").read()
                    if not os.path.exists(dst) or open(dst, "rb").read() != data: open(dst, "wb").write(data)
                for root, dirs, fns in os.walk(clone):   # deletions (site files removed on GitHub, e.g. adult exclusions)
                    if os.path.relpath(root, clone) == ".": dirs[:] = [d for d in dirs if d != ".git"]
                    for fn in fns:
                        rel = os.path.normpath(os.path.relpath(os.path.join(root, fn), clone))
                        if rel not in want: os.remove(os.path.join(root, fn)); print("[gitlab-mirror] deleted", rel)
                git("add", "-A", cwd=clone)
                if not git("status", "--porcelain", cwd=clone).stdout.strip():
                    res["result"] = "identical_remote"
                else:
                    git("-c", "user.name=rusumi-publisher", "-c", "user.email=publisher@users.noreply.gitlab.com",
                        "commit", "--quiet", "-m", "Mirror site from GitHub %s [skip ci]" % now.astimezone(datetime.timezone(datetime.timedelta(hours=3))).strftime("%Y-%m-%d %H:%M"), cwd=clone)
                    git("push", "--quiet", "-o", "ci.skip", "origin", "HEAD:" + br, cwd=clone)
                    res["result"] = "pushed"
                S.update({"site_hash": cur, "pushed_at_utc": NOW})
            except subprocess.CalledProcessError as e:
                res["result"] = "failed"; res["error"] = (e.stderr or "").replace(tok, "***").strip()[:300]
    res["last_push_utc"] = S.get("pushed_at_utc")
    if "--dry-run" not in sys.argv:
        S["last_check"] = res; save(STATE, S)
        H["gitlab_mirror"] = res; save(HEALTH, H)
    print("gitlab-mirror:", json.dumps(res, ensure_ascii=False))
    return 0 if res.get("result") != "failed" else 1

if __name__ == "__main__":
    sys.exit(main())

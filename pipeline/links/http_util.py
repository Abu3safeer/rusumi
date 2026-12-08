import json, subprocess, time
NET_CALLS = 0
UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
def fetch(url, data=None, headers=None, timeout=30):
    """Return (status, body_text, final_url) using curl (urllib gets 403 on some hosts)."""
    global NET_CALLS
    NET_CALLS += 1
    cmd = ['curl', '-sS', '-L', '-m', str(timeout), '-A', UA, '-H', 'Accept-Language: en-US,en;q=0.9',
           '-w', '\n__STATUS__%{http_code} %{url_effective}']
    for k, v in (headers or {}).items():
        cmd += ['-H', f'{k}: {v}']
    if data is not None:
        cmd += ['--data-binary', data if isinstance(data, str) else json.dumps(data)]
    cmd.append(url)
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout + 5)
    except subprocess.TimeoutExpired:
        return 0, '', url
    out = p.stdout.decode('utf-8', 'replace')
    body, _, tail = out.rpartition('\n__STATUS__')
    try:
        code, final = tail.split(' ', 1)
        return int(code), body, final.strip()
    except ValueError:
        return 0, out, url
def anilist(query, variables, tries=3):
    for i in range(tries):
        s, b, _ = fetch('https://graphql.anilist.co', data={'query': query, 'variables': variables},
                        headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
        if s == 200:
            return json.loads(b)['data']
        time.sleep(5 * (i + 1))
    raise RuntimeError(f'AniList failed: {s} {b[:200]}')

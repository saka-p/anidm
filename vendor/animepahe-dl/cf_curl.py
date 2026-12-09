#!/usr/bin/env python3
"""Drop-in curl replacement backed by curl_cffi (impersonate=chrome).

animepahe-dl.sh fetches through $_CURL; plain curl / curl-impersonate present a
TLS fingerprint Cloudflare no longer accepts for the cf_clearance cookie that
FlareSolverr mints, so requests get a challenge page. curl_cffi with
impersonate="chrome" matches (it's what anidm itself uses), so route the
script's requests through it. Only the handful of curl flags the script uses
are parsed; output goes to stdout like curl.
"""
import sys


def parse_args(argv):
    method, url, data, ua = "GET", None, None, None
    headers, cookies = {}, {}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-X", "--request"):
            i += 1; method = argv[i]
        elif a in ("-A", "--user-agent"):
            i += 1; ua = argv[i]
        elif a in ("-b", "--cookie"):
            i += 1
            for part in argv[i].split(";"):
                part = part.strip()
                if "=" in part:
                    k, v = part.split("=", 1); cookies[k] = v
        elif a in ("-H", "--header"):
            i += 1; h = argv[i]
            if ":" in h:
                k, v = h.split(":", 1); headers[k.strip()] = v.strip()
        elif a in ("--data-raw", "-d", "--data", "--data-binary"):
            i += 1; data = argv[i]
            if method == "GET":
                method = "POST"
        elif a in ("-e", "--referer"):
            i += 1; headers["Referer"] = argv[i]
        elif a in ("-o", "--output"):
            i += 1
        elif a.startswith("-"):
            pass
        else:
            url = a
        i += 1
    if ua:
        headers.setdefault("User-Agent", ua)
    return method, url, headers, cookies, data


def main():
    method, url, headers, cookies, data = parse_args(sys.argv[1:])
    if not url:
        sys.stderr.write("cf_curl: no URL given\n"); sys.exit(2)
    from curl_cffi import requests
    try:
        r = requests.request(method, url, headers=headers, cookies=cookies,
                             data=data, impersonate="chrome", timeout=60,
                             allow_redirects=True)
    except Exception as e:
        sys.stderr.write(f"cf_curl: request failed: {e}\n"); sys.exit(1)
    sys.stdout.write(r.text)


if __name__ == "__main__":
    main()

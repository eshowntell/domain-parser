"""
7i_load_redirects.py - load output/07_redirects.csv into the Redirection plugin on the new site and test it.

    python 7i_load_redirects.py            # test what is loaded now
    python 7i_load_redirects.py --load     # replace our group with the current list, then test

Only the group "FTJ pipeline" is replaced, so redirects added by hand in other groups stay. Re-run 7c_redirects.py
and then this after mappings change. Results -> output/07_redirect_test.csv
"""
import argparse
import csv
import io
import os
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlsplit

import requests

import config
import wp_paths

AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
SITE = config.NEW_SITE_URL.rstrip("/")
API = SITE + "/wp-json/redirection/v1"
GROUP = "FTJ pipeline"
SOURCE = os.path.join(config.OUTPUT_DIR, "07_redirects.csv")
REPORT = os.path.join(config.OUTPUT_DIR, "07_redirect_test.csv")


def call(method, path, **kw):
    r = requests.request(method, API + path, auth=AUTH, timeout=600, **kw)
    r.raise_for_status()
    return r.json()


def group_id():
    for g in call("GET", "/group", params={"per_page": 200})["items"]:
        if g["name"] == GROUP:
            return g["id"]
    call("POST", "/group", json={"name": GROUP, "moduleId": 1})
    return group_id()


def load(rows):
    gid = group_id()
    call("POST", "/bulk/redirect/delete", json={"global": True, "filterBy": {"group": gid}})
    text = io.StringIO()
    w = csv.writer(text)
    w.writerow(["source", "target", "regex", "code"])
    w.writerows([r["old_path"], r["new_path"], 0, 301] for r in rows)
    done = call("POST", f"/import/file/{gid}",
                files={"file": ("ftj_redirects.csv", text.getvalue().encode("utf-8"), "text/csv")})
    print(f"Loaded into '{GROUP}': {done.get('imported', done)}")


def wait_for_site():
    """The local server can answer 502 for a moment after a large import."""
    for _ in range(12):
        try:
            if requests.get(API + "/group", auth=AUTH, timeout=60).status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(10)


def path_of(url):
    return unquote(urlsplit(url).path).rstrip("/").lower() or "/"


def test(rows):
    def hop(r):
        try:
            x = requests.get(SITE + r["old_path"], allow_redirects=False, timeout=90)
            return r, x.status_code, x.headers.get("Location", "")
        except requests.RequestException as e:
            return r, 0, str(e)[:80]

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(hop, rows))

    pages = {p.lower().rstrip("/") or "/": item for p, item in wp_paths.index().items()}
    # a draft's link is ?p=ID, so posts are matched by the address they will have when published
    posts = {f"/community/blog/{p['slug']}".lower() for p in wp_paths.all_items("posts")}
    exists = {}
    out = []
    for r, code, location in results:
        want = path_of(r["new_path"])
        if code != 301 or path_of(location) != want:
            result = "wrong"
        elif want == "/" or want in pages or want in posts or want == "/community/blog":
            result = "ok"
        else:
            if want not in exists:
                exists[want] = requests.head(SITE + r["new_path"], allow_redirects=True, timeout=90).status_code == 200
            result = "ok" if exists[want] else "target missing"
        out.append([r["old_path"], r["new_path"], code, location, result])
    with open(REPORT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["old_path", "new_path", "status", "location", "result"])
        w.writerows(out)
    for name in ("ok", "wrong", "target missing"):
        hits = [o for o in out if o[4] == name]
        print(f"  {name}: {len(hits)}")
        for o in hits[:6] if name != "ok" else []:
            print(f"      {o[0]} -> {o[2]} {o[3]} (wanted {o[1]})")
    # an old address that is also a new page would hide that page
    hidden = [r["old_path"] for r in rows if path_of(r["old_path"]) in pages]
    print(f"  old addresses that are also a new page: {len(hidden)} {hidden[:6]}")
    print(f"Report -> {REPORT}")


def main():
    ap = argparse.ArgumentParser(description="Load the redirect list into WordPress and test it")
    ap.add_argument("--load", action="store_true", help="replace our redirect group with the current list first")
    a = ap.parse_args()
    with open(SOURCE, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if a.load:
        load(rows)
    wait_for_site()
    test(rows)


if __name__ == "__main__":
    main()

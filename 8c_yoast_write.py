"""
8c_yoast_write.py - put SEO titles and meta descriptions into Yoast on the new site (Yoast's own REST meta fields).

    python 8c_yoast_write.py                 # dry run: what would be written
    python 8c_yoast_write.py --apply         # write   (--limit N, default config.PHASE2_LIMIT; 0 = all)

Sources: the carried titles and descriptions (output/08_yoast_review*.csv, 8a) and, where the old page had none, the
drafted ones (output/08_yoast_descriptions*.csv, 8b). A "_marked" copy wins over the generated file.
A field that already holds something in Yoast is never overwritten, except an old over-long description carried over
unedited once a shorter one is drafted. Descriptions over config.META_DESCRIPTION_MAX are not written.
Page content is not touched.
"""
import argparse
import csv
import os

import requests

import config
import wp_paths

AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
WP = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2"
TITLE, DESC = "_yoast_wpseo_title", "_yoast_wpseo_metadesc"


def read(name):
    marked = os.path.join(config.OUTPUT_DIR, name + "_marked.csv")
    path = marked if os.path.exists(marked) else os.path.join(config.OUTPUT_DIR, name + ".csv")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def wanted():
    """planned address -> {Yoast field: value}."""
    out = {}
    too_long = {}
    for r in read("08_yoast_review"):
        fields = {TITLE: r["carry_title"].strip(), DESC: r["carry_description"].strip()}
        if len(fields[DESC]) > config.META_DESCRIPTION_MAX:        # never written as it is: 8b shortens it
            too_long[r["new_path"]] = fields.pop(DESC)
        out[r["new_path"]] = {k: v for k, v in fields.items() if v}
    for r in read("08_yoast_descriptions"):
        if r["description"].strip() and not r["check"].strip():
            out.setdefault(r["address"], {}).setdefault(DESC, r["description"].strip())
    return {p: f for p, f in out.items() if f}, too_long


def main():
    ap = argparse.ArgumentParser(description="Write SEO titles and descriptions into Yoast")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--limit", type=int, default=config.PHASE2_LIMIT)
    a = ap.parse_args()
    items = {p.rstrip("/").lower() or "/": i for p, i in wp_paths.index().items()}
    items.update({f"/community/blog/{i['slug']}": i for i in wp_paths.all_items("posts")})
    done = waiting = 0
    values, too_long = wanted()
    for path, fields in sorted(values.items()):
        item = items.get(path.rstrip("/").lower() or "/")
        if not item or wp_paths.is_stub(item):
            waiting += 1
            continue
        url = f"{WP}/{'posts' if item.get('type') == 'post' else 'pages'}/{item['id']}"
        now = requests.get(url, params={"context": "edit", "_fields": "meta"}, auth=AUTH, timeout=120).json()["meta"]
        # empty fields only, plus an old description carried over unedited that a shorter one can now replace
        new = {k: v for k, v in fields.items()
               if not now.get(k) or (k == DESC and now[k] == too_long.get(path) and now[k] != v)}
        if not new or (a.limit and done >= a.limit):
            continue
        done += 1
        print(f"  {path}  (id {item['id']})")
        for k, v in new.items():
            print(f"      {'title' if k == TITLE else 'description'}: {v}")
        if not a.apply:
            continue
        r = requests.post(url, json={"meta": new}, auth=AUTH, timeout=120)
        r.raise_for_status()
        head = requests.get(url, params={"context": "edit"}, auth=AUTH, timeout=120).json().get("yoast_head_json", {})
        shown = {TITLE: head.get("title"), DESC: head.get("description")}
        for k in new:
            if not shown[k]:
                print(f"      WARNING: saved, but Yoast does not output the {'title' if k == TITLE else 'description'} yet")
    print(f"{done} item(s) {'written' if a.apply else 'would be written'}; {waiting} not built yet")


if __name__ == "__main__":
    main()

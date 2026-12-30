"""
8c_yoast_write.py - write the checked list (output/08_yoast.csv) into Yoast on the new site. Run it after reviewing.

    python 8c_yoast_write.py                 # dry run
    python 8c_yoast_write.py --apply         # write   (--limit N, default config.PHASE2_LIMIT; 0 = all)

Edits made in the CSV are recorded first. A Yoast field is written when it is empty, or still holds what this step last
put there; anything typed into Yoast by hand is left alone. Page content is not touched.
"""
import argparse
import importlib
import json
import os

import requests

import config
import wp_paths

AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
WP = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2"
TITLE, DESC = "_yoast_wpseo_title", "_yoast_wpseo_metadesc"
LEDGER = os.path.join(config.DATA_DIR, "08_yoast_written.json")    # what this step put into Yoast
yoast = importlib.import_module("8a_yoast_review")


def wanted():
    """planned address -> {Yoast field: value}, from the list with your edits recorded."""
    out = {}
    for r in yoast.write_list():
        fields = {k: v for k, v in ((TITLE, r["title"].strip()), (DESC, r["description"].strip())) if v}
        if fields:
            out[r["address"]] = fields
    return out


def main():
    ap = argparse.ArgumentParser(description="Write SEO titles and descriptions into Yoast")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--limit", type=int, default=config.PHASE2_LIMIT)
    a = ap.parse_args()
    items = {p.rstrip("/").lower() or "/": i for p, i in wp_paths.index().items()}
    items.update({f"/community/blog/{i['slug']}": i for i in wp_paths.all_items("posts")})
    done = waiting = 0
    ledger = yoast.load(LEDGER, {})
    for path, fields in sorted(wanted().items()):
        item = items.get(path.rstrip("/").lower() or "/")
        if not item or wp_paths.is_stub(item):
            waiting += 1
            continue
        url = f"{WP}/{'posts' if item.get('type') == 'post' else 'pages'}/{item['id']}"
        now = requests.get(url, params={"context": "edit", "_fields": "meta"}, auth=AUTH, timeout=120).json()["meta"]
        mine = ledger.get(str(item["id"]), {})
        new = {k: v for k, v in fields.items() if now.get(k) != v and (not now.get(k) or now[k] == mine.get(k))}
        if not new or (a.limit and done >= a.limit):
            continue
        done += 1
        print(f"  {path}  (id {item['id']})")
        for k, v in new.items():
            print(f"      {'title' if k == TITLE else 'description'}: {v}")
        if not a.apply:
            continue
        requests.post(url, json={"meta": new}, auth=AUTH, timeout=120).raise_for_status()
        ledger[str(item["id"])] = {**mine, **new}
        with open(LEDGER, "w", encoding="utf-8") as f:
            json.dump(ledger, f, indent=1, ensure_ascii=False)
        head = requests.get(url, params={"context": "edit"}, auth=AUTH, timeout=120).json().get("yoast_head_json", {})
        shown = {TITLE: head.get("title"), DESC: head.get("description")}
        for k in new:
            if not shown[k]:
                print(f"      WARNING: saved, but Yoast does not output the {'title' if k == TITLE else 'description'} yet")
    print(f"{done} item(s) {'written' if a.apply else 'would be written'}; {waiting} not built yet")


if __name__ == "__main__":
    main()

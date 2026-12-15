"""
roobrik_capture.py  --  Build the Roobrik table (data/roobrik_widgets.json) from the old site.

Every old page that shows a Roobrik survey has three bits of code: loader <script> tags (the widget's id),
a placeholder <div id="rb_widget_<name>_content">, and a call rbWidget_<name>.Show(...). The extract drops
all of it. This scan visits each page in data/02_content.json ONE AT A TIME (parallel requests knocked the
local alpha server over, 502s) and records which widget each page shows.

    python roobrik_capture.py            # takes several minutes for ~860 pages
"""

import json
import os
import re
import time

import requests

import config

OUT = os.path.join(config.DATA_DIR, "roobrik_widgets.json")
LOADER = re.compile(r'<script[^>]+src="(https://tools\.roobrik\.com/widget/widgetjsv2\?id=([\w-]+)(?:&amp;|&)oid=rbWidget_(\w+))"')
SHOW = re.compile(r'rbWidget_(\w+)\.Show\(\s*["\']([^"\']+)')


def main() -> None:
    with open(os.path.join(config.DATA_DIR, "02_content.json"), encoding="utf-8") as f:
        urls = [p["url"] for p in json.load(f) if p.get("url", "").startswith("http")]
    sess = requests.Session()
    widgets, pages, bad = {}, {}, []
    for u in urls:
        text = None
        for _ in range(4):
            try:
                r = sess.get(u, timeout=30)
                if r.status_code == 200:
                    text = r.text
                    break
            except Exception:
                pass
            time.sleep(3)
        if text is None:
            bad.append(u)
            continue
        for m in LOADER.finditer(text):
            widgets[m.group(3)] = {"id": m.group(2), "loader": m.group(1).replace("&amp;", "&")}
        shown = SHOW.findall(text)
        if shown:
            pages[u.rstrip("/")] = shown[0][0]
        time.sleep(0.15)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"widgets": widgets, "pages": pages, "unreachable": bad}, f, indent=1)
    print(f"{len(urls)} pages scanned; {len(pages)} show a widget; {len(widgets)} widgets in the table; {len(bad)} unreachable")


if __name__ == "__main__":
    main()

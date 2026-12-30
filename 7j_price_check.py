"""
7j_price_check.py - after the build: compare every dollar amount in built pages and posts with the 2027 price sheets.

    python 7j_price_check.py        # read-only; writes output/07_price_check.csv

The sheets are price-pages/price_sheets.json (each already checked against its PDF by 6f_price_pages.py). An amount is
  on a sheet     the number appears on a sheet. Outside /pricing it is still listed: the figure will age with the sheet,
                 and the same number can belong to a different thing, so read the sentence.
  not on a sheet either old, wrong, or not a price (a donation, a study figure). Read the sentence.
"""
import csv
import html
import json
import os
import re

import config
import wp_paths

SPEC = os.path.join(config.BASE_DIR, "price-pages", "price_sheets.json")
PLAN = config.prep_file("ftj_money_plan.csv")
REPORT = os.path.join(config.OUTPUT_DIR, "07_price_check.csv")
MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)(\s?(?:million|billion)\b|[kKmM]\b)?")


def value(m):
    n = float(m.group(1).replace(",", ""))
    unit = (m.group(2) or "").strip().lower()
    return n * {"k": 1e3, "m": 1e6, "million": 1e6, "billion": 1e9}.get(unit, 1)


def text_of(markup):
    markup = re.sub(r"<!--.*?-->", " ", markup, flags=re.S)
    markup = re.sub(r"</(p|li|h\d|td|th|tr|summary)>", " \n", markup)
    return html.unescape(re.sub(r"<[^>]+>", " ", markup))


def main():
    with open(SPEC, encoding="utf-8") as f:
        sheets = {value(m) for m in MONEY.finditer(f.read())}
    with open(PLAN, encoding="utf-8-sig", newline="") as f:
        kept_as_is = {r["new_path"].replace("//", "/").rstrip("/").lower() for r in csv.DictReader(f) if r["plan"] == "keep"}
    items = [(p.rstrip("/"), i) for p, i in wp_paths.index().items()]
    items += [(f"/community/blog/{i['slug']}", i) for i in wp_paths.all_items("posts")]
    rows = []
    for path, item in sorted(items, key=lambda x: x[0]):
        if wp_paths.is_stub(item):
            continue
        for line in text_of(item["content"]["raw"]).split("\n"):
            for sentence in re.split(r"(?<=[.!?])\s+", " ".join(line.split())):
                for m in MONEY.finditer(sentence):
                    on_sheet = value(m) in sheets
                    if path.startswith("/pricing/") and path.endswith("-2027"):
                        if on_sheet:
                            continue                                   # a price page showing its sheet's figures
                    note = "money plan: keep as is" if path.lower() in kept_as_is else ""
                    rows.append([item["id"], path, m.group(0).strip(), "on a sheet" if on_sheet else "not on a sheet",
                                 note, sentence[:220]])
    with open(REPORT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "address", "amount", "check", "note", "sentence"])
        w.writerows(rows)
    look = [r for r in rows if not r[4]]
    print(f"{len(rows)} amount(s) to read, {len(look)} on pages not marked keep-as-is -> {REPORT}")
    for r in look:
        print(f"  {r[1]}  {r[2]}  ({r[3]})")


if __name__ == "__main__":
    main()

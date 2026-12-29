#!/usr/bin/env python3
"""
7c_redirects.py - the complete old-URL -> new-URL redirect list.

Read-only on the pipeline data; writes into output/. Rules (as decided in the prep phase):
  1. A kept page whose path changes     -> its new path            (ftj_remap_map.csv)
  2. A dismissed page with a remap row  -> the target you chose    (ftj_remap_map.csv)
  3. Any other dismissed blog post      -> the blog index          (REDIRECT_BLOG_INDEX, default: where the
                                                                    old blog hub page ends up)
  4. Any other dismissed page           -> its nearest kept parent (walking up the old URL path, using that
                                                                    parent's NEW path), else the home page
Dismissed = every page in 02_content.json that is not a keeper (ftj_keeper_list.csv / ftj_decisions.csv).

Output:
  output/07_redirects.htaccess   RedirectMatch lines, exact paths only (plain 'Redirect' also matches every
                                 path underneath, which would send /a/b/c wrong when /a has its own rule)
  output/07_redirects.csv        old_url, old_path, new_path, reason   (also usable for the Redirection plugin)
Usage:  python 7c_redirects.py
"""
import csv, json, os, re
from urllib.parse import urlsplit

import config
import wp_paths


def norm(u):
    p = urlsplit((u or "").strip())
    return (p.netloc.lower() + ((p.path or "/").rstrip("/") or "/")).lower()


def path_of(u):
    return (urlsplit((u or "").strip()).path.rstrip("/") or "/")


def clean_new(p):
    p = re.sub(r"/{2,}", "/", "/" + (p or "").strip().strip("/"))
    return re.sub(r"\.pdf$", "", p).rstrip("/") or "/"


def rx(path):
    return re.sub(r"([.+*?()\[\]{}|^$\\])", r"\\\1", path)


def rows(name):
    p = config.prep_file(name)
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def main():
    keep_urls = {r["URL"] for r in rows("ftj_keeper_list.csv") if r.get("URL")}
    keep_urls |= {r["URL"] for r in rows("ftj_decisions.csv") if (r.get("Decision") or "").lower() == "keep"}
    keep = {norm(u) for u in keep_urls}
    remap = {norm(r["old_url"]): r for r in config.read_remap(config.prep_file("ftj_remap_map.csv"))
             if r["old_url"].lower().startswith("http")}
    pages = json.load(open(os.path.join(config.DATA_DIR, "02_content.json"), encoding="utf-8"))

    # old path -> new path, for every kept page
    new_of = {}
    for p in pages:
        n = norm(p["url"])
        if n in keep:
            r = remap.get(n)
            new_of[path_of(p["url"]).lower()] = clean_new(r["new_path"]) if r and r["new_path"].strip() else path_of(p["url"])
    known_new = set(new_of.values()) | {clean_new(r["new_path"]) for r in remap.values() if r["new_path"].strip()} | {"/"}

    # parent pages the build creates as stubs: every ancestor of a new path exists on the new site at its own path
    stubs = set()
    for np_ in known_new:
        parts_ = [x for x in np_.split("/") if x]
        for i in range(1, len(parts_)):
            stubs.add("/" + "/".join(parts_[:i]))
    known_new |= stubs

    blog_index = getattr(config, "REDIRECT_BLOG_INDEX", "") or ""
    if not blog_index:                              # the old blog hub page, wherever it now lives
        for p in pages:
            if path_of(p["url"]).lower().endswith("/blog") and norm(p["url"]) in keep:
                blog_index = new_of.get(path_of(p["url"]).lower(), "")
    blog_index = blog_index or "/blog"

    review = wp_paths.review_targets()             # your choices for the dismissed blog posts win
    known_new |= set(review.values())
    out, skipped = [], []
    for p in pages:
        url = p["url"]
        if "?" in url:                              # bold-timeline entries: query-string URLs, no path to match
            skipped.append(url)
            continue
        n, old = norm(url), path_of(url)
        if old == "/":
            continue
        if n in keep:
            r = remap.get(n)
            new = clean_new(r["new_path"]) if r and r["new_path"].strip() else old
            if new.lower() != old.lower():
                out.append((url, old, new, "kept page moved"))
            continue
        if wp_paths.clean(old) in review:
            out.append((url, old, review[wp_paths.clean(old)], "dismissed blog post, your review list"))
            continue
        r = remap.get(n)
        # a dismissed post's "new path" under its own name is the export filling the column, not a chosen target
        own = r and old.lower().startswith("/blog/") and clean_new(r["new_path"]).lower() == "/community" + old.lower()
        if r and r["new_path"].strip() and not own:
            out.append((url, old, clean_new(r["new_path"]), "dismissed, chosen target"))
            continue
        if p.get("type") == "post" or old.lower().startswith("/blog/"):
            out.append((url, old, blog_index, "dismissed blog post -> blog index"))
            continue
        if old.lower() in stubs:                     # the build makes a parent page at this very path
            continue
        parts = [x for x in old.split("/") if x]
        target, why = "/", "dismissed page, no kept parent -> home"
        for i in range(len(parts) - 1, 0, -1):
            anc = "/" + "/".join(parts[:i])
            if anc.lower() in new_of:
                target, why = new_of[anc.lower()], f"dismissed page -> kept parent {anc}"
                break
            if anc.lower() in stubs:
                target, why = anc, f"dismissed page -> parent {anc}"
                break
        out.append((url, old, target, why))
    # the bare /blog (old posts lived under it) goes to the blog index too
    if not any(o[1].lower() == "/blog" for o in out) and "/blog" not in new_of and blog_index != "/blog":
        out.append(("", "/blog", blog_index, "old blog path -> blog index"))

    # download-only PDFs (6d_pdf_pages.py moved them): the old address and the planned one both go to the library copy
    files_f = os.path.join(config.DATA_DIR, "06d_pdf_files.json")
    if os.path.exists(files_f):
        with open(files_f, encoding="utf-8") as f:
            for old_url, rec in json.load(f).items():
                media = path_of(rec["media_url"])
                for src in dict.fromkeys((path_of(old_url), rec["target_path"])):
                    out.append((old_url, src, media, "download PDF -> media library"))
                    known_new.add(media)

    # timeline entries: their stories are now on the timeline page (7g_timeline.py)
    timeline_f = os.path.join(config.DATA_DIR, "07g_timeline.json")
    if os.path.exists(timeline_f):
        with open(timeline_f, encoding="utf-8") as f:
            for old_url, target in json.load(f).items():
                out.append((old_url, path_of(old_url), target, "timeline entry -> timeline page"))
                known_new.add(target)

    # never redirect an address that a kept page is going to live at: it would hide that page
    with open(config.prep_file("ftj_navigation_map.csv"), encoding="utf-8-sig", newline="") as f:
        taken = {(r["new_path"] or r["old_path"]).rstrip("/").lower() for r in csv.DictReader(f) if r.get("kind") == "kept"}
    hiding = sorted({o[1] for o in out if o[1].lower() in taken and o[1].lower() != o[2].lower()})
    if hiding:
        print(f"  {len(hiding)} redirect(s) left out, a kept page lives at that address: {hiding}")
    out = [o for o in out if o[1].lower() not in taken]

    out = [o for o in out if o[1].lower() != o[2].lower()]
    final = {o[1].lower(): o[2] for o in out}       # flatten chains: old -> A -> B becomes old -> B
    flat = []
    for url, old, new, why in out:
        seen = {old.lower()}
        while new.lower() in final and new.lower() not in seen:
            seen.add(new.lower())
            new = final[new.lower()]
        flat.append((url, old, new, why))
    out = [o for o in flat if o[1].lower() != o[2].lower()]

    # a target with no page or post on the new site was removed: go to the nearest page above it that does exist
    exists = {p.rstrip("/").lower() for p in wp_paths.index()} | {"/", blog_index.lower()}
    exists |= {f"{blog_index}/{p['slug']}".lower() for p in wp_paths.all_items("posts")}
    gone = {}

    def living(target):
        t = target.rstrip("/").lower() or "/"
        if t in exists or t.startswith("/wp-content/"):
            return target
        up = t.rsplit("/", 1)[0] or "/"
        while up not in exists and up != "/":
            up = up.rsplit("/", 1)[0] or "/"
        gone[target] = up
        return up

    out = [(u, old, living(new), why) for u, old, new, why in out]
    out = [o for o in out if o[1].lower() != o[2].lower()]
    known_new |= set(gone.values())
    for target, instead in sorted(gone.items()):
        print(f"  no page at {target} -> sending to {instead}")
    out.sort(key=lambda o: o[1].lower())
    os.makedirs(config.OUTPUT_DIR, exist_ok=True)
    with open(os.path.join(config.OUTPUT_DIR, "07_redirects.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["old_url", "old_path", "new_path", "reason"])
        w.writerows(out)
    with open(os.path.join(config.OUTPUT_DIR, "07_redirects.htaccess"), "w", encoding="utf-8", newline="\n") as f:
        f.write("# FTJ redirects - generated by 7c_redirects.py. Exact-path matches only.\n")
        f.write("<IfModule mod_alias.c>\n")
        for _, old, new, why in out:
            f.write(f"RedirectMatch 301 (?i)^{rx(old)}/?$ {new}\n")
        f.write("</IfModule>\n")

    by = {}
    for o in out:
        by[o[3].split(" ->")[0].split(",")[0]] = by.get(o[3].split(" ->")[0].split(",")[0], 0) + 1
    print(f"{len(out)} redirects -> output/07_redirects.htaccess / .csv   (blog index = {blog_index})")
    for k, v in sorted(by.items(), key=lambda x: -x[1]):
        print(f"  {v:4d}  {k}")
    home = [o for o in out if o[3].endswith("-> home")]
    print(f"  {len(home)} dismissed pages have no kept parent and go to the home page")
    bad = sorted({o[2] for o in out if o[2] not in known_new})
    for b in bad:
        print(f"  CHECK: target {b} is not a kept page or remap target")
    if skipped:
        print(f"  {len(skipped)} query-string URLs left out (no path to match): e.g. {skipped[0]}")
    chain = [o for o in out if o[2].lower() in {x[1].lower() for x in out}]
    print(f"  {len(chain)} redirects land on a path that is itself redirected" + (f": e.g. {chain[0][1]} -> {chain[0][2]}" if chain else ""))


if __name__ == "__main__":
    main()

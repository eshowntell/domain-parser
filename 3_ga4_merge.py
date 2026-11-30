#!/usr/bin/env python3
"""
3_ga4_merge.py  —  Merge GA4 / analytics traffic data into the page inventory.

Usage:
  python 3_ga4_merge.py
  python 3_ga4_merge.py --csv "C:/path/to/Landing_page_stats.csv"
  python 3_ga4_merge.py --lifetime ga4_all_time.csv --ninety ga4_90days.csv

CSV format (Landing_page_stats.csv):
  Column A  — page URL or path  (used for matching)
  Columns B+ — ALL remaining columns kept with their original header names

Output:  data/03_merged.json
"""

import argparse
import json
import os
import sys
from datetime import datetime as _dt
from urllib.parse import urlparse

import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
import config
from utils import setup_logging

log = setup_logging("3_ga4_merge")

IN_CONTENT  = os.path.join(config.DATA_DIR, "02_content.json")
OUT_FILE    = os.path.join(config.DATA_DIR, "03_merged.json")
DEFAULT_CSV = r"C:\Users\ErikS\Documents\coding_project\domain_parser\Landing_page_stats.csv"

# Map GA4 column names → our standard internal field names.
# 'sessions_lifetime' is the key one — drives the summary stats.
GA4_COLUMN_MAP = {
    "sessions":                              "sessions_lifetime",
    "views":                                 "pageviews_lifetime",
    "engaged sessions":                      "engaged_sessions",
    "active users":                          "active_users",
    "new users":                             "new_users",
    "average engagement time per session":   "avg_engagement_time",
    "key events":                            "key_events",
    "total revenue":                         "total_revenue",
    "session key event rate":                "session_key_event_rate",
    # add more mappings here if needed
}


def to_path(url_or_path: str) -> str:
    s = str(url_or_path).strip()
    if s.startswith("http"):
        s = urlparse(s).path
    s = s.rstrip("/")
    return s if s else "/"


def col_key(name: str) -> str:
    """Map a CSV column name to a storage key.
    Uses GA4_COLUMN_MAP for known columns, otherwise generates a clean snake_case key."""
    mapped = GA4_COLUMN_MAP.get(name.lower().strip())
    if mapped:
        return mapped
    return "stat_" + name.lower().strip().replace(" ", "_").replace("/", "_")[:50]


def _compact_date_str(raw: str) -> str:
    """Convert YYYYMMDD (or YYYY-MM-DD) to M/D/YY display format."""
    raw = raw.strip().replace("-", "")
    try:
        d = _dt.strptime(raw, "%Y%m%d")
        return f"{d.month}/{d.day}/{str(d.year)[2:]}"
    except Exception:
        return raw


def read_ga_dates(path: str) -> dict:
    """Pull the '# Start date: / # End date:' comment lines from a GA4 export header.
    Returns {"ga_start": "M/D/YY", "ga_end": "M/D/YY", "start_iso": "YYYY-MM-DD", "end_iso": "YYYY-MM-DD"}
    (keys omitted if not found)."""
    out = {}

    def iso(raw):
        raw = raw.strip().replace("-", "")
        try:
            return _dt.strptime(raw, "%Y%m%d").strftime("%Y-%m-%d")
        except Exception:
            return ""
    try:
        with open(path, encoding="utf-8-sig") as f:
            for line in f:
                s = line.strip()
                if not (s == "" or s.startswith("#")):
                    break
                low = s.lower()
                if "start date" in low:
                    out["ga_start"] = _compact_date_str(s.split(":")[-1])
                    out["start_iso"] = iso(s.split(":")[-1])
                elif "end date" in low:
                    out["ga_end"] = _compact_date_str(s.split(":")[-1])
                    out["end_iso"] = iso(s.split(":")[-1])
    except (OSError, UnicodeDecodeError):
        pass
    return out


def load_landing_csv(path: str):
    if not os.path.exists(path):
        log.error(f"CSV not found: {path}")
        log.error('Pass the correct path with:  python 3_ga4_merge.py --csv "path/to/file.csv"')
        return None

    header_row = 0
    ga_start = None
    ga_end   = None
    try:
        with open(path, encoding="utf-8-sig") as f:
            for i, line in enumerate(f):
                stripped = line.strip()
                if stripped == "" or stripped.startswith("#"):
                    header_row = i + 1
                    # Capture GA date range from comment lines
                    low = stripped.lower()
                    if "start date" in low:
                        raw = stripped.split(":")[-1].strip()
                        ga_start = _compact_date_str(raw)
                    elif "end date" in low:
                        raw = stripped.split(":")[-1].strip()
                        ga_end = _compact_date_str(raw)
                else:
                    break
    except UnicodeDecodeError:
        pass

    df = None
    for enc in ["utf-8-sig", "utf-8", "latin-1", "cp1252"]:
        try:
            df = pd.read_csv(path, skiprows=header_row, encoding=enc)
            if not df.empty:
                break
        except Exception:
            continue

    if df is None or df.empty:
        log.error(f"Could not parse {path}")
        return None

    log.info(f"  Loaded: {len(df)} rows")
    log.info(f"  Columns: {list(df.columns)}")

    url_col     = df.columns[0]
    metric_cols = list(df.columns[1:])          # ALL columns after A

    log.info(f"  URL column (A)  : '{url_col}'")
    log.info(f"  Metric columns  : {metric_cols}")
    log.info(f"  Column → key mapping:")
    for col in metric_cols:
        log.info(f"    '{col}'  →  '{col_key(col)}'")

    df = df[[url_col] + metric_cols].copy()
    df = df.dropna(subset=[url_col])
    df["_path"] = df[url_col].apply(to_path)

    # Coerce numeric columns
    for col in metric_cols:
        cleaned = df[col].astype(str).str.replace(",", "", regex=False).str.strip()
        numeric = pd.to_numeric(cleaned, errors="coerce")
        if numeric.notna().mean() > 0.8:
            df[col] = numeric.fillna(0)
        else:
            df[col] = df[col].astype(str).str.strip()

    df = df.drop_duplicates(subset=["_path"])
    log.info(f"  Unique paths: {len(df)}")
    log.info(f"\n  Sample data:\n{df[['_path'] + metric_cols[:4]].head(5).to_string(index=False)}\n")
    if ga_start or ga_end:
        log.info(f"  GA date range: {ga_start or '?'} → {ga_end or '?'}")
    return df, metric_cols, {"ga_start": ga_start, "ga_end": ga_end}


def detect_col(df_cols, candidates):
    cols_lower = {c.lower(): c for c in df_cols}
    for cand in candidates:
        for low, orig in cols_lower.items():
            if cand.lower() in low or low in cand.lower():
                return orig
    return None


def load_ga4_csv(path: str, label: str):
    if not os.path.exists(path):
        log.error(f"GA4 file not found: {path}")
        return None
    header_row = 0
    with open(path, encoding="utf-8-sig") as f:
        for i, line in enumerate(f):
            if line.startswith("#") or line.strip() == "":
                header_row = i + 1
            else:
                break
    try:
        df = pd.read_csv(path, skiprows=header_row, encoding="utf-8-sig")
    except Exception as e:
        log.error(f"Cannot parse {path}: {e}")
        return None
    log.info(f"  {label}: {len(df)} rows, columns: {list(df.columns)}")
    path_col = detect_col(list(df.columns), [
        "Page path", "page_path", "Page path and screen class", "Page path + query string"])
    if not path_col:
        log.error("Cannot find page-path column. Set GA4_PATH_COLUMN in config.py.")
        return None
    sessions_col = detect_col(list(df.columns), ["Sessions", "sessions"])
    views_col    = detect_col(list(df.columns), ["Views", "Pageviews", "pageviews", "Page views"])
    rename = {path_col: "ga4_path"}
    if sessions_col: rename[sessions_col] = "sessions"
    if views_col:    rename[views_col]    = "pageviews"
    df = df.rename(columns=rename)
    keep = ["ga4_path"] + [c for c in ("sessions", "pageviews") if c in df.columns]
    df = df[keep].copy()
    for col in ("sessions", "pageviews"):
        if col in df.columns:
            df[col] = pd.to_numeric(
                df[col].astype(str).str.replace(",","",regex=False),
                errors="coerce").fillna(0).astype(int)
    df["ga4_path"] = df["ga4_path"].astype(str).apply(to_path)
    agg = {c: "sum" for c in ("sessions","pageviews") if c in df.columns}
    if agg:
        df = df.groupby("ga4_path", as_index=False).agg(agg)
    return df


# ══ Full-metric lifetime merge (added 2026-11-25) ══════════════════════════════════════
# The older --lifetime path (load_ga4_csv + merge_ga4 above) keeps only Views and Sessions. This one also
# keeps active users, average engagement time, event count and key events, combines path variants
# correctly, and credits views recorded under OLD URLs to the page they now redirect to.
# Use --legacy-lifetime to run the older path instead.

GA4_REDIRECT_CACHE = os.path.join(config.DATA_DIR, "03_redirect_cache.json")
_SKIP_EXT = (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".css", ".js", ".xml", ".zip",
             ".doc", ".docx", ".xls", ".xlsx", ".mp4", ".txt", ".ico")


def _norm_key(path: str) -> str:
    """Comparable path: no scheme/host, no trailing slash, lower case."""
    return (to_path(path) or "/").lower()


def load_ga4_full(path: str) -> dict:
    """Read a GA4 'Pages and screens: Page path and screen class' export.
    Returns {normalized path: metrics}. Variants of one path (trailing slash, case) are combined:
    counts are summed and engagement time is weighted by active users."""
    header_row = 0
    with open(path, encoding="utf-8-sig") as f:
        for i, line in enumerate(f):
            if line.startswith("#") or line.strip() == "":
                header_row = i + 1
            else:
                break
    df = pd.read_csv(path, skiprows=header_row, encoding="utf-8-sig")
    cols = list(df.columns)
    c_path = detect_col(cols, ["Page path and screen class", "Page path", "Page path + query string"])
    if not c_path:
        raise SystemExit(f"{path}: no 'Page path' column. A 'Page title' export cannot be matched to URLs.")
    c = {
        "views":    detect_col(cols, ["Views"]),
        "sessions": detect_col(cols, ["Sessions"]),
        "users":    detect_col(cols, ["Active users"]),
        "time":     detect_col(cols, ["Average engagement time per active user", "Average engagement time per session"]),
        "events":   detect_col(cols, ["Event count"]),
        "keys":     detect_col(cols, ["Key events"]),
    }
    num = lambda v: float(str(v).replace(",", "") or 0) if str(v).strip() not in ("", "nan") else 0.0
    acc: dict = {}
    for _, row in df.iterrows():
        raw = str(row[c_path]).strip()
        if not raw.startswith("/"):
            continue                              # "(not set)" etc.
        k = _norm_key(raw)
        a = acc.setdefault(k, {"views": 0, "sessions": 0, "users": 0, "events": 0, "keys": 0, "time_x_users": 0.0, "variants": []})
        users = num(row[c["users"]]) if c["users"] else 0.0
        a["views"] += int(num(row[c["views"]])) if c["views"] else 0
        a["sessions"] += int(num(row[c["sessions"]])) if c["sessions"] else 0
        a["users"] += int(users)
        a["events"] += int(num(row[c["events"]])) if c["events"] else 0
        a["keys"] += int(num(row[c["keys"]])) if c["keys"] else 0
        a["time_x_users"] += (num(row[c["time"]]) * users) if c["time"] else 0.0
        a["variants"].append(raw)
    log.info(f"  lifetime export: {len(df)} rows -> {len(acc)} distinct paths; columns used: "
             f"{ {k: v for k, v in c.items() if v} }")
    return acc


def _follow_redirects(session, base: str, path: str, by_path: dict, hosts: set):
    """Follow the source site's redirects from `path` (up to 5 hops) until a crawled page is reached."""
    from urllib.parse import urljoin
    cur = path
    for _ in range(5):
        r = session.get(base + cur, allow_redirects=False, timeout=12, stream=True)
        code, loc = r.status_code, r.headers.get("location", "")
        r.close()
        if code not in (301, 302, 303, 307, 308) or not loc:
            return None
        full = urljoin(base + cur, loc)
        u = urlparse(full)
        if u.netloc.lower() not in hosts:
            return None                           # redirects off-site (e.g. a social page)
        tk = _norm_key(u.path)
        if tk in by_path:
            return tk
        if tk == _norm_key(cur):
            return None
        cur = u.path
    return None


def resolve_old_urls(candidates: dict, by_path: dict, refresh: bool = False) -> dict:
    """candidates = {normalized GA4 path: views}. Returns {path: target path or None}, cached on disk."""
    import requests
    from concurrent.futures import ThreadPoolExecutor
    from utils import _HEADERS
    cache = {}
    if os.path.exists(GA4_REDIRECT_CACHE) and not refresh:
        try:
            with open(GA4_REDIRECT_CACHE, encoding="utf-8") as f:
                cache = json.load(f)
        except Exception:
            cache = {}
    base = config.SITE_URL.rstrip("/")
    hosts = {urlparse(base).netloc.lower(), "franketobeyjones.com", "www.franketobeyjones.com"}
    todo = [k for k in candidates if k not in cache]
    if todo:
        log.info(f"  following the source site's redirects for {len(todo)} GA4 paths not on the site "
                 f"({len(candidates) - len(todo)} already cached) …")
        sess = requests.Session()
        sess.headers.update(_HEADERS)

        def work(k):
            try:
                return k, _follow_redirects(sess, base, k, by_path, hosts)
            except Exception:
                return k, None
        with ThreadPoolExecutor(max_workers=getattr(config, "GA4_OLD_URL_WORKERS", 8)) as ex:
            for k, t in ex.map(work, todo):
                cache[k] = t
        with open(GA4_REDIRECT_CACHE, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=1, ensure_ascii=False)
    return {k: cache.get(k) for k in candidates}


def merge_lifetime_full(pages: list, path: str, old_urls: bool = True, refresh: bool = False) -> None:
    acc = load_ga4_full(path)
    by_path: dict = {}
    for i, p in enumerate(pages):
        if "?" in p.get("url", ""):
            continue
        by_path.setdefault(_norm_key(p.get("url", "")), []).append(i)

    total_views = sum(a["views"] for a in acc.values())
    direct_views = sum(a["views"] for k, a in acc.items() if k in by_path)

    # old-URL credit
    credit: dict = {}          # target path -> {"views","sessions","users","time_x_users","sources"}
    unresolved_views = 0
    if old_urls:
        min_v = getattr(config, "GA4_OLD_URL_MIN_VIEWS", 10)
        cands = {k: a["views"] for k, a in acc.items()
                 if k not in by_path and a["views"] >= min_v and "?" not in k and "&" not in k
                 and not k.lower().endswith(_SKIP_EXT) and not k.startswith(("/wp-", "//")) and len(k) < 200}
        resolved = resolve_old_urls(cands, by_path, refresh=refresh) if cands else {}
        for k, tgt in resolved.items():
            a = acc[k]
            if not tgt:
                unresolved_views += a["views"]
                continue
            cr = credit.setdefault(tgt, {"views": 0, "sessions": 0, "users": 0, "time_x_users": 0.0, "sources": []})
            cr["views"] += a["views"]; cr["sessions"] += a["sessions"]; cr["users"] += a["users"]
            cr["time_x_users"] += a["time_x_users"]; cr["sources"].append({"path": k, "views": a["views"]})

    for k, idxs in by_path.items():
        a = acc.get(k)
        cr = credit.get(k)
        if not a and not cr:
            continue
        a = a or {"views": 0, "sessions": 0, "users": 0, "events": 0, "keys": 0, "time_x_users": 0.0}
        v_old = cr["views"] if cr else 0
        s_old = cr["sessions"] if cr else 0
        users = a["users"] + (cr["users"] if cr else 0)
        tx = a["time_x_users"] + (cr["time_x_users"] if cr else 0.0)
        src = sorted(cr["sources"], key=lambda x: -x["views"])[:6] if cr else []
        for i in idxs:
            p = pages[i]
            p["pageviews_direct"] = a["views"]
            p["sessions_direct"] = a["sessions"]
            p["pageviews_old_urls"] = v_old
            p["sessions_old_urls"] = s_old
            p["old_url_sources"] = src
            p["pageviews_lifetime"] = a["views"] + v_old
            p["sessions_lifetime"] = a["sessions"] + s_old
            p["active_users"] = users
            p["avg_engagement_time"] = round(tx / users, 1) if users else 0
            p["event_count"] = a["events"]
            p["key_events"] = a["keys"]

    credited_views = sum(c_["views"] for c_ in credit.values())
    log.info(f"  GA4 views in the export: {total_views:,}")
    log.info(f"    on a path that exists on the site: {direct_views:,} ({direct_views / max(total_views, 1):.0%})")
    log.info(f"    credited from OLD URLs via the site's redirects: {credited_views:,} onto {len(credit)} pages")
    log.info(f"    old paths with no current page (404 / off-site): {unresolved_views:,} views")
    log.info(f"    not looked at (below {getattr(config, 'GA4_OLD_URL_MIN_VIEWS', 10)} views, query strings, files): "
             f"{total_views - direct_views - credited_views - unresolved_views:,} views")
    for t, cr_ in sorted(credit.items(), key=lambda x: -x[1]["views"])[:5]:
        log.info(f"      +{cr_['views']:>6,} views -> {t[:60]}  (from {', '.join(s_['path'][:30] for s_ in cr_['sources'][:2])})")


def merge_recent_window(pages: list, path: str, old_urls: bool = True, refresh: bool = False, key: str = "recent") -> None:
    """Merge a SHORT-window export of the same GA4 report (e.g. the last two months) so each page has
    pageviews_<key> / sessions_<key> / avg_engagement_time_<key> (key = recent or year). Old-URL views are credited the same
    way as in the lifetime merge (same redirect cache)."""
    acc = load_ga4_full(path)
    by_path: dict = {}
    for i, p in enumerate(pages):
        if "?" in p.get("url", ""):
            continue
        by_path.setdefault(_norm_key(p.get("url", "")), []).append(i)

    credit: dict = {}
    if old_urls:
        min_v = getattr(config, "GA4_RECENT_OLD_URL_MIN_VIEWS", 3)
        cands = {k: a["views"] for k, a in acc.items()
                 if k not in by_path and a["views"] >= min_v and "?" not in k and "&" not in k
                 and not k.lower().endswith(_SKIP_EXT) and not k.startswith(("/wp-", "//")) and len(k) < 200}
        resolved = resolve_old_urls(cands, by_path, refresh=refresh) if cands else {}
        for k, tgt in resolved.items():
            if not tgt:
                continue
            a = acc[k]
            cr = credit.setdefault(tgt, {"views": 0, "sessions": 0, "users": 0, "time_x_users": 0.0})
            cr["views"] += a["views"]; cr["sessions"] += a["sessions"]; cr["users"] += a["users"]
            cr["time_x_users"] += a["time_x_users"]

    for p in pages:
        p[f"pageviews_{key}"] = 0
        p[f"sessions_{key}"] = 0
        p[f"avg_engagement_time_{key}"] = 0
        p[f"pageviews_{key}_old_urls"] = 0
    for k, idxs in by_path.items():
        a = acc.get(k) or {"views": 0, "sessions": 0, "users": 0, "time_x_users": 0.0}
        cr = credit.get(k) or {"views": 0, "sessions": 0, "users": 0, "time_x_users": 0.0}
        users = a["users"] + cr["users"]
        tx = a["time_x_users"] + cr["time_x_users"]
        for i in idxs:
            pg = pages[i]
            pg[f"pageviews_{key}"] = a["views"] + cr["views"]
            pg[f"sessions_{key}"] = a["sessions"] + cr["sessions"]
            pg[f"pageviews_{key}_old_urls"] = cr["views"]
            pg[f"avg_engagement_time_{key}"] = round(tx / users, 1) if users else 0
    tot = sum(a["views"] for a in acc.values())
    direct = sum(a["views"] for k, a in acc.items() if k in by_path)
    cred = sum(c_["views"] for c_ in credit.values())
    log.info(f"  {key} window: {tot:,} views in the export; {direct:,} on current paths; {cred:,} credited from old URLs "
             f"onto {len(credit)} pages; pages with any views in it: {sum(1 for p in pages if p['pageviews_' + key] > 0)}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv",      metavar="FILE", default=DEFAULT_CSV)
    parser.add_argument("--lifetime", metavar="FILE")
    parser.add_argument("--ninety",   metavar="FILE")
    parser.add_argument("--skip-csv", action="store_true")
    parser.add_argument("--recent", metavar="FILE",
                        help="Same GA4 report for a recent window (default: GA4_RECENT_CSV in .env) - used for 'Traffic now'")
    parser.add_argument("--year", metavar="FILE",
                        help="Same GA4 report for ~12 months (default: GA4_YEAR_CSV in .env) - tells 'stopped for good' from 'quiet lately'")
    parser.add_argument("--legacy-lifetime", action="store_true",
                        help="Use the older lifetime merge (Views + Sessions only, no old-URL credit)")
    parser.add_argument("--no-old-urls", action="store_true",
                        help="Do not credit views from old URLs (skips the redirect lookups)")
    parser.add_argument("--refresh-redirects", action="store_true",
                        help="Ignore the cached redirect lookups (data/03_redirect_cache.json) and ask the site again")
    args = parser.parse_args()

    # No flags given: use the GA4 export named in .env (GA4_LIFETIME_CSV) if there is one
    if not (args.lifetime or args.ninety or args.skip_csv) and getattr(config, "GA4_LIFETIME_CSV", ""):
        args.lifetime = config.GA4_LIFETIME_CSV
        print(f"No GA4 file given - using GA4_LIFETIME_CSV from .env: {args.lifetime}")

    if args.lifetime and not args.recent and getattr(config, "GA4_RECENT_CSV", "") and os.path.exists(config.GA4_RECENT_CSV):
        args.recent = config.GA4_RECENT_CSV
        print(f"Using GA4_RECENT_CSV from .env for the recent window: {args.recent}")

    if args.lifetime and not args.year and getattr(config, "GA4_YEAR_CSV", "") and os.path.exists(config.GA4_YEAR_CSV):
        args.year = config.GA4_YEAR_CSV
        print(f"Using GA4_YEAR_CSV from .env for the 12-month window: {args.year}")

    log.info("=" * 65)
    log.info("STEP 3 — Merge analytics traffic data")
    log.info("=" * 65)

    if not os.path.exists(IN_CONTENT):
        log.error(f"{IN_CONTENT} not found. Run 2_extract.py first.")
        sys.exit(1)

    with open(IN_CONTENT, encoding="utf-8") as f:
        pages = json.load(f)
    log.info(f"Loaded {len(pages)} pages")

    path_index: dict = {}
    for i, page in enumerate(pages):
        if "?" in page.get("url", ""):      # e.g. /?post_type=bold-timeline&p=123: its path is "/" - it must not
            continue                         # inherit the homepage's traffic
        p = to_path(page.get("url", ""))
        path_index.setdefault(p, []).append(i)

    for page in pages:
        page.setdefault("sessions_lifetime", 0)
        page.setdefault("pageviews_lifetime", 0)
        page.setdefault("sessions_90d", 0)
        page.setdefault("pageviews_90d", 0)

    # ── Landing page CSV ──────────────────────────────────────────────────────
    if not args.skip_csv and not (args.lifetime or args.ninety):
        log.info(f"\nLoading: {args.csv}")
        result = load_landing_csv(args.csv)
        if result is not None:
            df, metric_cols, ga_dates = result
            # Save date range for use by 5_report.py
            meta_path = os.path.join(config.DATA_DIR, "03_ga_meta.json")
            with open(meta_path, "w", encoding="utf-8") as _f:
                json.dump(ga_dates, _f)
            log.info(f"  Saved GA meta → {meta_path}")
            matched, unmatched = 0, []
            for _, row in df.iterrows():
                path = row["_path"]
                idxs = (path_index.get(path) or
                        path_index.get(path + "/") or
                        path_index.get(path.rstrip("/")))
                if not idxs:
                    unmatched.append(path)
                    continue
                for i in idxs:
                    for col in metric_cols:
                        pages[i][col_key(col)] = row[col]
                matched += 1
            log.info(f"  Matched {matched} / {len(df)} rows to pages")
            if unmatched:
                log.info(f"  Unmatched paths (first 10): {unmatched[:10]}")
                log.info(f"  ({len(unmatched)} total unmatched — likely posts/news pages not in WP inventory)")

    # ── GA4 export CSVs ───────────────────────────────────────────────────────
    def merge_ga4(df_ga4, suffix):
        matched, unmatched = 0, []
        for _, row in df_ga4.iterrows():
            path = row["ga4_path"]
            idxs = (path_index.get(path) or
                    path_index.get(path + "/") or
                    path_index.get(path.rstrip("/")))
            if not idxs:
                unmatched.append(path)
                continue
            for i in idxs:
                if "sessions"  in row: pages[i][f"sessions_{suffix}"]  = int(row["sessions"])
                if "pageviews" in row: pages[i][f"pageviews_{suffix}"] = int(row["pageviews"])
            matched += 1
        log.info(f"  Matched {matched} / {len(df_ga4)} rows")
        if unmatched:
            log.info(f"  Unmatched (first 10): {unmatched[:10]}")

    if args.lifetime and not args.legacy_lifetime:
        merge_lifetime_full(pages, args.lifetime, old_urls=not args.no_old_urls, refresh=args.refresh_redirects)
        ga_dates = read_ga_dates(args.lifetime)
        if ga_dates:
            with open(os.path.join(config.DATA_DIR, "03_ga_meta.json"), "w", encoding="utf-8") as _f:
                json.dump(ga_dates, _f)
            log.info(f"  GA date range {ga_dates.get('ga_start')} – {ga_dates.get('ga_end')} saved")

    if args.recent:
        merge_recent_window(pages, args.recent, old_urls=not args.no_old_urls, refresh=args.refresh_redirects)
        rd = read_ga_dates(args.recent)
        meta_path = os.path.join(config.DATA_DIR, "03_ga_meta.json")
        try:
            with open(meta_path, encoding="utf-8") as _f:
                meta = json.load(_f)
        except Exception:
            meta = {}
        meta.update({"recent_start": rd.get("ga_start", ""), "recent_end": rd.get("ga_end", ""),
                     "recent_start_iso": rd.get("start_iso", ""), "recent_end_iso": rd.get("end_iso", "")})
        try:
            meta["recent_days"] = (_dt.fromisoformat(rd["end_iso"]) - _dt.fromisoformat(rd["start_iso"])).days + 1
            if meta.get("start_iso") and meta.get("end_iso"):
                meta["lifetime_days"] = (_dt.fromisoformat(meta["end_iso"]) - _dt.fromisoformat(meta["start_iso"])).days + 1
        except Exception:
            pass
        with open(meta_path, "w", encoding="utf-8") as _f:
            json.dump(meta, _f)
        log.info(f"  recent window {meta.get('recent_start')} – {meta.get('recent_end')} "
                 f"({meta.get('recent_days')} days) saved; lifetime window {meta.get('lifetime_days')} days")

    if args.year:
        merge_recent_window(pages, args.year, old_urls=not args.no_old_urls, refresh=args.refresh_redirects, key="year")
        yd = read_ga_dates(args.year)
        meta_path = os.path.join(config.DATA_DIR, "03_ga_meta.json")
        try:
            with open(meta_path, encoding="utf-8") as _f:
                meta = json.load(_f)
        except Exception:
            meta = {}
        meta.update({"year_start": yd.get("ga_start", ""), "year_end": yd.get("ga_end", ""),
                     "year_start_iso": yd.get("start_iso", ""), "year_end_iso": yd.get("end_iso", "")})
        try:
            meta["year_days"] = (_dt.fromisoformat(yd["end_iso"]) - _dt.fromisoformat(yd["start_iso"])).days + 1
        except Exception:
            pass
        with open(meta_path, "w", encoding="utf-8") as _f:
            json.dump(meta, _f)
        log.info(f"  12-month window {meta.get('year_start')} – {meta.get('year_end')} ({meta.get('year_days')} days) saved")

    if args.lifetime and args.legacy_lifetime:
        df_lt = load_ga4_csv(args.lifetime, "lifetime")
        if df_lt is not None:
            merge_ga4(df_lt, "lifetime")
            # Save the export's date range so 5_report.py can label its columns
            # (the single-CSV mode above does this too; this mode did not).
            ga_dates = read_ga_dates(args.lifetime)
            if ga_dates:
                meta_path = os.path.join(config.DATA_DIR, "03_ga_meta.json")
                with open(meta_path, "w", encoding="utf-8") as _f:
                    json.dump(ga_dates, _f)
                log.info(f"  GA date range {ga_dates.get('ga_start')} – {ga_dates.get('ga_end')} "
                         f"saved → {meta_path}")

    if args.ninety:
        df_90 = load_ga4_csv(args.ninety, "90d")
        if df_90 is not None:
            merge_ga4(df_90, "90d")

    # Summary — dynamically report every metric column that was merged
    log.info(f"\n{'─'*65}")
    # Collect all stat_ and known mapped keys that appear across pages
    all_keys = set()
    for p in pages:
        for k in p:
            if k.startswith("stat_") or k in (
                "sessions_lifetime","active_users","new_users",
                "avg_engagement_time","key_events","total_revenue",
                "session_key_event_rate","sessions_90d","pageviews_lifetime","pageviews_90d",
                "pageviews_old_urls","pageviews_direct"
            ):
                all_keys.add(k)
    for key in sorted(all_keys):
        vals = [p[key] for p in pages if key in p and isinstance(p[key], (int, float)) and p[key] > 0]
        if not vals:
            continue
        label = key.replace("_", " ").replace("stat ", "").title()
        total = sum(vals)
        mean  = total / len(vals)
        # Show total for counts, mean for rates/times
        if "rate" in key or "time" in key or "avg" in key:
            log.info(f"  {label:<40}: {mean:.2f}  (avg across {len(vals)} pages)")
        else:
            log.info(f"  {label:<40}: {int(total):,}  (across {len(vals)} pages)")
    pages_matched = sum(1 for p in pages if any(k in p for k in all_keys))
    log.info(f"  {'Pages with any matched data':<40}: {pages_matched} / {len(pages)}")
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(pages, f, indent=2, ensure_ascii=False)
    log.info(f"\nSaved → {OUT_FILE}")
    log.info("Step 3 complete. Run:  python 4_similarity.py")


if __name__ == "__main__":
    main()

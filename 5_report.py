#!/usr/bin/env python3
"""
5_report.py  —  Build the final audit deliverables.

Outputs:
  output/ftj_site_audit.xlsx   — 5-tab Excel workbook
  output/ftj_site_audit.html   — Standalone searchable HTML dashboard

Excel tabs:
  1. URL Inventory   — every page with key metadata + traffic
  2. Page Content    — full extracted text per page
  3. Similar Pages   — duplicate/near-duplicate content clusters
  4. Navigation      — master menu items and links
  5. Summary         — counts, quick stats

HTML Dashboard:
  — Single file (no external dependencies needed if offline)
  — Searchable, sortable table
  — Tab navigation between the four views
"""

import csv
import json
import os
import re
import sys
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import (
    Font, PatternFill, Alignment, Border, Side
)
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.formatting.rule import ColorScaleRule

sys.path.insert(0, os.path.dirname(__file__))
import config
from utils import setup_logging

log = setup_logging("5_report")

# ── Date-age colour helper ─────────────────────────────────────
from datetime import date as _date

def date_age_months(date_str: str) -> int | None:
    if not date_str:
        return None
    try:
        d = _date.fromisoformat(date_str[:10])
        today = _date.today()
        return (today.year - d.year) * 12 + (today.month - d.month)
    except Exception:
        return None

# Excel fills — semi-opaque achieved by mixing with white
DATE_FILLS = [
    (3,  PatternFill("solid", fgColor="BDD7EE")),   # ≤3 mo  — blue
    (6,  PatternFill("solid", fgColor="C6EFCE")),   # ≤6 mo  — green
    (12, PatternFill("solid", fgColor="FFEB9C")),   # ≤12 mo — yellow
    (18, PatternFill("solid", fgColor="FCE4D6")),   # ≤18 mo — orange
    (24, PatternFill("solid", fgColor="FFC7CE")),   # ≤24 mo — red
    (9999, PatternFill("solid", fgColor="808080")), # 24+    — dark grey
]

def date_fill(date_str: str):
    months = date_age_months(date_str)
    if months is None:
        return None
    for threshold, fill in DATE_FILLS:
        if months <= threshold:
            return fill
    return DATE_FILLS[-1][1]


def _avg_sess_per_day(sessions_lifetime: int, date_created: str):
    """
    Returns avg sessions/day since the page was created.
    Values < 1 return the string '<1'; missing data returns 0.
    Used for both the Excel cell value and the HTML JSON field.
    """
    if not date_created or not sessions_lifetime:
        return 0
    try:
        created = _date.fromisoformat(date_created[:10])
        days = (_date.today() - created).days
        if days <= 0:
            return sessions_lifetime
        avg = sessions_lifetime / days
        return "<1" if avg < 1 else int(round(avg))
    except Exception:
        return 0


# ── Blog grading: traffic vs. time-on-site ─────────────────────
BLOG_MIN_AGE_DAYS = 90    # floor for the views/day denominator (stops brand-new posts spiking)
BLOG_TOO_NEW_DAYS = 180   # younger than this → "too new to judge"

def _blog_views(page: dict) -> int:
    """Lifetime views: GA4 pageviews if present, else 'Views' landing-page column, else sessions."""
    for key in ("pageviews_lifetime", "stat_views", "sessions_lifetime"):
        try:
            v = int(float(page.get(key, 0) or 0))
        except (TypeError, ValueError):
            v = 0
        if v:
            return v
    return 0


def annotate_blog_scores(pages: list[dict]) -> None:
    """
    Adds blog_* fields in place to published posts (pages are left untouched):
      blog_views_pct  views ÷ most-viewed post ×100        (top post = 100)
      blog_age_pct    days published ÷ oldest post ×100    (oldest = 100)
      blog_vpd        views per day since publish (age floored at BLOG_MIN_AGE_DAYS)
      blog_score      percentile rank of blog_vpd among all posts (0–100)
      blog_grade      A–F from blog_score
      blog_diag       plain-English read: content problem vs. just needs time

    Why views/day instead of  views% × (100 − age%):  that product gives the
    oldest post 0 no matter how well it performs. Views/day rewards a post for
    doing more with less time, which is the same intent without punishing
    evergreen winners.
    """
    today = _date.today()
    blogs = []
    for p in pages:
        if p.get("type") != "post" or p.get("status") != "publish" or is_artifact(p):
            continue
        try:
            age = (today - _date.fromisoformat((p.get("date_created") or "")[:10])).days
        except ValueError:
            continue
        blogs.append((p, _blog_views(p), max(age, 0)))
    if not blogs:
        return

    max_views = max(v for _, v, _ in blogs) or 1
    max_age   = max(a for _, _, a in blogs) or 1
    vpds = sorted(v / max(a, BLOG_MIN_AGE_DAYS) for _, v, a in blogs)
    n = len(vpds)

    for p, views, age in blogs:
        vpd = views / max(age, BLOG_MIN_AGE_DAYS)
        below = sum(1 for x in vpds if x < vpd)
        ties  = sum(1 for x in vpds if x == vpd)
        score = round((below + ties / 2) / n * 100)
        grade = "A" if score >= 80 else "B" if score >= 60 else "C" if score >= 40 else "D" if score >= 20 else "F"
        if age < BLOG_TOO_NEW_DAYS:
            diag = "Too new to judge"
        elif score >= 60:
            diag = "Strong"
        elif score >= 40:
            diag = "Average"
        elif age >= 365:
            diag = "Weak — content issue"
        else:
            diag = "Weak — watch"
        p["blog_views_pct"] = round(views / max_views * 100)
        p["blog_age_pct"]   = round(age / max_age * 100)
        p["blog_vpd"]       = round(vpd, 2)
        p["blog_score"]     = score
        p["blog_grade"]     = grade
        p["blog_diag"]      = diag


def annotate_pricing(pages: list[dict]) -> None:
    """
    Joins data/02_price_scan.json (2b_price_scan.py) onto pages by URL. Adds:
      price_n        number of price mentions ($ amounts + looser signals)
      price_living   True if any mention is tagged rent / community_fee / care_level
      price_tags     comma-separated primary tags found on the page
      price_matches  every mention (kind, tag, text, context, offsets) for the Price Mentions tab / drawer
    Silently does nothing if the scan has not been run.
    """
    scan = load_json(PRICE_SCAN, fallback=None)
    if not scan:
        log.warning("  No price scan found - run 2b_price_scan.py to add pricing columns.")
        return
    by_url = {r.get("url", "").rstrip("/"): r for r in scan.get("pages", [])}
    hit = 0
    for p in pages:
        r = by_url.get(p.get("url", "").rstrip("/"))
        if not r:
            continue
        p["price_n"]       = r.get("strict_count", 0) + r.get("loose_count", 0)
        p["price_living"]  = bool(r.get("has_living_cost"))
        p["price_tags"]    = ", ".join(r.get("tags", []))
        p["price_matches"] = r.get("matches", [])
        hit += 1 if p["price_n"] else 0
    log.info(f"Pages with price mentions: {hit}")


def annotate_phones(pages: list[dict]) -> None:
    """
    Joins data/02_phone_scan.json (2d_phone_scan.py) onto pages by URL. Adds:
      phone_n        number of phone-number mentions in the page body (header/footer already stripped)
      phone_matches  every mention (raw, normalized, kind, +-10-word context) for the Phone Numbers tab
    Silently does nothing if the scan has not been run.
    """
    scan = load_json(PHONE_SCAN, fallback=None)
    if not scan:
        log.warning("  No phone scan found - run 2d_phone_scan.py to add the Phone Numbers tab.")
        return
    _PHONE_NUMBERS[:] = scan.get("numbers", [])
    by_url = {r.get("url", "").rstrip("/"): r for r in scan.get("pages", [])}
    hit = 0
    for p in pages:
        r = by_url.get(p.get("url", "").rstrip("/"))
        if not r:
            continue
        p["phone_n"] = r.get("phone_count", 0)
        p["phone_matches"] = r.get("matches", [])
        p["phone_unknown_numbers"] = r.get("unknown_numbers", [])
        p["phone_unknown_n"] = sum(1 for m in p["phone_matches"] if m.get("known_status") == "UNKNOWN")
        hit += 1 if p["phone_n"] else 0
    # page views per number come from the merged traffic, so the call list is ordered by what people actually see
    vmap = {q.get("url", "").rstrip("/"): int(float(q.get("pageviews_lifetime", 0) or 0)) for q in pages}
    for n in _PHONE_NUMBERS:
        n["urls"] = sorted(n.get("urls", []), key=lambda u: (-vmap.get(u.rstrip("/"), 0), u))
        n["total_views"] = sum(vmap.get(u.rstrip("/"), 0) for u in n["urls"])
    log.info(f"Pages with phone numbers: {hit}")


_GRADE_RANK = {"green": 1, "orange": 2, "red": 3}


def _url_path(u: str) -> str:
    from urllib.parse import urlparse
    return urlparse((u or "").strip()).path.rstrip("/").lower() or "/"


def annotate_errors(pages: list[dict]) -> None:
    """
    Joins the pages-with-known-errors list (config.PAGES_ERRORS_CSV: page, grade, "x" = not to
    transfer / needs redirect) onto pages by URL PATH. A page can appear on several rows with
    different grades (read as one row per claim), so the page's grade is the WORST one. Adds:
      err_grade        worst grade: red > orange > green
      err_rows         how many rows listed the page
      err_not_transfer True if ANY row for the page has an x
    Only rows on franketobeyjones.com / www.franketobeyjones.com are matched (other hosts - third-party
    listings, www2 - are not pages of this site).
    """
    path = getattr(config, "PAGES_ERRORS_CSV", "")
    if not path or not os.path.exists(path):
        log.info("  No PAGES_ERRORS_CSV set/found - error-grade columns skipped.")
        return
    from urllib.parse import urlparse
    by_path: dict[str, dict] = {}
    other = 0
    for enc in ("utf-8-sig", "cp1252"):
        try:
            with open(path, encoding=enc, newline="") as f:
                rows = list(csv.reader(f))[1:]
            break
        except UnicodeDecodeError:
            continue
    for r in rows:
        if not r or not r[0].strip():
            continue
        host = urlparse(r[0].strip()).netloc.lower()
        if host not in ("franketobeyjones.com", "www.franketobeyjones.com"):
            other += 1
            continue
        g = (r[1] if len(r) > 1 else "").strip().lower()
        x = bool(len(r) > 2 and r[2].strip())
        e = by_path.setdefault(_url_path(r[0]), {"grade": "", "rows": 0, "x": False})
        e["rows"] += 1
        e["x"] = e["x"] or x
        if _GRADE_RANK.get(g, 0) > _GRADE_RANK.get(e["grade"], 0):
            e["grade"] = g
    matched = 0
    for p in pages:
        if "?" in p.get("url", ""):          # query-string URLs (e.g. bold-timeline) share path "/"
            continue
        e = by_path.get(_url_path(p.get("url", "")))
        if e:
            p["err_grade"], p["err_rows"], p["err_not_transfer"] = e["grade"], e["rows"], e["x"]
            matched += 1
    unmatched = [k for k in by_path if k not in {_url_path(p.get("url", "")) for p in pages}]
    log.info(f"Errors list: {len(by_path)} own-site pages listed, {matched} matched to the crawl; "
             f"{sum(1 for p in pages if p.get('err_not_transfer'))} marked not-to-transfer; "
             f"{other} rows on other hosts ignored; {len(unmatched)} own-site paths not in the crawl")


def annotate_ai_errors(pages: list[dict]) -> None:
    """
    Joins data/02_ai_errors.json (2e_ai_errors.py - the AI answer-accuracy report) onto pages by PATH.
    Own-site pages only (third-party listings and www2 are ignored). Adds:
      ai_cited        how many AI answers cited the page
      ai_wrong        wrong statements traced to the page
      ai_error_rate   % of the page's statements that were wrong
      ai_facts_wrong  key facts for which THIS page shows a wrong value (the corrections key)
    """
    data = load_json(AI_ERRORS, fallback=None)
    if not data:
        log.info("  No AI errors data (run 2e_ai_errors.py) - AI columns skipped.")
        return
    _AI_FACTS[:] = data.get("facts", [])
    by_path = {q["path"]: q for q in data.get("pages", []) if q.get("own_site")}
    facts_by_path: dict[str, list] = {}
    for f in _AI_FACTS:
        for u in f.get("own_pages_wrong", []):
            facts_by_path.setdefault(_url_path(u), []).append(f["fact"])
    matched = 0
    for p in pages:
        if "?" in p.get("url", ""):
            continue
        k = _url_path(p.get("url", ""))
        q = by_path.get(k)
        if q:
            p["ai_cited"], p["ai_wrong"], p["ai_error_rate"] = q["cited_by_answers"], q["wrong"], q["error_rate_pct"]
            matched += 1
        if k in facts_by_path:
            p["ai_facts_wrong"] = facts_by_path[k]
    log.info(f"AI accuracy report: {len(by_path)} own-site pages listed, {matched} matched to the crawl; "
             f"{sum(1 for p in pages if p.get('ai_wrong', 0) > 0)} pages have wrong statements traced to them")


def annotate_traffic_trend(pages: list[dict]) -> None:
    """
    Is the traffic still coming? Compares each page's views in the RECENT window (GA4_RECENT_CSV, e.g. the
    last two months) with its own historic daily rate (lifetime views over the days it has existed, capped
    at the lifetime export's length). Adds:
      views_recent, sessions_recent, recent_days
      rate_now / rate_hist     views per day now vs. historically
      trend_pct                rate_now as % of rate_hist
      traffic_now              No traffic / New / Stopped / Quiet / Fading / Declining / Active / Trickle
    With a 12-month export (GA4_YEAR_CSV) Stopped means almost nothing for a whole year; "Quiet" means nothing
    lately but views earlier in the year (seasonal, or ended recently) - not a redirect candidate.
    Thresholds: TREND_* in config.py. Does nothing if no recent export was merged.
    """
    meta = load_json(GA_META_FILE, fallback={}) or {}
    rdays, ldays = meta.get("recent_days"), meta.get("lifetime_days")
    ydays = meta.get("year_days")
    has_year = bool(ydays) and any("pageviews_year" in p for p in pages)
    if not rdays or not ldays or not any("pageviews_recent" in p for p in pages):
        log.info("  No recent-window data (set GA4_RECENT_CSV and re-run 3_ga4_merge.py) - 'Traffic now' skipped.")
        return
    from datetime import date as _d
    end = _d.fromisoformat(meta["end_iso"])
    g = lambda k, d: getattr(config, k, d)
    counts: dict[str, int] = {}
    for p in pages:
        if p.get("type") not in ("page", "post") or p.get("status") != "publish" or "?" in p.get("url", ""):
            continue
        life = int(float(p.get("pageviews_lifetime", 0) or 0))
        rec = int(float(p.get("pageviews_recent", 0) or 0))
        yr = int(float(p.get("pageviews_year", 0) or 0)) if has_year else 0
        try:
            age = (end - _d.fromisoformat((p.get("date_created") or "")[:10])).days
        except ValueError:
            age = ldays
        if p.get("pageviews_old_urls", 0) > 0:        # its history lives on old URLs, so it is older than its WP date
            age = ldays
        days_hist = max(min(ldays, age), 1)
        rate_hist = life / days_hist
        rate_now = rec / rdays
        pct = round(rate_now / rate_hist * 100) if rate_hist > 0 else 0
        if life < g("TREND_NONE_MAX_LIFETIME", 10) and rec == 0 and (not has_year or yr == 0):
            label = "No traffic"
        elif age < rdays:
            label = "New"
        elif life < g("TREND_SMALL_LIFETIME", 30):
            label = "Trickle" if (rec > 0 or yr > 0) else "No traffic"
        elif has_year and yr <= g("TREND_STOPPED_MAX_YEAR", 5) and life >= g("TREND_STOPPED_MIN_LIFETIME", 50):
            label = "Stopped"          # nothing for a whole year
        elif rec <= g("TREND_STOPPED_MAX_RECENT", 2) and life >= g("TREND_STOPPED_MIN_LIFETIME", 50):
            label = "Quiet" if has_year else "Stopped"   # nothing lately, but views earlier in the year (seasonal / just ended)
        elif pct < g("TREND_FADING_PCT", 25):
            label = "Fading"
        elif pct < g("TREND_DECLINING_PCT", 60):
            label = "Declining"
        elif rate_now >= g("TREND_ACTIVE_MIN_PER_DAY", 1.0):
            label = "Active"
        else:
            label = "Trickle"
        p["recent_days"], p["views_recent"] = rdays, rec
        if has_year:
            p["year_days"], p["views_year"] = ydays, yr
        p["rate_now"], p["rate_hist"], p["trend_pct"], p["traffic_now"] = round(rate_now, 2), round(rate_hist, 2), pct, label
        counts[label] = counts.get(label, 0) + 1
    log.info(f"Traffic now (last {rdays} days vs history): " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda x: -x[1])))


def annotate_suggestions(pages: list[dict]) -> None:
    """
    Rule-based keeper suggestion per page (a suggestion only - you decide in the dashboard).
      Cut    URL/title matches config.SUGGEST_CUT_PATTERNS (featured-apartment series) OR the page is
             marked x (not to transfer) in the errors list
      Redirect  traffic has Stopped (see annotate_traffic_trend) but the page had >= SUGGEST_REDIRECT_MIN_LIFETIME
             lifetime views: worth a redirect, not a transfer / recreate
      Keep   more than config.SUGGEST_KEEP_MIN_VIEWS lifetime pageviews
      Review flagged for money (any price mention) or an unknown phone number
    Precedence Cut > Redirect > Keep > Review. A Keep page that is also flagged keeps the flags in
    `suggest_why` and `needs_review`, so nothing is hidden.
    """
    keep_min = getattr(config, "SUGGEST_KEEP_MIN_VIEWS", 100)
    cut_res = [re.compile(x, re.I) for x in getattr(config, "SUGGEST_CUT_PATTERNS", [])]
    redirect_min = getattr(config, "SUGGEST_REDIRECT_MIN_LIFETIME", 100)
    counts = {"Cut": 0, "Redirect": 0, "Keep": 0, "Review": 0}
    for p in pages:
        p["suggest"], p["suggest_why"], p["needs_review"] = "", "", False
        if p.get("status") != "publish" or is_artifact(p) or p.get("type") not in ("page", "post"):
            continue
        hay = f"{p.get('url', '')} {p.get('title', '')}"
        cut = []
        if any(rx.search(hay) for rx in cut_res):
            cut.append("featured-apartment series (stale)")
        if p.get("err_not_transfer"):
            cut.append("marked not-to-transfer in errors list")
        if cut and p.get("ai_cited", 0) > 0:
            cut.append(f"cited by {p['ai_cited']} AI answers - redirect to the right page, not the blog home")
        views = int(float(p.get("pageviews_lifetime", 0) or 0))
        flags = []
        if p.get("price_n", 0) > 0:
            flags.append("money (living-cost)" if p.get("price_living") else "money")
        if p.get("phone_unknown_n", 0) > 0:
            flags.append(f"unknown phone ({len(p.get('phone_unknown_numbers', []))})")
        if p.get("ai_wrong", 0) > 0:
            flags.append(f"AI errors ({p['ai_wrong']} wrong, cited by {p.get('ai_cited', 0)})")
        p["needs_review"] = bool(flags)
        if cut:
            p["suggest"], why = "Cut", "; ".join(cut)
        elif p.get("traffic_now") == "Stopped" and views >= redirect_min:
            p["suggest"], why = "Redirect", (f"had {views:,} views but only {p.get('views_recent', 0)} in the last "
                                             f"{p.get('recent_days', '?')} days - redirect, don't recreate")
        elif views > keep_min:
            p["suggest"], why = "Keep", f">{keep_min} views ({views:,})"
            if p.get("traffic_now") in ("Fading", "Declining"):
                why += f" | traffic {p['traffic_now'].lower()} ({p.get('trend_pct', 0)}% of its historic rate)"
            elif p.get("traffic_now") == "Quiet":
                why += (f" | quiet lately ({p.get('views_recent', 0)} in {p.get('recent_days', '?')} days, "
                        f"{p.get('views_year', 0)} in the last {p.get('year_days', '?')} days)")
        elif flags:
            p["suggest"], why = "Review", "flagged: " + ", ".join(flags)
        else:
            continue
        if flags and p["suggest"] != "Review":
            why += " | also flagged: " + ", ".join(flags)
        p["suggest_why"] = why
        counts[p["suggest"]] += 1
    log.info(f"Suggested decisions: Cut {counts['Cut']}, Redirect {counts['Redirect']}, Keep {counts['Keep']}, Review {counts['Review']}; "
             f"{sum(1 for p in pages if p.get('needs_review'))} pages flagged for money / unknown phone")


def _compact_today() -> str:
    d = _date.today()
    return f"{d.month}/{d.day}/{str(d.year)[2:]}"


def _load_ga_dates() -> tuple:
    """Returns (ga_start, ga_end) as M/D/YY display strings."""
    try:
        meta = load_json(GA_META_FILE, fallback={})
        ga_start = (meta or {}).get("ga_start") or "1/1/22"
        ga_end   = (meta or {}).get("ga_end")   or _compact_today()
        return ga_start, ga_end
    except Exception:
        return "1/1/22", _compact_today()


def page_score(page: dict) -> tuple:
    """
    Page grade, v2 (2026-11-25). Returns (score 0-100, label Migrate / Improve / Review / Archive).

    Built only from numbers that are actually meaningful for this site: GA4 views, sessions and time on
    site (average engagement time per active user), plus content depth and images. Engaged-session rate
    and key events are NOT used - the GA4 property has no key events set up and the pages export carries
    no engaged-session count, so v1 (below) scored everything as 0% engaged.

      Views        0-25   lifetime views for the URL, including views recorded under old URLs that
                          redirect to it (3_ga4_merge.py)
      Sessions     0-15
      Time on site 0-15   neutral (7) when there is no traffic or fewer than 5 sessions (too few to trust)
      Words        0-18   content depth
      Images       0-7
    raw (max 80) is scaled to 0-100; rich content (600+ words) with a good dwell time (>= 60 s) gets x1.1,
    and rich content with no traffic history x1.06 (substance is a positive signal on its own).
    Label cut-offs are config.GRADE_MIGRATE_MIN / GRADE_IMPROVE_MIN / GRADE_REVIEW_MIN.
    The previous engagement-based scorer is kept as page_score_v1_engagement() for rollback.
    """
    views    = _blog_views(page)
    sessions = int(float(page.get("sessions_lifetime", 0) or 0))
    time_s   = float(page.get("avg_engagement_time", 0) or 0)
    words    = int(page.get("word_count", 0) or 0)
    images   = int(page.get("image_count", 0) or 0)

    def band(x, cuts):                       # cuts = [(upper_bound, points), ...] ; last is the open-ended top
        for ub, pts in cuts:
            if x <= ub:
                return pts
        return cuts[-1][1]

    a = band(views, [(0, 0), (5, 3), (25, 7), (100, 11), (500, 16), (2000, 20), (10000, 23), (float("inf"), 25)])
    b = band(sessions, [(0, 0), (5, 2), (25, 5), (100, 8), (500, 11), (2000, 13), (float("inf"), 15)])
    if sessions < 5:
        t = 7
    else:
        t = band(time_s, [(14.99, 2), (24.99, 5), (39.99, 8), (59.99, 11), (89.99, 13), (float("inf"), 15)])
    w = 0 if words == 0 else 4 if words < 100 else 9 if words < 300 else 13 if words < 600 else 16 if words < 1000 else 18
    i = 0 if images == 0 else 2 if images == 1 else 4 if images <= 3 else 6 if images <= 6 else 7

    raw = a + b + t + w + i
    if words >= 600:
        if sessions >= 5 and time_s >= 60:
            raw = int(raw * 1.10)
        elif views == 0:
            raw = int(raw * 1.06)
    score = max(0, min(100, round(raw * 100 / 80)))

    if   score >= getattr(config, "GRADE_MIGRATE_MIN", 70): label = "Migrate"
    elif score >= getattr(config, "GRADE_IMPROVE_MIN", 50): label = "Improve"
    elif score >= getattr(config, "GRADE_REVIEW_MIN", 30):  label = "Review"
    else:                                                   label = "Archive"
    return score, label


def page_score_v1_engagement(page: dict) -> tuple:   # ROLLBACK COPY of the pre-2026-11-25 scorer (not used)
    """
    Score a page 0–100 for migration worthiness.
    Returns (score: int, label: str) where label is one of:
      Migrate / Improve / Review / Archive

    Weighting rationale
    ───────────────────
    Engagement quality (45 pts combined) is the strongest signal post-
    Google Helpful Content updates. Traffic (30 pts) is a lagging
    indicator — useful but not disqualifying on its own. Content depth
    (25 pts) provides the floor: a well-written page with no traffic
    history is still Review-worthy, not Archive. Images score modestly
    (7 pts) — they aid UX and conversion on a senior living site but are
    a weak direct ranking signal without verified alt text.

    Key interactions
    ────────────────
    • High traffic + low engagement (<30 %) gets a 0.75× penalty.
      The page is drawing but not serving users — migrating it carries
      that problem forward.
    • Rich content (600+ words) + high dwell time (≥90s) gets a 1.12×
      bonus: content quality confirmed by behaviour data.
    • Rich content + zero traffic gets a 1.06× bump: substance is a
      positive signal even without traffic history.
    • Zero-traffic pages get neutral scores on engagement metrics
      (12/25 and 10/20) rather than zero — we simply don't have the
      data; they shouldn't be penalised for a missing signal.
    """
    sessions = int(page.get("sessions_lifetime", 0) or 0)
    engaged  = int(page.get("engaged_sessions",  0) or 0)
    avg_time = float(page.get("avg_engagement_time", 0) or 0)
    words    = int(page.get("word_count",  0) or 0)
    images   = int(page.get("image_count", 0) or 0)

    has_traffic = sessions > 0

    # A. Traffic (0–30) — log-scaled
    if   sessions == 0:      t = 0
    elif sessions <= 25:     t = 5
    elif sessions <= 100:    t = 12
    elif sessions <= 500:    t = 19
    elif sessions <= 2000:   t = 25
    elif sessions <= 10000:  t = 28
    else:                    t = 30

    # B. Engaged-session rate (0–25)
    if not has_traffic:
        e = 12                              # neutral — no data
    else:
        rate = engaged / sessions
        if   rate < 0.25: e = 2
        elif rate < 0.40: e = 8
        elif rate < 0.55: e = 14
        elif rate < 0.70: e = 18
        else:             e = 25

    # C. Average engagement time (0–20)
    # GA4 benchmarks: <30 s ≈ bounce, 60 s = decent, 90 s+ = quality
    if not has_traffic:
        g = 10                              # neutral — no data
    else:
        if   avg_time < 15:  g = 1
        elif avg_time < 30:  g = 4
        elif avg_time < 60:  g = 9
        elif avg_time < 90:  g = 13
        elif avg_time < 150: g = 16
        else:                g = 20

    # D. Content depth — words (0–18)
    # Google HCU penalises thin pages; 600+ is a healthy floor
    if   words == 0:    w = 0
    elif words < 100:   w = 4
    elif words < 300:   w = 9
    elif words < 600:   w = 13
    elif words < 1000:  w = 16
    else:               w = 18

    # E. Images (0–7) — UX / conversion signal, weak direct rank signal
    if   images == 0:  i = 0
    elif images == 1:  i = 2
    elif images <= 3:  i = 4
    elif images <= 6:  i = 6
    else:              i = 7

    raw = t + e + g + w + i    # theoretical max = 100

    # Interaction: penalty — high traffic, low engagement
    if has_traffic and sessions > 100:
        eng_rate = engaged / sessions
        if eng_rate < 0.30:
            raw = int(raw * 0.75)

    # Interaction: bonus — rich content quality confirmed (or implied)
    if words >= 600:
        if has_traffic and avg_time >= 90:
            raw = int(raw * 1.12)   # confirmed by dwell data
        elif not has_traffic:
            raw = int(raw * 1.06)   # implied by substance alone

    score = max(0, min(100, raw))

    if   score >= 72: label = "Migrate"
    elif score >= 48: label = "Improve"
    elif score >= 25: label = "Review"
    else:             label = "Archive"

    return score, label

# ── Input paths ────────────────────────────────────────────────
DATA_PAGES    = os.path.join(config.DATA_DIR, "03_merged.json")
DATA_CONTENT  = os.path.join(config.DATA_DIR, "02_content.json")
DATA_MENUS    = os.path.join(config.DATA_DIR, "02_menus.json")
DATA_CLUSTERS = os.path.join(config.DATA_DIR, "04_clusters.json")
GA_META_FILE  = os.path.join(config.DATA_DIR, "03_ga_meta.json")
PRICE_SCAN    = os.path.join(config.DATA_DIR, "02_price_scan.json")   # from 2b_price_scan.py (optional)
PHONE_SCAN    = os.path.join(config.DATA_DIR, "02_phone_scan.json")   # from 2d_phone_scan.py (optional)
_PHONE_NUMBERS: list[dict] = []   # per-distinct-number summary from the phone scan (filled by annotate_phones)
AI_ERRORS     = os.path.join(config.DATA_DIR, "02_ai_errors.json")    # from 2e_ai_errors.py (optional)
_AI_FACTS: list[dict] = []        # "facts where the pages need attention" (filled by annotate_ai_errors)

XL_OUT   = os.path.join(config.OUTPUT_DIR, "ftj_site_audit.xlsx")
HTML_OUT = os.path.join(config.OUTPUT_DIR, "ftj_site_audit.html")


# ── Excel helpers ──────────────────────────────────────────────

HEADER_FILL   = PatternFill("solid", fgColor="1F3864")   # dark navy
HEADER_FONT   = Font(name="Arial", bold=True, color="FFFFFF", size=10)
BODY_FONT     = Font(name="Arial", size=9)
ALT_FILL      = PatternFill("solid", fgColor="F2F2F2")

STATUS_FILLS = {
    "publish":  PatternFill("solid", fgColor="C6EFCE"),   # green
    "draft":    PatternFill("solid", fgColor="FFEB9C"),   # yellow
    "private":  PatternFill("solid", fgColor="FFC7CE"),   # red
    "pending":  PatternFill("solid", fgColor="FFEB9C"),
    "trash":    PatternFill("solid", fgColor="E0E0E0"),   # grey
    "future":   PatternFill("solid", fgColor="DDEBF7"),
}

GRADE_FILLS = {
    "Migrate": PatternFill("solid", fgColor="C6EFCE"),   # green
    "Improve": PatternFill("solid", fgColor="DDEBF7"),   # blue
    "Review":  PatternFill("solid", fgColor="FFEB9C"),   # yellow
    "Archive": PatternFill("solid", fgColor="FFC7CE"),   # red/pink
}

GRADE_EMOJI = {
    "Migrate": "✅", "Improve": "🔵", "Review": "🟡", "Archive": "❌",
}

THIN = Side(style="thin", color="D0D0D0")
THIN_BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def write_header_row(ws, headers: list[str], row: int = 1):
    for col, h in enumerate(headers, start=1):
        cell = ws.cell(row=row, column=col, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=False)
        cell.border = THIN_BORDER


def style_data_rows(ws, start_row: int, end_row: int, num_cols: int):
    for row in range(start_row, end_row + 1):
        fill = ALT_FILL if row % 2 == 0 else None
        for col in range(1, num_cols + 1):
            cell = ws.cell(row=row, column=col)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            if fill:
                cell.fill = fill
            cell.alignment = Alignment(vertical="top", wrap_text=False)


def auto_width(ws, min_w=10, max_w=60):
    for col_cells in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col_cells[0].column)
        for cell in col_cells:
            try:
                val = str(cell.value or "")
                max_len = max(max_len, len(val.split("\n")[0]))
            except Exception:
                pass
        ws.column_dimensions[col_letter].width = max(min_w, min(max_w, max_len + 2))


def add_table(ws, ref: str, name: str, style: str = "TableStyleMedium2"):
    table = Table(displayName=name, ref=ref)
    table.tableStyleInfo = TableStyleInfo(
        name=style, showFirstColumn=False,
        showLastColumn=False, showRowStripes=True, showColumnStripes=False
    )
    ws.add_table(table)


def load_json(path: str, fallback=None):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    log.warning(f"  Missing: {path}")
    return fallback


# ── TAB 1: URL Inventory ───────────────────────────────────────

def build_inventory_tab(wb: Workbook, pages: list[dict], ga_start: str, ga_end: str):
    ws = wb.create_sheet("URL Inventory")
    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 20

    sess_label = f"Sessions {ga_start}–{ga_end}"

    headers = [
        "URL", "Title", "H1 (Best)", "Type", "Status",
        "Grade", "Score",
        "Date Created", "Date Modified",
        "Word Count", "Image Count",
        "Internal Links", "External Links",
        sess_label, "Engaged Sessions", "Avg Eng Time (s)",
        "Pageviews (Lifetime)",
        "Avg Sessions/Day", "Pageviews (90 Days)",
        "Slug", "Template",
        "Blog Views %", "Blog Age %", "Views/Day", "Blog Score", "Blog Grade", "Blog Diagnosis",
        "Price Mentions", "Living-Cost $", "Price Tags", "Phone Numbers",
        "Error Grade", "Error Rows", "Not To Transfer (x)", "Unknown Phone #s", "Suggested", "Suggested Why",
        "AI Cited By", "AI Wrong Statements", "AI Error Rate %", "AI Wrong Facts",
        "Views From Old URLs", "Sessions From Old URLs",
        "Views (Recent Window)", "Sessions (Recent Window)", "Traffic Now", "Recent Rate vs History %",
        "Views (12-Month Window)", "Sessions (12-Month Window)",
    ]
    write_header_row(ws, headers)

    for r, page in enumerate(pages, start=2):
        score, label = page_score(page)
        row = [
            page.get("url", ""),
            page.get("title", ""),
            page.get("h1_best", "") or page.get("h1_title", ""),
            page.get("type", ""),
            page.get("status", ""),
            f"{GRADE_EMOJI.get(label, '')} {label}",
            score,
            page.get("date_created", ""),
            page.get("date_modified", ""),
            page.get("word_count", 0),
            page.get("image_count", 0),
            len(page.get("internal_links", [])),
            len(page.get("external_links", [])),
            page.get("sessions_lifetime", 0),
            page.get("engaged_sessions", 0),
            round(float(page.get("avg_engagement_time", 0) or 0), 1),
            page.get("pageviews_lifetime", 0),
            _avg_sess_per_day(page.get("sessions_lifetime", 0), page.get("date_created", "")),
            page.get("pageviews_90d", 0),
            page.get("slug", ""),
            page.get("template", ""),
            page.get("blog_views_pct", ""),
            page.get("blog_age_pct", ""),
            page.get("blog_vpd", ""),
            page.get("blog_score", ""),
            page.get("blog_grade", ""),
            page.get("blog_diag", ""),
            page.get("price_n", ""),
            "YES" if page.get("price_living") else "",
            page.get("price_tags", ""),
            page.get("phone_n", ""),
            page.get("err_grade", ""),
            page.get("err_rows", ""),
            "x" if page.get("err_not_transfer") else "",
            page.get("phone_unknown_n", "") or "",
            page.get("suggest", ""),
            page.get("suggest_why", ""),
            page.get("ai_cited", ""),
            page.get("ai_wrong", ""),
            page.get("ai_error_rate", ""),
            len(page.get("ai_facts_wrong", [])) or "",
            page.get("pageviews_old_urls", "") or "",
            page.get("sessions_old_urls", "") or "",
            page.get("views_recent", ""),
            page.get("sessions_recent", ""),
            page.get("traffic_now", ""),
            page.get("trend_pct", ""),
            page.get("views_year", ""),
            page.get("sessions_year", ""),
        ]
        for c, val in enumerate(row, start=1):
            cell = ws.cell(row=r, column=c, value=val)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            cell.alignment = Alignment(vertical="top")
            # URL column: blue link colour (col 1)
            if c == 1 and val:
                cell.font = Font(name="Arial", size=9, color="1155CC")

        # Status colour (col 5)
        status = page.get("status", "")
        if status in STATUS_FILLS:
            ws.cell(row=r, column=5).fill = STATUS_FILLS[status]

        # Grade colour (col 6)
        if label in GRADE_FILLS:
            ws.cell(row=r, column=6).fill = GRADE_FILLS[label]

        # Date Modified colour (col 9) — age-based
        fill = date_fill(page.get("date_modified", ""))
        if fill:
            ws.cell(row=r, column=9).fill = fill

    style_data_rows(ws, 2, len(pages) + 1, len(headers))

    # Traffic heatmap on lifetime sessions column only (col 14)
    # Avg Sessions/Day (col 18) may contain '<1' strings — skip heatmap there
    last_row = len(pages) + 1
    for col in (14,):
        col_letter = get_column_letter(col)
        ws.conditional_formatting.add(
            f"{col_letter}2:{col_letter}{last_row}",
            ColorScaleRule(
                start_type="num",   start_value=0,    start_color="FFFFFF",
                mid_type="num",     mid_value=100,    mid_color="FFEB9C",
                end_type="max",                       end_color="63BE7B",
            )
        )

    auto_width(ws)
    add_table(ws, f"A1:{get_column_letter(len(headers))}{max(2, len(pages)+1)}", "InventoryTable")
    log.info(f"  Tab 'URL Inventory': {len(pages)} rows")
    return ws


# ── TAB: Price Mentions (one row per mention) ──────────────────

def build_price_tab(wb: Workbook, pages: list[dict]):
    """One row per price mention, with the page's traffic and age beside it so
    mentions can be filtered by tag / views / blog grade."""
    ws = wb.create_sheet("Price Mentions")
    ws.freeze_panes = "A2"
    headers = ["URL", "Title", "Type", "Status", "Date Created", "Pageviews (Lifetime)", "Views/Day",
               "Blog Grade", "Words", "Tag", "Matched Text", "Kind", "Context",
               "Other Tags Nearby", "Past 32K Cutoff", "Past 3K-Word Cutoff"]
    write_header_row(ws, headers)
    r = 2
    for page in pages:
        for m in page.get("price_matches", []):
            row = [
                page.get("url", ""), page.get("title", ""), page.get("type", ""), page.get("status", ""),
                page.get("date_created", ""), page.get("pageviews_lifetime", 0), page.get("blog_vpd", ""),
                page.get("blog_grade", ""), page.get("word_count", 0),
                m.get("tag", ""), m.get("text", ""), m.get("kind", ""), m.get("context", ""),
                ", ".join(t for t in m.get("all_tags", []) if t != m.get("tag")),
                "YES" if m.get("past_excel_cutoff") else "",
                "YES" if m.get("past_rewrite_cutoff") else "",
            ]
            for c, val in enumerate(row, start=1):
                cell = ws.cell(row=r, column=c, value=val)
                cell.font = BODY_FONT
                cell.border = THIN_BORDER
                cell.alignment = Alignment(vertical="top", wrap_text=(c == 13))
                if c == 1 and val:
                    cell.font = Font(name="Arial", size=9, color="1155CC")
            r += 1
    auto_width(ws)
    ws.column_dimensions["M"].width = 90
    if r > 2:
        add_table(ws, f"A1:{get_column_letter(len(headers))}{r - 1}", "PriceMentionsTable")
    log.info(f"  Tab 'Price Mentions': {r - 2} rows")
    return ws


# ── TAB: Phone Numbers (one row per mention) ───────────────────

def build_phone_tab(wb: Workbook, pages: list[dict]):
    """One row per phone number found in page body text (header/footer excluded by
    extraction), with 10 words of context either side, for cleanup / replacement."""
    ws = wb.create_sheet("Phone Numbers")
    ws.freeze_panes = "A2"
    headers = ["URL", "Title", "Type", "Status", "Pageviews (Lifetime)", "Number (As Written)",
               "Normalized", "Known?", "Known As", "Context (10 Words Either Side)", "Kind",
               "Times This Number Is On Page", "Is tel: Link", "Link Text (tel: links)"]
    write_header_row(ws, headers)
    r = 2
    for page in pages:
        for m in page.get("phone_matches", []):
            row = [
                page.get("url", ""), page.get("title", ""), page.get("type", ""), page.get("status", ""),
                page.get("pageviews_lifetime", 0), m.get("raw", ""), m.get("normalized", ""),
                m.get("known_status", ""), m.get("known_name", ""),
                m.get("context", ""), m.get("kind", ""), m.get("times_on_page", ""),
                "YES" if m.get("tel_link") else "", m.get("link_text", ""),
            ]
            for c, val in enumerate(row, start=1):
                cell = ws.cell(row=r, column=c, value=val)
                cell.font = BODY_FONT
                cell.border = THIN_BORDER
                cell.alignment = Alignment(vertical="top", wrap_text=(c == 10))
                if c == 1 and val:
                    cell.font = Font(name="Arial", size=9, color="1155CC")
                if c == 8 and val == "UNKNOWN":
                    cell.font = Font(name="Arial", size=9, bold=True, color="C00000")
            r += 1
    auto_width(ws)
    ws.column_dimensions["J"].width = 90
    if r > 2:
        add_table(ws, f"A1:{get_column_letter(len(headers))}{r - 1}", "PhoneNumbersTable")
    log.info(f"  Tab 'Phone Numbers': {r - 2} rows")
    return ws


# ── TAB: Unknown Numbers (the call list) ───────────────────────

def build_unknown_numbers_tab(wb: Workbook):
    """Phone numbers on the site that are NOT in the known-numbers sheet, busiest first,
    with every page they are on - the list to call/verify."""
    unknown = sorted((n for n in _PHONE_NUMBERS if n.get("status") == "UNKNOWN"),
                     key=lambda n: (-n.get("pages", 0), -n.get("mentions", 0)))
    if not unknown:
        log.info("  Tab 'Unknown Numbers': skipped (no unknown numbers, or no known-numbers sheet)")
        return None
    ws = wb.create_sheet("Unknown Numbers")
    ws.freeze_panes = "A2"
    headers = ["Number", "Mentions", "Pages", "Total Views of Those Pages", "Pages (URLs, most-viewed first)",
               "Sample Context", "Who / What Is This (edit me)", "Action (edit me)"]
    write_header_row(ws, headers)
    for r, n in enumerate(unknown, start=2):
        urls = n.get("urls", [])
        row = [n["number"], n["mentions"], n["pages"], n.get("total_views", 0),
               "\n".join(urls[:30]) + (f"\n... +{len(urls) - 30} more" if len(urls) > 30 else ""),
               "\n".join(n.get("contexts", [])), "", ""]
        for c, val in enumerate(row, start=1):
            cell = ws.cell(row=r, column=c, value=val)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            cell.alignment = Alignment(vertical="top", wrap_text=(c in (5, 6)))
    auto_width(ws)
    ws.column_dimensions["E"].width = 70
    ws.column_dimensions["F"].width = 70
    add_table(ws, f"A1:{get_column_letter(len(headers))}{len(unknown) + 1}", "UnknownNumbersTable")
    log.info(f"  Tab 'Unknown Numbers': {len(unknown)} numbers")
    return ws


# ── TAB: AI Error Facts (corrections key) ──────────────────────

def build_ai_facts_tab(wb: Workbook):
    """Key facts the AI assistants got wrong, with the pages that show the wrong / right value.
    This is the corrections key for the pricing step."""
    if not _AI_FACTS:
        log.info("  Tab 'AI Error Facts': skipped (no AI errors data)")
        return None
    ws = wb.create_sheet("AI Error Facts")
    ws.freeze_panes = "A2"
    headers = ["Key Fact (answer key value)", "Importance", "Wrong Statements", "Models",
               "Pages Showing A Wrong Value", "Pages Showing The Right Value", "Right Value On A Cited Page?",
               "What To Do", "Corrected Value / Decision (edit me)"]
    write_header_row(ws, headers)
    for r, f in enumerate(sorted(_AI_FACTS, key=lambda f: (f.get("importance") != "high-stakes", -f.get("wrong", 0))), start=2):
        row = [f["fact"], f.get("importance", ""), f.get("wrong", 0), f.get("models", ""),
               "\n".join(f.get("pages_wrong", [])), "\n".join(f.get("pages_right", [])),
               "NO" if f.get("right_value_nowhere") else "yes", f.get("what_to_do", ""), ""]
        for c, val in enumerate(row, start=1):
            cell = ws.cell(row=r, column=c, value=val)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            cell.alignment = Alignment(vertical="top", wrap_text=(c in (1, 5, 6, 8)))
    auto_width(ws)
    for col, w in (("A", 60), ("E", 60), ("F", 60), ("H", 50)):
        ws.column_dimensions[col].width = w
    add_table(ws, f"A1:{get_column_letter(len(headers))}{len(_AI_FACTS) + 1}", "AIErrorFactsTable")
    log.info(f"  Tab 'AI Error Facts': {len(_AI_FACTS)} facts")
    return ws


# ── TAB 2: Page Content ────────────────────────────────────────

def build_content_tab(wb: Workbook, pages: list[dict]):
    ws = wb.create_sheet("Page Content")
    ws.freeze_panes = "A2"

    headers = ["URL", "Title", "H1 (Best)", "Status", "Word Count",
           "Headings (H2–H4)", "Image URLs", "Video URLs", "Full Body Text"]
    write_header_row(ws, headers)

    for r, page in enumerate(pages, start=2):
        # Headings summary (H2–H4 only)
        headings = page.get("headings", [])
        h_summary = " | ".join(
            f"[{h['level'].upper()}] {h['text']}"
            for h in headings if h.get("level") in ("h2", "h3", "h4")
        )[:500]

        text = page.get("body_text", "")[:32000]   # Excel cell limit ~32K chars

        row_vals = [
            page.get("url", ""),
            page.get("title", ""),
            page.get("h1_best", "") or page.get("h1_title", ""),
            page.get("status", ""),
            page.get("word_count", 0),
            h_summary,
            "\n".join(page.get("image_urls", [])),   # ← new
            "\n".join(page.get("video_urls", [])),   # ← new
            text,
        ]
        for c, val in enumerate(row_vals, start=1):
            cell = ws.cell(row=r, column=c, value=val)
            cell.border = THIN_BORDER
            cell.alignment = Alignment(vertical="top", wrap_text=(c == 7))
            cell.font = Font(name="Arial", size=9,
                             color="1155CC" if c == 1 else "000000")

    # Wider text column
    ws.column_dimensions["G"].width = 80
    ws.column_dimensions["H"].width = 80
    ws.column_dimensions["I"].width = 80
    ws.column_dimensions["A"].width = 45
    ws.column_dimensions["B"].width = 35
    ws.column_dimensions["C"].width = 35
    for col in ("D", "E", "F"):
        ws.column_dimensions[col].width = 15

    log.info(f"  Tab 'Page Content': {len(pages)} rows")
    return ws


# ── TAB 3: Similar Pages ───────────────────────────────────────

def build_similarity_tab(wb: Workbook, sim_data: dict | None):
    ws = wb.create_sheet("Similar Pages")
    ws.freeze_panes = "A2"

    if not sim_data:
        ws["A1"] = "Similarity analysis not run. Execute 4_similarity.py first."
        return ws

    all_pairs = sim_data.get("all_pairs", [])
    clusters  = sim_data.get("clusters", [])

    # Section A: All similar pairs
    ws["A1"] = "ALL SIMILAR PAGE PAIRS"
    ws["A1"].font = Font(name="Arial", bold=True, size=11, color="1F3864")

    pair_headers = ["Score", "Cluster ID", "URL A", "Title A", "URL B", "Title B"]
    write_header_row(ws, pair_headers, row=2)

    # Build URL → cluster map
    url_cluster: dict[str, int] = {}
    for cl in clusters:
        for url in cl["urls"]:
            url_cluster[url] = cl["cluster_id"]

    row = 3
    for pair in all_pairs:
        score = pair.get("score", 0)
        fill = PatternFill("solid", fgColor=(
            "FFC7CE" if score >= 0.90 else
            "FFEB9C" if score >= 0.80 else
            "DDEBF7"
        ))
        vals = [
            round(score, 3),
            url_cluster.get(pair.get("url_a", ""), ""),
            pair.get("url_a", ""),
            pair.get("title_a", ""),
            pair.get("url_b", ""),
            pair.get("title_b", ""),
        ]
        for c, v in enumerate(vals, start=1):
            cell = ws.cell(row=row, column=c, value=v)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            cell.fill = fill
        row += 1

    auto_width(ws)
    ws.column_dimensions["C"].width = 50
    ws.column_dimensions["E"].width = 50

    # Section B: Cluster summary further down
    row += 2
    ws.cell(row=row, column=1, value="CLUSTER SUMMARY").font = Font(
        name="Arial", bold=True, size=11, color="1F3864"
    )
    row += 1
    cl_headers = ["Cluster ID", "Pages in Cluster", "Max Similarity", "URLs"]
    write_header_row(ws, cl_headers, row=row)
    row += 1
    for cl in clusters:
        ws.cell(row=row, column=1, value=cl["cluster_id"]).font = BODY_FONT
        ws.cell(row=row, column=2, value=cl["page_count"]).font = BODY_FONT
        ws.cell(row=row, column=3, value=cl["max_similarity"]).font = BODY_FONT
        ws.cell(row=row, column=4, value="\n".join(cl["urls"])).font = Font(name="Arial", size=8)
        ws.row_dimensions[row].height = max(15, 12 * len(cl["urls"]))
        row += 1

    log.info(f"  Tab 'Similar Pages': {len(all_pairs)} pairs, {len(clusters)} clusters")
    return ws


# ── TAB 4: Navigation ──────────────────────────────────────────

def build_nav_tab(wb: Workbook, menus: list[dict] | None):
    ws = wb.create_sheet("Navigation")
    ws.freeze_panes = "A2"

    if not menus:
        ws["A1"] = "Menu data not available. Check that 2_extract.py ran successfully."
        return ws

    headers = ["Menu Name", "Depth", "Label", "URL", "Parent Label", "Target"]
    write_header_row(ws, headers)

    cur_menu = None
    for r, item in enumerate(menus, start=2):
        if item.get("menu_name") != cur_menu:
            cur_menu = item["menu_name"]
        depth = item.get("depth", 0)
        indent = "  " * depth
        vals = [
            item.get("menu_name", ""),
            depth,
            indent + item.get("label", ""),
            item.get("url", ""),
            item.get("parent_text", ""),
            item.get("target", ""),
        ]
        for c, v in enumerate(vals, start=1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            if c == 4:
                cell.font = Font(name="Arial", size=9, color="1155CC")

        if depth == 0:
            for c in range(1, 7):
                ws.cell(row=r, column=c).font = Font(name="Arial", size=9, bold=True)

    auto_width(ws)
    add_table(ws, f"A1:{get_column_letter(len(headers))}{max(2, len(menus)+1)}", "NavTable")
    log.info(f"  Tab 'Navigation': {len(menus)} menu items")
    return ws

# ── TAB migration ─────────────────────────────────────────────

def build_migration_tab(wb: Workbook, pages: list[dict]):
    ws = wb.create_sheet("Migration Plan")
    ws.freeze_panes = "A2"

    headers = [
        "URL (Old)",
        "Redirect From",        # explicit old path for .htaccess export
        "New Slug",
        "New Title",
        "Layout Hint",
        "Parent Slug",
        "Priority",
        "Note",
        "Grade",
        "Score",
        "Sessions (LT)",
        "Word Count",
        "Images",
        "Has Video",
    ]
    write_header_row(ws, headers)

    for r, page in enumerate(pages, start=2):
        score, label = page_score(page)
        row = [
            page.get("url", ""),
            page.get("redirect_from", page.get("url", "")),
            page.get("new_slug", ""),
            page.get("new_title", ""),
            page.get("layout_hint", ""),
            page.get("parent_slug", ""),
            page.get("priority", ""),
            page.get("note", ""),
            f"{GRADE_EMOJI.get(label,'')} {label}",
            score,
            page.get("sessions_lifetime", 0),
            page.get("word_count", 0),
            page.get("image_count", 0),
            "yes" if page.get("video_urls") else "",
        ]
        for c, val in enumerate(row, start=1):
            cell = ws.cell(row=r, column=c, value=val)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            cell.alignment = Alignment(vertical="top",
                                       wrap_text=(c == 8))  # wrap Note column
            if c == 1:
                cell.font = Font(name="Arial", size=9, color="1155CC")
        if label in GRADE_FILLS:
            ws.cell(row=r, column=9).fill = GRADE_FILLS[label]

    # Widen the editable columns so they're usable
    ws.column_dimensions["A"].width = 50
    ws.column_dimensions["C"].width = 35   # new_slug
    ws.column_dimensions["D"].width = 35   # new_title
    ws.column_dimensions["H"].width = 40   # note

    auto_width(ws)
    add_table(ws, f"A1:{get_column_letter(len(headers))}{max(2, len(pages)+1)}", "MigrationTable")
    log.info(f"  Tab 'Migration Plan': {len(pages)} rows")
    return ws

# ── TAB 5: Summary ─────────────────────────────────────────────

def build_summary_tab(wb: Workbook, pages: list[dict], sim_data: dict | None):
    ws = wb.create_sheet("Summary", 0)   # First tab

    def section(title, row):
        cell = ws.cell(row=row, column=1, value=title)
        cell.font = Font(name="Arial", bold=True, size=12, color="1F3864")
        cell.fill = PatternFill("solid", fgColor="DDEBF7")
        ws.merge_cells(f"A{row}:C{row}")
        return row + 1

    def kv(label, value, row, note=""):
        ws.cell(row=row, column=1, value=label).font  = Font(name="Arial", bold=True, size=10)
        ws.cell(row=row, column=2, value=value).font  = Font(name="Arial", size=10)
        if note:
            ws.cell(row=row, column=3, value=note).font = Font(name="Arial", size=9, italic=True, color="666666")
        return row + 1

    r = 1
    ws.cell(row=r, column=1, value=f"FTJ Site Audit — {config.SITE_URL}").font = \
        Font(name="Arial", bold=True, size=14, color="1F3864")
    ws.merge_cells(f"A{r}:F{r}")
    r += 1
    ws.cell(row=r, column=1, value=f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}").font = \
        Font(name="Arial", size=9, italic=True, color="666666")
    r += 2

    # ── Page counts ────────────────────────────────────────────
    r = section("PAGE INVENTORY", r)

    by_status = {}
    by_type   = {}
    for p in pages:
        by_status[p.get("status","?")] = by_status.get(p.get("status","?"), 0) + 1
        by_type[p.get("type","?")]     = by_type.get(p.get("type","?"), 0) + 1

    r = kv("Total URLs found", len(pages), r)
    for s, c in sorted(by_status.items()):
        r = kv(f"  Status: {s}", c, r)
    r += 1
    for t, c in sorted(by_type.items()):
        r = kv(f"  Type: {t}", c, r)
    r += 1

    # ── Content health ────────────────────────────────────────
    r = section("CONTENT HEALTH", r)
    no_text   = sum(1 for p in pages if p.get("word_count", 0) == 0)
    thin      = sum(1 for p in pages if 0 < p.get("word_count", 0) < 100)
    avg_words = int(sum(p.get("word_count", 0) for p in pages) / max(1, len(pages)))
    total_img = sum(p.get("image_count", 0) for p in pages)
    no_h1     = sum(1 for p in pages if not (p.get("h1_best") or p.get("h1_title", "")))

    r = kv("Pages with no extractable text",    no_text,   r, "review manually")
    r = kv("Thin pages (< 100 words)",          thin,      r)
    r = kv("Average word count",                avg_words, r)
    r = kv("Total images across all pages",     total_img, r)
    r = kv("Pages missing H1",                  no_h1,     r)
    r += 1

    # ── Traffic ───────────────────────────────────────────────
    r = section("TRAFFIC (GA4)", r)
    lt_total = sum(p.get("sessions_lifetime", 0) for p in pages)
    d90_total = sum(p.get("sessions_90d", 0) for p in pages)
    zero_traffic = sum(1 for p in pages if p.get("sessions_lifetime", 0) == 0 and p.get("status") == "publish")

    r = kv("Total sessions (lifetime)",   lt_total,     r, "0 = GA4 not merged yet")
    r = kv("Total sessions (90 days)",    d90_total,    r)
    r = kv("Published pages: zero traffic", zero_traffic, r, "possible candidates for removal")

    # Top 10 pages by lifetime sessions
    top10 = sorted(pages, key=lambda x: x.get("sessions_lifetime", 0), reverse=True)[:10]
    if any(p.get("sessions_lifetime", 0) > 0 for p in top10):
        r += 1
        ws.cell(row=r, column=1, value="Top 10 Pages by Lifetime Sessions").font = \
            Font(name="Arial", bold=True, size=10)
        r += 1
        for p in top10:
            ws.cell(row=r, column=1, value=p.get("url","")).font = Font(name="Arial", size=9, color="1155CC")
            ws.cell(row=r, column=2, value=p.get("sessions_lifetime",0)).font = Font(name="Arial", size=9)
            r += 1
    r += 1

    # ── Similarity ────────────────────────────────────────────
    r = section("DUPLICATE / SIMILAR CONTENT", r)
    if sim_data:
        pairs   = sim_data.get("all_pairs", [])
        near_dupe = sum(1 for p in pairs if p["score"] >= 0.90)
        high_sim  = sum(1 for p in pairs if 0.80 <= p["score"] < 0.90)
        mod_sim   = sum(1 for p in pairs if 0.70 <= p["score"] < 0.80)
        r = kv("Near-duplicate pairs (≥ 0.90)",  near_dupe, r, "strong consolidation candidates")
        r = kv("High similarity pairs (0.80–0.89)", high_sim, r)
        r = kv("Moderate similarity (0.70–0.79)",  mod_sim,  r)
        r = kv("Total similarity clusters",       len(sim_data.get("clusters",[])), r)
    else:
        r = kv("Similarity data", "Not available — run 4_similarity.py", r)

    # ── Column widths ─────────────────────────────────────────

    ws.column_dimensions["A"].width = 38
    ws.column_dimensions["B"].width = 18
    ws.column_dimensions["C"].width = 35
    log.info("  Tab 'Summary' built")
    return ws



# ── WP Artifact types ─────────────────────────────────────────
ARTIFACT_TYPES = {
    "wp_template","wp_template_part","wp_global_styles","wp_navigation",
    "wp_font_family","wp_font_face","wp_block","nav_menu_item",
    "bold-timeline","sitemap-only",
}

def is_artifact(page):
    t, url, st = page.get("type",""), page.get("url",""), page.get("status","")
    return t in ARTIFACT_TYPES or "?post_type=" in url or st in ("auto-draft","inherit")


def build_html(pages, menus, sim_data):
    from datetime import datetime as _dt
    import json as _j

    ga_start, ga_end = _load_ga_dates()
    generated = _dt.now().strftime("%Y-%m-%d %H:%M")
    site_url  = config.SITE_URL

    # ── Build URL meta for enriching similarity pairs ──────────
    url_meta = {p.get("url","").rstrip("/"): {
        "sess":p.get("sessions_lifetime",0),"words":p.get("word_count",0),
        "created":p.get("date_created",""),
        "modified":p.get("date_modified","")} for p in pages}

    # ── INV (no body text — keeps JSON small) ──────────────────
    inv_rows = []
    for p in pages:
        score, label = page_score(p)
        inv_rows.append({
            "url":      p.get("url",""),
            "title":    p.get("title",""),
            "h1":       p.get("h1_best","") or p.get("h1_title",""),
            "type":     p.get("type",""),
            "status":   p.get("status",""),
            "grade":    label,
            "score":    score,
            "created":  p.get("date_created",""),
            "modified": p.get("date_modified",""),
            "b_views":  p.get("blog_views_pct"),
            "b_age":    p.get("blog_age_pct"),
            "b_vpd":    p.get("blog_vpd"),
            "b_score":  p.get("blog_score"),
            "b_grade":  p.get("blog_grade",""),
            "b_diag":   p.get("blog_diag",""),
            "words":    p.get("word_count",0),
            "images":   p.get("image_count",0),
            "sess_lt":  p.get("sessions_lifetime",0),
            "engaged":  p.get("engaged_sessions",0),
            "avg_time": round(float(p.get("avg_engagement_time",0) or 0), 1),
            "avg_spd":  _avg_sess_per_day(p.get("sessions_lifetime",0), p.get("date_created","")),
            "pageviews": p.get("pageviews_lifetime",0),
            "old_views": p.get("pageviews_old_urls",0),
            "views_recent": p.get("views_recent",0),
            "views_year": p.get("views_year"),
            "year_days": p.get("year_days",0),
            "traffic_now": p.get("traffic_now",""),
            "trend_pct": p.get("trend_pct",0),
            "rate_now": p.get("rate_now",0),
            "rate_hist": p.get("rate_hist",0),
            "recent_days": p.get("recent_days",0),
            "old_sess":  p.get("sessions_old_urls",0),
            "old_src":   [x.get("path","") + " (" + format(x.get("views",0), ",") + ")" for x in p.get("old_url_sources",[])[:6]],
            "price_n":  p.get("price_n",0),
            "price_living": 1 if p.get("price_living") else 0,
            "price_tags": p.get("price_tags",""),
            "price_hits": [{"tag":m.get("tag",""),"text":m.get("text",""),"ctx":m.get("context","")[:200]}
                           for m in p.get("price_matches",[])[:25]],
            "err_grade": p.get("err_grade",""),
            "err_x":    1 if p.get("err_not_transfer") else 0,
            "phone_unk": p.get("phone_unknown_n",0),
            "suggest":  p.get("suggest",""),
            "suggest_why": p.get("suggest_why",""),
            "needs_review": 1 if p.get("needs_review") else 0,
            "ai_cited": p.get("ai_cited", 0),
            "ai_wrong": p.get("ai_wrong", 0),
            "ai_rate":  p.get("ai_error_rate", 0),
            "ai_facts": p.get("ai_facts_wrong", [])[:12],
            "phone_hits": [{"n": m.get("normalized",""), "s": m.get("known_status",""), "k": m.get("known_name",""),
                            "c": (m.get("context","") or "")[:200]} for m in p.get("phone_matches",[])[:12]],
            "artifact": is_artifact(p),
                "image_urls":   p.get("image_urls", []),
                "video_urls":   p.get("video_urls", []),
                "redirect_from": p.get("redirect_from", p.get("url", "")),
                "new_slug":     p.get("new_slug", ""),
                "new_title":    p.get("new_title", ""),
                "layout_hint":  p.get("layout_hint", ""),
                "parent_slug":  p.get("parent_slug", ""),
                "note":         p.get("note", ""),
                "priority":     p.get("priority", ""),
            })

    # ── Body text in separate lookup (url -> text) ─────────────
    text_map = {}
    for p in pages:
        t = (p.get("body_text","") or "")[:10000]
        if t:
            text_map[p.get("url","")] = t

    # ── Similar pairs ──────────────────────────────────────────
    pair_rows = []
    if sim_data:
        for pair in (sim_data.get("all_pairs") or [])[:500]:
            ua,ub = pair.get("url_a","").rstrip("/"), pair.get("url_b","").rstrip("/")
            ma,mb = url_meta.get(ua,{}), url_meta.get(ub,{})
            sa,sb = ma.get("sess",0), mb.get("sess",0)
            wa,wb = ma.get("words",0), mb.get("words",0)
            score = round(pair.get("score",0),3)
            if   score>=0.97: rec="🔴 Near-identical — redirect one"
            elif score>=0.90: rec="🟠 Strong duplicate — consolidate"
            elif score>=0.80: rec="🟡 High overlap — review & merge"
            else:             rec="🔵 Similar topic"
            if   sa>sb*1.5:   keep="Keep A (traffic)"
            elif sb>sa*1.5:   keep="Keep B (traffic)"
            elif wa>wb*1.5:   keep="Keep A (content)"
            elif wb>wa*1.5:   keep="Keep B (content)"
            else:             keep="Toss-up"
            pair_rows.append({
                "score":score,"rec":rec,"keep":keep,
                "url_a":pair.get("url_a",""),"title_a":pair.get("title_a",""),
                "sess_a":sa,"words_a":wa,"mod_a":ma.get("modified",""),
                "url_b":pair.get("url_b",""),"title_b":pair.get("title_b",""),
                "sess_b":sb,"words_b":wb,"mod_b":mb.get("modified",""),
            })

    # ── Nav ────────────────────────────────────────────────────
    nav_rows = []
    if menus:
        for m in menus:
            nav_rows.append({"menu":m.get("menu_name",""),"depth":m.get("depth",0),
                "label":m.get("label",""),"url":m.get("url",""),"parent":m.get("parent_text","")})
    else:
        nav_items = sorted([p for p in pages if p.get("type")=="nav_menu_item"],key=lambda x:x.get("menu_order",0))
        id_title  = {p.get("wp_id"):p.get("title","") for p in nav_items}
        for p in nav_items:
            pt = id_title.get(p.get("parent_id")) if p.get("parent_id") else ""
            nav_rows.append({"menu":"WP Menu (API)","depth":1 if p.get("parent_id") else 0,
                "label":p.get("title",""),"url":p.get("url",""),"parent":pt or ""})

    # Replace </ with <\/ so </script> in page text can't close the HTML script tag
    def _jsafe(obj):
        s = _j.dumps(obj, ensure_ascii=False)
        return (s.replace("&", "\\u0026")
                 .replace("<", "\\u003c")
                 .replace(">", "\\u003e")
                 .replace("\u2028", "\\u2028")   # ← add these two
                 .replace("\u2029", "\\u2029"))  # ← add these two



    inv_json  = _jsafe(inv_rows)
    text_json = _jsafe(text_map)
    pair_json = _jsafe(pair_rows)
    nav_json  = _jsafe(nav_rows)

    # ── Data for the Prices / Phones / AI Facts tabs ──────────────
    def _views(pg):
        try:
            return int(float(pg.get("pageviews_lifetime", 0) or 0))
        except (TypeError, ValueError):
            return 0
    from urllib.parse import unquote as _unq, urlparse as _urlp
    _pdfmap = {}
    for pg in pages:
        _lks = list(pg.get("internal_links", []) or []) + [l for l in (pg.get("external_links", []) or [])
                                                          if "franketobeyjones" in str(l).lower()]
        for lk in _lks:
            if str(lk).lower().endswith(".pdf"):
                _pdfmap.setdefault(str(lk).rstrip("/"), set()).add(pg.get("url", ""))
    extra = {
        "pdfs": [{"u": u, "f": _unq(_urlp(u).path.split("/")[-1]), "n": sorted(v)[:120]}
                 for u, v in sorted(_pdfmap.items())],
        "prices": [{"u": pg.get("url", ""), "t": pg.get("title", ""), "ty": pg.get("type", ""),
                    "tag": m.get("tag", ""), "x": m.get("text", ""), "c": (m.get("context", "") or "")[:240],
                    "v": _views(pg), "s": pg.get("suggest", "")}
                   for pg in pages for m in pg.get("price_matches", [])],
        "phones": [{"number": n.get("number", ""), "status": n.get("status", ""), "known_as": n.get("known_as", ""),
                    "forwards_to": n.get("forwards_to", ""), "mentions": n.get("mentions", 0), "pages": n.get("pages", 0),
                    "total_views": n.get("total_views", 0), "urls": n.get("urls", [])[:60], "ctx": n.get("contexts", [])[:3]}
                   for n in _PHONE_NUMBERS],
        "facts": [{"fact": f.get("fact", ""), "imp": f.get("importance", ""), "wrong": f.get("wrong", 0),
                   "models": f.get("models", ""), "pw": f.get("pages_wrong", []), "pr": f.get("pages_right", []),
                   "none": bool(f.get("right_value_nowhere")), "todo": f.get("what_to_do", "")}
                  for f in _AI_FACTS],
    }
    extra_json = _jsafe(extra)
    html = _build_template(site_url, generated, ga_start, ga_end, inv_json, text_json, pair_json, nav_json)
    assert "__EXTRA__" in html
    html = html.replace("__EXTRA__", extra_json, 1)
    _rd = next((p.get("recent_days") for p in pages if p.get("recent_days")), None)
    html = html.replace("__RECENT_DAYS__", str(_rd) if _rd else "recent")
    return html, inv_json, text_json, pair_json, nav_json


def _build_template(site_url, generated, ga_start, ga_end, inv_json, text_json, pair_json, nav_json):
    html = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>FTJ Site Audit</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:Arial,sans-serif;font-size:13px;background:#f0f2f5;color:#222;padding-bottom:56px}
/* sticky chrome */
#chrome{position:sticky;top:0;z-index:200;box-shadow:0 2px 8px rgba(0,0,0,.3)}
#header{background:#1F3864;color:#fff;padding:10px 20px;display:flex;align-items:center;gap:12px}
#header h1{font-size:16px;font-weight:bold;flex:1}
#header .sub{font-size:10px;opacity:.65}
.hbtn{padding:5px 12px;border:1px solid rgba(255,255,255,.4);border-radius:4px;font-size:11px;
      cursor:pointer;background:rgba(255,255,255,.1);color:#fff}
.hbtn:hover{background:rgba(255,255,255,.2)}
.hbtn-red{border-color:#e74c3c;background:#c0392b}.hbtn-red:hover{background:#e74c3c}
#tabs{background:#163060;display:flex;padding:0;overflow-x:auto}
.tab{padding:13px 0;cursor:pointer;color:rgba(255,255,255,.6);font-size:13px;font-weight:700;
     border-bottom:3px solid transparent;white-space:nowrap;user-select:none;transition:all .15s;
     flex:1;text-align:center;letter-spacing:.01em}
.tab:hover{color:rgba(255,255,255,.9);background:rgba(255,255,255,.07)}
.tab.active{color:#fff;border-bottom-color:#5B9BD5;background:rgba(255,255,255,.12)}
.tab .tc{display:inline-block;background:rgba(255,255,255,.2);border-radius:8px;
         padding:1px 6px;font-size:10px;margin-left:4px}
#controls{background:#fff;border-bottom:2px solid #dde;padding:8px 14px;display:flex;gap:8px;flex-wrap:wrap;align-items:center}
#controls input{padding:6px 10px;border:1px solid #ccc;border-radius:4px;font-size:12px;width:220px}
select{padding:5px 8px;border:1px solid #ccc;border-radius:4px;font-size:12px;background:#fff}
.legend{display:flex;gap:5px;align-items:center;font-size:10px;color:#555}
.leg{width:11px;height:11px;border-radius:2px;flex-shrink:0}
/* sel-bar — lives above the table inside the panel, not in sticky chrome */
#sel-bar{background:#e8f4fd;border:1px solid #bee3f8;border-radius:6px;padding:6px 12px;
         font-size:11px;display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:8px}
#sel-bar strong{color:#1F3864}
.sbtn{padding:3px 10px;border-radius:4px;font-size:11px;cursor:pointer;border:1px solid}
.sbtn-keep{background:#d4edda;color:#155724;border-color:#c3e6cb}.sbtn-keep:hover{background:#c3e6cb}
.sbtn-dismiss{background:#f8d7da;color:#721c24;border-color:#f5c6cb}.sbtn-dismiss:hover{background:#f5c6cb}
.sbtn-clear{background:#e2e3e5;color:#383d41;border-color:#d6d8db}.sbtn-clear:hover{background:#d6d8db}
/* quick filters — now inline within #controls */
.qf{padding:2px 9px;border-radius:10px;font-size:11px;cursor:pointer;border:1px solid #ccc;
    background:#fff;white-space:nowrap;transition:all .15s}
.qf:hover,.qf.active{background:#1F3864;color:#fff;border-color:#1F3864}
/* content */
#content{padding:12px 16px}
.panel{display:none}.panel.active{display:block}
/* stats strip — single compact summary row */
#stats-strip{display:flex;gap:0;flex-wrap:wrap;margin-bottom:8px;background:#fff;
  border-radius:6px;box-shadow:0 1px 3px rgba(0,0,0,.08);overflow:hidden}
.ss-item{padding:5px 14px;font-size:11px;cursor:pointer;border-right:1px solid #eee;
  white-space:nowrap;display:flex;align-items:center;gap:5px;transition:background .12s}
.ss-item:last-child{border-right:none}
.ss-item:hover,.ss-item.ss-active{background:#f0f4ff}
.ss-n{font-weight:bold;font-size:14px;color:#1F3864;line-height:1}
.ss-l{color:#777;font-size:10px;margin-top:1px}
.ss-item.ss-warn .ss-n{color:#e74c3c}
.ss-item.ss-info .ss-n{color:#27ae60}
.ss-item.ss-art  .ss-n{color:#e67e22}
/* table */
#tbl-wrap{max-height:calc(100vh - 335px);overflow-y:auto;overflow-x:auto;border-radius:6px}
table{border-collapse:collapse;width:100%;background:#fff;min-width:1000px}
th{background:#1F3864;color:#fff;padding:7px 9px;text-align:left;font-size:11px;font-weight:bold;
   position:sticky;top:0;cursor:pointer;user-select:none;white-space:nowrap;z-index:2}
th:hover{background:#2E75B6}
td{padding:5px 8px;border-bottom:1px solid #eee;vertical-align:top;font-size:11px}
tr:hover td{background:#f0f4ff!important}
th.sortable{cursor:pointer;user-select:none}
th.sortable:hover{background:#2c4a82}
.sarrow{font-size:10px;margin-left:3px}
tr.selected td{background:#dceeff!important}
tr.kept-row td{background:#f0fff4!important}
tr.dismissed-row{display:none}
tr.artifact-row td{opacity:.55}
a{color:#1155cc;text-decoration:none}a:hover{text-decoration:underline}
.badge{display:inline-block;padding:1px 5px;border-radius:8px;font-size:10px;font-weight:bold}
.bp{background:#C6EFCE;color:#276221}.bd{background:#FFEB9C;color:#7d6608}
.bpr{background:#FFC7CE;color:#9c0006}.bt{background:#e0e0e0;color:#555}
.ba{background:#fde8c8;color:#874d00}
/* date age */
.dc{display:inline-block;padding:2px 6px;border-radius:3px;font-size:11px}
.da0{background:rgba(59,130,246,.35);color:#1e3a5f}.da1{background:rgba(34,197,94,.35);color:#14532d}
.da2{background:rgba(234,179,8,.4);color:#713f12}.da3{background:rgba(249,115,22,.4);color:#7c2d12}
.da4{background:rgba(239,68,68,.4);color:#7f1d1d}.da5{background:rgba(80,80,80,.5);color:#f0f0f0}
/* row action btns */
.rbtn{border:none;border-radius:3px;padding:2px 6px;cursor:pointer;font-size:10px;margin:0 1px}
.rbtn-k{background:#d4edda;color:#155724}.rbtn-k:hover{background:#b8e0c0}
.rbtn-d{background:#f8d7da;color:#721c24}.rbtn-d:hover{background:#f0b8bc}
.rbtn-t{background:#1F3864;color:#fff}.rbtn-t:hover{background:#2E75B6}
/* notice */
.notice{background:#fff3cd;border:1px solid #ffc107;border-radius:6px;padding:7px 12px;
        font-size:11px;color:#664d03;margin-bottom:10px;display:flex;justify-content:space-between;align-items:center;gap:8px}
/* drawer */
#drawer{position:fixed;top:0;right:-560px;width:540px;height:100vh;background:#fff;
        box-shadow:-4px 0 24px rgba(0,0,0,.2);z-index:1000;transition:right .25s ease;display:flex;flex-direction:column}
#drawer.open{right:0}
#dhdr{background:#1F3864;color:#fff;padding:12px 16px;display:flex;justify-content:space-between;align-items:flex-start;gap:8px;flex-shrink:0}
#dhdr .dt{font-size:13px;font-weight:bold;line-height:1.4}
#dhdr .du{font-size:10px;opacity:.8;word-break:break-all;margin-top:2px}
#dclose{background:none;border:none;color:#fff;font-size:22px;cursor:pointer;line-height:1;flex-shrink:0;padding:0 4px}
#dmeta{padding:7px 16px;background:#f4f6f9;border-bottom:1px solid #ddd;font-size:11px;display:flex;gap:12px;flex-wrap:wrap;flex-shrink:0}
#dnotes{padding:8px 16px;border-bottom:1px solid #eee;flex-shrink:0}
#dnotes label{font-size:10px;color:#666;display:block;margin-bottom:4px}
#dnotes textarea{width:100%;border:1px solid #ccc;border-radius:4px;padding:6px;font-size:11px;resize:vertical;min-height:52px}
#dbody{flex:1;overflow-y:auto;padding:16px;font-size:12px;line-height:1.8;color:#333;white-space:pre-wrap;word-break:break-word}
#overlay{display:none;position:fixed;inset:0;background:rgba(0,0,0,.15);z-index:999}
#overlay.open{display:block}
/* sim */
.rec-r{color:#9c0006;font-weight:bold}.rec-o{color:#b45309;font-weight:bold}.rec-y{color:#713f12}.rec-b{color:#1e3a5f}
.keep-tag{background:#e0e7ff;color:#3730a3;padding:1px 6px;border-radius:3px;font-size:10px}
/* nav tree */
.nav-sec{background:#fff;border-radius:8px;padding:12px 16px;margin-bottom:12px;box-shadow:0 1px 4px rgba(0,0,0,.08)}
.nav-sec h3{font-size:12px;font-weight:bold;color:#1F3864;margin-bottom:8px;padding-bottom:5px;border-bottom:1px solid #eee}
.tree-row{display:flex;align-items:center;padding:3px 0;font-size:11px}
.tree-row a{color:#1155cc}.tree-row .url-hint{color:#aaa;font-size:10px;margin-left:8px}
/* nav sub-tabs */
.stab-bar{display:flex;border-bottom:2px solid #dde;margin-bottom:12px;background:#f4f6f9;border-radius:6px 6px 0 0;overflow:hidden}
.stab{padding:9px 20px;cursor:pointer;font-size:12px;font-weight:600;color:#666;border-bottom:2px solid transparent;margin-bottom:-2px;transition:all .15s}
.stab:hover{color:#1F3864;background:rgba(31,56,100,.06)}
.stab.active{color:#1F3864;border-bottom-color:#2E75B6;background:#fff}
.sub-panel{display:none}.sub-panel.active{display:block}
/* remap helper */
.remap-node{display:flex;align-items:center;gap:8px;padding:5px 8px;font-size:11px;border-bottom:1px solid #f0f0f0}
.remap-node.missing{background:#fff5f5;border-left:3px solid #e74c3c;padding-left:8px;color:#9c0006;font-style:italic}
.remap-node.kept{background:#f0fff4;border-left:3px solid #27ae60;padding-left:8px}
.remap-node.dismissed{background:#fff8f8;border-left:3px solid #e74c3c;opacity:.6}
.remap-slug{border:1px solid #ccc;border-radius:3px;padding:2px 6px;font-size:11px;width:300px;font-family:monospace;color:#1F3864}
.remap-slug:focus{border-color:#2E75B6;outline:none;background:#f0f8ff}
.remap-orig{color:#aaa;font-size:10px;margin-left:4px;text-decoration:line-through}
.orphan-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:8px;margin-top:8px}
.oc{background:#fff;border-radius:6px;padding:9px 12px;font-size:11px;box-shadow:0 1px 3px rgba(0,0,0,.08);border-left:4px solid #e74c3c}
.oc.has-t{border-left-color:#f39c12}.oc.art{border-left-color:#95a5a6}
.oc-r{font-size:10px;color:#888;margin-top:3px}
/* keeper/dismissed list */
.decision-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:8px;margin-top:8px}
.dec-card{background:#fff;border-radius:6px;padding:10px 14px;font-size:11px;box-shadow:0 1px 3px rgba(0,0,0,.08);border-left:4px solid #27ae60;position:relative}
.dec-card.dis{border-left-color:#e74c3c}
.dec-card .dc-title{font-weight:bold;margin-bottom:2px}
.dec-card .dc-url{color:#1155cc;font-size:10px;word-break:break-all}
.dec-card .dc-note{color:#666;font-size:10px;margin-top:4px;font-style:italic}
.dec-card .dc-undo{position:absolute;top:8px;right:10px;background:none;border:1px solid #ccc;border-radius:3px;padding:1px 6px;font-size:10px;cursor:pointer}
/* drawer media section */
#dmedia{padding:10px 16px;border-bottom:1px solid rgba(255,255,255,.12)}
#dmedia .dm-label{font-size:10px;font-weight:bold;color:rgba(255,255,255,.5);text-transform:uppercase;letter-spacing:.06em;margin-bottom:6px}
.dm-thumbs{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}
.dm-thumb{width:72px;height:56px;object-fit:cover;border-radius:4px;border:1px solid rgba(255,255,255,.15);cursor:pointer;transition:opacity .15s}
.dm-thumb:hover{opacity:.8}
.dm-video-list{display:flex;flex-direction:column;gap:4px}
.dm-video-list a{color:#7ec8f8;font-size:10px;word-break:break-all;text-decoration:none}
.dm-video-list a:hover{text-decoration:underline}
.dm-none{color:rgba(255,255,255,.3);font-size:10px;font-style:italic}
/* bottom bar */
#bbar{position:fixed;bottom:0;left:0;right:0;background:#1F3864;color:#fff;padding:7px 16px;
      display:flex;align-items:center;gap:12px;font-size:11px;z-index:300;box-shadow:0 -2px 8px rgba(0,0,0,.2)}
#bbar span{opacity:.7}
</style>
</head>
<body>
<div id="chrome">
<div id="header">
  <div>
    <div class="sub">""" + site_url + """ &nbsp;·&nbsp; Generated """ + generated + """</div>
    <h1>FTJ Site Audit Dashboard</h1>
  </div>
  <button class="hbtn" onclick="showDismissed()" id="btn-show-dismissed">👁 Show dismissed</button>
  <button class="hbtn" onclick="exportKept()">⬇ Export kept/selected</button>
  <button class="hbtn" onclick="exportDecisions()">⬇ Export all decisions</button>
  <label class="hbtn" style="cursor:pointer">⬆ Import <input type="file" accept=".csv" onchange="importDecisions(event)" style="display:none" /></label>
  <button class="hbtn hbtn-red" onclick="clearAll()">🗑 Clear all</button>
</div>
<div id="tabs">
  <div class="tab active" onclick="switchTab('inventory',this)">📋 URL Inventory <span class="tc" id="tc-inv">0</span></div>
  <div class="tab" onclick="switchTab('similar',this)">🔄 Similar Pages <span class="tc" id="tc-sim">0</span></div>
  <div class="tab" onclick="switchTab('keeper',this)">✅ Keeper List <span class="tc" id="tc-keep">0</span></div>
  <div class="tab" onclick="switchTab('dismissed',this)">🗑 Dismissed <span class="tc" id="tc-dis">0</span></div>
  <div class="tab" onclick="switchTab('notkept',this)">📤 Not Kept <span class="tc" id="tc-nk">0</span></div>
  <div class="tab" onclick="switchTab('conflicts',this)">⚖ Conflicts <span class="tc" id="tc-cf">0</span></div>
  <div class="tab" onclick="switchTab('nav',this)">🗂 Navigation</div>
  <div class="tab" onclick="switchTab('remap',this)">🗺 Remap Helper</div>
  <div class="tab" onclick="switchTab('prices',this)">💲 Prices <span class="tc" id="tc-pr">0</span></div>
  <div class="tab" onclick="switchTab('phones',this)">☎ Phones <span class="tc" id="tc-ph">0</span></div>
  <div class="tab" onclick="switchTab('aifacts',this)">🤖 AI Facts <span class="tc" id="tc-af">0</span></div>
  <div class="tab" onclick="switchTab('pdfs',this)">📄 PDFs <span class="tc" id="tc-pd">0</span></div>
  <div class="tab" onclick="switchTab('edits',this)">✏️ Text edits <span class="tc" id="tc-te">0</span></div>
</div>
<div id="controls">
  <input type="text" id="search" placeholder="Search URLs, titles, text…" oninput="filterTable()" />
  <select id="status-f" onchange="filterTable()"><option value="">All statuses</option>
    <option>publish</option><option>draft</option><option>private</option><option>trash</option></select>
  <select id="type-f" onchange="filterTable()"><option value="">All types</option></select>
  <select id="artifact-f" onchange="filterTable()">
    <option value="">All (incl. artifacts)</option>
    <option value="real">Real pages only</option>
    <option value="artifact">Artifacts only</option>
  </select>
  <label style="font-size:11px;white-space:nowrap" title="Combine with any other filter, e.g. Has Price + Kept only">
    <input type="checkbox" id="kept-only" onchange="filterTable();if(currentPanel==='phones')renderPhones();if(currentPanel==='aifacts')renderFacts()" /> ⭐ Kept only</label>
  <div class="legend" id="dl">
    <b style="font-size:10px">Modified:</b>
    <span class="leg" style="background:rgba(59,130,246,.5)"></span><span>≤3mo</span>
    <span class="leg" style="background:rgba(34,197,94,.5)"></span><span>≤6mo</span>
    <span class="leg" style="background:rgba(234,179,8,.5)"></span><span>≤12mo</span>
    <span class="leg" style="background:rgba(249,115,22,.5)"></span><span>≤18mo</span>
    <span class="leg" style="background:rgba(239,68,68,.5)"></span><span>≤24mo</span>
    <span class="leg" style="background:rgba(80,80,80,.5)"></span><span>24mo+</span>
  </div>
  <span id="qfilters" style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;margin-left:6px">
    <button class="qf" id="qf-orphan" onclick="quickFilter('orphan')">🔍 Orphans <span id="qfc-orphan"></span></button>
    <button class="qf" id="qf-blog" onclick="quickFilter('blog')">📝 Posts <span id="qfc-blog"></span></button>
    <button class="qf" id="qf-notraffic" onclick="quickFilter('notraffic')">📉 No Traffic <span id="qfc-notraffic"></span></button>
    <button class="qf" id="qf-migrate" onclick="quickFilter('migrate')">✅ Migrate <span id="qfc-migrate"></span></button>
    <button class="qf" id="qf-archive" onclick="quickFilter('archive')">❌ Archive <span id="qfc-archive"></span></button>
    <button class="qf" id="qf-kept" onclick="quickFilter('kept')">⭐ Kept <span id="qfc-kept"></span></button>
    <button class="qf" id="qf-price" onclick="quickFilter('price')">💲 Has Price <span id="qfc-price"></span></button>
    <button class="qf" id="qf-living" onclick="quickFilter('living')">🏠 Living-Cost $ <span id="qfc-living"></span></button>
    <button class="qf" id="qf-scut" onclick="quickFilter('scut')">✂ Suggest Cut <span id="qfc-scut"></span></button>
    <button class="qf" id="qf-skeep" onclick="quickFilter('skeep')">✔ Suggest Keep <span id="qfc-skeep"></span></button>
    <button class="qf" id="qf-sreview" onclick="quickFilter('sreview')">🔎 Needs Review <span id="qfc-sreview"></span></button>
    <button class="qf" id="qf-unkphone" onclick="quickFilter('unkphone')">☎ Unknown Phone <span id="qfc-unkphone"></span></button>
    <button class="qf" id="qf-aicited" onclick="quickFilter('aicited')">🤖 AI-cited <span id="qfc-aicited"></span></button>
    <button class="qf" id="qf-sredirect" onclick="quickFilter('sredirect')">↪ Suggest Redirect <span id="qfc-sredirect"></span></button>
    <button class="qf" id="qf-stopped" onclick="quickFilter('stopped')">⏹ Traffic Stopped <span id="qfc-stopped"></span></button>
    <button class="qf" id="qf-quiet" onclick="quickFilter('quiet')">💤 Quiet lately <span id="qfc-quiet"></span></button>
    <button class="qf" id="qf-fading" onclick="quickFilter('fading')">📉 Fading / Declining <span id="qfc-fading"></span></button>
    <button class="qf" id="qf-active" onclick="quickFilter('active')">📈 Active <span id="qfc-active"></span></button>
  </span>
  <span id="row-count" style="margin-left:auto;font-size:11px;color:#666"></span>
</div>
<div id="kpibar" style="padding:6px 14px;background:#f4f7ff;border-bottom:1px solid #d6def5;font-size:12px;display:flex;flex-direction:column;gap:5px">
  <div style="display:flex;flex-wrap:wrap;gap:4px 16px;align-items:center;background:#eaf8ee;border-radius:5px;padding:3px 8px">
    <b style="color:#1e7a3a">✔ KEEP KPIs</b>
    <span id="kpi-keep-controls" style="display:flex;flex-wrap:wrap;gap:4px 16px;align-items:center"></span>
    <label>Match <select id="kpi-kmode" onchange="kpiChanged()"><option value="any">ANY ticked</option><option value="all">ALL ticked</option></select></label>
  </div>
  <div style="display:flex;flex-wrap:wrap;gap:4px 16px;align-items:center;background:#fdeeea;border-radius:5px;padding:3px 8px">
    <b style="color:#b3261e">✖ REMOVE KPIs</b>
    <span id="kpi-remove-controls" style="display:flex;flex-wrap:wrap;gap:4px 16px;align-items:center"></span>
    <label>Match <select id="kpi-rmode" onchange="kpiChanged()"><option value="any">ANY ticked</option><option value="all">ALL ticked</option></select></label>
  </div>
  <div style="display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center">
    <span style="color:#666">KPIs only filter - nothing is decided until you press a button.</span>
    <span>Show:</span>
    <select id="kpi-show" onchange="kpiChanged()" style="display:none">
      <option value="auto">Auto (keep ticked: keep matches · remove ticked: remove matches · both: removable pages no keep KPI saves)</option>
      <option value="km">Pages meeting the ticked KEEP KPIs</option>
      <option value="km_not_rm">Keep matches with no remove KPI (clean keeps)</option>
      <option value="rm">Pages meeting the ticked REMOVE KPIs</option>
      <option value="rm_not_km">Remove matches that no keep KPI saves (safe to dismiss)</option>
      <option value="both">Conflicts: meet a keep AND a remove KPI</option>
      <option value="neither">Meet neither</option>
      <option value="not_km">Do NOT meet the ticked keep KPIs</option></select>
    <span id="kpi-seg" style="display:inline-flex;border:1px solid #99a;border-radius:5px;overflow:hidden"></span>
    <button onclick="kpiSwap()" style="padding:2px 10px;cursor:pointer" title="Flip between the keep view and the remove view, keeping the same ticks">⇄ Swap keep / remove view</button>
    <button onclick="bulkMark('keep')" style="padding:2px 10px;cursor:pointer" title="Marks every undecided page in the current view as Keep">✅ Keep all shown (undecided)</button>
    <button onclick="bulkMark('dismiss')" style="padding:2px 10px;cursor:pointer" title="Marks every undecided page in the current view as Dismissed (they stay listed on the Not Kept tab)">🗑 Dismiss all shown (undecided)</button>
    <button class="undo-btn" onclick="undoBulk()" style="padding:2px 10px;cursor:pointer;background:#fff7e0;border:1px solid #e0c060">↩ Undo last bulk action</button>
    <label title="A page that meets any ticked KEEP KPI is never dismissed in bulk, whatever remove KPIs it also hits. Pages already marked Keep are never touched either way."><input type="checkbox" id="kpi-tie" checked onchange="kpiChanged()" /> 🤝 Tie goes to keeper</label>
    <button onclick="dismissNotKept()" style="padding:2px 10px;cursor:pointer" title="Dismisses every page that is not on the Keep list. Kept pages are never touched. Undo is available.">🗑 Dismiss everything not kept</button>
    <span id="kpi-summary" style="color:#223;font-weight:bold"></span>
  </div>
</div>
</div><!-- #chrome -->

<!-- Drawer -->
<div id="overlay" onclick="closeDrawer()"></div>
<div id="drawer">
  <div id="dhdr">
    <div><div class="dt" id="d-title"></div>
    <div class="du"><a id="d-url" href="#" target="_blank" style="color:rgba(255,255,255,.8)"></a></div></div>
    <button id="dclose" onclick="closeDrawer()">✕</button>
  </div>
  <div id="dmeta"></div>
  <div id="dmedia"></div>
  <div id="dprice" style="padding:0 18px"></div>
  <div id="dnotes"><label>📝 Notes (auto-saved)</label>
    <textarea id="d-note-ta" placeholder="Add notes about this page…" oninput="saveNote(this)"></textarea>
  </div>
  <div id="dbody"></div>
</div>

<div id="content">

<!-- URL INVENTORY -->
<div id="panel-inventory" class="panel active">
  <div id="stats-strip"></div>
  <div id="bold-notice" class="notice" style="display:none">
    ⚠ <b>bold-timeline</b> entries are decade-slide plugin components, not real pages.
    <button onclick="document.getElementById('artifact-f').value='real';filterTable()"
      style="background:#ffc107;border:none;padding:3px 10px;border-radius:4px;cursor:pointer;font-size:11px">Show pages only</button>
    <button onclick="this.parentElement.style.display='none'" style="background:none;border:none;cursor:pointer;font-size:18px">✕</button>
  </div>
  <div id="sel-bar">
    <span>Selected: <strong id="sel-n">0</strong></span>
    <span>Sessions (sel): <strong id="sel-sess">0</strong></span>
    <span>Kept: <strong id="kept-n">0</strong></span>
    <span>Dismissed: <strong id="dis-n">0</strong></span>
    <button class="sbtn sbtn-keep" onclick="bulkKeep()">✅ Keep selected</button>
    <button class="sbtn sbtn-dismiss" onclick="bulkDismiss()">🗑 Dismiss selected</button>
    <button class="sbtn sbtn-clear" onclick="clearSel()">✕ Clear selection</button>
    <button class="sbtn undo-btn" onclick="undoBulk()" style="background:#fff7e0;border:1px solid #e0c060">↩ Undo last bulk action</button>
    <button class="sbtn" style="background:#eef;border:1px solid #99c" onclick="applySuggestions()" title="Mark every undecided page that has a Keep or Cut suggestion">✨ Apply suggestions</button>
  </div>
  <div id="tbl-wrap">
  <table>
    <thead><tr>
      <th style="width:24px"><input type="checkbox" id="sel-all" onchange="selAll(this.checked)" title="Select all visible" /></th>
      <th style="width:22px">#</th>
      <th style="width:64px"></th>
      <th onclick="sortInv(3)">URL ↕</th>
      <th onclick="sortInv(4)">Title ↕</th>
      <th onclick="sortInv(5)">Type ↕</th>
      <th onclick="sortInv(6)">Status ↕</th>
      <th onclick="sortInv(7)">Grade ↕</th>
      <th onclick="sortInv(8)">Created ↕</th>
      <th onclick="sortInv(9)">Modified ↕</th>
      <th onclick="sortInv(10)">Words ↕</th>
      <th onclick="sortInv(11)">Images ↕</th>
      <th onclick="sortInv(12)">Sessions """ + ga_start + """–""" + ga_end + """ ↕</th>
      <th onclick="sortInv(13)" title="Lifetime page views for this URL, including views recorded under old URLs that redirect here">Views (total) ↕</th>
      <th onclick="sortInv(14)" title="Average engagement time per active user, from GA4">Time on site (s) ↕</th>
      <th onclick="sortInv(15)" title="Views in the recent window (the last __RECENT_DAYS__ days) / views in the 12-month window">Recent / 12-mo views ↕</th>
      <th onclick="sortInv(16)" title="Is the traffic still coming? Recent daily rate compared with the page's own historic daily rate">Traffic now ↕</th>
      <th onclick="sortInv(17)" title="Views per day since publish">Views/Day ↕</th>
      <th onclick="sortInv(18)" title="Percentile rank of Views/Day among posts">Blog Grade ↕</th>
      <th onclick="sortInv(19)">Diagnosis ↕</th>
      <th onclick="sortInv(20)" title="Views already included in Views (total) that were recorded under OLD URLs which redirect to this page">of which old-URL ↕</th>
      <th onclick="sortInv(21)" title="Price mentions found on the page">$ Mentions ↕</th>
      <th onclick="sortInv(22)" title="Has rent / community fee / care-level pricing">Living $ ↕</th>
      <th onclick="sortInv(23)">Price Tags ↕</th>
      <th onclick="sortInv(24)" title="Worst grade from the pages-with-known-errors list">Error Grade ↕</th>
      <th onclick="sortInv(25)" title="Marked x: not to be transferred, needs redirect">Not To Transfer ↕</th>
      <th onclick="sortInv(26)" title="Phone numbers on the page that are not in the known-numbers sheet">Unknown Phone ↕</th>
      <th onclick="sortInv(27)" title="Rule-based suggestion: Cut > Keep > Review">Suggested ↕</th>
      <th onclick="sortInv(28)">Why ↕</th>
      <th onclick="sortInv(29)" title="How many AI answers cited this page (AI accuracy report)">AI Cited ↕</th>
      <th onclick="sortInv(30)" title="Wrong statements the AI assistants made that trace to this page">AI Wrong ↕</th>
      <th onclick="sortInv(31)" title="Share of this page's statements that were wrong">AI Err % ↕</th>
    </tr></thead>
    <tbody id="inv-body"></tbody>
  </table>
  </div>
</div>

<!-- SIMILAR PAGES -->
<div id="panel-similar" class="panel">
  <p style="font-size:11px;color:#555;margin-bottom:8px">💡 Score 1.0 = identical text. Auto-recommendation based on traffic & word count.</p>
  <div id="tbl-wrap-sim">
  <table>
    <thead><tr>
      <th>Score</th><th>Recommendation</th><th>Keep</th>
      <th>URL A</th><th>Title A</th><th>Sess A</th><th>Words A</th><th>Mod A</th>
      <th>URL B</th><th>Title B</th><th>Sess B</th><th>Words B</th><th>Mod B</th>
    </tr></thead>
    <tbody id="sim-body"></tbody>
  </table>
  </div>
</div>

<!-- CONFLICTS -->
<div id="panel-conflicts" class="panel">
  <div style="margin-bottom:6px;display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <b>Pages that meet both a keep KPI and a remove KPI</b>
    <select id="cf-state" onchange="renderConflicts()"><option value="open">Unresolved only</option><option value="all">All conflicts</option></select>
    <input id="cf-q" placeholder="Search page or title…" oninput="renderConflicts()" style="width:220px" />
    <button onclick="cfBulk('keep')" style="padding:2px 10px;cursor:pointer">✅ Keep all unresolved shown</button>
    <button onclick="cfBulk('dismiss')" style="padding:2px 10px;cursor:pointer">🗑 Dismiss all unresolved shown</button>
    <span id="cf-count" style="font-size:11px;color:#666"></span>
  </div>
  <p style="font-size:11px;color:#555;margin:0 0 6px"><span id="cf-ticks"></span><br>Last step of the clean-up: after the bulk Keep / Dismiss passes, settle the pages the KPIs disagree about. Press <b>Keep</b> or <b>Dismiss</b> on each row (press the lit button again to undo). The two columns show which keep KPIs and which remove KPIs the page hit.</p>
  <div style="max-height:calc(100vh - 250px);overflow:auto"><table><thead><tr>
    <th>Decide</th><th class="sortable" data-t="cf" data-k="page" onclick="sortBy('cf','page')">Page<span class="sarrow"></span></th><th class="sortable" data-t="cf" data-k="keepk" onclick="sortBy('cf','keepk')" style="color:#9be7b0">Keep KPIs met<span class="sarrow"></span></th><th class="sortable" data-t="cf" data-k="remk" onclick="sortBy('cf','remk')" style="color:#ffb4a8">Remove KPIs met<span class="sarrow"></span></th><th class="sortable" data-t="cf" data-k="views" onclick="sortBy('cf','views')">Views (whole export)<span class="sarrow"></span></th><th class="sortable" data-t="cf" data-k="year" onclick="sortBy('cf','year')">Last 12 mo<span class="sarrow"></span></th><th class="sortable" data-t="cf" data-k="traffic" onclick="sortBy('cf','traffic')">Traffic now<span class="sarrow"></span></th><th class="sortable" data-t="cf" data-k="modified" onclick="sortBy('cf','modified')">Modified<span class="sarrow"></span></th><th class="sortable" data-t="cf" data-k="money" onclick="sortBy('cf','money')">$<span class="sarrow"></span></th><th class="sortable" data-t="cf" data-k="suggest" onclick="sortBy('cf','suggest')">Suggested<span class="sarrow"></span></th><th class="sortable" data-t="cf" data-k="state" onclick="sortBy('cf','state')">Decision<span class="sarrow"></span></th>
  </tr></thead><tbody id="cf-body"></tbody></table></div>
</div>

<!-- NOT KEPT -->
<div id="panel-notkept" class="panel">
  <div style="margin-bottom:8px;display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <b>Everything that is not marked Keep</b>
    <select id="nk-state" onchange="renderNotKept()"><option value="">Undecided + Dismissed</option><option value="undecided">Undecided only</option><option value="dismissed">Dismissed only</option></select>
    <select id="nk-type" onchange="renderNotKept()"><option value="">All types</option><option>page</option><option>post</option></select>
    <input id="nk-q" placeholder="Search page, title or note…" oninput="renderNotKept()" style="width:240px" />
    <span id="nk-count" style="font-size:11px;color:#666"></span>
    <button onclick="dismissNotKept()" style="padding:2px 10px;cursor:pointer" title="Moves every undecided page here to Dismissed. Kept pages are never touched.">🗑 Dismiss everything not kept</button>
  </div>
  <p style="font-size:11px;color:#555;margin:0 0 6px">Clean-up view: scan what is being left behind and press <b>✅ Keep</b> on anything that should be moved back. Nothing here is deleted - pages that stay off the Keep list are the ones to redirect or retire.</p>
  <div style="max-height:calc(100vh - 230px);overflow:auto"><table><thead><tr>
    <th></th><th class="sortable" data-t="nk" data-k="page" onclick="sortBy('nk','page')">Page<span class="sarrow"></span></th><th class="sortable" data-t="nk" data-k="type" onclick="sortBy('nk','type')">Type<span class="sarrow"></span></th><th class="sortable" data-t="nk" data-k="views" onclick="sortBy('nk','views')">Views (whole export)<span class="sarrow"></span></th><th class="sortable" data-t="nk" data-k="year" onclick="sortBy('nk','year')">Last 12 mo<span class="sarrow"></span></th><th class="sortable" data-t="nk" data-k="recent" onclick="sortBy('nk','recent')">Recent window<span class="sarrow"></span></th><th class="sortable" data-t="nk" data-k="traffic" onclick="sortBy('nk','traffic')">Traffic now<span class="sarrow"></span></th><th class="sortable" data-t="nk" data-k="modified" onclick="sortBy('nk','modified')">Modified<span class="sarrow"></span></th><th class="sortable" data-t="nk" data-k="money" onclick="sortBy('nk','money')">$<span class="sarrow"></span></th><th class="sortable" data-t="nk" data-k="suggest" onclick="sortBy('nk','suggest')">Suggested<span class="sarrow"></span></th><th class="sortable" data-t="nk" data-k="state" onclick="sortBy('nk','state')">State<span class="sarrow"></span></th><th>Redirect to (new path)</th><th class="sortable" data-t="nk" data-k="note" onclick="sortBy('nk','note')">Note / why<span class="sarrow"></span></th>
  </tr></thead><tbody id="nk-body"></tbody></table></div>
</div>

<!-- PDFS -->
<div id="panel-pdfs" class="panel">
  <div style="margin-bottom:6px;display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <b>PDFs linked from the old site</b>
    <select id="pd-dec" onchange="renderPdfs()"><option value="">Any decision</option><option>Undecided</option><option>Carry over</option><option>Drop</option></select>
    <select id="pd-use" onchange="renderPdfs()"><option value="">Linked from anywhere</option><option value="kept">Linked from a kept page</option><option value="nokept">Not linked from any kept page</option></select>
    <input id="pd-q" placeholder="Search file, path, note…" oninput="renderPdfs()" style="width:230px" />
    <button onclick="pdDropUnused()" style="padding:2px 10px;cursor:pointer" title="Marks every undecided PDF that no kept page links to as Drop">🗑 Drop undecided PDFs no kept page links to</button>
    <button onclick="pdUndo()" style="padding:2px 10px;cursor:pointer;background:#fff7e0;border:1px solid #e0c060">↩ Undo last bulk drop</button>
    <button onclick="exportPdfCsv()" style="padding:2px 10px;cursor:pointer">&darr; Export PDF decisions CSV</button>
    <span id="pd-count" style="font-size:11px;color:#666"></span>
  </div>
  <p style="font-size:11px;color:#555;margin:0 0 6px">Pages linking = how many pages on the old site link to the PDF; Kept pages = how many of those you have marked Keep. Typing a <b>target path</b> marks the PDF Carry over and adds a "page needed" entry (with this PDF as its source) in the Remap Helper. No traffic or date data exists for PDFs.</p>
  <div style="max-height:calc(100vh - 250px);overflow:auto"><table><thead><tr>
    <th class="sortable" data-t="pd" data-k="state" onclick="sortBy('pd','state')">Decide<span class="sarrow"></span></th>
    <th class="sortable" data-t="pd" data-k="file" onclick="sortBy('pd','file')">File<span class="sarrow"></span></th>
    <th class="sortable" data-t="pd" data-k="pages" onclick="sortBy('pd','pages')">Pages linking<span class="sarrow"></span></th>
    <th class="sortable" data-t="pd" data-k="kept" onclick="sortBy('pd','kept')">Kept pages<span class="sarrow"></span></th>
    <th>Linked from</th>
    <th class="sortable" data-t="pd" data-k="target" onclick="sortBy('pd','target')">Target path (page needed)<span class="sarrow"></span></th>
    <th class="sortable" data-t="pd" data-k="note" onclick="sortBy('pd','note')">Note<span class="sarrow"></span></th>
  </tr></thead><tbody id="pd-body"></tbody></table></div>
</div>

<!-- TEXT EDITS -->
<div id="panel-edits" class="panel">
  <div style="margin-bottom:6px;display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <b>Text edits for kept pages with $ mentions</b>
    <label style="font-size:11px"><input type="checkbox" id="te-all" onchange="renderEdits()" /> also show kept pages with no $</label>
    <input id="te-q" placeholder="Search page…" oninput="renderEdits()" style="width:200px" />
    <button onclick="exportEditsCsv()" style="padding:2px 10px;cursor:pointer" title="One row per page, with find_1/replace_1 … find_12/replace_12. 6e_money_worklist.py --compile-pairs reads this.">&darr; Export text edits CSV</button>
    <span id="te-count" style="font-size:11px;color:#666"></span>
  </div>
  <div style="margin:0 0 6px;display:flex;gap:6px;flex-wrap:wrap;align-items:center;font-size:11px;background:#f0f7ff;border:1px solid #9cc2ee;border-radius:4px;padding:4px 8px">
    <b>Pricing buttons</b> — click into a <b>With this</b> box, then click a button to insert its code:
    <span id="te-btns" style="display:inline-flex;gap:4px;flex-wrap:wrap"></span>
  </div>
  <p style="font-size:11px;color:#555;margin:0 0 6px">Open the page, copy the chunk you want changed into <b>Replace this</b>, and the new wording into <b>With this</b>. Leave <b>With this</b> empty to <b>remove</b> the chunk. Up to 12 per page. In the new text, <code>{{link|anchor text}}</code> makes a link to the Pricing page path (Remap Helper), and <code>{{link:/path|anchor text}}</code> links to a path you give. Entries save in this browser as you type.</p>
  <div style="max-height:calc(100vh - 250px);overflow:auto"><table><thead id="te-head"></thead><tbody id="te-body"></tbody></table></div>
</div>

<!-- PRICES -->
<div id="panel-prices" class="panel">
  <div style="margin-bottom:8px;display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <b>Every price mention</b>
    <select id="pr-tag" onchange="renderPrices()"><option value="">All tags</option></select>
    <select id="pr-sug" onchange="renderPrices()"><option value="">Any suggestion</option><option>Cut</option><option>Keep</option><option>Review</option><option value="none">No suggestion</option></select>
    <input id="pr-q" placeholder="Search amount, context, page…" oninput="renderPrices()" style="width:260px" />
    <span id="pr-count" style="font-size:11px;color:#666"></span>
    <span style="font-size:11px;color:#888">Click a page to open its details; ↗ opens the page itself.</span>
  </div>
  <div style="max-height:calc(100vh - 210px);overflow:auto"><table><thead><tr>
    <th class="sortable" data-t="pr" data-k="tag" onclick="sortBy('pr','tag')">Tag<span class="sarrow"></span></th><th class="sortable" data-t="pr" data-k="amount" onclick="sortBy('pr','amount')">Amount<span class="sarrow"></span></th><th class="sortable" data-t="pr" data-k="ctx" onclick="sortBy('pr','ctx')">Context<span class="sarrow"></span></th><th class="sortable" data-t="pr" data-k="page" onclick="sortBy('pr','page')">Page<span class="sarrow"></span></th><th class="sortable" data-t="pr" data-k="suggest" onclick="sortBy('pr','suggest')">Suggested<span class="sarrow"></span></th><th class="sortable" data-t="pr" data-k="views" onclick="sortBy('pr','views')">Page views<span class="sarrow"></span></th>
  </tr></thead><tbody id="pr-body"></tbody></table></div>
</div>

<!-- PHONES -->
<div id="panel-phones" class="panel">
  <div style="margin-bottom:8px;display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <b>Phone numbers on the site</b>
    <select id="ph-st" onchange="renderPhones()"><option value="">All numbers</option><option value="UNKNOWN" selected>Unknown only (the call list)</option><option value="known">Known only</option></select>
    <input id="ph-q" placeholder="Search number, name, page…" oninput="renderPhones()" style="width:240px" />
    <span id="ph-count" style="font-size:11px;color:#666"></span>
    <button onclick="exportPhones()" style="padding:3px 10px;cursor:pointer">⬇ Export phone list (CSV)</button>
    <span style="font-size:11px;color:#888">Who/What, Action and New number are saved in this browser as you type; export to keep a copy.</span>
  </div>
  <div style="max-height:calc(100vh - 210px);overflow:auto"><table><thead><tr>
    <th class="sortable" data-t="ph" data-k="number" onclick="sortBy('ph','number')">Number<span class="sarrow"></span></th><th class="sortable" data-t="ph" data-k="status" onclick="sortBy('ph','status')">Status<span class="sarrow"></span></th><th class="sortable" data-t="ph" data-k="known" onclick="sortBy('ph','known')">Known as / forwards to<span class="sarrow"></span></th><th class="sortable" data-t="ph" data-k="mentions" onclick="sortBy('ph','mentions')">Mentions<span class="sarrow"></span></th><th class="sortable" data-t="ph" data-k="pages" onclick="sortBy('ph','pages')">Pages<span class="sarrow"></span></th><th class="sortable" data-t="ph" data-k="views" onclick="sortBy('ph','views')">Page views<span class="sarrow"></span></th><th>Where it appears</th>
    <th class="sortable" data-t="ph" data-k="who" onclick="sortBy('ph','who')">Who / what is this<span class="sarrow"></span></th><th class="sortable" data-t="ph" data-k="action" onclick="sortBy('ph','action')">Action<span class="sarrow"></span></th><th class="sortable" data-t="ph" data-k="new" onclick="sortBy('ph','new')">New number<span class="sarrow"></span></th>
  </tr></thead><tbody id="ph-body"></tbody></table></div>
</div>

<!-- AI FACTS -->
<div id="panel-aifacts" class="panel">
  <div style="margin-bottom:8px;display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <b>Facts the AI assistants got wrong (corrections key)</b>
    <span id="af-count" style="font-size:11px;color:#666"></span>
    <button onclick="exportFacts()" style="padding:3px 10px;cursor:pointer">⬇ Export corrections (CSV)</button>
    <span style="font-size:11px;color:#888">Type the corrected value or decision; it is saved in this browser as you type.</span>
  </div>
  <div style="max-height:calc(100vh - 210px);overflow:auto"><table><thead><tr>
    <th class="sortable" data-t="af" data-k="imp" onclick="sortBy('af','imp')">Importance<span class="sarrow"></span></th><th class="sortable" data-t="af" data-k="fact" onclick="sortBy('af','fact')">Key fact (answer key)<span class="sarrow"></span></th><th class="sortable" data-t="af" data-k="wrong" onclick="sortBy('af','wrong')">Wrong<span class="sarrow"></span></th><th>Pages showing a WRONG value</th><th>Pages showing the RIGHT value</th><th>What to do</th><th>Corrected value / decision</th>
  </tr></thead><tbody id="af-body"></tbody></table></div>
</div>

<!-- KEEPER LIST -->
<div id="panel-keeper" class="panel">
  <p style="font-size:11px;color:#555;margin-bottom:10px">Pages you've marked ✅ Keep. These will be recreated in the new site.
    <button onclick="clearKeepMarks()" style="margin-left:10px;padding:2px 10px;cursor:pointer" title="Removes every Keep mark; dismissals and notes stay">↺ Clear all Keep marks</button>
    <button class="undo-btn" onclick="undoBulk()" style="margin-left:6px;padding:2px 10px;cursor:pointer;background:#fff7e0;border:1px solid #e0c060">↩ Undo last bulk action</button></p>
  <div style="margin-bottom:8px;display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <select id="kp-type" onchange="renderKeepers()"><option value="">All types</option><option>page</option><option>post</option></select>
    <input id="kp-q" placeholder="Search page, title or note…" oninput="renderKeepers()" style="width:240px" />
    <span id="kp-count" style="font-size:11px;color:#666"></span>
  </div>
  <div id="keeper-grid" style="max-height:calc(100vh - 250px);overflow:auto"><table><thead><tr>
    <th>Move</th><th class="sortable" data-t="kp" data-k="page" onclick="sortBy('kp','page')">Page<span class="sarrow"></span></th><th class="sortable" data-t="kp" data-k="type" onclick="sortBy('kp','type')">Type<span class="sarrow"></span></th><th class="sortable" data-t="kp" data-k="views" onclick="sortBy('kp','views')">Views (whole export)<span class="sarrow"></span></th><th class="sortable" data-t="kp" data-k="year" onclick="sortBy('kp','year')">Last 12 mo<span class="sarrow"></span></th><th class="sortable" data-t="kp" data-k="recent" onclick="sortBy('kp','recent')">Recent window<span class="sarrow"></span></th><th class="sortable" data-t="kp" data-k="traffic" onclick="sortBy('kp','traffic')">Traffic now<span class="sarrow"></span></th><th class="sortable" data-t="kp" data-k="modified" onclick="sortBy('kp','modified')">Modified<span class="sarrow"></span></th><th class="sortable" data-t="kp" data-k="money" onclick="sortBy('kp','money')">$<span class="sarrow"></span></th><th class="sortable" data-t="kp" data-k="suggest" onclick="sortBy('kp','suggest')">Suggested<span class="sarrow"></span></th><th class="sortable" data-t="kp" data-k="note" onclick="sortBy('kp','note')">Note<span class="sarrow"></span></th>
  </tr></thead><tbody id="kp-body"></tbody></table></div>
  <p id="keeper-empty" style="color:#888;padding:20px;text-align:center">No pages kept yet. Use the ✅ buttons in URL Inventory.</p>
</div>

<!-- DISMISSED -->
<div id="panel-dismissed" class="panel">
  <p style="font-size:11px;color:#555;margin-bottom:10px">Pages marked for removal. Click Undo to restore.</p>
  <div id="dismissed-grid" class="decision-grid"></div>
  <p id="dismissed-empty" style="color:#888;padding:20px;text-align:center">No pages dismissed yet.</p>
</div>

<!-- NAV & ORPHANS -->
<div id="panel-nav" class="panel">
  <div class="stab-bar">
    <div class="stab active" onclick="switchNavTab('navtree',this)">🌿 Nav Tree</div>
    <div class="stab" onclick="switchNavTab('orphans',this)">🔍 Orphans <span id="orphan-stab-count" style="font-size:10px;color:#e74c3c;font-weight:normal"></span></div>
    <div class="stab" onclick="switchNavTab('sitemap',this)">🗺 Visual Sitemap</div>
  </div>
  <!-- Nav Tree sub-panel -->
  <div id="subpanel-navtree" class="sub-panel active">
    <div style="background:#fff;border-radius:6px;padding:10px 14px;margin-bottom:12px;font-size:11px;color:#555;box-shadow:0 1px 3px rgba(0,0,0,.08)">
      <b>Reading this view:</b> The tree shows your nav menus with indented sub-items.
    </div>
    <div id="nav-api-notice" class="notice" style="display:none">
      ℹ Nav data from WP API records. Re-run <code>2_extract.py</code> for the fully-rendered menu tree.
    </div>
    <div id="nav-tree-wrap"></div>
  </div>
  <!-- Orphans sub-panel -->
  <div id="subpanel-orphans" class="sub-panel">
    <div style="font-size:10px;color:#666;margin-bottom:8px;padding:8px 0">
      Every published real page not linked from any menu. &nbsp;
      <span style="border-left:4px solid #e74c3c;padding-left:5px;margin-right:10px">No menu link, no traffic</span>
      <span style="border-left:4px solid #f39c12;padding-left:5px;margin-right:10px">No menu link, has traffic</span>
      <span style="border-left:4px solid #95a5a6;padding-left:5px">Artifact</span>
    </div>
    <h3 style="font-size:13px;color:#1F3864;margin-bottom:6px">🔍 Orphan &amp; Missing Pages <span id="orphan-hdr" style="font-weight:normal;color:#666;font-size:11px"></span></h3>
    <div id="orphan-grid" class="orphan-grid"></div>
  </div>
  <!-- Visual Sitemap sub-panel -->
  <div id="subpanel-sitemap" class="sub-panel">
    <div style="background:#fff;border-radius:6px;padding:10px 14px;margin-bottom:12px;font-size:11px;color:#555;box-shadow:0 1px 3px rgba(0,0,0,.08)">
      All published pages arranged by URL structure. <span style="color:#e74c3c;font-weight:bold">Red = missing parent page</span> (has child pages but no page at that path itself).
    </div>
    <div id="sitemap-tree"></div>
  </div>
</div>

<!-- REMAP HELPER -->
<div id="panel-remap" class="panel">
  <div style="background:#fff;border-radius:6px;padding:12px 16px;margin-bottom:12px;font-size:11px;color:#555;box-shadow:0 1px 3px rgba(0,0,0,.08)">
    <b>🗺 Redirect / Remap Helper</b> — Your <b>Kept</b> pages arranged by URL hierarchy.
    Set a new path for any page. <span style="background:#fff5f5;color:#9c0006;padding:1px 5px;border-radius:3px;font-weight:bold">Red rows</span> = missing parent pages (child pages exist but no page at that path — e.g. <code>/blog</code> has dozens of posts but no landing page).
    Export when ready.
  </div>
  <div style="display:flex;gap:8px;margin-bottom:12px;flex-wrap:wrap;align-items:center">
    <button class="sbtn sbtn-keep" onclick="exportHtaccess()">&darr; Export .htaccess (301s)</button>
    <button class="sbtn sbtn-dismiss" onclick="exportWpRedirection()">&darr; Export WP Redirection CSV</button>
    <button class="sbtn" onclick="exportNavCsv()" title="The navigation tree in the order shown: order, depth, old path, new path, title, kind (kept / page needed / missing parent)">&darr; Export navigation map CSV</button>
    <span style="display:inline-flex;gap:4px;align-items:center;background:#fff8e1;border:1px solid #f0c060;border-radius:4px;padding:2px 6px">Add <b>page needed</b>:
      <input id="nav-add-path" placeholder="/living-options/memory-care" style="width:200px" />
      <input id="nav-add-title" placeholder="Title (optional)" style="width:150px" />
      <input id="nav-add-src" placeholder="Source PDF URL or path (optional)" style="width:230px" title="If this page will be built from a PDF, the PDF's current URL or path. Old links to the PDF will be pointed at this page." />
      <button onclick="navAddNeeded()" style="cursor:pointer;padding:1px 8px">+ Add</button></span>
    <button class="sbtn" onclick="exportRemapCsv()" title="Every page with a new path set (kept or not): old URL, old path, new path, status, title, note. This is the file the link scan will read.">&darr; Export full remap CSV</button>
    <span style="display:inline-flex;gap:4px;align-items:center;background:#f0f7ff;border:1px solid #9cc2ee;border-radius:4px;padding:2px 6px">💲 Pricing page path:
      <input id="mon-link" placeholder="/pricing (where $ mentions will point)" style="width:210px" oninput="setMoneyLink(this.value)" title="Default new-site page that 'Link to pricing' pages send readers to. Can be a page you list under Add page needed." />
      <button class="sbtn" onclick="exportMoneyCsv()" title="Kept pages that have $ mentions: new path, count, tags and the plan you chose (edit text / link to pricing / keep). 6e_money_worklist.py reads this to build a per-mention edit sheet.">&darr; Export money plan CSV</button></span>
    <span id="remap-summary" style="font-size:11px;color:#888"></span>
  </div>
  <div id="remap-tree" style="background:#fff;border-radius:6px;box-shadow:0 1px 3px rgba(0,0,0,.08);overflow:hidden"></div>
  <p id="remap-empty" style="color:#888;padding:20px;text-align:center;display:none">No pages kept yet. Mark pages ✅ Keep in URL Inventory first.</p>
</div>

</div><!-- #content -->

<div id="bbar">
  <span>💾 Decisions auto-save to browser storage</span>
  <span id="bbar-count" style="background:rgba(255,255,255,.2);padding:1px 8px;border-radius:8px"></span>
  <span style="margin-left:auto;opacity:.4;font-size:10px">key: ftj-audit-v2</span>
</div>

<script>
const INV = """ + inv_json + """;
const TEXT = """ + text_json + """;
const PAIR = """ + pair_json + """;
const NAV = """ + nav_json + """;
const EXTRA = __EXTRA__;

// ── Persistence ──────────────────────────────────────────────
const LS = 'ftj-audit-v2';
let D = {};
try { D = JSON.parse(localStorage.getItem(LS)||'{}'); } catch(e){}
function persist(){ try{localStorage.setItem(LS,JSON.stringify(D));}catch(e){} updateCounts(); }
function getD(url){ return D[url]||(D[url]={}); }

// Row button handlers (use data attrs to avoid URL escaping issues)
function rowKeep(btn){ const url=btn.dataset.url, v=btn.dataset.val==='true'; setKept(url,v); }
function rowDismiss(btn){ const url=btn.dataset.url, v=btn.dataset.val==='true'; setDismissed(url,v); }
function rowOpen(btn){ const i=parseInt(btn.dataset.idx); openDrawer(INV_F[i],btn.closest('tr')); }

function setKept(url,v){
  getD(url).kept=v; if(v) delete getD(url).dismissed;
  persist(); refreshDecisionLists(); renderInventory(INV_F);
}
function setDismissed(url,v){
  getD(url).dismissed=v; if(v) delete getD(url).kept;
  persist(); refreshDecisionLists(); renderInventory(INV_F);
}
function saveNote(ta){ getD(ta.dataset.url).note=ta.value; persist(); }
function clearAll(){ if(!confirm('Clear ALL decisions? (Undo is available right afterwards.)')) return; snapD('Clear all decisions'); D={}; localStorage.removeItem(LS); persist(); renderInventory(INV_F); refreshDecisionLists(); }

function updateCounts(){
  const kept=Object.values(D).filter(d=>d.kept).length;
  const dis=Object.values(D).filter(d=>d.dismissed).length;
  document.getElementById('kept-n').textContent=kept;
  document.getElementById('dis-n').textContent=dis;
  document.getElementById('tc-keep').textContent=kept;
  document.getElementById('tc-dis').textContent=dis;
  document.getElementById('bbar-count').textContent=kept+' kept · '+dis+' dismissed';
  if(typeof cfBadge==='function') cfBadge();
  const _nk=document.getElementById('tc-nk'); if(_nk) _nk.textContent=INV.filter(r=>!r.artifact&&r.status==='publish'&&!(D[r.url]||{}).kept).length;
}

// ── Export / Import ──────────────────────────────────────────
function exportKept(){
  const vis=new Set(INV_F.map(x=>x.url));
  const rows=[['URL','Title','Type','Status','Words','Sessions LT','Note','Pageviews LT','Price Mentions','Living-Cost $']];
  INV.forEach(r=>{
    const d=D[r.url]||{};
    if(d.kept || (SELECTED.has(r.url)&&vis.has(r.url))) rows.push([r.url,r.title,r.type,r.status,r.words,r.sess_lt,d.note||'',r.pageviews||0,r.price_n||0,r.price_living?'YES':'']);
  });
  dlCsv(rows,'ftj_keeper_list.csv');
}
function exportDecisions(){
  const rows=[['URL','Title','Decision','Note']];
  INV.forEach(r=>{ const d=D[r.url]||{}; if(d.kept||d.dismissed) rows.push([r.url,r.title,d.kept?'Keep':'Dismiss',d.note||'']); });
  dlCsv(rows,'ftj_decisions.csv');
}
function dlCsv(rows,fname){
  const csv=rows.map(r=>r.map(c=>'"'+String(c||'').replace(/"/g,'""')+'"').join(',')).join('\\r\\n');
  const a=document.createElement('a'); a.href='data:text/csv;charset=utf-8,'+encodeURIComponent(csv);
  a.download=fname; a.click();
}
function importDecisions(evt){
  const f=evt.target.files[0]; if(!f) return;
  const rd=new FileReader(); rd.onload=e=>{
    e.target.result.trim().split('\\n').slice(1).forEach(line=>{
      const c=line.match(/"(?:[^"]|"")*"|[^,]*/g)||[];
      const un=s=>s.replace(/^"|"$/g,'').replace(/""/g,'"');
      const url=un(c[0]||''), dec=un(c[2]||''), note=un(c[3]||'');
      if(url){ getD(url).note=note; if(dec==='Keep') getD(url).kept=true; else if(dec==='Dismiss') getD(url).dismissed=true; }
    });
    persist(); renderInventory(INV_F); refreshDecisionLists(); alert('Imported.');
  }; rd.readAsText(f);
}
function showDismissed(){
  const b=document.getElementById('btn-show-dismissed');
  document.querySelectorAll('tr.dismissed-row').forEach(r=>{ r.style.display=r.style.display==='none'?'table-row':'none'; });
  b.textContent=b.textContent.includes('Show')?'👁 Hide dismissed':'👁 Show dismissed';
}

// ── Selection ────────────────────────────────────────────────
let SELECTED=new Set();
// ── Undo for bulk actions: a snapshot of all decisions is saved before each one ──
const LSU = LS+'-undo';
function snapD(label){
  try{ const arr=JSON.parse(localStorage.getItem(LSU)||'[]'); arr.push({label:label,t:Date.now(),D:JSON.parse(JSON.stringify(D))});
       while(arr.length>10) arr.shift(); localStorage.setItem(LSU,JSON.stringify(arr)); }catch(e){}
  undoLabel();
}
function undoLabel(){
  let arr=[]; try{ arr=JSON.parse(localStorage.getItem(LSU)||'[]'); }catch(e){}
  const txt=arr.length?('↩ Undo: '+arr[arr.length-1].label):'↩ Undo last bulk action';
  document.querySelectorAll('.undo-btn').forEach(b=>{ b.textContent=txt; b.disabled=!arr.length; b.style.opacity=arr.length?1:.5; });
}
function undoBulk(){
  let arr=[]; try{ arr=JSON.parse(localStorage.getItem(LSU)||'[]'); }catch(e){}
  if(!arr.length){ alert('Nothing to undo.'); return; }
  const snap=arr[arr.length-1];
  if(!confirm('Undo "'+snap.label+'"?\\n\\nEvery decision goes back to how it was just before that action.')) return;
  arr.pop(); try{ localStorage.setItem(LSU,JSON.stringify(arr)); }catch(e){}
  D=snap.D; persist(); refreshDecisionLists(); renderInventory(INV_F);
  if(currentPanel==='notkept') renderNotKept(); if(currentPanel==='conflicts') renderConflicts();
  undoLabel();
}
function clearKeepMarks(){
  const n=Object.values(D).filter(d=>d.kept).length;
  if(!n){ alert('No pages are marked Keep.'); return; }
  if(!confirm('Remove the Keep mark from all '+n+' kept pages?\\n\\nDismissed pages and notes are not touched. You can press Undo afterwards.')) return;
  snapD('Clear all Keep marks ('+n+')');
  Object.keys(D).forEach(u=>{ delete D[u].kept; });
  persist(); refreshDecisionLists(); renderInventory(INV_F);
}
// Selection is scoped to what is on screen: the rows of the current view, minus dismissed rows (which are hidden).
function shownRows(){ return INV_F.filter(r=>!(D[r.url]||{}).dismissed); }
function selAll(v){ SELECTED.clear(); if(v) shownRows().forEach(r=>SELECTED.add(r.url)); renderInventory(INV_F); }
function pruneSel(rows){ const ok=new Set(rows.filter(r=>!(D[r.url]||{}).dismissed).map(r=>r.url)); [...SELECTED].forEach(u=>{ if(!ok.has(u)) SELECTED.delete(u); }); }
function toggleSel(url){ if(SELECTED.has(url)) SELECTED.delete(url); else SELECTED.add(url); updateSelBar(); }
function clearSel(){ SELECTED.clear(); renderInventory(INV_F); }
function selVisible(){ return shownRows().filter(r=>SELECTED.has(r.url)); }
function selBulk(kind){
  const rows=selVisible();
  if(!rows.length){ alert('None of the selected pages are in the current view.'); return; }
  const hidden=SELECTED.size-rows.length;
  if(!confirm((kind==='keep'?'Keep ':'Dismiss ')+rows.length+' selected page'+(rows.length===1?'':'s')+' in the current view?'+(hidden>0?'\\n\\n'+hidden+' other selected page'+(hidden===1?' is':'s are')+' hidden by your filters and will NOT be touched (Clear selection resets them).':''))) return;
  snapD((kind==='keep'?'Keep':'Dismiss')+' selected ('+rows.length+')');
  rows.forEach(r=>{ const x=getD(r.url); if(kind==='keep'){ x.kept=true; delete x.dismissed; } else { x.dismissed=true; delete x.kept; } SELECTED.delete(r.url); });
  persist(); renderInventory(INV_F); refreshDecisionLists();
}
function bulkKeep(){ selBulk('keep'); }
function applySuggestions(){
  const rows=INV.filter(r=>!r.artifact&&(r.suggest==='Keep'||r.suggest==='Cut')&&!((D[r.url]||{}).kept||(D[r.url]||{}).dismissed));
  if(!rows.length){ alert('No undecided pages have a Keep or Cut suggestion.'); return; }
  const k=rows.filter(r=>r.suggest==='Keep').length, c=rows.length-k;
  if(!confirm('Apply suggestions to '+rows.length+' undecided pages?\\n\\n  Keep: '+k+'\\n  Cut (moves to Dismissed): '+c+'\\n\\nPages you already marked Keep/Dismiss are not touched. "Review" and "Redirect" suggestions are left for you.')) return;
  snapD('Apply suggestions ('+rows.length+')');
  rows.forEach(r=>{ const d=getD(r.url); if(r.suggest==='Keep'){ d.kept=true; delete d.dismissed; } else { d.dismissed=true; delete d.kept; } });
  persist(); refreshDecisionLists(); renderInventory(INV_F);
}
function bulkDismiss(){ selBulk('dismiss'); }
function updateSelBar(){
  const sr=shownRows(), sel=sr.filter(r=>SELECTED.has(r.url));
  const allBox=document.getElementById('sel-all'); if(allBox) allBox.checked=sr.length>0&&sel.length===sr.length;
  document.getElementById('sel-n').textContent=sel.length+(SELECTED.size>sel.length?' (+'+(SELECTED.size-sel.length)+' hidden by filters)':'');
  document.getElementById('sel-sess').textContent=fmt(sel.reduce((s,r)=>s+(r.sess_lt||0),0));
}

// ── Quick filters ────────────────────────────────────────────
let QF=null;
function quickFilter(f){ QF=(QF===f)?null:f; document.querySelectorAll('.qf').forEach(b=>b.classList.remove('active')); if(QF) document.getElementById('qf-'+QF).classList.add('active'); filterTable(); }
function navUrls(){ return new Set(NAV.map(r=>r.url.replace(/\/$/,''))); }
// ── Date helpers ─────────────────────────────────────────────
function dageCls(d){ if(!d) return ''; const m=(Date.now()-new Date(d))/(1000*60*60*24*30.44); return m<=3?'da0':m<=6?'da1':m<=12?'da2':m<=18?'da3':m<=24?'da4':'da5'; }
function dcell(d){
  if(!d) return '—';
  const p=d.split('-'); const disp=`${parseInt(p[1])}/${parseInt(p[2])}/${p[0].slice(2)}`;
  return `<span class="dc ${dageCls(d)}" title="${d}">${disp}</span>`;
}
function badge(s){ const c={publish:'bp',draft:'bd',private:'bpr',trash:'bt'}; return `<span class="badge ${c[s]||'ba'}">${s||'—'}</span>`; }
function fmt(n){ return n?Number(n).toLocaleString():'0'; }

// ── Drawer ───────────────────────────────────────────────────
function openDrawer(row, tr){
  document.querySelectorAll('tr.selected').forEach(r=>r.classList.remove('selected'));
  if(tr) tr.classList.add('selected');
  document.getElementById('d-title').textContent=row.title||row.h1||'(no title)';
  const lnk=document.getElementById('d-url'); lnk.href=row.url; lnk.textContent=row.url;
  document.getElementById('dmeta').innerHTML=
    `<span>Status: ${badge(row.status)}</span><span>Words: ${fmt(row.words)}</span>`+
    `<span>Sessions: ${fmt(row.sess_lt)}</span><span>Created: ${row.created||'—'}</span><span>Modified: ${row.modified||'—'}</span>`+
    `<span>Views (lifetime): <b>${fmt(row.pageviews)}</b>${row.old_views?' (incl. '+fmt(row.old_views)+' from old URLs: '+row.old_src.join(', ')+')':''}</span>`+
    (row.traffic_now?`<span>Traffic now: <b>${row.traffic_now}</b> — ${fmt(row.views_recent)} views in the last ${row.recent_days} days (${row.rate_now}/day)${row.year_days?', '+fmt(row.views_year)+' in the last '+row.year_days+' days':''}, vs ${row.rate_hist}/day historically (${row.trend_pct}%)</span>`:'')+
    (row.suggest?`<span>Suggested: <b>${row.suggest}</b> — ${row.suggest_why}</span>`:'')+
    (row.err_grade?`<span>Errors list: ${row.err_grade}${row.err_x?' · marked x (not to transfer)':''}</span>`:'')+
    (row.ai_cited?`<span>AI: cited by ${row.ai_cited} answers · ${row.ai_wrong} wrong (${row.ai_rate}%)</span>`:'');

  // ── Media section ────────────────────────────────────────────
  const imgs  = (row.image_urls  || []).filter(Boolean);
  const vids  = (row.video_urls  || []).filter(Boolean);
  let mediaHtml = '';
  if(imgs.length){
    mediaHtml += `<div class="dm-label">🖼 Images (${imgs.length})</div><div class="dm-thumbs">`;
    imgs.forEach(src=>{
      mediaHtml += `<a href="${src}" target="_blank" title="${src}">` +
        `<img class="dm-thumb" src="${src}" loading="lazy" onerror="this.style.display='none'" /></a>`;
    });
    mediaHtml += '</div>';
  }
  if(vids.length){
    mediaHtml += `<div class="dm-label">🎬 Videos / Embeds (${vids.length})</div><div class="dm-video-list">`;
    vids.forEach(v=>{ mediaHtml += `<a href="${v}" target="_blank">${v}</a>`; });
    mediaHtml += '</div>';
  }
  if(!imgs.length && !vids.length){
    mediaHtml = '<span class="dm-none">No media detected for this page</span>';
  }
  document.getElementById('dmedia').innerHTML = mediaHtml;
  const hits = row.price_hits || [];
  let prHtml = hits.length
    ? '<div class="dm-label">💲 Price mentions ('+row.price_n+(row.price_n>hits.length?', first '+hits.length+' shown':'')+')</div>'
      + hits.map(h=>'<div style="font-size:12px;margin:3px 0"><b>'+h.text+'</b> <span style="background:#eef;border-radius:3px;padding:0 4px;font-size:10px">'+h.tag+'</span> <span style="color:#555">…'+h.ctx.replace(/</g,'&lt;')+'…</span></div>').join('')
    : '';
  const af = row.ai_facts || [];
  if(af.length) prHtml += '<div class="dm-label">🤖 Facts this page gets wrong (AI accuracy report)</div>'
    + af.map(f=>'<div style="font-size:12px;margin:3px 0">• '+f.replace(/</g,'&lt;')+'</div>').join('');
  const ph = row.phone_hits || [];
  if(ph.length) prHtml += '<div class="dm-label">☎ Phone numbers on this page ('+ph.length+')</div>'
    + ph.map(h=>'<div style="font-size:12px;margin:3px 0"><b>'+hx(h.n)+'</b> <span style="background:'+(h.s==='UNKNOWN'?'#fde8e8':'#eaf7ee')+';border-radius:3px;padding:0 4px;font-size:10px">'+hx(h.s)+'</span>'
      +(h.k?' <i>'+hx(h.k)+'</i>':'')+' <span style="color:#555">…'+hx(h.c)+'…</span></div>').join('');
  document.getElementById('dprice').innerHTML = prHtml;

  const ta=document.getElementById('d-note-ta'); ta.dataset.url=row.url; ta.value=(D[row.url]||{}).note||'';
  document.getElementById('dbody').textContent=TEXT[row.url]||'(no text extracted for this page)';
  document.getElementById('drawer').classList.add('open');
  document.getElementById('overlay').classList.add('open');
}
function closeDrawer(){
  document.getElementById('drawer').classList.remove('open');
  document.getElementById('overlay').classList.remove('open');
  document.querySelectorAll('tr.selected').forEach(r=>r.classList.remove('selected'));
}

// ── Render inventory ─────────────────────────────────────────
let INV_F=INV;
function renderInventory(rows){
  INV_F=rows;
  document.getElementById('inv-body').innerHTML=rows.map((r,i)=>{
    const d=D[r.url]||{}, isK=d.kept, isDis=d.dismissed, isSel=SELECTED.has(r.url);
    const rowCls=(isK?'kept-row':'')+(isDis?' dismissed-row':'')+(isSel?' selected':'');
    const disp=isDis?'style="display:none"':'';
    return `<tr class="${rowCls}" ${disp}>
      <td><input type="checkbox" ${isSel?'checked':''} data-url="${r.url}" onchange="toggleSel(this.dataset.url);renderInventory(INV_F)" /></td>
      <td style="color:#999;text-align:right">${i+1}</td>
      <td>
        <button class="rbtn rbtn-k" data-url="${r.url}" data-val="${!isK}" onclick="rowKeep(this)" title="${isK?'Un-keep':'Keep'}">${isK?'★':'✅'}</button>
        <button class="rbtn rbtn-d" data-url="${r.url}" data-val="${!isDis}" onclick="rowDismiss(this)" title="${isDis?'Restore':'Dismiss'}">${isDis?'↩':'🗑'}</button>
        <button class="rbtn rbtn-t" data-idx="${i}" onclick="rowOpen(this)" title="Read text">📄</button>
      </td>
      <td><a href="${r.url}" target="_blank">${r.url}</a></td>
      <td>${r.title}</td>
      <td><code style="font-size:10px">${r.type}</code>${r.artifact?' <span class="badge ba">artifact</span>':''}</td>
      <td>${badge(r.status)}</td>
      <td style="white-space:nowrap;font-weight:bold;color:${r.grade==='Migrate'?'#27ae60':r.grade==='Improve'?'#2E75B6':r.grade==='Review'?'#b45309':'#c0392b'}">${r.grade==='Migrate'?'✅':r.grade==='Improve'?'🔵':r.grade==='Review'?'🟡':'❌'} ${r.grade} <small style="color:#aaa;font-weight:normal">${r.score}</small></td>
      <td>${dcell(r.created)}</td>
      <td>${dcell(r.modified)}</td>
      <td>${fmt(r.words)}</td>
      <td>${fmt(r.images)}</td>
      <td>${fmt(r.sess_lt)}</td>
      <td style="font-weight:bold">${fmt(r.pageviews)}</td>
      <td>${r.avg_time>0?r.avg_time:'—'}</td>
      <td style="white-space:nowrap">${r.traffic_now?fmt(r.views_recent)+(r.views_year!=null?' <span style="color:#999">/ '+fmt(r.views_year)+'</span>':''):''}</td>
      <td style="white-space:nowrap;font-weight:bold;color:${({'Active':'#27ae60','Trickle':'#777','Declining':'#d97706','Quiet':'#7c3aed','Fading':'#c2410c','Stopped':'#c0392b','New':'#2563eb','No traffic':'#999'})[r.traffic_now]||'#555'}" title="${r.traffic_now?(r.rate_now+'/day now vs '+r.rate_hist+'/day historically ('+r.trend_pct+'%)'):''}">${r.traffic_now||''}</td>
      <td>${r.b_vpd!=null?r.b_vpd:'—'}</td>
      <td style="white-space:nowrap;font-weight:bold">${r.b_grade?r.b_grade+' <small style="color:#aaa;font-weight:normal">'+r.b_score+'</small>':'—'}</td>
      <td style="white-space:nowrap;font-size:11px">${r.b_diag||'—'}</td>
      <td style="color:#777">${r.old_views?('+'+fmt(r.old_views)):''}</td>
      <td>${r.price_n||'—'}</td>
      <td style="text-align:center">${r.price_living?'🏠':''}</td>
      <td style="white-space:nowrap;font-size:11px">${r.price_tags||''}</td>
      <td style="text-align:center;font-weight:bold;color:${r.err_grade==='red'?'#c0392b':r.err_grade==='orange'?'#d97706':'#27ae60'}">${r.err_grade||''}</td>
      <td style="text-align:center;font-weight:bold">${r.err_x?'x':''}</td>
      <td style="text-align:center">${r.phone_unk?('☎ '+r.phone_unk):''}</td>
      <td style="white-space:nowrap;font-weight:bold;color:${r.suggest==='Cut'?'#c0392b':r.suggest==='Redirect'?'#2563eb':r.suggest==='Keep'?'#27ae60':'#b45309'}">${r.suggest||''}</td>
      <td style="font-size:11px;min-width:220px">${r.suggest_why||''}</td>
      <td style="text-align:center">${r.ai_cited||''}</td>
      <td style="text-align:center;font-weight:bold;color:${r.ai_wrong>10?'#c0392b':r.ai_wrong>0?'#d97706':'#555'}">${r.ai_wrong||''}</td>
      <td style="text-align:center">${r.ai_rate?r.ai_rate+'%':''}</td>
    </tr>`;
  }).join('');
  document.getElementById('row-count').textContent=rows.length+' rows';
  updateSelBar(); updateCounts();
}

function renderSimilar(rows){
  document.getElementById('sim-body').innerHTML=rows.map(r=>`<tr>
    <td style="font-weight:bold;color:${r.score>=0.9?'#9c0006':r.score>=0.8?'#b45309':'#1e3a5f'}">${r.score}</td>
    <td class="${r.rec.startsWith('🔴')?'rec-r':r.rec.startsWith('🟠')?'rec-o':r.rec.startsWith('🟡')?'rec-y':'rec-b'}">${r.rec}</td>
    <td><span class="keep-tag">${r.keep}</span></td>
    <td><a href="${r.url_a}" target="_blank">${r.url_a}</a></td><td>${r.title_a}</td>
    <td>${fmt(r.sess_a)}</td><td>${fmt(r.words_a)}</td><td>${dcell(r.mod_a)}</td>
    <td><a href="${r.url_b}" target="_blank">${r.url_b}</a></td><td>${r.title_b}</td>
    <td>${fmt(r.sess_b)}</td><td>${fmt(r.words_b)}</td><td>${dcell(r.mod_b)}</td>
  </tr>`).join('');
  document.getElementById('row-count').textContent=rows.length+' pairs';
}

function refreshDecisionLists(){
  const kept=INV.filter(r=>(D[r.url]||{}).kept);
  const dis=INV.filter(r=>(D[r.url]||{}).dismissed);
  const kGrid=document.getElementById('keeper-grid');
  const dGrid=document.getElementById('dismissed-grid');
  renderKeepers();
  dGrid.innerHTML=dis.map(r=>`<div class="dec-card dis">
    <div class="dc-title">${r.title||'(no title)'}</div>
    <div class="dc-url"><a href="${r.url}" target="_blank">${r.url}</a></div>
    <div style="font-size:10px;color:#666;margin-top:3px">${fmt(r.sess_lt)} sessions · ${fmt(r.words)} words</div>
    ${(D[r.url]||{}).note?`<div class="dc-note">📝 ${D[r.url].note}</div>`:''}
    <button class="dc-undo" data-url="${r.url}" onclick="setDismissed(this.dataset.url,false)">↩ Restore</button>
  </div>`).join('');
  document.getElementById('keeper-empty').style.display=kept.length?'none':'';
  document.getElementById('dismissed-empty').style.display=dis.length?'none':'';
  updateCounts();
}

function renderNav(){
  const nu=navUrls(), menus={};
  NAV.forEach(r=>{ (menus[r.menu]||(menus[r.menu]=[])).push(r); });
  const wrap=document.getElementById('nav-tree-wrap');
  if(!NAV.length){ wrap.innerHTML='<div style="color:#888;padding:20px;background:#fff;border-radius:6px">No nav data. Re-run 2_extract.py.</div>'; }
  else{
    wrap.innerHTML=Object.entries(menus).map(([name,items])=>
      `<div class="nav-sec"><h3>${name} (${items.length} items)</h3><div>${items.map(item=>
        `<div class="tree-row" style="padding-left:${item.depth*20}px">
          ${item.depth>0?'<span style="color:#bbb;margin-right:6px;font-size:12px">└─</span>':''}
          <a href="${item.url}" target="_blank">${item.label}</a>
          <span class="url-hint">${item.url}</span>
        </div>`).join('')}</div></div>`
    ).join('');
    if(NAV.length&&NAV[0].menu==='WP Menu (API)') document.getElementById('nav-api-notice').style.display='flex';
  }
  const real=INV.filter(r=>!r.artifact&&r.status==='publish');
  const orphans=real.filter(r=>!nu.has(r.url.replace(/\/$/,'')));
  document.getElementById('orphan-hdr').textContent=`(${orphans.length} of ${real.length} published real pages)`;
  document.getElementById('orphan-stab-count').textContent=`(${orphans.length})`;
  document.getElementById('orphan-grid').innerHTML=orphans.map(r=>{
    const hasT=r.sess_lt>0, cls=r.artifact?'art':hasT?'has-t':'';
    let why=r.words===0?'No text — may be a redirect or media page':
             hasT?`Has ${fmt(r.sess_lt)} sessions — reachable via direct or internal links`:
             'No traffic — likely orphaned';
    return `<div class="oc ${cls}"><a href="${r.url}" target="_blank" style="font-weight:bold">${r.title||r.url}</a>
      <div style="font-size:10px;color:#888;word-break:break-all">${r.url}</div>
      <div class="oc-r">⚠ ${why}</div></div>`;
  }).join('');
}

// ── Visual Sitemap ────────────────────────────────────────────
let _sitemapBuilt=false;
function renderSitemap(){
  if(_sitemapBuilt) return; _sitemapBuilt=true;
  const host=new URL(INV[0]&&INV[0].url||location.href).origin;
  const real=INV.filter(r=>!r.artifact&&r.status==='publish');
  // Build set of known paths
  const pageByPath={};
  real.forEach(r=>{ try{ const p=new URL(r.url).pathname.replace(/\/$/,'')||'/'; pageByPath[p]=r; }catch(e){} });
  // Collect all path segments to find missing parents
  const allPaths=new Set(Object.keys(pageByPath));
  const missingPaths=new Set();
  allPaths.forEach(p=>{
    const parts=p.split('/').filter(Boolean);
    for(let i=1;i<parts.length;i++){
      const parent='/'+parts.slice(0,i).join('/');
      if(!allPaths.has(parent)&&parent!=='/') missingPaths.add(parent);
    }
  });
  // Build tree nodes
  const allNodes=[...allPaths,...missingPaths].sort();
  // Render as indented tree
  const wrap=document.getElementById('sitemap-tree');
  const lines=allNodes.map(p=>{
    const depth=p.split('/').filter(Boolean).length;
    const r=pageByPath[p];
    const missing=missingPaths.has(p);
    const label=missing?p.split('/').pop():(r.title||p.split('/').pop()||'/');
    const sessions=r?r.sess_lt:0;
    return `<div class="remap-node ${missing?'missing':''}" style="padding-left:${8+depth*20}px">
      ${depth>0?'<span style="color:#ccc;margin-right:4px;font-size:11px;flex-shrink:0">└─</span>':''}
      ${missing
        ?`<span style="color:#e74c3c;font-weight:bold">⚠ ${label}</span><span style="font-size:10px;color:#e74c3c;margin-left:6px">[missing page — ${host}${p}]</span>`
        :`<a href="${r.url}" target="_blank" style="font-weight:${depth===0?'bold':'normal'}">${label}</a>
          <span class="url-hint">${p}</span>
          ${sessions>0?`<span style="margin-left:8px;font-size:10px;color:#27ae60;flex-shrink:0">${fmt(sessions)} sess</span>`:''}`
      }
    </div>`;
  });
  wrap.innerHTML=lines.join('')||'<div style="padding:20px;color:#888">No published pages found.</div>';
}

// ── Remap Helper ─────────────────────────────────────────────
const LSR=LS+'-remap';
const REMAPS=(function(){ try{ return JSON.parse(localStorage.getItem(LSR)||'{}')||{}; }catch(e){ return {}; } })();
function saveRemaps(){ try{ localStorage.setItem(LSR,JSON.stringify(REMAPS)); }catch(e){} }
function setRemap(url,val,dropSame){
  val=val.trim();
  // Remap Helper boxes start filled with the current path; a value equal to it is "no change", so it is not stored
  if(dropSame){ try{ if(val.replace(/[/]+$/,'').toLowerCase()===navPathOf(url).toLowerCase()) val=''; }catch(e){} }
  if(val) REMAPS[url]=val; else delete REMAPS[url]; saveRemaps(); }
function remapStatus(r){ const d=D[r.url]||{}; return d.kept?'kept':d.dismissed?'dismissed':'undecided'; }
function exportRemapCsv(){
  const rows=[['old_url','old_path','new_path','status','title','note']];
  INV.forEach(r=>{ const np=REMAPS[r.url]; if(!np) return;
    let op=''; try{ op=new URL(r.url).pathname; }catch(e){}
    rows.push([r.url,op,np,remapStatus(r),r.title||'',(D[r.url]||{}).note||'']); });
  NAVX.needed.forEach(n=>{ if(n.src) rows.push([n.src,'',n.path,'pdf source',n.title||'','Page built from this PDF']); });
  if(rows.length<=1){ alert('No remaps set yet.'); return; }
  dlCsv(rows,'ftj_remap_map.csv');
}
// order + "page needed" placeholders for the navigation tree are saved in the browser
const LSNAVX=LS+'-nav';
const NAVX=(function(){ try{ const x=JSON.parse(localStorage.getItem(LSNAVX)||'{}')||{}; return {needed:x.needed||[], order:x.order||{}, sort:x.sort||null}; }catch(e){ return {needed:[],order:{},sort:null}; } })();
function saveNav(){ try{ localStorage.setItem(LSNAVX,JSON.stringify(NAVX)); }catch(e){} }
function navPathOf(u){ try{ return new URL(u).pathname.replace(/[/]$/,'')||'/'; }catch(e){ return u; } }
function navEff(r){
  let n=(REMAPS[r.url]||'').trim().toLowerCase();
  if(!n) return navPathOf(r.url);
  if(n.charAt(0)!=='/') n='/'+n;
  return n.replace(/[/]+$/,'')||'/';
}
function navParent(p){ const parts=p.split('/').filter(Boolean); return parts.length>1?'/'+parts.slice(0,-1).join('/'):''; }
function navTree(){
  const kept=INV.filter(r=>(D[r.url]||{}).kept);
  const byPath={}; kept.forEach(r=>{ byPath[navEff(r)]=r; });
  const needed={}; NAVX.needed.forEach(n=>{ if(!byPath[n.path]) needed[n.path]=n; });
  const known=new Set(Object.keys(byPath).concat(Object.keys(needed)));
  const missing=new Set();
  known.forEach(p=>{ const parts=p.split('/').filter(Boolean); for(let i=1;i<parts.length;i++){ const par='/'+parts.slice(0,i).join('/'); if(!known.has(par)) missing.add(par); } });
  const kids={};
  new Set(Array.from(known).concat(Array.from(missing))).forEach(p=>{ const par=navParent(p); (kids[par]=kids[par]||[]).push(p); });
  const rank=p=>NAVX.order[p]!=null?NAVX.order[p]:1e6;
  const sk=NAVX.sort;
  const keyOf=p=>{ const r=byPath[p]; if(!sk) return 0;
    if(sk.k==='url') return p;
    if(sk.k==='new') return r?(REMAPS[r.url]?navEff(r):''):'';
    if(sk.k==='sess') return r?(+r.sess_lt||0):0; return 0; };
  const sibs=par=>(kids[par]||[]).slice().sort((a,b)=>{
    if(sk){ const x=keyOf(a), y=keyOf(b); if(x!==y) return (x<y?-1:1)*sk.dir; return a<b?-1:1; }
    return rank(a)-rank(b)||(a<b?-1:1); });
  const out=[];
  (function walk(par,depth){ sibs(par).forEach(p=>{ out.push({p:p,depth:depth,r:byPath[p],need:needed[p],missing:!byPath[p]&&!needed[p]}); walk(p,depth+1); }); })('',0);
  return {out:out, sibs:sibs, keptN:kept.length, missingN:missing.size};
}
function navSort(k){
  const c=NAVX.sort;
  if(!c||c.k!==k) NAVX.sort={k:k,dir:1}; else if(c.dir===1) NAVX.sort={k:k,dir:-1}; else NAVX.sort=null;
  saveNav(); renderRemap();
}
function navMove(p,dir){
  const arr=navTree().sibs(navParent(p)); const i=arr.indexOf(p), j=i+dir;
  if(NAVX.sort){ NAVX.sort=null; }
  if(i<0||j<0||j>=arr.length) return;
  arr.forEach((q,k)=>{ NAVX.order[q]=k; });
  const t=NAVX.order[arr[i]]; NAVX.order[arr[i]]=NAVX.order[arr[j]]; NAVX.order[arr[j]]=t;
  saveNav(); renderRemap();
}
function navAddNeeded(){
  let p=(document.getElementById('nav-add-path').value||'').trim().toLowerCase();
  const title=(document.getElementById('nav-add-title').value||'').trim();
  if(!p){ alert('Type the path the new page will live at, e.g. /living-options/memory-care'); return; }
  if(p.charAt(0)!=='/') p='/'+p;
  p=p.replace(/[/]+$/,'')||'/';
  if(NAVX.needed.some(n=>n.path===p)){ alert('A "page needed" entry already exists at '+p); return; }
  const src=(document.getElementById('nav-add-src').value||'').trim();
  NAVX.needed.push({path:p,title:title,src:src});
  if(src){ (PD[src]=PD[src]||{}).target=p; if(!PD[src].d) PD[src].d='carry'; savePD(); }
  document.getElementById('nav-add-path').value=''; document.getElementById('nav-add-title').value=''; document.getElementById('nav-add-src').value='';
  saveNav(); renderRemap();
}
function navEditNeeded(el){
  const p=el.dataset.p, f=el.dataset.f, n=NAVX.needed.find(q=>q.path===p); if(!n) return;
  let v=(el.value||'').trim();
  if(f==='title'){ n.title=v; }
  else if(f==='src'){
    const old=n.src; n.src=v;                 // keep the PDFs tab in step with this entry
    if(old&&PD[old]&&PD[old].target===p) delete PD[old].target;
    if(v){ (PD[v]=PD[v]||{}).target=p; if(!PD[v].d) PD[v].d='carry'; }
    savePD();
  }
  else if(f==='path'){
    v=v.toLowerCase(); if(v&&v.charAt(0)!=='/') v='/'+v; v=v.replace(/[/]+$/,'')||'/';
    if(!el.value.trim()){ renderRemap(); return; }
    if(v!==p){
      if(NAVX.needed.some(q=>q.path===v)){ alert('Another page-needed entry already uses '+v+'.'); renderRemap(); return; }
      if(INV.some(r=>(D[r.url]||{}).kept&&navEff(r)===v)){ alert('A kept page already lives at '+v+'.'); renderRemap(); return; }
      if(NAVX.order[p]!=null){ NAVX.order[v]=NAVX.order[p]; delete NAVX.order[p]; }
      if(n.src&&PD[n.src]&&PD[n.src].target===p){ PD[n.src].target=v; savePD(); }
      n.path=v;
    }
  }
  saveNav(); renderRemap();
}
function navDelNeeded(p){ NAVX.needed=NAVX.needed.filter(n=>n.path!==p); saveNav(); renderRemap(); }
// ── Money plan: what to do about $ mentions on each kept page (saved in the browser) ──
const LSM=LS+'-money';
const MON=(function(){ try{ return JSON.parse(localStorage.getItem(LSM)||'{}')||{}; }catch(e){ return {}; } })();
function saveMon(){ try{ localStorage.setItem(LSM,JSON.stringify(MON)); }catch(e){} }
function setMoney(url,v){ if(v) MON[url]={plan:v}; else delete MON[url]; saveMon(); remapSummary(); }
function setMoneyLink(v){ MON._link=(v||'').trim(); saveMon(); }
function moneyCell(r){
  const n=r.price_n||0;
  if(!n) return '<span style="width:170px;flex-shrink:0"></span>';
  const cur=(MON[r.url]||{}).plan||'';
  const opt=(v,t)=>'<option value="'+v+'"'+(cur===v?' selected':'')+'>'+t+'</option>';
  const tip=(r.price_living?'Living-cost $. ':'')+'Tags: '+(r.price_tags||'none');
  return '<span style="width:170px;flex-shrink:0;white-space:nowrap" title="'+hx(tip)+'"><b style="color:#b45309;font-size:11px">'+(r.price_living?'🏠':'💲')+n+'</b> '
    +'<select data-url="'+hx(r.url)+'" onchange="setMoney(this.dataset.url,this.value)" style="font-size:11px;width:118px">'
    +opt('','plan…')+opt('edit','Edit the text')+opt('link','Link to pricing')+opt('keep','Keep as is')+'</select></span>';
}
function exportMoneyCsv(){
  const rows=[['url','title','new_path','price_mentions','living_cost','tags','plan','link_to']];
  const dflt=MON._link||'';
  navTree().out.forEach(x=>{ const r=x.r; if(!r||!(r.price_n>0)) return;
    const pl=(MON[r.url]||{}).plan||'';
    rows.push([r.url,r.title||'',x.p,r.price_n,r.price_living?'YES':'',r.price_tags||'',pl,pl==='link'?dflt:'']); });
  if(rows.length<=1){ alert('No kept pages with $ mentions yet.'); return; }
  dlCsv(rows,'ftj_money_plan.csv');
}
// ── Text edits tab: up to 12 "replace this / with this" pairs per kept page ──
const LSE=LS+'-textedits', TE_N=12;
const TE=(function(){ try{ return JSON.parse(localStorage.getItem(LSE)||'{}')||{}; }catch(e){ return {}; } })();
function saveTE(){ try{ localStorage.setItem(LSE,JSON.stringify(TE)); }catch(e){} }
// Pricing buttons: [button text, slug]. Clicking one inserts {{button:slug|text}} into the With-this box you last used.
const TE_BTNS=[['Pricing','/pricing'],['Bristol Pricing','/pricing/bristol-view-2027'],['Duplex Pricing','/pricing/duplexes-2027'],
  ['FTJ Building Pricing','/pricing/ftj-2027'],['Garden Apartments Pricing','/pricing/garden-apartments-2027'],
  ['Lillian Pratt Pricing','/pricing/lillian-pratt-2027'],['Memory Care Pricing','/pricing/memory-care-2027'],
  ['Skilled Nursing Pricing','/pricing/skilled-nursing-2027']];
let TE_LAST=null;
document.addEventListener('focusin',e=>{ if(e.target&&e.target.tagName==='TEXTAREA'&&e.target.dataset.k) TE_LAST=e.target; });
function teInsertBtn(b){
  const el=TE_LAST;
  if(!el||!document.body.contains(el)||el.dataset.k!=='r'){ alert('Click into a "With this" box first, then pick the button.'); return; }
  const code='{{button:'+b.dataset.p+'|'+b.dataset.t+'}}';
  const s=el.selectionStart==null?el.value.length:el.selectionStart, e2=el.selectionEnd==null?s:el.selectionEnd;
  el.value=el.value.slice(0,s)+code+el.value.slice(e2);
  el.focus(); el.selectionStart=el.selectionEnd=s+code.length; teSet(el);
}
function teFilled(u){ return (TE[u]||[]).filter(x=>x&&(x.f||'').trim()).length; }
function teBadge(){ const el=document.getElementById('tc-te'); if(el) el.textContent=Object.keys(TE).filter(u=>teFilled(u)>0).length; }
function teSet(el){
  const u=el.dataset.u, i=+el.dataset.i, k=el.dataset.k;
  const a=TE[u]=TE[u]||[]; while(a.length<=i) a.push({f:'',r:''});
  (a[i]=a[i]||{f:'',r:''})[k]=el.value;
  if(!a.some(x=>x&&((x.f||'').trim()||(x.r||'').trim()))) delete TE[u];
  saveTE(); teBadge(); teCount();
}
function teCount(){
  const el=document.getElementById('te-count'); if(!el) return;
  const pages=Object.keys(TE).filter(u=>teFilled(u)>0);
  el.textContent=pages.length+' page(s) with edits · '+pages.reduce((s,u)=>s+teFilled(u),0)+' replacement(s)';
}
function renderEdits(){
  const head=document.getElementById('te-head'), body=document.getElementById('te-body'); if(!head||!body) return;
  const all=document.getElementById('te-all').checked, q=(document.getElementById('te-q').value||'').toLowerCase();
  document.getElementById('te-btns').innerHTML=TE_BTNS.map(b=>'<button data-p="'+hx(b[1])+'" data-t="'+hx(b[0])+'" onmousedown="event.preventDefault()" onclick="teInsertBtn(this)" style="cursor:pointer;padding:1px 8px;border:1px solid #1F3864;background:#fff;border-radius:10px;font-size:11px" title="Inserts a button linking to '+hx(b[1])+'">'+hx(b[0])+'</button>').join('');
  let h='<tr><th style="min-width:260px;position:sticky;left:0;background:#1F3864;z-index:2">Page (opens live)</th><th>$</th>';
  for(let i=1;i<=TE_N;i++) h+='<th style="min-width:210px">Replace this #'+i+'</th><th style="min-width:210px">With this #'+i+'</th>';
  head.innerHTML=h+'</tr>';
  const rows=INV.filter(r=>(D[r.url]||{}).kept&&(all||r.price_n>0)&&(!q||((r.title||'')+' '+r.url).toLowerCase().indexOf(q)>=0))
    .sort((a,b)=>(b.price_n||0)-(a.price_n||0)||(a.url<b.url?-1:1));
  body.innerHTML=rows.map(r=>{
    const a=TE[r.url]||[];
    let c='<tr><td style="position:sticky;left:0;background:#fff;z-index:1"><a href="'+hx(r.url)+'" target="_blank" style="font-weight:bold;font-size:11px">'+hx(r.title||r.url)+'</a><br><span class="url-hint">'+hx(navPathOf(r.url))+'</span></td>'
      +'<td style="text-align:center;font-weight:bold;color:#b45309">'+(r.price_n||'')+'</td>';
    for(let i=0;i<TE_N;i++){ const x=a[i]||{f:'',r:''};
      c+='<td><textarea rows="2" data-u="'+hx(r.url)+'" data-i="'+i+'" data-k="f" onchange="teSet(this)" style="width:200px;font-size:11px">'+hx(x.f)+'</textarea></td>'
        +'<td><textarea rows="2" data-u="'+hx(r.url)+'" data-i="'+i+'" data-k="r" onchange="teSet(this)" style="width:200px;font-size:11px" placeholder="'+(x.f&&!x.r?'(removed)':'')+'">'+hx(x.r)+'</textarea></td>'; }
    return c+'</tr>';
  }).join('')||'<tr><td colspan="26" style="padding:20px;color:#888">No kept pages with $ mentions yet.</td></tr>';
  teBadge(); teCount();
}
function exportEditsCsv(){
  const hdr=['url','title','new_path','link_to'];
  for(let i=1;i<=TE_N;i++){ hdr.push('find_'+i,'replace_'+i); }
  const rows=[hdr];
  INV.forEach(r=>{ if(!teFilled(r.url)) return;
    const a=TE[r.url]||[]; const row=[r.url,r.title||'',navEff(r),MON._link||''];
    for(let i=0;i<TE_N;i++){ const x=a[i]||{}; row.push((x.f||'').trim(),x.r||''); }
    rows.push(row); });
  if(rows.length<=1){ alert('No text edits entered yet.'); return; }
  dlCsv(rows,'ftj_text_edits.csv');
}
function remapSummary(){
  const t=navTree(); const el=document.getElementById('remap-summary'); if(!el) return;
  const kp=INV.filter(r=>(D[r.url]||{}).kept&&r.price_n>0), pl=kp.filter(r=>(MON[r.url]||{}).plan).length;
  el.textContent=t.keptN+' kept pages · '+NAVX.needed.length+' page(s) needed · '+t.missingN+' missing parents · '+Object.values(REMAPS).filter(v=>v).length+' remaps set · 💲 '+pl+' of '+kp.length+' money pages planned';
  const ml=document.getElementById('mon-link'); if(ml&&document.activeElement!==ml) ml.value=MON._link||'';
}
function exportNavCsv(){
  const t=navTree(); const rows=[['order','depth','old_path','new_path','title','kind','source_pdf']];
  t.out.forEach((x,i)=>{ rows.push([i+1,x.depth,x.r?navPathOf(x.r.url):x.p,(x.r&&REMAPS[x.r.url])||'',x.r?(x.r.title||''):(x.need?x.need.title:''),x.r?'kept':x.need?'page needed':'missing parent',(x.need&&x.need.src)||'']); });
  if(rows.length<=1){ alert('The navigation list is empty.'); return; }
  dlCsv(rows,'ftj_navigation_map.csv');
}
function renderRemap(){
  const el=document.getElementById('remap-tree');
  const empty=document.getElementById('remap-empty');
  const t=navTree();
  if(!t.out.length){ el.style.display='none'; empty.style.display=''; remapSummary(); return; }
  el.style.display=''; empty.style.display='none';
  remapSummary();
  const hd=k=>NAVX.sort&&NAVX.sort.k===k?(NAVX.sort.dir===1?' ▲':' ▼'):'';
  const header='<div style="display:flex;align-items:center;gap:8px;padding:6px 8px;background:#1F3864;color:#fff;font-size:11px;font-weight:bold">'
    +'<span style="width:52px" title="Use the arrows to move a row by hand. Clicking a heading sorts and replaces the hand order on screen">Order</span>'
    +'<span style="flex:1;cursor:pointer" data-k="url" onclick="navSort(this.dataset.k)" title="Sort A-Z, then Z-A, then back to your hand order">Current URL / Path'+hd('url')+'</span>'
    +'<span style="width:300px;cursor:pointer" data-k="new" onclick="navSort(this.dataset.k)" title="Sort by new path">New path (leave blank = keep as-is)'+hd('new')+'</span>'
    +'<span style="width:170px;flex-shrink:0" title="Pages with $ mentions: choose what to do about them (edit the text, link to the pricing page, or keep)">💲 Money plan</span>'
    +'<span style="width:80px;text-align:right;cursor:pointer" data-k="sess" onclick="navSort(this.dataset.k)" title="Sort by sessions">Sessions'+hd('sess')+'</span></div>';
  const arrows=p=>'<span style="width:52px;flex-shrink:0;white-space:nowrap"><button data-p="'+hx(p)+'" onclick="navMove(this.dataset.p,-1)" style="cursor:pointer;padding:0 5px" title="Move up among its siblings">▲</button><button data-p="'+hx(p)+'" onclick="navMove(this.dataset.p,1)" style="cursor:pointer;padding:0 5px" title="Move down among its siblings">▼</button></span>';
  const rows=t.out.map(x=>{
    const pad='padding-left:'+(8+x.depth*20)+'px';
    const tick=x.depth>0?'<span style="color:#bbb;margin-right:4px;flex-shrink:0">└─</span>':'';
    if(x.missing){
      return '<div class="remap-node missing" style="'+pad+'">'+arrows(x.p)+tick+'<span style="flex:1;color:#e74c3c">⚠ <b>'+hx(x.p)+'</b> <small>(no page here — needed as parent)</small></span>'
        +'<span style="width:300px;font-size:10px;color:#e74c3c">Create this page in new site, or use Add page needed above</span><span style="width:170px;flex-shrink:0"></span><span style="width:80px"></span></div>';
    }
    if(x.need){
      return '<div class="remap-node" style="'+pad+';background:#fff8e1;border-left:3px solid #f0a020">'+arrows(x.p)+tick+'<span style="flex:1;display:flex;gap:4px;flex-wrap:wrap;align-items:center"><span style="color:#b45309;white-space:nowrap;font-weight:bold">(page needed)</span>'
          +'<input data-p="'+hx(x.p)+'" data-f="title" value="'+hx(x.need.title||'')+'" placeholder="Title" onchange="navEditNeeded(this)" style="width:170px" title="Edit the title" />'
          +'<input data-p="'+hx(x.p)+'" data-f="path" value="'+hx(x.p)+'" placeholder="/path" onchange="navEditNeeded(this)" style="width:230px;font-family:monospace" title="Edit the path this page will live at" />'
          +'<input data-p="'+hx(x.p)+'" data-f="src" value="'+hx(x.need.src||'')+'" placeholder="Source PDF URL or path (optional)" onchange="navEditNeeded(this)" style="width:230px" title="Add or change the PDF this page is built from" /></span>'
        +'<span style="width:300px"><button data-p="'+hx(x.p)+'" onclick="navDelNeeded(this.dataset.p)" style="cursor:pointer;padding:1px 8px">✕ Remove</button></span><span style="width:170px;flex-shrink:0"></span><span style="width:80px"></span></div>';
    }
    const r=x.r, cur=REMAPS[r.url]||'';
    return '<div class="remap-node kept" style="'+pad+'">'+arrows(x.p)+tick+'<span style="flex:1;min-width:0"><a href="'+hx(r.url)+'" target="_blank" style="font-weight:'+(x.depth===0?'bold':'normal')+';font-size:11px">'+hx(r.title||x.p.split('/').pop()||'/')+'</a> <span class="remap-orig">'+hx(navPathOf(r.url))+'</span>'+(x.p!==navPathOf(r.url)?' <span style="color:#1F3864;font-size:10px">→ '+hx(x.p)+'</span>':'')+'</span>'
      +'<input class="remap-slug" placeholder="'+hx(navPathOf(r.url))+'" value="'+hx(cur||navPathOf(r.url))+'" data-url="'+hx(r.url)+'" oninput="setRemap(this.dataset.url,this.value,true);remapSummary()" onchange="renderRemap()" title="Type the new path, then press Enter or click away: the page moves to its new place in the tree" />'
      +moneyCell(r)
      +'<span style="width:80px;text-align:right;font-size:11px;color:#27ae60">'+fmt(r.sess_lt)+'</span></div>';
  });
  el.innerHTML=header+rows.join('');
}
function exportHtaccess(){
  const lines=['# FTJ Site Redirect Map — generated '+new Date().toLocaleDateString(),'# Format: Redirect 301 /old-path /new-path',''];
  INV.forEach(r=>{
    const d=D[r.url]||{};
    const newPath=REMAPS[r.url]||'';
    if(!newPath) return;
    try{ const old=new URL(r.url).pathname; if(old.replace(/[/]+$/,'').toLowerCase()===newPath.replace(/[/]+$/,'').toLowerCase()) return; lines.push(`Redirect 301 ${old} ${newPath}`); }catch(e){}
  });
  if(lines.length<=3){ alert('No remaps set yet. Fill in new paths in the table first.'); return; }
  const a=document.createElement('a'); a.href='data:text/plain;charset=utf-8,'+encodeURIComponent(lines.join('\\n'));
  a.download='ftj_redirects.htaccess'; a.click();
}
function exportWpRedirection(){
  const rows=[['source','target','regex','priority']];
  INV.forEach(r=>{
    const newPath=REMAPS[r.url]||'';
    if(!newPath) return;
    try{ const old=new URL(r.url).pathname; if(old.replace(/[/]+$/,'').toLowerCase()===newPath.replace(/[/]+$/,'').toLowerCase()) return; rows.push([old,newPath,'0','10']); }catch(e){}
  });
  if(rows.length<=1){ alert('No remaps set yet. Fill in new paths in the table first.'); return; }
  dlCsv(rows,'ftj_wp_redirection.csv');
}

// ── Filter ───────────────────────────────────────────────────
let sortCol=-1, sortAsc=true, currentPanel='inventory';
// ── KPIs: toggles that FILTER the inventory (nothing is decided until you press Keep/Dismiss) ──
const LSK = LS+'-kpi2';
const _RD=(INV.find(r=>r.recent_days)||{}).recent_days, _YD=(INV.find(r=>r.year_days)||{}).year_days;
const KPI_KEEP=[
  {id:'mod',  pre:'🔵🟢 Modified in the last 6 months (blue + green dates)', post:'', s:'modified in the last 6 months',
     test:r=>{ const c=dageCls(r.modified); return c==='da0'||c==='da1'; }},
  {id:'yr',   pre:'More than', num:100, post:'views in the last '+(_YD||'12-month')+' days', s:'views in the 12-month window',
     test:(r,n)=>r.views_year!=null&&r.views_year>n},
  {id:'rec',  pre:'At least', num:50, post:'views in the last '+(_RD||'recent')+' days', s:'views in the recent window',
     test:(r,n)=>!!r.traffic_now&&r.views_recent>=n},
  {id:'life', pre:'More than', num:1000, post:'views since """ + ga_start + """ (whole export, about 4.8 years)', s:'views over the whole export',
     test:(r,n)=>r.pageviews>n},
  {id:'kany', pre:'💲 Has any $ mention', post:'', s:'has a $ mention', test:r=>r.price_n>0},
  {id:'kliv', pre:'💲 Has a living-cost $ (rent / community fee / care level)', post:'', s:'has a living-cost $', test:r=>!!r.price_living}
];
const KPI_REMOVE=[
  {id:'dred', pre:'🔴 Modified 18-24 months ago (red)', post:'', s:'modified red', test:r=>dageCls(r.modified)==='da4'},
  {id:'dgry', pre:'⚪ Modified 24+ months ago (grey)', post:'', s:'modified grey', test:r=>dageCls(r.modified)==='da5'},
  {id:'dyel', pre:'🟡 Modified 6-12 months ago (yellow)', post:'', s:'modified yellow', test:r=>dageCls(r.modified)==='da2'},
  {id:'dora', pre:'🟠 Modified 12-18 months ago (orange)', post:'', s:'modified orange', test:r=>dageCls(r.modified)==='da3'},
  {id:'tfad', pre:'Traffic Fading', post:'', s:'traffic fading', test:r=>r.traffic_now==='Fading'},
  {id:'tdec', pre:'Traffic Declining', post:'', s:'traffic declining', test:r=>r.traffic_now==='Declining'},
  {id:'ttri', pre:'Traffic Trickle (under 1 view a day)', post:'', s:'traffic trickle', test:r=>r.traffic_now==='Trickle'},
  {id:'rany', pre:'💲 Has any $ mention', post:'', s:'has a $ mention', test:r=>r.price_n>0},
  {id:'roth', pre:'💲 Has $ mentions but none are living-cost (events, donations, other)', post:'', s:'has only non-living-cost $', test:r=>r.price_n>0&&!r.price_living}
];
function kpiBox(list,pf){
  return list.map(k=>'<label style="white-space:nowrap"><input type="checkbox" id="'+pf+'-'+k.id+'" onchange="kpiChanged()" /> '+k.pre+' '
    +(k.num!=null?'<input type="number" id="'+pf+'n-'+k.id+'" value="'+k.num+'" min="0" style="width:64px" oninput="kpiChanged()" />':'')
    +' '+k.post+' <span id="'+pf+'c-'+k.id+'" style="color:#2563eb"></span></label>').join('');
}
function kpiBuild(){
  const kb=document.getElementById('kpi-keep-controls'), rb=document.getElementById('kpi-remove-controls'); if(!kb||!rb) return;
  kb.innerHTML=kpiBox(KPI_KEEP,'kk'); rb.innerHTML=kpiBox(KPI_REMOVE,'kr');
  try{
    const st=JSON.parse(localStorage.getItem(LSK)||'{}');
    [[KPI_KEEP,'kk','keep'],[KPI_REMOVE,'kr','remove']].forEach(([list,pf,grp])=>list.forEach(k=>{
      const v=(st[grp]||{})[k.id]; if(!v) return;
      document.getElementById(pf+'-'+k.id).checked=!!v.on;
      if(k.num!=null&&v.n!=null) document.getElementById(pf+'n-'+k.id).value=v.n; }));
    if(st.kmode) document.getElementById('kpi-kmode').value=st.kmode;
    if(st.rmode) document.getElementById('kpi-rmode').value=st.rmode;
    if(st.show) document.getElementById('kpi-show').value=st.show;
    if(st.tie!=null) document.getElementById('kpi-tie').checked=!!st.tie;
  }catch(e){}
}
function kpiState(){
  const st={kmode:document.getElementById('kpi-kmode').value, rmode:document.getElementById('kpi-rmode').value,
            show:document.getElementById('kpi-show').value, tie:document.getElementById('kpi-tie').checked, keep:{}, remove:{}};
  KPI_KEEP.forEach(k=>{ st.keep[k.id]={on:document.getElementById('kk-'+k.id).checked, n:k.num!=null?+document.getElementById('kkn-'+k.id).value:null}; });
  KPI_REMOVE.forEach(k=>{ st.remove[k.id]={on:document.getElementById('kr-'+k.id).checked, n:null}; });
  return st;
}
function kpiChanged(){ try{ localStorage.setItem(LSK, JSON.stringify(kpiState())); }catch(e){} filterTable(); cfBadge(); }
const KPI_SEG=[['auto','Auto'],['km','Keep matches'],['km_not_rm','Clean keeps'],['rm','Remove matches'],['rm_not_km','Safe to dismiss'],['both','Conflicts'],['neither','Neither'],['not_km','Not keep']];
function kpiSegRender(){
  const st=kpiState(), eff=kpiShowMode(st);
  document.getElementById('kpi-seg').innerHTML=KPI_SEG.map(([v,l])=>{
    const on=(st.show===v), isEff=(st.show==='auto'&&v!=='auto'&&eff===v);
    return '<button data-v="'+v+'" onclick="kpiSetShow(this.dataset.v)" style="border:0;border-right:1px solid #ccd;padding:3px 9px;cursor:pointer;background:'+(on?'#1f3864':isEff?'#cfdcf7':'#fff')+';color:'+(on?'#fff':'#223')+'">'+l+'</button>';
  }).join('');
}
function kpiSetShow(v){ document.getElementById('kpi-show').value=v; kpiChanged(); }
function kpiSwap(){ const eff=kpiShowMode(kpiState()); document.getElementById('kpi-show').value=(eff==='km')?'rm':'km'; kpiChanged(); }
function kpiSets(r,st){
  const ka=KPI_KEEP.filter(k=>st.keep[k.id].on), ra=KPI_REMOVE.filter(k=>st.remove[k.id].on);
  const run=(list,grp,mode)=>{ if(!list.length) return false; const f=k=>k.test(r,grp[k.id].n); return mode==='all'?list.every(f):list.some(f); };
  return {ka:ka.length, ra:ra.length, km:run(ka,st.keep,st.kmode), rm:run(ra,st.remove,st.rmode)};
}
function kpiShowMode(st){
  const ka=KPI_KEEP.some(k=>st.keep[k.id].on), ra=KPI_REMOVE.some(k=>st.remove[k.id].on);
  return st.show!=='auto'?st.show:(ka&&ra?'rm_not_km':ka?'km':'rm');
}
function kpiMatch(r,st){
  const {ka,ra,km,rm}=kpiSets(r,st);
  if(!ka&&!ra) return true;
  if(r.artifact) return false;                 // plugin entries (bold-timeline) are never judged by the KPIs
  const isKept=!!(D[r.url]||{}).kept;          // pages already on the Keep list never appear in a removal view
  switch(kpiShowMode(st)){
    case 'km': return km; case 'km_not_rm': return km&&!rm;
    case 'rm': return !isKept&&rm&&!(st.tie&&km);
    case 'rm_not_km': return !isKept&&rm&&!km;
    case 'both': return km&&rm;
    case 'neither': return !isKept&&!km&&!rm;
    case 'not_km': return !isKept&&!km;
  }
  return true;
}
const KPI_DESC={km:'meeting the ticked KEEP KPIs', km_not_rm:'meeting a ticked KEEP KPI and no ticked REMOVE KPI (clean keeps)', rm:'meeting the ticked REMOVE KPIs', rm_not_km:'meeting a ticked REMOVE KPI that no ticked KEEP KPI saves',
  both:'meeting a keep AND a remove KPI (conflicts)', neither:'meeting neither', not_km:'NOT meeting the ticked KEEP KPIs'};
function kpiSummary(shown){
  const st=kpiState(), base=INV.filter(r=>!r.artifact&&r.status==='publish');
  KPI_KEEP.forEach(k=>{ const el=document.getElementById('kkc-'+k.id); if(el) el.textContent='('+base.filter(r=>k.test(r,st.keep[k.id].n)).length+')'; });
  KPI_REMOVE.forEach(k=>{ const el=document.getElementById('krc-'+k.id); if(el) el.textContent='('+base.filter(r=>k.test(r,st.remove[k.id].n)).length+')'; });
  const ka=KPI_KEEP.filter(k=>st.keep[k.id].on).length, ra=KPI_REMOVE.filter(k=>st.remove[k.id].on).length;
  let msg=(ka||ra)?(shown+' of '+INV.length+' pages shown: '+KPI_DESC[kpiShowMode(st)]):'no KPI ticked - showing everything';
  if(ka&&ra){ const c=base.filter(r=>{ const x=kpiSets(r,st); return x.km&&x.rm; }).length; msg+=' · '+c+' page'+(c===1?'':'s')+' meet both a keep and a remove KPI'; }
  if(['rm','rm_not_km','neither','not_km'].indexOf(kpiShowMode(st))>=0){ const nk=base.filter(r=>(D[r.url]||{}).kept).length; if(nk) msg+=' · '+nk+' kept page'+(nk===1?'':'s')+' never shown in this view'; }
  if(st.tie&&ka&&ra) msg+=' · tie goes to keeper';
  document.getElementById('kpi-summary').textContent=msg;
  kpiSegRender();
}
function kpiTicked(st){
  return KPI_KEEP.filter(k=>st.keep[k.id].on).map(k=>'keep: '+k.s).concat(KPI_REMOVE.filter(k=>st.remove[k.id].on).map(k=>'remove: '+k.s)).join(', ');
}
function bulkMark(kind){
  const st=kpiState();
  let rows=INV_F.filter(r=>!r.artifact&&!((D[r.url]||{}).kept||(D[r.url]||{}).dismissed));
  let protectedN=0;
  if(kind==='dismiss'&&st.tie){ const safe=rows.filter(r=>!kpiSets(r,st).km); protectedN=rows.length-safe.length; rows=safe; }
  if(!rows.length){ alert('No undecided pages to '+(kind==='keep'?'keep':'dismiss')+' in the current view.'+(protectedN?' ('+protectedN+' skipped because they meet a keep KPI - tie goes to keeper.)':'')); return; }
  const what=kind==='keep'?'KEEP':'DISMISS';
  if(!confirm('Mark '+rows.length+' undecided pages in the current view as '+what+'?\\n\\nView: '+KPI_DESC[kpiShowMode(st)]+(protectedN?'\\n\\n'+protectedN+' page'+(protectedN===1?'':'s')+' left alone because they meet a ticked KEEP KPI (tie goes to keeper).':'')+'\\n\\nPages already marked Keep or Dismiss are not touched.'+(kind==='keep'?'':' Dismissed pages stay on the Not Kept tab, where each one can be moved back to Keep.'))) return;
  const why=kpiTicked(st);
  snapD((kind==='keep'?'Keep':'Dismiss')+' all shown ('+rows.length+')');
  rows.forEach(r=>{ const x=getD(r.url);
    if(kind==='keep'){ x.kept=true; delete x.dismissed; } else { x.dismissed=true; delete x.kept; }
    if(!x.note&&why) x.note=(kind==='keep'?'Kept':'Dismissed')+' by KPI view ('+why+')'; });
  persist(); refreshDecisionLists(); renderInventory(INV_F);
}
function dismissNotKept(){
  const st=kpiState();
  const pub=INV.filter(r=>!r.artifact&&r.status==='publish');
  const kept=pub.filter(r=>(D[r.url]||{}).kept).length;
  const rows=pub.filter(r=>!((D[r.url]||{}).kept||(D[r.url]||{}).dismissed));
  if(!kept){ alert('No pages are marked Keep yet, so nothing is protected - this would dismiss every page. Mark your keepers first.'); return; }
  if(!rows.length){ alert('Every page is already either kept or dismissed.'); return; }
  const meet=rows.filter(r=>kpiSets(r,st).km).length;
  if(!confirm('Dismiss '+rows.length+' pages that are not on the Keep list?\\n\\n'+kept+' kept pages are not touched.'+(meet?'\\n\\n'+meet+' of the pages to be dismissed meet a ticked KEEP KPI but are not marked Keep. Cancel and use Keep all shown first if they should stay.':'')+'\\n\\nThey go to the Dismissed list and stay on the Not Kept tab. Undo is available right afterwards.')) return;
  snapD('Dismiss everything not kept ('+rows.length+')');
  rows.forEach(r=>{ const x=getD(r.url); x.dismissed=true; delete x.kept; if(!x.note) x.note='Dismissed: not on the Keep list'; });
  persist(); refreshDecisionLists(); renderInventory(INV_F);
  if(currentPanel==='notkept') renderNotKept();
}

// ── Conflicts tab: pages that meet a ticked KEEP KPI and a ticked REMOVE KPI - decide each one ──
function kpiWhy(r,st){
  return {keep:KPI_KEEP.filter(k=>st.keep[k.id].on&&k.test(r,st.keep[k.id].n)).map(k=>k.s),
          remove:KPI_REMOVE.filter(k=>st.remove[k.id].on&&k.test(r,st.remove[k.id].n)).map(k=>k.s)};
}
function cfAll(){
  if(!document.getElementById('kk-mod')) return [];
  const st=kpiState();
  return INV.filter(r=>!r.artifact&&r.status==='publish').filter(r=>{ const x=kpiSets(r,st); return x.km&&x.rm; });
}
function cfBadge(){ const el=document.getElementById('tc-cf'); if(el) el.textContent=cfAll().length; }
function cfRows(){
  _cfSt=kpiState();
  const st=document.getElementById('cf-state').value, q=(document.getElementById('cf-q').value||'').toLowerCase();
  let rows=cfAll();
  if(st==='open') rows=rows.filter(r=>!((D[r.url]||{}).kept||(D[r.url]||{}).dismissed));
  if(q) rows=rows.filter(r=>(r.url+' '+r.title).toLowerCase().indexOf(q)>=0);
  rows=applySort(rows,'cf');
  return rows;
}
function renderConflicts(){
  markSort('cf');
  const st=kpiState(), all=cfAll(), rows=cfRows();
  const decided=all.filter(r=>(D[r.url]||{}).kept||(D[r.url]||{}).dismissed).length;
  document.getElementById('cf-count').textContent=rows.length+' shown · '+all.length+' conflicts in total · '+decided+' resolved';
  const t=kpiTicked(st);
  document.getElementById('cf-ticks').textContent=t?('KPIs ticked on the URL Inventory tab: '+t):'No KPIs are ticked - tick at least one KEEP and one REMOVE KPI on the URL Inventory tab.';
  const seg=(u,kind,on)=>'<button data-u="'+hx(u)+'" data-k="'+kind+'" onclick="cfSet(this.dataset.u,this.dataset.k)" style="border:1px solid #bbb;padding:2px 9px;cursor:pointer;background:'+(on?(kind==='keep'?'#27ae60':'#c0392b'):'#fff')+';color:'+(on?'#fff':'#333')+'">'+(kind==='keep'?'Keep':'Dismiss')+'</button>';
  document.getElementById('cf-body').innerHTML=rows.slice(0,1500).map(r=>{
    const d=D[r.url]||{}, w=kpiWhy(r,st);
    return '<tr><td style="white-space:nowrap"><span style="display:inline-flex">'+seg(r.url,'keep',!!d.kept)+seg(r.url,'dismiss',!!d.dismissed)+'</span></td>'
      +'<td style="max-width:340px"><a href="#" data-u="'+hx(r.url)+'" onclick="openByUrl(this.dataset.u);return false">'+hx(shortPath(r.url))+'</a> <a href="'+hx(r.url)+'" target="_blank">↗</a><div style="color:#888">'+hx(r.title)+'</div></td>'
      +'<td style="color:#1e7a3a">'+w.keep.map(hx).join('<br>')+'</td><td style="color:#b3261e">'+w.remove.map(hx).join('<br>')+'</td>'
      +'<td style="text-align:right">'+fmt(r.pageviews)+'</td><td style="text-align:right">'+(r.views_year!=null?fmt(r.views_year):'')+'</td><td>'+hx(r.traffic_now||'')+'</td>'
      +'<td>'+dcell(r.modified)+'</td><td style="text-align:center">'+(r.price_n||'')+'</td><td>'+hx(r.suggest||'')+'</td><td>'+(d.kept?'<b style="color:#27ae60">Kept</b>':d.dismissed?'<b style="color:#c0392b">Dismissed</b>':'Undecided')+'</td></tr>';
  }).join('');
}
function cfSet(url,kind){
  const x=getD(url);
  if(kind==='keep'){ if(x.kept) delete x.kept; else { x.kept=true; delete x.dismissed; } }
  else { if(x.dismissed) delete x.dismissed; else { x.dismissed=true; delete x.kept; } }
  persist(); refreshDecisionLists(); renderConflicts();
}
function cfBulk(kind){
  if(kind==='dismiss'&&kpiState().tie){ alert('"Tie goes to keeper" is on, and every page here meets a keep KPI, so bulk-dismissing them is blocked. Untick Tie goes to keeper, or press Dismiss on individual rows.'); return; }
  const rows=cfRows().filter(r=>!((D[r.url]||{}).kept||(D[r.url]||{}).dismissed));
  if(!rows.length){ alert('No unresolved conflicts in the current view.'); return; }
  if(!confirm('Mark '+rows.length+' unresolved conflicts as '+(kind==='keep'?'KEEP':'DISMISS')+'?\\n\\nYou can still flip any single page afterwards.')) return;
  snapD('Conflicts: '+(kind==='keep'?'keep':'dismiss')+' all ('+rows.length+')');
  rows.forEach(r=>{ const x=getD(r.url); if(kind==='keep'){ x.kept=true; delete x.dismissed; } else { x.dismissed=true; delete x.kept; } });
  persist(); refreshDecisionLists(); renderConflicts();
}

// ── Keeper List tab: every kept page as a table, with buttons back to Not Kept ──
function kpRows(){
  const ty=document.getElementById('kp-type').value;
  const q=(document.getElementById('kp-q').value||'').toLowerCase();
  let rows=INV.filter(r=>(D[r.url]||{}).kept);
  if(ty) rows=rows.filter(r=>r.type===ty);
  if(q) rows=rows.filter(r=>(r.url+' '+r.title+' '+(((D[r.url]||{}).note)||'')).toLowerCase().indexOf(q)>=0);
  rows=applySort(rows,'kp');
  return rows;
}
function renderKeepers(){
  const body=document.getElementById('kp-body'); if(!body) return;
  markSort('kp');
  const all=INV.filter(r=>(D[r.url]||{}).kept).length, rows=kpRows();
  document.getElementById('kp-count').textContent=rows.length+' shown · '+all+' kept in total';
  const chip=s=>'<span style="font-weight:bold;color:'+(s==='Cut'?'#c0392b':s==='Redirect'?'#2563eb':s==='Keep'?'#27ae60':'#b45309')+'">'+hx(s||'')+'</span>';
  body.innerHTML=rows.slice(0,2000).map(r=>{
    const d=D[r.url]||{};
    return '<tr class="kept-row"><td style="white-space:nowrap"><button data-u="'+hx(r.url)+'" onclick="kpUnkeep(this.dataset.u)" style="cursor:pointer;padding:2px 8px" title="Takes the Keep mark off: the page goes back to Not Kept (undecided)">↩ Not Kept</button> '
      +'<button data-u="'+hx(r.url)+'" onclick="kpDismiss(this.dataset.u)" style="cursor:pointer;padding:2px 8px" title="Moves the page to Dismissed">🗑 Dismiss</button></td>'
      +'<td style="max-width:360px"><a href="#" data-u="'+hx(r.url)+'" onclick="openByUrl(this.dataset.u);return false">'+hx(shortPath(r.url))+'</a> <a href="'+hx(r.url)+'" target="_blank">↗</a><div style="color:#888">'+hx(r.title)+'</div></td>'
      +'<td>'+hx(r.type)+'</td><td style="text-align:right">'+fmt(r.pageviews)+'</td><td style="text-align:right">'+(r.views_year!=null?fmt(r.views_year):'')+'</td>'
      +'<td style="text-align:right">'+(r.traffic_now?fmt(r.views_recent):'')+'</td><td>'+hx(r.traffic_now||'')+'</td><td>'+dcell(r.modified)+'</td>'
      +'<td style="text-align:center">'+(r.price_n||'')+'</td><td>'+chip(r.suggest)+'</td><td style="max-width:300px;font-size:11px">'+hx(d.note||'')+'</td></tr>';
  }).join('');
}
function kpUnkeep(url){ const x=getD(url); delete x.kept; persist(); refreshDecisionLists(); renderInventory(INV_F); }
function kpDismiss(url){ const x=getD(url); x.dismissed=true; delete x.kept; persist(); refreshDecisionLists(); renderInventory(INV_F); }

// ── Not Kept tab: every page that is not marked Keep, with a one-click way back ──
function nkRows(){
  const st=document.getElementById('nk-state').value, ty=document.getElementById('nk-type').value;
  const q=(document.getElementById('nk-q').value||'').toLowerCase();
  let rows=INV.filter(r=>!r.artifact&&r.status==='publish'&&!(D[r.url]||{}).kept);
  if(st==='undecided') rows=rows.filter(r=>!(D[r.url]||{}).dismissed);
  else if(st==='dismissed') rows=rows.filter(r=>(D[r.url]||{}).dismissed);
  if(ty) rows=rows.filter(r=>r.type===ty);
  if(q) rows=rows.filter(r=>(r.url+' '+r.title+' '+(((D[r.url]||{}).note)||'')).toLowerCase().indexOf(q)>=0);
  rows=applySort(rows,'nk');
  return rows;
}
function renderNotKept(){
  markSort('nk');
  const rows=nkRows(); const total=INV.filter(r=>!r.artifact&&r.status==='publish').length;
  const kept=INV.filter(r=>!r.artifact&&r.status==='publish'&&(D[r.url]||{}).kept).length;
  document.getElementById('nk-count').textContent=rows.length+' shown · '+kept+' kept · '+(total-kept)+' not kept (of '+total+' pages)';
  const chip=s=>'<span style="font-weight:bold;color:'+(s==='Cut'?'#c0392b':s==='Redirect'?'#2563eb':s==='Keep'?'#27ae60':'#b45309')+'">'+hx(s||'')+'</span>';
  document.getElementById('nk-body').innerHTML=rows.slice(0,1500).map(r=>{
    const d=D[r.url]||{};
    return '<tr><td style="white-space:nowrap"><button data-u="'+hx(r.url)+'" onclick="nkKeep(this.dataset.u)" style="cursor:pointer;padding:2px 8px">✅ Keep</button></td>'
      +'<td style="max-width:360px"><a href="#" data-u="'+hx(r.url)+'" onclick="openByUrl(this.dataset.u);return false">'+hx(shortPath(r.url))+'</a> <a href="'+hx(r.url)+'" target="_blank">↗</a><div style="color:#888">'+hx(r.title)+'</div></td>'
      +'<td>'+hx(r.type)+'</td><td style="text-align:right">'+fmt(r.pageviews)+'</td><td style="text-align:right">'+(r.views_year!=null?fmt(r.views_year):'')+'</td>'
      +'<td style="text-align:right">'+(r.traffic_now?fmt(r.views_recent):'')+'</td><td>'+hx(r.traffic_now||'')+'</td><td>'+dcell(r.modified)+'</td>'
      +'<td style="text-align:center">'+(r.price_n||'')+'</td><td>'+chip(r.suggest)+'</td>'
      +'<td>'+(d.dismissed?'<b style="color:#6b7280">Dismissed</b>':'Undecided')+'</td>'
      +'<td><input class="remap-slug" style="width:200px" placeholder="/new-path/" value="'+hx(REMAPS[r.url]||'')+'" data-u="'+hx(r.url)+'" onchange="setRemap(this.dataset.u,this.value)" /></td>'
      +'<td style="max-width:300px;font-size:11px">'+hx(d.note||r.suggest_why||'')+'</td></tr>';
  }).join('');
}
function nkKeep(url){ const x=getD(url); x.kept=true; delete x.dismissed; persist(); refreshDecisionLists(); renderNotKept(); }


function filterTable(){
  const q=document.getElementById('search').value.toLowerCase();
  const st=document.getElementById('status-f').value;
  const ty=document.getElementById('type-f').value;
  const af=document.getElementById('artifact-f').value;
  if(currentPanel==='inventory'){
    let r=INV;
    if(st) r=r.filter(x=>x.status===st);
    if(ty) r=r.filter(x=>x.type===ty);
    if(af==='real')     r=r.filter(x=>!x.artifact);
    if(af==='artifact') r=r.filter(x=>x.artifact);
    if(document.getElementById('kept-only').checked) r=r.filter(x=>(D[x.url]||{}).kept);
    { const ks=kpiState(); r=r.filter(x=>kpiMatch(x,ks)); }
    if(QF==='orphan')   { const nu=navUrls(); r=r.filter(x=>!x.artifact&&x.status==='publish'&&!nu.has(x.url.replace(/\/$/,''))); }
    if(QF==='blog')     r=r.filter(x=>x.type==='post');
    if(QF==='notraffic')r=r.filter(x=>x.sess_lt===0&&!x.artifact&&x.status==='publish');
    if(QF==='migrate')  r=r.filter(x=>x.grade==='Migrate');
    if(QF==='archive')  r=r.filter(x=>x.grade==='Archive');
    if(QF==='kept')     r=r.filter(x=>(D[x.url]||{}).kept);
    if(QF==='price')    r=r.filter(x=>x.price_n>0);
    if(QF==='living')   r=r.filter(x=>x.price_living);
    if(QF==='scut')     r=r.filter(x=>x.suggest==='Cut');
    if(QF==='skeep')    r=r.filter(x=>x.suggest==='Keep');
    if(QF==='sreview')  r=r.filter(x=>x.needs_review);
    if(QF==='unkphone') r=r.filter(x=>x.phone_unk>0);
    if(QF==='aicited')  r=r.filter(x=>x.ai_cited>0);
    if(QF==='sredirect') r=r.filter(x=>x.suggest==='Redirect');
    if(QF==='stopped')  r=r.filter(x=>x.traffic_now==='Stopped');
    if(QF==='quiet')    r=r.filter(x=>x.traffic_now==='Quiet');
    if(QF==='fading')   r=r.filter(x=>x.traffic_now==='Fading'||x.traffic_now==='Declining');
    if(QF==='active')   r=r.filter(x=>x.traffic_now==='Active');
    if(q) r=r.filter(x=>(x.url+x.title+x.h1+x.type+x.status).toLowerCase().includes(q));
    pruneSel(r); renderInventory(r); kpiSummary(r.length);
  } else if(currentPanel==='similar'){
    let r=PAIR; if(q) r=r.filter(x=>(x.url_a+x.title_a+x.url_b+x.title_b).toLowerCase().includes(q));
    renderSimilar(r);
  }
}
// ── Click-to-sort column headings (A-Z for text, high to low for numbers; click again to reverse) ──
const SORT={kp:{k:'views',d:-1}, nk:{k:'views',d:-1}, cf:{k:'views',d:-1}, pr:{k:'views',d:-1}, ph:{k:'pages',d:-1}, af:{k:'imp',d:1}, pd:{k:'kept',d:-1}};
let _cfSt=null;
const _invCols={
  page:{g:r=>(r.url||'').toLowerCase(),t:'s'}, type:{g:r=>r.type||'',t:'s'},
  views:{g:r=>r.pageviews||0,t:'n'}, year:{g:r=>r.views_year==null?null:r.views_year,t:'n'},
  recent:{g:r=>r.traffic_now?r.views_recent:null,t:'n'}, traffic:{g:r=>r.traffic_now||'',t:'s'},
  modified:{g:r=>r.modified||'',t:'s',d0:-1}, money:{g:r=>r.price_n||0,t:'n'}, suggest:{g:r=>r.suggest||'',t:'s'},
  note:{g:r=>(((D[r.url]||{}).note)||'').toLowerCase(),t:'s'},
  state:{g:r=>(D[r.url]||{}).kept?'Kept':(D[r.url]||{}).dismissed?'Dismissed':'Undecided',t:'s'},
  keepk:{g:r=>kpiWhy(r,_cfSt).keep.length,t:'n'}, remk:{g:r=>kpiWhy(r,_cfSt).remove.length,t:'n'}
};
const COLS={kp:_invCols, nk:_invCols, cf:_invCols,
  pr:{tag:{g:r=>r.tag,t:'s'}, amount:{g:r=>{ const m=String(r.x).match(/\d[\d,]*(?:\.\d+)?\s?([kKmM])?/); if(!m) return 0; let n=parseFloat(m[0].replace(/[^0-9.]/g,''))||0; if(m[1]&&/[kK]/.test(m[1])) n*=1000; if(m[1]&&/[mM]/.test(m[1])) n*=1000000; return n; },t:'n'}, ctx:{g:r=>r.c,t:'s'},
      page:{g:r=>pathOf(r.u),t:'s'}, suggest:{g:r=>r.s||'',t:'s'}, views:{g:r=>r.v||0,t:'n'}},
  ph:{number:{g:r=>r.number,t:'s'}, status:{g:r=>r.status,t:'s'}, known:{g:r=>(r.known_as||'').toLowerCase(),t:'s'},
      mentions:{g:r=>r.mentions,t:'n'}, pages:{g:r=>r.pages,t:'n'}, views:{g:r=>r.total_views||0,t:'n'},
      who:{g:r=>((X['ph:'+r.number]||{}).who||'').toLowerCase(),t:'s'}, action:{g:r=>((X['ph:'+r.number]||{}).action||'').toLowerCase(),t:'s'},
      new:{g:r=>((X['ph:'+r.number]||{}).new||''),t:'s'}},
  af:{imp:{g:r=>({'high-stakes':0,'normal':1,'minor':2}[r.imp]??3)*1000-(r.wrong||0),t:'n',d0:1}, fact:{g:r=>r.fact,t:'s'}, wrong:{g:r=>r.wrong||0,t:'n'}},
  pd:{state:{g:r=>pdState(r),t:'s'}, file:{g:r=>r.f.toLowerCase(),t:'s'}, pages:{g:r=>r.n.length,t:'n'}, kept:{g:r=>pdKept(r),t:'n'},
      target:{g:r=>((PD[r.u]||{}).target||''),t:'s'}, note:{g:r=>((PD[r.u]||{}).note||'').toLowerCase(),t:'s'}}
};
const SORT_BODY={kp:'kp-body', nk:'nk-body', cf:'cf-body', pr:'pr-body', ph:'ph-body', af:'af-body', pd:'pd-body'};
function applySort(rows,tab){
  const sd=SORT[tab], c=(COLS[tab]||{})[sd.k]; if(!c) return rows;
  const empty=v=>v===''||v==null||(typeof v==='number'&&isNaN(v));
  return rows.slice().sort((a,b)=>{
    const x=c.g(a), y=c.g(b), ex=empty(x), ey=empty(y);
    if(ex||ey) return ex&&ey?0:(ex?1:-1);                       // blanks always last
    const r=(c.t==='n')?(x-y):String(x).localeCompare(String(y),undefined,{numeric:true,sensitivity:'base'});
    return r*sd.d;
  });
}
function markSort(tab){
  const body=document.getElementById(SORT_BODY[tab]); if(!body) return;
  body.closest('table').querySelectorAll('th.sortable').forEach(th=>{
    const a=th.querySelector('.sarrow'); if(a) a.textContent=(th.dataset.k===SORT[tab].k)?(SORT[tab].d>0?' ▲':' ▼'):'';
  });
}
function sortBy(tab,k){
  const sd=SORT[tab], c=COLS[tab][k]; if(!c) return;
  if(sd.k===k) sd.d=-sd.d; else { sd.k=k; sd.d=(c.d0!=null?c.d0:(c.t==='s'?1:-1)); }
  ({kp:renderKeepers, nk:renderNotKept, cf:renderConflicts, pr:renderPrices, ph:renderPhones, af:renderFacts, pd:renderPdfs})[tab]();
}

// ── PDFs tab: every PDF the old site links to; decide which to carry over ──
const LSP=LS+'-pdf';
let PD={}; try{ PD=JSON.parse(localStorage.getItem(LSP)||'{}')||{}; }catch(e){}
function savePD(){ try{ localStorage.setItem(LSP,JSON.stringify(PD)); }catch(e){} }
function pdKept(r){ return r.n.filter(u=>(D[u]||{}).kept).length; }
function pdState(r){ const d=(PD[r.u]||{}).d; return d==='carry'?'Carry over':d==='drop'?'Drop':'Undecided'; }
function pdTitle(f){ return String(f||'').replace(/[.]pdf$/i,'').replace(/[-_]+/g,' ').trim(); }
function pdRows(){
  const st=document.getElementById('pd-dec').value, us=document.getElementById('pd-use').value;
  const q=(document.getElementById('pd-q').value||'').toLowerCase();
  let rows=EXTRA.pdfs;
  if(st) rows=rows.filter(r=>pdState(r)===st);
  if(us==='kept') rows=rows.filter(r=>pdKept(r)>0);
  else if(us==='nokept') rows=rows.filter(r=>pdKept(r)===0);
  if(q) rows=rows.filter(r=>(r.f+' '+r.u+' '+((PD[r.u]||{}).note||'')+' '+((PD[r.u]||{}).target||'')).toLowerCase().indexOf(q)>=0);
  return applySort(rows,'pd');
}
function pdBadge(){ const el=document.getElementById('tc-pd'); if(el) el.textContent=EXTRA.pdfs.filter(r=>!(PD[r.u]||{}).d).length; }
function renderPdfs(){
  markSort('pd');
  const rows=pdRows(), all=EXTRA.pdfs;
  const c=k=>all.filter(r=>pdState(r)===k).length;
  document.getElementById('pd-count').textContent=rows.length+' shown · '+all.length+' PDFs · '+c('Carry over')+' carry over · '+c('Drop')+' drop · '+c('Undecided')+' undecided';
  pdBadge();
  const btn=(u,k,on,lab)=>'<button data-u="'+hx(u)+'" data-k="'+k+'" onclick="pdSet(this.dataset.u,this.dataset.k)" style="border:1px solid #bbb;padding:2px 8px;cursor:pointer;background:'+(on?(k==='carry'?'#27ae60':'#c0392b'):'#fff')+';color:'+(on?'#fff':'#333')+'">'+lab+'</button>';
  document.getElementById('pd-body').innerHTML=rows.slice(0,1500).map(r=>{
    const d=PD[r.u]||{}, kn=pdKept(r), top=r.n.slice().sort((a,b)=>((D[b]||{}).kept?1:0)-((D[a]||{}).kept?1:0)).slice(0,3);
    return '<tr><td style="white-space:nowrap"><span style="display:inline-flex">'+btn(r.u,'carry',d.d==='carry','Carry over')+btn(r.u,'drop',d.d==='drop','Drop')+'</span></td>'
      +'<td style="max-width:300px"><a href="'+hx(r.u)+'" target="_blank">'+hx(r.f)+'</a><div style="color:#888;font-size:10px">'+hx(shortPath(r.u))+'</div></td>'
      +'<td style="text-align:center">'+r.n.length+'</td><td style="text-align:center;font-weight:bold;color:'+(kn?'#1e7a3a':'#999')+'">'+kn+'</td>'
      +'<td style="max-width:280px;font-size:11px">'+top.map(u=>pageLink(u,shortPath(u))+((D[u]||{}).kept?' ✅':'')).join('<br>')+(r.n.length>3?'<div style="color:#888">+'+(r.n.length-3)+' more</div>':'')+'</td>'
      +'<td><input class="remap-slug" style="width:200px" placeholder="/new-path/" value="'+hx(d.target||'')+'" data-u="'+hx(r.u)+'" onchange="pdTarget(this)" title="Where the page built from this PDF will live. Setting it adds a page-needed entry in the Remap Helper." /></td>'
      +'<td><input style="width:200px" value="'+hx(d.note||'')+'" data-u="'+hx(r.u)+'" onchange="pdNote(this)" /></td></tr>';
  }).join('');
}
function pdSet(u,k){ const x=PD[u]=PD[u]||{}; if(x.d===k) delete x.d; else x.d=k; savePD(); renderPdfs(); }
function pdNote(el){ const x=PD[el.dataset.u]=PD[el.dataset.u]||{}; x.note=el.value.trim(); if(!x.note) delete x.note; savePD(); }
function pdTarget(el){
  const u=el.dataset.u; let v=(el.value||'').trim().toLowerCase();
  if(v){ if(v.charAt(0)!=='/') v='/'+v; v=v.replace(/[/]+$/,'')||'/'; }
  if(v&&NAVX.needed.some(n=>n.path===v&&n.src!==u)){ alert('Another page-needed entry already uses '+v+'. Pick a different path or remove that entry in the Remap Helper.'); renderPdfs(); return; }
  const x=PD[u]=PD[u]||{};
  NAVX.needed=NAVX.needed.filter(n=>n.src!==u);
  if(v){ x.target=v; const r=EXTRA.pdfs.find(p=>p.u===u); NAVX.needed.push({path:v,title:pdTitle(r?r.f:''),src:u}); if(!x.d) x.d='carry'; }
  else delete x.target;
  savePD(); saveNav(); renderPdfs();
}
function pdDropUnused(){
  const rows=EXTRA.pdfs.filter(r=>!(PD[r.u]||{}).d&&pdKept(r)===0);
  if(!rows.length){ alert('Every PDF that is not linked from a kept page already has a decision.'); return; }
  if(!confirm('Mark '+rows.length+' undecided PDFs as DROP?'+String.fromCharCode(10,10)+'These are PDFs that no kept page links to. PDFs you have already decided are not touched. Undo is available.')) return;
  try{ localStorage.setItem(LSP+'-undo',JSON.stringify(PD)); }catch(e){}
  rows.forEach(r=>{ (PD[r.u]=PD[r.u]||{}).d='drop'; });
  savePD(); renderPdfs();
}
function pdUndo(){
  let prev=null; try{ prev=JSON.parse(localStorage.getItem(LSP+'-undo')||'null'); }catch(e){}
  if(!prev){ alert('Nothing to undo.'); return; }
  PD=prev; savePD(); try{ localStorage.removeItem(LSP+'-undo'); }catch(e){} renderPdfs();
}
function exportPdfCsv(){
  const rows=[['file','url','decision','target_path','pages_linking','kept_pages_linking','note','linked_from_kept']];
  EXTRA.pdfs.forEach(r=>{ const d=PD[r.u]||{};
    rows.push([r.f,r.u,pdState(r),d.target||'',r.n.length,pdKept(r),d.note||'',r.n.filter(u=>(D[u]||{}).kept).join(' | ')]); });
  dlCsv(rows,'ftj_pdf_decisions.csv');
}

// ── Extra tabs: Prices / Phones / AI facts ─────────────────────
const LSX = LS+'-extra';
let X = {}; try{ X = JSON.parse(localStorage.getItem(LSX)||'{}'); }catch(e){}
function saveX(){ try{ localStorage.setItem(LSX, JSON.stringify(X)); }catch(e){} }
function setX(el){ const k=el.dataset.k, f=el.dataset.f; (X[k]=X[k]||{})[f]=el.value; saveX(); }
function hx(s){ return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }
function pathOf(u){ try{ let p=new URL(u).pathname.toLowerCase(); if(p.length>1&&p.endsWith('/')) p=p.slice(0,-1); return p; }catch(e){ return u; } }
let INV_BY_PATH=null;
function openByUrl(u){
  if(!INV_BY_PATH){ INV_BY_PATH={}; INV.forEach(r=>{ if(r.url.indexOf('?')<0) INV_BY_PATH[pathOf(r.url)]=r; }); }
  const r=INV.find(x=>x.url===u)||INV_BY_PATH[pathOf(u)];
  if(r) openDrawer(r,null); else window.open(u,'_blank');
}
function shortPath(u){ const p=pathOf(u); return p.length>64?p.slice(0,61)+'…':p; }
function pageLink(u,label){
  return '<a href="#" data-u="'+hx(u)+'" onclick="openByUrl(this.dataset.u);return false" title="Open details">'+hx(label)+'</a> <a href="'+hx(u)+'" target="_blank" title="Open the page">↗</a>';
}
function anyLink(u){
  let h=''; try{ h=new URL(u).hostname; }catch(e){}
  return h.indexOf('franketobeyjones.com')>=0 && h.indexOf('www2')<0 ? pageLink(u,shortPath(u))
       : '<a href="'+hx(u)+'" target="_blank">'+hx(h.replace('www.','')+shortPath(u))+'</a>';
}
function initExtra(){
  EXTRA.prices.sort((a,b)=>b.v-a.v);
  const tags=[...new Set(EXTRA.prices.map(r=>r.tag))].sort();
  document.getElementById('pr-tag').innerHTML='<option value="">All tags</option>'+tags.map(t=>'<option>'+hx(t)+'</option>').join('');
  document.getElementById('tc-pr').textContent=EXTRA.prices.length;
  document.getElementById('tc-ph').textContent=EXTRA.phones.filter(r=>r.status==='UNKNOWN').length;
  document.getElementById('tc-af').textContent=EXTRA.facts.length;
  pdBadge(); teBadge();
}
function renderPrices(){
  const tag=document.getElementById('pr-tag').value, sg=document.getElementById('pr-sug').value;
  const q=(document.getElementById('pr-q').value||'').toLowerCase();
  let rows=EXTRA.prices;
  if(tag) rows=rows.filter(r=>r.tag===tag);
  if(sg==='none') rows=rows.filter(r=>!r.s); else if(sg) rows=rows.filter(r=>r.s===sg);
  if(q) rows=rows.filter(r=>(r.x+' '+r.c+' '+r.u+' '+r.t).toLowerCase().indexOf(q)>=0);
  rows=applySort(rows,'pr'); markSort('pr');
  document.getElementById('pr-count').textContent=rows.length+' of '+EXTRA.prices.length+' mentions';
  document.getElementById('pr-body').innerHTML=rows.slice(0,2000).map(r=>
    '<tr><td>'+hx(r.tag)+'</td><td style="white-space:nowrap"><b>'+hx(r.x)+'</b></td><td style="max-width:520px">'+hx(r.c)+'</td><td>'
    +pageLink(r.u,shortPath(r.u))+'<div style="color:#888">'+hx(r.t)+'</div></td><td>'+hx(r.s)+'</td><td style="text-align:right">'+fmt(r.v)+'</td></tr>').join('');
}
function renderPhones(){
  const st=document.getElementById('ph-st').value, q=(document.getElementById('ph-q').value||'').toLowerCase();
  let rows=EXTRA.phones;
  if(document.getElementById('kept-only').checked){   // kept pages only: the counts and page lists follow
    const bare=u=>String(u||'').replace(/[/]+$/,'').toLowerCase(), kept=INV.filter(p=>(D[p.url]||{}).kept);
    rows=rows.map(r=>{ const listed=new Set(r.urls.map(bare));
      const on=kept.filter(p=>listed.has(bare(p.url))||(p.phone_hits||[]).some(h=>h.n===r.number));
      return Object.assign({},r,{urls:on.map(p=>p.url),pages:on.length,
        total_views:on.reduce((t,p)=>t+(p.pageviews||0),0),
        mentions:on.reduce((t,p)=>t+Math.max(1,(p.phone_hits||[]).filter(h=>h.n===r.number).length),0)}); }).filter(r=>r.pages);
  }
  if(st==='UNKNOWN') rows=rows.filter(r=>r.status==='UNKNOWN'); else if(st==='known') rows=rows.filter(r=>r.status!=='UNKNOWN');
  if(q) rows=rows.filter(r=>{ const x=X['ph:'+r.number]||{}; return (r.number+' '+(r.known_as||'')+' '+(x.who||'')+' '+r.urls.join(' ')).toLowerCase().indexOf(q)>=0; });
  rows=applySort(rows,'ph'); markSort('ph');
  document.getElementById('ph-count').textContent=rows.length+' of '+EXTRA.phones.length+' numbers';
  document.getElementById('ph-body').innerHTML=rows.map(r=>{
    const x=X['ph:'+r.number]||{}, k='ph:'+hx(r.number);
    const inp=(f,w)=>'<td><input data-k="'+k+'" data-f="'+f+'" value="'+hx(x[f]||'')+'" oninput="setX(this)" style="width:'+w+'px" /></td>';
    return '<tr><td style="white-space:nowrap"><b>'+hx(r.number)+'</b></td>'
      +'<td style="font-weight:bold;color:'+(r.status==='UNKNOWN'?'#c0392b':'#27ae60')+'">'+hx(r.status)+'</td>'
      +'<td>'+hx(r.known_as||'')+(r.forwards_to?'<div style="color:#888">forwards to '+hx(r.forwards_to)+'</div>':'')+'</td>'
      +'<td style="text-align:right">'+r.mentions+'</td><td style="text-align:right">'+r.pages+'</td><td style="text-align:right">'+fmt(r.total_views)+'</td>'
      +'<td style="max-width:420px"><details><summary>'+r.urls.length+' page'+(r.urls.length===1?'':'s')+(r.pages>r.urls.length?' (first '+r.urls.length+')':'')+'</summary>'
      +r.urls.map(u=>'<div>'+pageLink(u,shortPath(u))+'</div>').join('')+'</details>'
      +'<div style="color:#666;margin-top:3px">'+hx((r.ctx||[])[0]||'')+'</div></td>'
      +inp('who',150)+inp('action',120)+inp('new',120)+'</tr>';
  }).join('');
}
function renderFacts(){
  markSort('af');
  let list=EXTRA.facts;
  if(document.getElementById('kept-only').checked){   // only facts cited on a kept page, showing just those pages
    const path=u=>String(u||'').replace(/^https?:[/][/][^/]+/i,'').replace(/[?#].*$/,'').replace(/[/]+$/,'').toLowerCase()||'/';
    const kept=new Set(INV.filter(p=>(D[p.url]||{}).kept).map(p=>path(p.url))), on=a=>a.filter(u=>kept.has(path(u)));
    list=list.map(f=>Object.assign({},f,{pw:on(f.pw),pr:on(f.pr),anyRight:f.pr.length>0})).filter(f=>f.pw.length||f.pr.length);
  }
  document.getElementById('af-count').textContent=list.length+' of '+EXTRA.facts.length+' facts';
  const rows=applySort(list,'af');
  document.getElementById('af-body').innerHTML=rows.map(f=>{
    const x=X['fact:'+f.fact]||{}, k='fact:'+hx(f.fact);
    return '<tr><td style="font-weight:bold;color:'+(f.imp==='high-stakes'?'#c0392b':'#555')+'">'+hx(f.imp)+'</td>'
      +'<td style="max-width:300px">'+hx(f.fact)+'<div style="color:#888">'+hx(f.models)+'</div></td>'
      +'<td style="text-align:right">'+f.wrong+'</td>'
      +'<td style="max-width:300px">'+(f.pw.length?f.pw.map(u=>'<div>'+anyLink(u)+'</div>').join(''):'<span style="color:#888">none</span>')+'</td>'
      +'<td style="max-width:300px">'+(f.pr.length?f.pr.map(u=>'<div>'+anyLink(u)+'</div>').join(''):(f.anyRight?'<span style="color:#888">only on pages not kept</span>':'<b style="color:#c0392b">no cited page shows it</b>'))+'</td>'
      +'<td style="max-width:260px;font-size:11px">'+hx(f.todo)+'</td>'
      +'<td><textarea data-k="'+k+'" data-f="value" oninput="setX(this)" rows="3" style="width:220px">'+hx(x.value||'')+'</textarea></td></tr>';
  }).join('');
}
function exportPhones(){
  const rows=[['Number','Status','Known as','Forwards to','Mentions','Pages','Total views','Pages (URLs)','Who / what is this','Action','New number']];
  EXTRA.phones.forEach(r=>{ const x=X['ph:'+r.number]||{};
    rows.push([r.number,r.status,r.known_as,r.forwards_to,r.mentions,r.pages,r.total_views,r.urls.join(' | '),x.who||'',x.action||'',x.new||'']); });
  dlCsv(rows,'ftj_phone_numbers_reviewed.csv');
}
function exportFacts(){
  const rows=[['Key fact','Importance','Wrong statements','Pages with wrong value','Pages with right value','What to do','Corrected value / decision']];
  EXTRA.facts.forEach(f=>{ const x=X['fact:'+f.fact]||{};
    rows.push([f.fact,f.imp,f.wrong,f.pw.join(' | '),f.pr.join(' | '),f.todo,x.value||'']); });
  dlCsv(rows,'ftj_ai_fact_corrections.csv');
}

function switchTab(p,el){
  currentPanel=p;
  document.querySelectorAll('.panel').forEach(x=>x.classList.remove('active'));
  document.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));
  document.getElementById('panel-'+p).classList.add('active'); el.classList.add('active');
  const inv=p==='inventory';
  ['status-f','type-f','artifact-f','dl'].forEach(id=>{
    const el2=document.getElementById(id); if(el2) el2.style.display=inv?'':'none';
  });
  const qf=document.getElementById('qfilters');
  if(qf) qf.style.display=inv?'flex':'none';
  const kb=document.getElementById('kpibar'); if(kb) kb.style.display=inv?'flex':'none';
  closeDrawer();
  if(p==='nav'){renderNav();return;}
  if(p==='prices'){renderPrices();return;}
  if(p==='notkept'){renderNotKept();return;}
  if(p==='conflicts'){renderConflicts();return;}
  if(p==='phones'){renderPhones();return;}
  if(p==='aifacts'){renderFacts();return;}
  if(p==='pdfs'){renderPdfs();return;}
  if(p==='edits'){renderEdits();return;}
  if(p==='remap'){renderRemap();return;}
  if(p==='keeper'||p==='dismissed'){refreshDecisionLists();return;}
  filterTable();
}
function switchNavTab(p,el){
  document.querySelectorAll('#panel-nav .stab').forEach(x=>x.classList.remove('active'));
  document.querySelectorAll('#panel-nav .sub-panel').forEach(x=>x.classList.remove('active'));
  el.classList.add('active');
  document.getElementById('subpanel-'+p).classList.add('active');
  if(p==='sitemap') renderSitemap();
}
function sortInv(col){
  if(sortCol===col) sortAsc=!sortAsc; else{sortCol=col;sortAsc=true;}
  const keys=[null,null,null,'url','title','type','status','score','created','modified','words','images','sess_lt','pageviews','avg_time','views_recent','traffic_now','b_vpd','b_score','b_diag','old_views','price_n','price_living','price_tags','err_grade','err_x','phone_unk','suggest','suggest_why','ai_cited','ai_wrong','ai_rate'];
  INV.sort((a,b)=>{const k=keys[col],av=a[k]??'',bv=b[k]??'';
    return(typeof av==='number'?av-bv:String(av).localeCompare(String(bv)))*(sortAsc?1:-1);});
  filterTable();
}

// ── Stats ────────────────────────────────────────────────────
function buildStats(){
  const nu=navUrls();
  const real=INV.filter(r=>!r.artifact), arts=INV.filter(r=>r.artifact);
  const pub=real.filter(r=>r.status==='publish');
  const noText=real.filter(r=>r.words===0&&r.status==='publish');
  const lt=real.reduce((s,r)=>s+(r.sess_lt||0),0);
  const orphans=pub.filter(r=>!nu.has(r.url.replace(/\/$/,'')));
  const blogs=INV.filter(r=>r.type==='post');
  const noTraff=pub.filter(r=>r.sess_lt===0);
  const migrate=INV.filter(r=>r.grade==='Migrate');
  const archive=INV.filter(r=>r.grade==='Archive');

  // Update quick filter counts
  document.getElementById('qfc-orphan').textContent='('+orphans.length+')';
  document.getElementById('qfc-blog').textContent='('+blogs.length+')';
  document.getElementById('qfc-notraffic').textContent='('+noTraff.length+')';
  document.getElementById('qfc-migrate').textContent='('+migrate.length+')';
  document.getElementById('qfc-archive').textContent='('+archive.length+')';
  document.getElementById('qfc-price').textContent='('+INV.filter(r=>r.price_n>0).length+')';
  document.getElementById('qfc-living').textContent='('+INV.filter(r=>r.price_living).length+')';
  document.getElementById('qfc-scut').textContent='('+INV.filter(r=>r.suggest==='Cut').length+')';
  document.getElementById('qfc-skeep').textContent='('+INV.filter(r=>r.suggest==='Keep').length+')';
  document.getElementById('qfc-sreview').textContent='('+INV.filter(r=>r.needs_review).length+')';
  document.getElementById('qfc-unkphone').textContent='('+INV.filter(r=>r.phone_unk>0).length+')';
  document.getElementById('qfc-aicited').textContent='('+INV.filter(r=>r.ai_cited>0).length+')';
  document.getElementById('qfc-sredirect').textContent='('+INV.filter(r=>r.suggest==='Redirect').length+')';
  document.getElementById('qfc-stopped').textContent='('+INV.filter(r=>r.traffic_now==='Stopped').length+')';
  document.getElementById('qfc-quiet').textContent='('+INV.filter(r=>r.traffic_now==='Quiet').length+')';
  document.getElementById('qfc-fading').textContent='('+INV.filter(r=>r.traffic_now==='Fading'||r.traffic_now==='Declining').length+')';
  document.getElementById('qfc-active').textContent='('+INV.filter(r=>r.traffic_now==='Active').length+')';
  document.getElementById('qfc-kept').textContent='('+Object.values(D).filter(d=>d.kept).length+')';
  document.getElementById('tc-inv').textContent=pub.length;
  document.getElementById('tc-sim').textContent=PAIR.length;

  // Compact strip — one row of clickable stat tiles
  const items=[
    {n:INV.length,   l:'Total URLs',  cls:'',        qf:''},
    {n:pub.length,   l:'Published',   cls:'',        qf:''},
    {n:arts.length,  l:'Artifacts',   cls:'ss-art',  qf:''},
    {n:noText.length,l:'No Text',     cls:'ss-warn', qf:''},
    {n:lt.toLocaleString(), l:'Sessions """ + ga_start + """–""" + ga_end + """', cls:'', qf:''},
    {n:migrate.length,l:'✅ Migrate',  cls:'ss-info', qf:'migrate'},
    {n:archive.length,l:'❌ Archive',  cls:'ss-warn', qf:'archive'},
    {n:orphans.length,l:'Orphans',    cls:'ss-warn', qf:'orphan'},
    {n:blogs.length, l:'Blog Posts',  cls:'',        qf:'blog'},
    {n:noTraff.length,l:'No Traffic', cls:'ss-warn', qf:'notraffic'},
  ];
  const el=document.getElementById('stats-strip');
  el.innerHTML='';
  items.forEach(({n,l,cls,qf})=>{
    const d=document.createElement('div');
    d.className='ss-item'+(cls?' '+cls:'');
    d.innerHTML=`<span class="ss-n">${n}</span><span class="ss-l">${l}</span>`;
    if(qf) d.onclick=()=>quickFilter(qf);
    el.appendChild(d);
  });
}

// ── Init ─────────────────────────────────────────────────────
try {
  [...new Set(INV.map(r=>r.type))].sort().forEach(t=>{
    const o=document.createElement('option'); o.value=t; o.textContent=t;
    document.getElementById('type-f').appendChild(o);
  });
  if(INV.some(r=>r.type==='bold-timeline')) document.getElementById('bold-notice').style.display='flex';
  document.getElementById('qfilters').style.display='flex';
  buildStats(); updateCounts(); INV_F=INV; initExtra(); kpiBuild(); filterTable(); undoLabel();
} catch(e) {
  console.error('Init error:', e);
  const tb = document.getElementById('inv-body');
  if(tb) tb.innerHTML = '<tr><td colspan="12" style="color:#c0392b;padding:20px;font-size:13px;font-weight:bold">'+
    '\u26a0 JS init error \u2014 check browser console (F12):<br><code style="font-size:11px">'+
    e.message+'</code></td></tr>';
}
</script>
</body>
</html>"""
    return html
# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    log.info("=" * 65)
    log.info("STEP 5 — Building reports")
    log.info("=" * 65)

    # Load data — use the most complete file available
    pages = (
        load_json(DATA_PAGES)    or
        load_json(DATA_CONTENT)  or []
    )
    if not pages:
        log.error("No page data found. Run at least 2_extract.py first.")
        sys.exit(1)

    menus    = load_json(DATA_MENUS,    fallback=[])
    sim_data = load_json(DATA_CLUSTERS, fallback=None)

    annotate_blog_scores(pages)
    annotate_pricing(pages)
    annotate_phones(pages)
    annotate_errors(pages)
    annotate_ai_errors(pages)
    annotate_traffic_trend(pages)
    annotate_suggestions(pages)
    log.info(f"Blog posts graded: {sum(1 for p in pages if 'blog_score' in p)}")
    log.info(f"Pages: {len(pages)}  |  Menu items: {len(menus)}  |  "
             f"Similarity data: {'yes' if sim_data else 'no'}")

    # ── Excel ──────────────────────────────────────────────────
    log.info("\nBuilding Excel workbook …")
    wb = Workbook()
    wb.remove(wb.active)   # remove default blank sheet

    build_summary_tab(wb, pages, sim_data)
    ga_start, ga_end = _load_ga_dates()
    build_inventory_tab(wb, pages, ga_start, ga_end)
    build_price_tab(wb, pages)
    build_phone_tab(wb, pages)
    build_unknown_numbers_tab(wb)
    build_ai_facts_tab(wb)
    build_content_tab(wb, pages)
    build_migration_tab(wb, pages)
    build_similarity_tab(wb, sim_data)
    build_nav_tab(wb, menus)

    wb.save(XL_OUT)
    log.info(f"  Saved → {XL_OUT}")

    # ── HTML ───────────────────────────────────────────────────
    log.info("\nBuilding HTML dashboard …")
    html, inv_json, text_json, pair_json, nav_json = build_html(pages, menus, sim_data)

    # ── Sanity check: </script> in a <script> block kills the page ──
    import re as _re
    script_blocks = _re.findall(r'<script[^>]*>(.*?)</script>', html, _re.DOTALL)
    for blk in script_blocks:
        # Simpler and actually correct: just search the raw string
        if '</script>' in html[html.index('<script>') + 8 : html.rindex('</script>')].lower():
            raise RuntimeError("Unescaped </script> inside the <script> block")
            log.error("The HTML will render blank. Check _jsafe() escaping in build_html.")
            raise RuntimeError("Unescaped </script> in generated HTML")
    log.info("  ✓ Script block safety check passed")
    # ── Write self-contained HTML ──────────────────────────────
    with open(HTML_OUT, "w", encoding="utf-8") as f:
        f.write(html)
    log.info(f"  Saved → {HTML_OUT}")

    log.info(f"\n{'='*65}")
    log.info("All done! Your deliverables are in the output/ folder:")
    log.info(f"  {XL_OUT}")
    log.info(f"  {HTML_OUT}")


if __name__ == "__main__":
    main()

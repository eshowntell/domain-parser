#!/usr/bin/env python3
"""
run.py — FTJ migration runner. One front door for the whole pipeline.

Each step either shells out to a real script (extra args pass through) or is a
MANUAL checkpoint that pauses with instructions (e.g. "now run Phoso"). Steps are
grouped into phases; you can run one step or a whole phase in order.

USAGE
─────
  python run.py                       # list every step, grouped by phase
  python run.py <step> [args...]      # run one step (extra args pass through)
  python run.py <phase>               # run a phase in order, pausing at each step
                                      #   phases: phase1  decide  media  content  phase3

EXAMPLES
────────
  python run.py crawl
  python run.py media-upload-dry
  python run.py reconcile --test
  python run.py media                 # guided media sequence incl. the Phoso pause
"""

import os
import subprocess

import run_log
import sys

try:                       # so box-drawing / arrows / emoji don't crash a cp1252 console
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PY   = sys.executable

# Each step is a dict:
#   phase   : grouping label
#   desc    : one-line description
#   script  : script filename to shell out to  (omit for a MANUAL checkpoint)
#   args    : baked-in args prepended before pass-through args
#   wp      : True if it WRITES to WordPress (prompts before running)
#   manual  : instruction text for a checkpoint (omit for a script step)
STEPS = {
    # ── Phase 1 — audit (crawl the OLD site → dashboard) ──────────────
    "crawl":     dict(phase="1·audit", script="1_crawl.py", args=[], wp=False,
                      desc="Crawl old site (REST + sitemap) → data/01_pages.json"),
    "extract":   dict(phase="1·audit", script="2_extract.py", args=[], wp=False,
                      desc="Extract text/images/links/menus → data/02_content.json"),
    "price-scan":dict(phase="1·audit", script="2b_price_scan.py", args=[], wp=False,
                      desc="Scan page text for $ / price mentions + length flags → data/02_price_scan.json, output/02_price_scan.csv"),
    "phone-scan":dict(phase="1·audit", script="2d_phone_scan.py", args=[], wp=False,
                      desc="Find phone numbers in page body text (±10 words of context), label known/unknown → data/02_phone_scan.json, output/02_phone_*.csv. Run after ga4 so page views are available"),
    "ai-errors": dict(phase="1·audit", script="2e_ai_errors.py", args=[], wp=False,
                      desc="Parse the AI answer-accuracy report (pages behind errors, wrong facts) → data/02_ai_errors.json, output/02_ai_*.csv"),
    "ga4":       dict(phase="1·audit", script="3_ga4_merge.py", args=[], wp=False,
                      desc="Merge GA4 CSVs → data/03_merged.json (pass --lifetime/--ninety, or none to skip)"),
    "similarity":dict(phase="1·audit", script="4_similarity.py", args=[], wp=False,
                      desc="TF-IDF similarity clusters → data/04_clusters.json"),
    "report":    dict(phase="1·audit", script="5_report.py", args=[], wp=False,
                      desc="Build audit Excel + HTML dashboard → output/"),
    "review-audit": dict(phase="1·audit", desc="MANUAL: review dashboard, export keeper + decisions CSVs",
                      manual="Open output/ftj_site_audit.html. Mark Keep/Dismiss, then export "
                             "ftj_keeper_list.csv (and the 06c decision CSVs). Place them in the "
                             "project root, then continue."),
    "phone-keepers": dict(phase="1·audit", script="2d_phone_scan.py", args=["--keepers"], wp=False,
                      desc="Keeper-only phone-number list from ftj_keeper_list.csv → output/02_phone_keepers.csv"),
    "price-keepers": dict(phase="1·audit", script="2b_price_scan.py", args=["--keepers"], wp=False,
                      desc="Keeper-only price worklist from ftj_keeper_list.csv (+ views/age) → output/02_price_keepers.csv. "
                           "Re-run any time you swap in a new keeper CSV"),

    "link-scan": dict(phase="1·audit", script="7_link_scan.py", args=[], wp=False,
                      desc="Read-only: links on kept pages/menus pointing at moved or dismissed pages -> output/07_link_*.csv "
                           "(needs ftj_keeper_list.csv, ftj_decisions.csv, ftj_remap_map.csv in the project root)"),

    # ── Phase 2 — decide what to keep/merge ───────────────────────────
    "group":     dict(phase="2·decide", script="6c_group.py", args=[], wp=False,
                      desc="Cluster review → 06c_groupings.json + review HTML"),
    "review-groups": dict(phase="2·decide", desc="MANUAL: review clusters, export 06c_decisions.json",
                      manual="Open output/06c_review.html, make merge/archive/skip decisions, and "
                             "export the 06c_decisions*.json files into data/. Then continue."),
    "prep-blogs":dict(phase="2·decide", script="6c_prep_blogs.py", args=[], wp=False,
                      desc="Blog decision engine → data/06c_decisions_blogs.json / solo_blogs"),
    "prep-pages":dict(phase="2·decide", script="6c_prep_pages.py", args=[], wp=False,
                      desc="Page decision engine → data/06c_decisions_pages.json"),

    # ── Phase 2 — media (bridge slots in around 6b; runs BEFORE content) ──
    "media-download": dict(phase="2·media", script="6b_media.py", args=["--skip-upload"], wp=False,
                      desc="Download keeper media to disk (upload superseded by the bridge)"),
    "manifest":  dict(phase="2·media", script="phoso_bridge.py", args=["--og-manifest",
                      "--download-dir", os.path.join(os.path.expanduser("~"), "Downloads", "ftj-media")],
                      wp=False, desc="Build Map 1 (og_url↔local_path↔pHash) from the download"),
    "run-phoso": dict(phase="2·media", desc="MANUAL: run Phoso — sort, caption, correct + Commit",
                      manual="In Phoso (E:\\image_sorter → run_desktop.bat), set OUTPUT to "
                             "config.PHOSO_OUTPUT_DIR, point INPUT at ~/Downloads/ftj-media, sort. "
                             "Let 'Generating descriptions' finish, then Review → correct + Commit. "
                             "LEAVE every image in its category folder — the bridge reads the buckets; "
                             "'correcting' means MOVING an image to the right bucket, never flattening "
                             "them to the parent. Then continue."),
    "reconcile": dict(phase="2·media", script="phoso_bridge.py", args=["--reconcile"], wp=False,
                      desc="pHash-join finals→originals, caption→name → rename map + report"),
    "reconcile-report": dict(phase="2·media", script="phoso_bridge.py", args=["--report"], wp=False,
                      desc="Read-only reconcile summary (orphans / weak names)"),
    "review-media": dict(phase="2·media", desc="MANUAL: review reconcile report, edit new_name if needed",
                      manual="Open data/06_media_reconcile_report.csv. Fix any weak/wrong new_name "
                             "(rows flagged template/none/orphan). Then continue."),
    "media-upload-dry": dict(phase="2·media", script="phoso_bridge.py", args=["--upload"], wp=False,
                      desc="Preview media upload (dry-run)"),
    "media-upload": dict(phase="2·media", script="phoso_bridge.py", args=["--upload", "--post"], wp=True,
                      desc="Upload renamed media + meta → new site; write 06_media_map.json"),

    # ── Phase 2 — content (bakes correct renamed media URLs on first pass) ──
    "combine":   dict(phase="2·content", script="6c_combine.py", args=["--post"], wp=True,
                      desc="Merge grouped blogs → new posts (drafts)"),
    "rewrite-blogs": dict(phase="2·content", script="6_rewrite.py", args=["--post"], wp=True,
                      desc="AI-rewrite solo blog posts → new posts"),
    "qa-page":   dict(phase="2·content", script="6i_qa_page.py", args=["--post"], wp=True,
                      desc="Question-and-answer pages word for word (no AI)"),
    "rewrite-pages": dict(phase="2·content", script="6_rewrite_pages.py", args=["--post"], wp=True,
                      desc="AI-rewrite + publish site pages → data/06_pages/*.json"),
    "pdf":       dict(phase="2·content", script="6d_pdf_pages.py", args=["--post"], wp=True,
                      desc="Linked PDFs → searchable WP pages (its images feed the bridge too)"),
    "run-prep":  dict(phase="2·content", script="run_prep.py", args=[], wp=True,
                      desc="BEFORE the full run: list what would go back to STUB (clone first; see run_prep.py)"),
    "stubs":     dict(phase="2·content", script="7e_stubs.py", args=["--apply"], wp=True,
                      desc="STUB page at every planned address + floor-plan file links (safe to repeat)"),
    "price-pages": dict(phase="2·content", script="6f_price_pages.py", args=["--post"], wp=True,
                      desc="Price sheets as pages; built ones are kept unless --overwrite"),
    "timeline":  dict(phase="2·content", script="7g_timeline.py", args=["--apply"], wp=True,
                      desc="Full timeline stories on the timeline page, as collapsed Details blocks"),
    "page-checks": dict(phase="2·content", script="7h_page_checks.py", args=["--apply"], wp=True,
                      desc="Add missing form placeholders and photos, list every form/map/widget spot"),
    "video-cards": dict(phase="2·content", script="7m_video_cards.py", args=["--apply"], wp=True,
        desc="Show the videos on named pages as the design's green cards"),
    "review-fixes": dict(phase="2·content", script="7k_review_fixes.py", args=["--apply"], wp=True,
                      desc="Apply the wording and video fixes from page reviews (review_fixes.json)"),
    "redirect-list": dict(phase="3·golive", script="7c_redirects.py", args=[], wp=False,
                      desc="Old->new redirect list -> output/07_redirects.csv / .htaccess"),
    "links-dry": dict(phase="2·content", script="7f_link_rewrite.py", args=[], wp=False,
                      desc="Dry run: links in built drafts that would move to planned addresses -> output/07_link_rewrite.csv"),
    "links":     dict(phase="2·content", script="7f_link_rewrite.py", args=["--apply"], wp=True,
                      desc="Point links in built pages and posts at the planned addresses (addresses only; safe to repeat)"),
    "yoast-list": dict(phase="2·content", script="8a_yoast_review.py", args=[], wp=True,
                      desc="Build the titles and descriptions list to check (output/08_yoast.csv)"),
    "yoast-write": dict(phase="2·content", script="8c_yoast_write.py", args=["--apply"], wp=True,
                        desc="AFTER reviewing output/08_yoast.csv: write it into Yoast"),
    "enhance":   dict(phase="2·content", script="8b_enhance_live.py", args=[], wp=True,
                      desc="Draft missing or long descriptions into the list, then STOP for review"),

    # ── Phase 3 — pre-go-live (all target NEW_SITE_URL) ───────────────
    "schema-dry":dict(phase="3·golive", script="inject_schema.py", args=["--dry-run"], wp=False,
                      desc="OLD (replaced by schema-carry): preview schema types"),
    "schema-carry": dict(phase="2·content", script="8d_schema_carry.py", args=["--apply"], wp=True,
                         desc="Copy the old pages' hand-written schema onto built drafts"),
    "schema":    dict(phase="3·golive", script="inject_schema.py", args=[], wp=False,
                      desc="OLD (replaced by schema-carry)"),
    "upload-dry":dict(phase="3·golive", script="upload_pages.py", args=[], wp=False,
                      desc="Preview page upload (dry-run)"),
    "upload":    dict(phase="3·golive", script="upload_pages.py", args=["--post"], wp=True,
                      desc="OLD: upload saved page files (keeps built pages)"),
    "redirects": dict(phase="3·golive", script="update_slugs.py", args=["--redirects"], wp=False,
                      desc="OLD (replaced by redirect-list)"),
    "audit":     dict(phase="3·golive", script="update_slugs.py", args=["--audit-old-site"], wp=False,
                      desc="Check every old-site URL live vs 404 (run near launch)"),
    "fallback":  dict(phase="3·golive", script="update_slugs.py", args=["--fallback-redirects"], wp=False,
                      desc="Catch-all redirects for orphaned old URLs"),
    "redirection":dict(phase="3·golive", script="update_slugs.py", args=["--export-redirection"], wp=False,
                      desc="Export combined Redirection-plugin import CSV"),
    "sitemaps":  dict(phase="3·golive", script="update_slugs.py", args=["--sitemaps"], wp=False,
                      desc="Regenerate XML sitemaps from live WP state"),
    "meta-extract":dict(phase="3·golive", script="extract_yoast_from_wxr.py", args=[], wp=False,
                      desc="Extract Yoast meta from a WXR export (pass --wxr <path>) → yoast_meta.csv"),
    "meta-prep": dict(phase="3·golive", script="prep_meta.py", args=[], wp=False,
                      desc="yoast_meta.csv + redirects → old_site_meta.json"),
    "meta-dry":  dict(phase="3·golive", script="apply_meta.py", args=["--dry-run"], wp=False,
                      desc="Preview Yoast meta patches"),
    "meta":      dict(phase="3·golive", script="apply_meta.py", args=[], wp=True,
                      desc="Push Yoast meta to WP (AFTER go-live, Yoast active)"),
}

# Guided phase sequences (run in order, pausing at each step).
SEQUENCES = {
    "phase1": ["crawl", "extract", "price-scan", "ai-errors", "ga4", "phone-scan", "similarity", "report", "review-audit", "price-keepers", "phone-keepers"],
    "decide": ["group", "review-groups", "prep-blogs", "prep-pages"],
    "media":  ["media-download", "manifest", "run-phoso", "reconcile",
               "reconcile-report", "review-media", "media-upload-dry", "media-upload"],
    # stubs runs twice: before the builds (addresses to fill) and after (file links need the PDF step).
    # links comes after everything that writes content.
    "content":["stubs", "combine", "rewrite-blogs", "qa-page", "rewrite-pages", "pdf", "price-pages", "stubs",
               "timeline", "page-checks", "review-fixes", "video-cards", "links", "schema-carry", "redirect-list", "yoast-list", "enhance"],
    "phase3": ["links", "redirect-list", "schema-carry"],

}
# Legacy alias
SEQUENCES["pre-golive"] = SEQUENCES["phase3"]

PHASE_ORDER = ["1·audit", "2·decide", "2·media", "2·content", "3·golive"]


def site_url() -> str:
    try:
        sys.path.insert(0, HERE)
        import config
        return getattr(config, "NEW_SITE_URL", "?")
    except Exception:
        return "?"


def run_step(name: str, extra: list, force_yes: bool = False, log=None) -> int:
    step = STEPS[name]

    # ── Manual checkpoint ─────────────────────────────────────────────
    if "manual" in step:
        print(f"\n{'='*68}\n  ⏸  MANUAL — {name}: {step['desc']}\n{'-'*68}")
        print("  " + step["manual"].replace(". ", ".\n  "))
        print("=" * 68)
        if not force_yes:
            input("  Press Enter when done (Ctrl+C to stop) … ")
        return 0

    # ── Script step ───────────────────────────────────────────────────
    script, baked, wp = step["script"], step.get("args", []), step.get("wp", False)
    cmd = [PY, os.path.join(HERE, script), *baked, *extra]
    pretty = " ".join([os.path.basename(PY), script, *baked, *extra])

    print(f"\n{'='*68}\n  STEP: {name} — {step['desc']}\n  CMD : {pretty}")
    if wp:
        print(f"  ⚠️  WRITES TO WORDPRESS at {site_url()}")
        if not force_yes:
            if input("  Proceed? [y/N] ").strip().lower() != "y":
                print("  Skipped.")
                return 0
    print("=" * 68)
    return (log or run_log.Run()).step(name, cmd, HERE, interactive=not force_yes)


def list_steps():
    print(f"\nFTJ runner — new site: {site_url()}\n")
    for phase in PHASE_ORDER:
        print(f"  ── {phase} " + "─" * (58 - len(phase)))
        for name, s in STEPS.items():
            if s["phase"] != phase:
                continue
            tag = "⏸ " if "manual" in s else ("⚠️ " if s.get("wp") else "  ")
            print(f"    {name:<17} {tag} {s['desc']}")
        print()
    print("  Guided phases (run in order, pausing each step):")
    for seq in ["phase1", "decide", "media", "content", "phase3"]:
        print(f"    python run.py {seq:<9} → {' → '.join(SEQUENCES[seq])}")
    print("\n  Extra args pass through, e.g.:  python run.py upload --limit 3\n")


def run_sequence(seq_name: str, force_yes: bool = False):
    log = run_log.Run()                          # one folder for the whole sequence
    print(f"  log: {log.folder}")
    for step in SEQUENCES[seq_name]:
        rc = run_step(step, [], force_yes, log)
        if rc != 0:
            print(f"\n  ✗ '{step}' exited with code {rc} — stopping.")
            sys.exit(rc)
        if not force_yes and input(f"\n  '{step}' done. Continue to next step? [Y/n] ").strip().lower() == "n":
            print("  Stopped by user.")
            return
    print(f"\n  ✓ '{seq_name}' sequence complete.")


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "list"):
        list_steps()
        return

    name, extra = args[0], args[1:]

    if name in SEQUENCES:
        run_sequence(name, "--yes" in extra)        # --yes: no prompts between steps
        return

    if name not in STEPS:
        print(f"Unknown step: {name}")
        list_steps()
        sys.exit(1)

    sys.exit(run_step(name, extra))


if __name__ == "__main__":
    main()

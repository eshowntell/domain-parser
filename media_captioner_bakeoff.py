#!/usr/bin/env python3
"""
media_captioner_bakeoff.py  --  Run several image captioners over the same photos and put the alt texts side by side.

Models (run any subset, in any order; results are cached per model so you can add models later):
  florence-base    Florence-2-base   (0.23B)  caption -> LLM fuse (same as media_caption_compare.py)
  florence-large   Florence-2-large  (0.77B)  caption -> LLM fuse
  qwen2-vl-2b      Qwen2-VL-2B-Instruct (2.2B)   sees the photo + page text + staff label, writes the alt text itself
  qwen2.5-vl-3b    Qwen2.5-VL-3B-Instruct (3.75B) same; needs transformers >= 4.49 (use a SEPARATE venv, see the handoff)

Rules baked in:
  - CUDA only. If CUDA is missing the script stops. Nothing is ever offloaded to the CPU.
  - Every model is loaded whole onto the GPU (.to("cuda")), never device_map / offload.
  - Spelling gate (media_gates.fix_names) is applied to every result; alt text is trimmed to 125 characters.
  - Records seconds per image, load time and peak VRAM for each model.

    python media_captioner_bakeoff.py --models florence-base florence-large qwen2-vl-2b
    python media_captioner_bakeoff.py --models qwen2.5-vl-3b          (in the newer-transformers venv)
    python media_captioner_bakeoff.py --report-only                   (rebuild the CSV from cached results)

Output: output/06_media_bakeoff.csv, output/bakeoff/<model>.json
Inputs (made earlier by 6b_media_page.py): ~/Downloads/ftj-media-test/ images, data/06_media_og_alts.json.
"""

import argparse
import csv
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config
import media_gates as gates
from utils import setup_logging

log = setup_logging("media_captioner_bakeoff")
PHOSO_DIR = os.environ.get("PHOSO_DIR", r"F:\phoso")
IMG = (".jpg", ".jpeg", ".png", ".webp")
CACHE = Path(config.OUTPUT_DIR) / "bakeoff"

MODELS = {
    "florence-base":  {"kind": "florence", "id": "microsoft/Florence-2-base"},
    "florence-large": {"kind": "florence", "id": "microsoft/Florence-2-large"},
    "qwen2-vl-2b":    {"kind": "qwen2",    "id": "Qwen/Qwen2-VL-2B-Instruct"},
    "qwen2.5-vl-3b":  {"kind": "qwen25",   "id": "Qwen/Qwen2.5-VL-3B-Instruct"},
    # describe-then-fuse: the VLM only describes the photo (no page text); the LLM then writes the alt text
    "qwen2-vl-2b+fuse":   {"kind": "qwen2",  "id": "Qwen/Qwen2-VL-2B-Instruct",   "fuse": True},
    "qwen2.5-vl-3b+fuse": {"kind": "qwen25", "id": "Qwen/Qwen2.5-VL-3B-Instruct", "fuse": True},
}

DESCRIBE_PROMPT = """Describe this photo in 2 or 3 factual sentences (at most 60 words).
Say what kind of room or space it is, then the main furniture, objects, colors and any readable text.
Describe only what is clearly visible. Do not guess, do not name the place."""

VLM_PROMPT = """You write alt text for a photo on a senior-living community website.
Look at the photo and write ONE sentence of 8 to 18 words, at most 125 characters.
- Describe only what is clearly visible. Do not guess or invent details.
- Say what kind of room or space it is (dining room, recreation room, hall, bedroom, lounge, kitchen, exterior...).
- Mention the community name at most once, and only if the photo shows the building, grounds or an interior of the
  community. Leave it out for logos, badges and close-ups. Spell it exactly as in the page text below.
- A STAFF LABEL may be given. It is sometimes generic or wrong. Use it for the kind of room only if the photo agrees.
- No "image of", "photo of", "picture of". No keyword lists. No quotation marks. Output the alt text only.

PAGE TITLE: {title}
PAGE TEXT (excerpt): {text}
{label}Alt text:"""


def need_cuda():
    import torch
    if not torch.cuda.is_available():
        sys.exit("CUDA is not available in this Python. Stopping: nothing is run on the CPU.")
    return torch


def page_context() -> tuple[str, str]:
    with open(config.MEDIA_PAGE_CONTEXT, encoding="utf-8") as f:
        ctx = json.load(f)
    first = next(iter(ctx.values()))
    return first.get("title", ""), first.get("text", "")


def clean(t: str) -> str:
    t = (t or "").strip().strip('"').strip()
    t = re.sub(r"^(alt text|alt)\s*:\s*", "", t, flags=re.I)
    return gates.trim_alt(gates.fix_names(t.split("\n")[0])[0])


def run_florence(spec, files, alts, title, text):
    torch = need_cuda()
    sys.path.insert(0, PHOSO_DIR)
    import src.florence as fm
    from PIL import Image
    fm.MODEL_ID = spec["id"]
    t0 = time.time()
    fm.florence.load("cuda")
    load_s = time.time() - t0
    torch.cuda.reset_peak_memory_stats()
    out = {}
    for p in files:
        t1 = time.time()
        with Image.open(p) as im:
            r = fm.florence.caption_and_ocr(im.convert("RGB"))
        cap_s = time.time() - t1
        label = gates.staff_label(alts.get(og_url(p), ""))
        alt = gates.fuse_alt(r["caption"], title, text, r["ocr"] if r["has_text"] else "", label=label)
        out[p.name] = {"alt": alt, "raw": r["caption"], "sec": round(cap_s, 2)}
        log.info(f"  {p.name[:44]:<44} {cap_s:4.1f}s  {alt}")
    peak = torch.cuda.max_memory_allocated() / 1024 ** 2
    fm.florence.unload()
    return out, load_s, peak


def run_qwen(spec, files, alts, title, text):
    torch = need_cuda()
    from PIL import Image
    from transformers import AutoProcessor
    if spec["kind"] == "qwen25":
        from transformers import Qwen2_5_VLForConditionalGeneration as Cls
    else:
        from transformers import Qwen2VLForConditionalGeneration as Cls
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() and torch.cuda.get_device_capability()[0] >= 8 else torch.float16
    t0 = time.time()
    processor = AutoProcessor.from_pretrained(spec["id"], min_pixels=128 * 28 * 28, max_pixels=640 * 28 * 28)
    model = Cls.from_pretrained(spec["id"], torch_dtype=dtype).to("cuda").eval()
    load_s = time.time() - t0
    torch.cuda.reset_peak_memory_stats()
    out = {}
    for p in files:
        label = gates.staff_label(alts.get(og_url(p), ""))
        prompt = DESCRIBE_PROMPT if spec.get("fuse") else VLM_PROMPT.format(title=title, text=text[:1200], label=(f"STAFF LABEL: {label}\n" if label else ""))
        msgs = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": prompt}]}]
        chat = processor.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
        t1 = time.time()
        with Image.open(p) as im:
            inputs = processor(text=[chat], images=[im.convert("RGB")], return_tensors="pt").to("cuda")
        with torch.no_grad():
            gen = model.generate(**inputs, max_new_tokens=140 if spec.get("fuse") else 60, do_sample=False)
        raw = processor.batch_decode(gen[:, inputs["input_ids"].shape[1]:], skip_special_tokens=True)[0]
        sec = time.time() - t1
        if spec.get("fuse"):
            alt = gates.fuse_alt(raw.strip(), title, text, label=label, limit=150, words="12 to 24")
            alt = gates.fix_names(alt)[0]
        else:
            alt = clean(raw)
        out[p.name] = {"alt": alt, "raw": raw.strip(), "sec": round(sec, 2)}
        log.info(f"  {p.name[:44]:<44} {sec:4.1f}s  {out[p.name]['alt']}")
    peak = torch.cuda.max_memory_allocated() / 1024 ** 2
    del model
    torch.cuda.empty_cache()
    return out, load_s, peak


def og_url(p: Path) -> str:
    return config.SITE_URL.rstrip("/") + "/" + p.relative_to(BASE).as_posix()


def report(files, alts):
    cached = {m: json.load(open(CACHE / f"{m}.json", encoding="utf-8")) for m in MODELS if (CACHE / f"{m}.json").exists()}
    if not cached:
        log.warning("No cached results yet.")
        return
    rows = []
    for p in files:
        row = {"file": p.name, "staff_label": gates.staff_label(alts.get(og_url(p), "")),
               "existing_alt": gates.fix_names(alts.get(og_url(p), ""))[0]}
        for m, d in cached.items():
            r = d["results"].get(p.name, {})
            row[f"{m}"] = r.get("alt", "")
        rows.append(row)
    out = Path(config.OUTPUT_DIR) / "06_media_bakeoff.csv"
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    log.info(f"\nWritten: {out}")
    log.info(f"{'model':<16}{'load s':>8}{'s/image':>9}{'peak VRAM MB':>14}{'images':>8}")
    for m, d in cached.items():
        secs = [r["sec"] for r in d["results"].values()]
        log.info(f"{m:<16}{d['load_s']:>8.1f}{sum(secs) / max(len(secs), 1):>9.2f}{d['peak_mb']:>14.0f}{len(secs):>8}")


def main() -> None:
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="*", default=[], choices=list(MODELS))
    ap.add_argument("--dir", default=str(Path.home() / "Downloads" / "ftj-media-test"))
    ap.add_argument("--limit", type=int, default=0, help="only the first N images (for a quick check)")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()

    BASE = Path(args.dir)
    files = sorted(p for p in BASE.rglob("*") if p.suffix.lower() in IMG)
    if args.limit:
        files = files[:args.limit]
    alts = json.load(open(config.MEDIA_OG_ALTS, encoding="utf-8")) if os.path.exists(config.MEDIA_OG_ALTS) else {}
    title, text = page_context()
    CACHE.mkdir(parents=True, exist_ok=True)
    log.info(f"{len(files)} images from {BASE}")

    if not args.report_only:
        import torch
        for m in args.models:
            log.info(f"\n=== {m} ({MODELS[m]['id']}) ===")
            if torch.cuda.is_available():
                log.info(f"  GPU: {torch.cuda.get_device_name(0)}  {torch.cuda.get_device_properties(0).total_memory // 1024**2} MB")
            runner = run_florence if MODELS[m]["kind"] == "florence" else run_qwen
            res, load_s, peak = runner(MODELS[m], files, alts, title, text)
            with open(CACHE / f"{m}.json", "w", encoding="utf-8") as f:
                json.dump({"model": MODELS[m]["id"], "load_s": load_s, "peak_mb": peak, "results": res}, f, indent=2, ensure_ascii=False)
    report(files, alts)


if __name__ == "__main__":
    main()

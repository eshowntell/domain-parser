#!/usr/bin/env python3
"""
media_alt_qwen.py  --  Alt text for a page's photos: Qwen2.5-VL describes each photo, then the LLM fuses that description
with the page title/text and the staff label into one alt sentence (about 100-150 characters).

Page-subject cap: at most MEDIA_NAME_CAP (25%) of a page's photos may name the page subject (never fewer than one).
Photos that show the building/grounds/signage get the name first; logos, badges and close-ups never do; leftover
slots are spread evenly. Each fuse call is told explicitly whether it may use the name.

Writes config.MEDIA_ALT_DB (data/06_media_alt_db.json): {og_url: {file, alt, description, label, name_allowed, model}}.
CUDA only; the model is put whole on the GPU, nothing is offloaded to the CPU.

    python media_alt_qwen.py --dir bakeoff_images --subject "Lillian Pratt"
"""
import argparse, json, math, os, re, sys, time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config
import media_gates as gates
from utils import setup_logging

log = setup_logging("media_alt_qwen")
MODEL_ID = "Qwen/Qwen2.5-VL-3B-Instruct"
NAME_CAP = getattr(config, "MEDIA_NAME_CAP", 0.25)
ALT_DB = getattr(config, "MEDIA_ALT_DB", os.path.join(config.DATA_DIR, "06_media_alt_db.json"))
TIGHT = ("Keep it to ONE sentence of 12 to 20 words. Name the kind of room or space first, then only the 3 or 4 most "
         "distinctive things (not every object). No lists of more than three items. Do not end mid-phrase.")
IMG = (".jpg", ".jpeg", ".png", ".webp")

DESCRIBE_PROMPT = """Describe this photo in 2 or 3 factual sentences (at most 60 words).
Say what kind of room or space it is, then the main furniture, objects, colors and any readable text.
Describe only what is clearly visible. Do not guess, do not name the place."""

_SHOWS_PLACE = re.compile(r"\b(building|exterior|facade|entrance|entry|sign|signage|grounds|garden|gardens|aerial|campus|courtyard|"
                          r"fountain|lawn|driveway|patio|porch|brick|lobby)\b", re.I)
_NEVER_NAMED = re.compile(r"\b(badge|logo|ribbon|seal|award|icon|close-?up|illustration|graphic|poster)\b", re.I)


def choose_name_slots(descs: list[str], cap: float = NAME_CAP) -> list[bool]:
    """Which photos may name the page subject. At most ceil(cap*n)... floored, min 1, only among eligible photos."""
    n = len(descs)
    k = max(1, math.floor(cap * n)) if n else 0
    eligible = [i for i, d in enumerate(descs) if not _NEVER_NAMED.search(d)]
    place = sorted((i for i in eligible if _SHOWS_PLACE.search(descs[i])),
                   key=lambda i: -len(_SHOWS_PLACE.findall(descs[i])))
    chosen = place[:k]
    rest = [i for i in eligible if i not in chosen]
    need = k - len(chosen)
    if need > 0 and rest:
        step = len(rest) / need
        chosen += [rest[int(j * step)] for j in range(min(need, len(rest)))]
    return [i in set(chosen) for i in range(n)]


def load_qwen():
    import torch
    if not torch.cuda.is_available():
        sys.exit("CUDA is not available in this Python. Stopping: nothing is run on the CPU.")
    from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration as Cls
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() and torch.cuda.get_device_capability()[0] >= 8 else torch.float16
    proc = AutoProcessor.from_pretrained(MODEL_ID, min_pixels=128 * 28 * 28, max_pixels=640 * 28 * 28)
    model = Cls.from_pretrained(MODEL_ID, torch_dtype=dtype).to("cuda").eval()
    return torch, proc, model


def describe(torch, proc, model, path: Path) -> str:
    from PIL import Image
    msgs = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": DESCRIBE_PROMPT}]}]
    chat = proc.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    with Image.open(path) as im:
        inputs = proc(text=[chat], images=[im.convert("RGB")], return_tensors="pt").to("cuda")
    with torch.no_grad():
        gen = model.generate(**inputs, max_new_tokens=140, do_sample=False)
    return proc.batch_decode(gen[:, inputs["input_ids"].shape[1]:], skip_special_tokens=True)[0].strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--subject", default="", help="page subject (for the name-cap check only)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--db", default=ALT_DB)
    ap.add_argument("--reuse-descriptions", action="store_true", help="skip the GPU: re-fuse from descriptions already in --db")
    a = ap.parse_args()
    base = Path(a.dir)
    files = sorted(p for p in base.rglob("*") if p.suffix.lower() in IMG)
    if a.limit:
        files = files[:a.limit]
    def og_url(p: Path) -> str:
        return config.SITE_URL.rstrip("/") + "/" + p.relative_to(base).as_posix()
    with open(config.MEDIA_OG_ALTS, encoding="utf-8") as f:
        og_alts = json.load(f)
    with open(config.MEDIA_PAGE_CONTEXT, encoding="utf-8") as f:
        ctx = json.load(f)       # {og_url: {title, text, page}} written by 6b_media_page.py, one entry per image
    # pages: photos are grouped by the page they appear on; each page gets its own context and its own name cap
    page_of = [(ctx.get(og_url(p), {}).get("page") or ctx.get(og_url(p), {}).get("title") or "") for p in files]

    prev = {}
    if os.path.exists(a.db):
        with open(a.db, encoding="utf-8") as f:
            prev = json.load(f)
    peak = 0
    ckpt_path = a.db + ".descriptions.json"          # {og_url: description}; resume point for long runs
    ckpt = {}
    if os.path.exists(ckpt_path):
        with open(ckpt_path, encoding="utf-8") as f:
            ckpt = json.load(f)
    for k, v in prev.items():                         # descriptions already stored in the database count too
        if v.get("description") and k not in ckpt:
            ckpt[k] = v["description"]
    missing = [p for p in files if og_url(p) not in ckpt]
    if a.reuse_descriptions:
        missing = []
    log.info(f"{len(files)} images: {len(files) - len(missing)} already described, {len(missing)} to describe")
    if missing:
        t0 = time.time()
        torch, proc, model = load_qwen()
        log.info(f"Loaded {MODEL_ID} in {time.time() - t0:.0f}s on {torch.cuda.get_device_name(0)}")
        for n, p in enumerate(missing, 1):
            try:
                ckpt[og_url(p)] = describe(torch, proc, model, p)
            except Exception as e:                    # one bad file must not stop the batch
                log.warning(f"  describe failed {p.name}: {e}")
                ckpt[og_url(p)] = ""
            if n % 25 == 0 or n == len(missing):
                with open(ckpt_path, "w", encoding="utf-8") as f:
                    json.dump(ckpt, f, ensure_ascii=False)
                log.info(f"  described {n}/{len(missing)}  ({(time.time() - t0) / n:.1f}s/image incl. load)")
        peak = torch.cuda.max_memory_allocated() / 1024 ** 2
        del model
        torch.cuda.empty_cache()
    files = [p for p in files if ckpt.get(og_url(p))]    # drop images that could not be described
    page_of = [(ctx.get(og_url(p), {}).get("page") or ctx.get(og_url(p), {}).get("title") or "") for p in files]
    descs = [ckpt[og_url(p)] for p in files]

    allowed = [False] * len(files)
    for pg in dict.fromkeys(page_of):
        idx = [i for i, g in enumerate(page_of) if g == pg]
        for i, ok in zip(idx, choose_name_slots([descs[i] for i in idx])):
            allowed[i] = ok
        log.info(f"Name cap {NAME_CAP:.0%}, page {pg or '(none)'}: {sum(allowed[i] for i in idx)} of {len(idx)} photos may name the subject")
    db = {}
    if os.path.exists(a.db):
        with open(a.db, encoding="utf-8") as f:
            db = json.load(f)
    for p, d, ok in zip(files, descs, allowed):
        og = og_url(p)
        c = ctx.get(og, {})
        title, text = c.get("title", ""), c.get("text", "")
        label = gates.staff_label(og_alts.get(og, ""))
        alt = gates.fuse_alt(d, title, text, label=label, limit=140, words="12 to 20", allow_name=ok, extra=TIGHT)
        alt = gates.fix_names(alt)[0]
        db[og] = {"file": p.name, "alt": alt, "description": d, "label": label, "name_allowed": ok,
                  "model": MODEL_ID, "page_title": title, "page": c.get("page", "")}
        log.info(f"  {'N' if ok else '-'} {p.name[:40]:<40} {alt}")
    os.makedirs(os.path.dirname(a.db), exist_ok=True)
    with open(a.db, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=2, ensure_ascii=False)
    subj = a.subject or ""
    if subj:
        named = [p.name for p, ok in zip(files, allowed) if re.search(re.escape(subj), db[og_url(p)]["alt"], re.I)]
        leaks = [p.name for p, ok in zip(files, allowed) if not ok and re.search(re.escape(subj), db[og_url(p)]["alt"], re.I)]
        log.info(f"\nSubject '{subj}' appears in {len(named)}/{len(files)} alts ({len(named) / max(len(files), 1):.0%}); "
                 f"not-allowed leaks: {len(leaks)} {leaks}")
    log.info(f"Wrote {len(db)} records -> {a.db}   peak VRAM {peak:.0f} MB")


if __name__ == "__main__":
    main()

# Handoff: captioner bake-off (run on the Tower)

Written 2026-12-15 on Lappy (RTX 2070 Max-Q, 8 GB). To be run on the Tower (RTX 4070, 12 GB, fast internet).
Goal: pick the model that writes the best alt text for the site's photos, before the big media run.

## 1. Where we are

The media chain for **one page** (Lillian Pratt Assisted Living, 45 images) is built and its mechanics are tested.
What is NOT done: Phoso has not been run on the images, nothing has been uploaded to the beta site, and nothing about
this is committed.

Decisions already made (all in `config.py` / `media_gates.py`):
- **Alt text mode = "fused"** (`MEDIA_ALT_MODE`). A captioner describes the photo, then an LLM (DeepSeek, over the
  internet) writes one alt-text sentence from that caption + the page title/text. The LLM never sees the photo.
- **Staff-label hint** (`MEDIA_USE_STAFF_LABEL`). The old site's short label ("Recreation Room") is passed along as a
  hint for the room type. It is ignored when the caption contradicts it (it correctly ignored "Campus design" for a lounge).
- **Alt-text gate** (`media_gates.alt_ok`). An old alt is kept only if it has 4+ words, does not end in .jpg/.png/.webp,
  is not the file name, and is not plugin junk ("Retrieving data...", "Click here", "Image 3 of 44").
- **Spelling gate** (`config.NAME_FIXES`). "Lilian Pratt" becomes "Lillian Pratt" everywhere (alt text, descriptions, file names).
- **No slug-stuffing.** Alt text describes the photo and names the place at most once. No "living options assisted living" tails.

Baseline result with Florence-2-**base** + fuse + hint on all 45 images (`output/06_media_caption_compare.csv`):
45/45 produced, all <= 125 characters, none say "Lilian". It still gets some room types wrong, because Florence
labels rooms by what is in them: a small dining room reads as a kitchen, and a resident lounge reads as a "living room".
On Lappy: 1.3 s/image, 618 MB peak VRAM, 6.9 s to load.

## 2. What the bake-off tests

Four models, same 45 photos, same page context, same staff labels:

| Key | Model | Size | How it works |
|---|---|---|---|
| `florence-base` | microsoft/Florence-2-base | 0.23B, 463 MB | caption, then LLM fuse (the baseline) |
| `florence-large` | microsoft/Florence-2-large | 0.77B, 1.55 GB | caption, then LLM fuse |
| `qwen2-vl-2b` | Qwen/Qwen2-VL-2B-Instruct | 2.2B, ~4.4 GB | sees photo + page text + label, writes the alt text itself |
| `qwen2.5-vl-3b` | Qwen/Qwen2.5-VL-3B-Instruct | 3.75B, ~7.5 GB | same, newer. Fits the 4070. Too tight for the 2070 |

Sizes are from Hugging Face. Total download is about 8 GB.

**Rule: nothing may run on the CPU.** The script refuses to start without CUDA, and every model is put whole onto the
GPU with `.to("cuda")`, never `device_map` or offload. If a model does not fit it fails with an out-of-memory error. That is
the correct outcome; a CPU run would be far too slow to be useful. Check the log shows the 4070.

## 3. Setup on the Tower

The project drive is the same physical drive as on Lappy, but Windows may give it a different letter on the Tower
(the old docs say `E:`, Lappy shows `F:`). Use whatever letter it shows. In the commands below, replace `F:` if needed.

**a) Open PowerShell in the project.**
```powershell
cd F:\domain-parser
```

**b) Keep the downloaded models ON the drive.** This is the point of doing it at home: the 8 GB download lands on the
drive, and Lappy can use it later without downloading. Set this in every PowerShell window you use for this work:
```powershell
$env:HF_HOME = "F:\hf_cache"
```
`hf_cache/` is git-ignored. Phoso loads its models only from the default cache, so when you launch Phoso on Lappy later
with the same variable set, it will see these too.

**c) Tell the script where Phoso is** (its Florence code is reused for the two Florence models):
```powershell
$env:PHOSO_DIR = "F:\phoso"
```

**d) Check Python and the GPU.** This must print `True` and the 4070:
```powershell
python -c "import torch; print(torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_name(0))"
```
If it prints `False` or a different Python, stop: you are on the wrong Python (this is what broke Phoso on 23 Aug, when the
batch file picked Python 3.13, which has no torch). Use the Python 3.11 that has torch with CUDA.

**e) Packages for the existing Python** (Florence needs `einops` and `timm`; Qwen2-VL works on transformers 4.46, which
Lappy has). Skip any that are already installed:
```powershell
python -m pip install einops timm pillow requests python-dotenv beautifulsoup4
```
**Do not upgrade `transformers` in this Python.** Florence loads its model code remotely and is sensitive to the
transformers version. Lappy's working versions are torch 2.6.0+cu124, transformers 4.46.0, einops 0.8.2, timm 1.0.32.

**f) A separate venv for Qwen2.5-VL only.** It needs transformers 4.49 or newer, which could break Florence in the main
Python. Create the venv on the Tower's own disk (not the project drive; a venv hard-codes its path):
```powershell
python -m venv C:\venvs\qwen25
C:\venvs\qwen25\Scripts\python -m pip install torch --index-url https://download.pytorch.org/whl/cu124
C:\venvs\qwen25\Scripts\python -m pip install transformers accelerate pillow requests python-dotenv beautifulsoup4 lxml
```
Then check CUDA the same way as in (d), using `C:\venvs\qwen25\Scripts\python`.

**g) Download the models** (so the timed run is not mixed with download time):
```powershell
python -c "from huggingface_hub import snapshot_download as d; [d(m) for m in ['microsoft/Florence-2-base','microsoft/Florence-2-large','Qwen/Qwen2-VL-2B-Instruct','Qwen/Qwen2.5-VL-3B-Instruct']]"
```

## 4. Run it

The 45 test photos are already copied to `bakeoff_images\` on the drive, and the old-site alt text and page context are in
`data\`. A quick check first (3 images, one model) to catch setup problems early:
```powershell
python media_captioner_bakeoff.py --dir bakeoff_images --models florence-base --limit 3
```
Then the three models that share the main Python, in one go:
```powershell
python media_captioner_bakeoff.py --dir bakeoff_images --models florence-base florence-large qwen2-vl-2b
```
Then Qwen2.5-VL in its own venv:
```powershell
C:\venvs\qwen25\Scripts\python media_captioner_bakeoff.py --dir bakeoff_images --models qwen2.5-vl-3b
```
Results are cached per model in `output\bakeoff\<model>.json`, so models can be run in any order, and a finished model is not
repeated. Rebuild the side-by-side file at any time with `--report-only`.

**Note:** the two Florence models need internet for the fuse step (DeepSeek). The key is in `.env` at the project root, which is on the
drive. The Qwen models do not call DeepSeek at all.

## 5. What you get and how to judge it

- `output\06_media_bakeoff.csv`: one row per photo, columns: file, staff_label, existing_alt, then one column per model.
- The log ends with a table: load seconds, seconds per image, peak VRAM, images done, for each model.

Things to check, in this order:
1. **Wrong room types.** The known trouble cases: `Small-Dining-Room-Style-Living-Apartments-Tacoma` (a kitchen or a dining
   room? look at the photo), `Senior-Assisted-Living-Recreation-Room`, and `Senior-Assisted-Living-Campus-Design` (a resident
   lounge/parlor; the old alt text, "campus design", is wrong).
2. **Invented details.** Anything described that is not in the photo, such as a fireplace or people. This is worse than being vague.
3. **Name use.** "Lillian Pratt" about once at most, on interiors and exteriors, left off the badge and close-ups. No "Lilian".
4. **Variety.** 44 gallery photos on one page: the sentences should not all start and end alike.
5. **Speed and memory.** Seconds per image and peak VRAM. Time is not a big concern here; fitting on the GPU is.

## 6. Known risks (the Qwen code has never been run)

I could only test the Florence path (on Lappy, 3 images). The Qwen paths were written from the library's documented usage and
never executed, because the models are not downloaded on Lappy. Likely failure points, if one appears:
- A `transformers` version problem (Qwen2-VL needs >= 4.45, Qwen2.5-VL needs >= 4.49).
- A dtype problem: the script picks bfloat16 on the 4070 and float16 on the 2070.
- The processor's image-size arguments (`min_pixels` / `max_pixels`).
Paste the traceback into the next Claude session and it can be fixed quickly.

## 7. After the bake-off: decide, then integrate

- If a Florence model wins: it stays inside Phoso. The change is `MODEL_ID` in `F:\phoso\src\florence.py`. Phoso also still lacks
  the "caption everything" change from 1 Sep, which was lost or never applied. Re-apply it before the big run.
- If a Qwen model wins: the better design is to use it as its own step (like `media_captioner_bakeoff.py` does), writing alt
  text straight into the report, with Phoso still used for sorting and file naming. That is not built yet.
- If Qwen2.5-VL-3B wins, it can only run on the Tower (12 GB). Do the big media run there, using the shared `hf_cache`.

Then the rest of the media chain: run Phoso on the images, `python phoso_bridge.py --reconcile --phoso-dir phoso_output_test`,
upload as a dry run, then a real upload to `ftj2027.local`, then re-run the page rewrite so the image URLs swap.

---

## 8. RESULT (2026-12-16, run on the Tower, RTX 4070 12 GB)  -- bake-off done, model chosen

All four models ran on the 4070, 45/45 photos each (output/06_media_bakeoff.csv, output/bakeoff/*.json).
Direct (one-step) vs describe-then-fuse (the VLM only describes the photo; the LLM fuses it with the page text):

| Variant | s/image | Peak VRAM | Verdict |
|---|---|---|---|
| florence-base + fuse | 0.5 | 0.6 GB | baseline; mislabels rooms |
| florence-large + fuse | 0.8 | 1.8 GB | same room-type blind spots, names the place on most photos |
| qwen2-vl-2b direct | 1.1 | 4.4 GB | rejected: reads page text instead of the photo (junk alts) |
| qwen2.5-vl-3b direct | 1.2 | 7.6 GB | good, but little page context |
| qwen2-vl-2b + fuse | 3.5 | 4.3 GB | close second; fits the Lappy's 8 GB |
| **qwen2.5-vl-3b + fuse** | 4.2 | 7.4 GB | **chosen**: most accurate and specific |

Decisions: alt text length is NOT capped at 125 (that was a screen-reader rule of thumb); target ~100-140 chars, hard guard 140.
Per-page name cap: at most 25% of a page's photos (min 1) may name the page subject; exteriors/signage first, never badges/close-ups.

### New pieces (branch `media-qwen-alt-db`)
- `media_alt_qwen.py`: Qwen2.5-VL describes, LLM fuses, writes `data/06_media_alt_db.json` {og_url: {alt, description, label, name_allowed, page}}.
  Resumable (`<db>.descriptions.json` checkpoint, every 25 images). `--reuse-descriptions` re-fuses with no GPU. Needs CUDA, ~7.4 GB.
- `6b_media_all.py`: discovers images (content + gallery) for every page in 02_content.json from the LIVE site, downloads to `media_downloads/` (on the drive).
  `--discover`, `--download`. Handles HTTP 429 with backoff. Skips theme/plugin assets.
- `phoso_bridge.py --reconcile --direct`: no Phoso. Dedupes by pixel hash, culls images < MEDIA_MIN_PX, maps duplicate URLs to one upload,
  stores paths relative to the project drive. `MEDIA_ALT_MODE = "qwen_db"` reads the alt database; no AI runs.
- File names: filler/dangling words dropped in `seo_slug`.

### Full media database (built 2026-12-16)
864 pages/posts scanned -> 1,006 unique images (282 gallery) -> 1,003 downloaded (99 MB, 3 non-media skipped) -> 1,003 alt records
-> rename map: 991 unique images, 10 duplicate URLs collapsed, 2 tiny logos culled. Files: data/06_media_alt_db.json, data/06_media_rename_map.json,
data/06_media_discovery.json, media_downloads/.  Build time on the 4070: ~4 min model load + ~3.2 s/image (67 min for 958 images).

### Running on the Lappy without a GPU
`python phoso_bridge.py --reconcile --direct` then `--upload` need only the database + downloads (Pillow, imagehash, requests), no torch.
Upload and the rewrite's URL swap have NOT been run against ftj2027.local yet.

### Tower network quirk
The Tower's IPv6 route resets connections to huggingface.co and pytorch.org (IPv4 works). Python/curl try IPv6 first. Workaround: force IPv4
(a wrapper that patches socket.getaddrinfo to AF_INET). Venvs: `C:\venvs\florence` (py3.11, torch 2.6.0+cu124, transformers 4.46.0) for Florence;
`C:\Users\ErikS\domain_crawler\.venv` (py3.13, transformers 5.4.0) runs Qwen and the new scripts.
Known gaps: images shared by several pages keep only the first page's context; the Phoso GUI itself was not used or run on the Tower.

### Full-size originals (2026-12-16)
`6b_media_originals.py` swaps WordPress resized copies (`name-600x400.jpg`) for the full-size original on the live site when one exists
(37 of 39 swapped; the replaced variants are in `media_variants_backup/`). The file keeps its variant path, so og_url, alt text and context are unchanged.
Library is now 991 files / ~121 MB (largest 6.7 MB). Most other images were authored at ~600 px on the old site (median 600 px long side, 57 of 991 are >= 1000 px).
Alt text was written from the variant; a few originals may be uncropped versions of the same photo.
Check on the Lappy whether the new theme shows any image wider than its source (hero/full-width) and looks soft.

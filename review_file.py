"""
review_file.py - CSV files a person checks and edits, where the edits are never lost.

A step hands save() the rows it generated. Before the file is rewritten, every cell that differs from what the pipeline
last put there is recorded as a hand edit in data/review/<name>.json and laid over the newly generated rows, so edits
survive re-runs, and even deleting the CSV. The previous file is copied to data/review/backup/ first.
"""
import csv
import json
import os
import shutil
import time

import config

DIR = os.path.join(config.DATA_DIR, "review")


def path_of(name):
    return os.path.join(config.OUTPUT_DIR, name + ".csv")


def _store(name):
    f = os.path.join(DIR, name + ".json")
    if os.path.exists(f):
        with open(f, encoding="utf-8") as h:
            return json.load(h)
    return {"written": {}, "edits": {}}


def _read(path):
    for encoding in ("utf-8-sig", "cp1252"):                       # Excel may save either
        try:
            with open(path, encoding=encoding, newline="") as h:
                return list(csv.DictReader(h))
        except UnicodeDecodeError:
            continue
    raise SystemExit(f"cannot read {path}: save it as CSV UTF-8")


def _keep(name, store):
    os.makedirs(DIR, exist_ok=True)
    with open(os.path.join(DIR, name + ".json"), "w", encoding="utf-8") as h:
        json.dump(store, h, indent=1, ensure_ascii=False)


def pull(name, key, editable):
    """Record hand edits made in the CSV. Returns {key: {column: value}} of all edits so far."""
    store, path = _store(name), path_of(name)
    if os.path.exists(path):
        for row in _read(path):
            last = store["written"].get(row.get(key))
            if last is None:
                continue
            for col in editable:
                if col in row and row[col].strip() != last.get(col, "").strip():
                    store["edits"].setdefault(row[key], {})[col] = row[col].strip()
                    last[col] = row[col].strip()
        _keep(name, store)
    return store["edits"]


def save(name, rows, key, editable):
    """Write the generated rows with the hand edits on top. Returns the rows as written."""
    edits = pull(name, key, editable)
    store, path = _store(name), path_of(name)
    for row in rows:
        mine = edits.get(row[key], {})
        row.update(mine)
        if mine and "from" in row:
            row["from"] = "your edit"
    if os.path.exists(path):
        os.makedirs(os.path.join(DIR, "backup"), exist_ok=True)
        shutil.copy2(path, os.path.join(DIR, "backup", f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.csv"))
    try:
        with open(path, "w", encoding="utf-8-sig", newline="") as h:
            w = csv.DictWriter(h, list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    except PermissionError:
        # leave "written" as it was: the file on disk is still the old one, so nothing in it counts as a new edit
        print(f"WARNING: {path} is open elsewhere and was not updated; close it and run this step again")
        return rows
    store["written"] = {r[key]: {c: r[c] for c in editable} for r in rows}
    _keep(name, store)
    return rows

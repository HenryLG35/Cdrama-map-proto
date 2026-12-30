"""Shared paths, vocabulary and JSONL helpers for the pipeline."""
import json
import os
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    _s.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
CACHE = DATA / "cache"
RAW = DATA / "raw_dramas.jsonl"
ENRICHED = DATA / "enriched_dramas.jsonl"
WEB_JSON = ROOT.parent / "web" / "public" / "dramas.json"

ERAS = ["Costume", "Xianxia / Wuxia", "Republican", "Modern", "Other"]
TAGS = [
    "Xianxia", "Wuxia", "Palace Intrigue", "Political Scheming", "Historical Romance",
    "Enemies to Lovers", "Contract Marriage", "Revenge", "Transmigration / Rebirth",
    "Slow Burn", "Angst", "Mystery / Detective", "Crime / Thriller", "Youth / Campus",
    "Workplace", "Slice of Life", "Family Drama", "Comedy", "Action / Martial Arts",
    "Military / War", "Sci-Fi", "Fantasy", "E-Sports / Gaming", "Melodrama",
]


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def write_jsonl(path, rows):
    write_atomic(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))

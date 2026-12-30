"""Step 2: era, controlled tags, English synopsis and missing English titles via local Ollama.

Resumable: each result is appended to data/cache/enrich_<model>.jsonl as it
arrives; data/enriched_dramas.jsonl is written once every drama is done.
"""
import argparse
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import islice

import requests

from common import CACHE, ENRICHED, ERAS, RAW, TAGS, read_jsonl, write_jsonl
from fallback_tags import ROMANCE, infer

SYSTEM = f"""You classify Chinese TV dramas. Reply with JSON only:
{{"era": "...", "tags": ["...", "..."], "summary_en": "..."}}

era: exactly one of {json.dumps(ERAS)}
- "Costume": imperial / ancient China without cultivation or martial-arts-world focus (palace, historical, period romance)
- "Xianxia / Wuxia": immortals, gods, demons, cultivation, or jianghu martial-arts heroes
- "Republican": roughly 1911-1949, including warlords, war of resistance, spies of that time
- "Modern": 1949 to the present day or near future
- "Other": anything else (children's tokusatsu, puppet, non-Chinese or unclear setting)
A modern character who travels to ancient China belongs to the era where most of the story happens.

tags: 3 to 5 of these, copied exactly, most important first: {json.dumps(TAGS)}
- "Xianxia" = immortals/cultivation. "Wuxia" = jianghu martial heroes. Do not use either for ordinary costume dramas.
- "Historical Romance" needs a pre-1949 setting AND a love story as the main plot. War epics, court politics and folklore are not romances.
- "Political Scheming" needs power struggles in government or court, not ordinary conflict.
- "Contract Marriage" includes arranged, fake, substitute and marriage-first romances.
- "Transmigration / Rebirth" needs time travel, body-swap across worlds, or reliving a past life.
- Only use a tag the synopsis or known facts about this drama support. Never invent tags.

summary_en: exactly 2 sentences of clear, natural English for someone deciding whether to watch.
- At most 55 words in total. Say who the story is about, the setting, and the problem they face at the start.
- Use only facts from the PREMISE part of the input. The rest of the synopsis is for choosing era and tags.
- Spoiler-free: set up the situation and stop. Never reveal later twists, sacrifices, deaths, the culprit,
  or how things end ("ultimately", "eventually", "finally" are signs that you have gone too far).
- Write Chinese names in pinyin without tone marks (Xue Li, not 薛狸). No Chinese characters.
- No actor names, episode counts, broadcasters or praise."""

TITLE_SYSTEM = """Translate a Chinese TV drama title into a short, natural English title. Reply with JSON only: {"title_en": "..."}
Translate the meaning of the words. Do not guess which show it is and do not answer with another show's name.
Title case. People and places in pinyin without tone marks. Keep numbers; 第二季 becomes "Season 2". No Chinese characters.
Examples: 平凡之路 -> The Ordinary Road; 大唐女法医 -> Female Coroner of the Tang; 李小龙传奇 -> The Legend of Li Xiaolong; 我的邻居第二季 -> My Neighbor Season 2"""

REPAIR = """The English text below still contains some Chinese words. Return JSON only: {"text": "..."} with the same
text, where each Chinese word is replaced by its English meaning (丐帮 -> Beggars' Sect, 陀螺 -> spinning top,
眷村 -> military dependents' village) or pinyin for a name. Change nothing else."""

CANON = {re.sub(r"[^a-z]", "", t.lower()): t for t in TAGS + ERAS}
PARTS = {re.sub(r"[^a-z]", "", p.lower()): t for t in TAGS for p in t.split("/")}


def canon(value, allowed):
    k = re.sub(r"[^a-z]", "", str(value).lower())
    hit = CANON.get(k)
    if hit in allowed:
        return hit
    return PARTS.get(k) if PARTS.get(k) in allowed else None


CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def needs_title(d):
    return d["title_source"] == "zh" and bool(CJK.search(d["zh_title"]))


def clean_text(value, lo, hi):
    """Collapsed English text, or None when it is missing, off-length or still has CJK."""
    text = re.sub(r"\s+", " ", value).strip().strip('"') if isinstance(value, str) else ""
    return text if lo <= len(text) <= hi and not CJK.search(text) else None


def two_sentences(text):
    """First two sentences, or None if there are fewer than two."""
    ends = [m.end() for m in re.finditer(r"(?<!\bMr)(?<!\bMrs)(?<!\bMs)(?<!\bDr)(?<!\bSt)[.!?][\"')]*(?=\s+[A-Z\"'(]|$)", text)]
    return text[:ends[1]] if len(ends) >= 2 else None


LATE = re.compile(r"\b(ultimately|eventually|finally|in the end|sacrifices? (?:her|him|them)sel)", re.I)


def premise(text):
    """Opening half of the synopsis (at least two sentences), so late plot never reaches summary_en."""
    parts = [x for x in re.split(r"(?<=[。！？!?])\s*|\n+", text) if x.strip()]
    out = ""
    for i, part in enumerate(parts):
        if i >= 2 and len(out) + len(part) > max(110, len(text) * 0.5):
            break
        out += part
    return out[:700]


def prompt(d):
    names = d["zh_title"] + (f" / {d['title']}" if d["title"] != d["zh_title"] else "")
    return (f"Title: {names}\nYear: {d['year'] or 'unknown'}\nRegion: {d['region']}\n"
            f"User tags: {', '.join(d['bgm_tags'][:12]) or 'none'}\nSynopsis: {d['summary'][:1500]}\n\n"
            f"PREMISE (the only source for summary_en): {premise(d['summary'])}")


def chat(session, args, system, user, temperature, tokens):
    """One JSON reply as a dict ({} when it isn't valid JSON)."""
    r = session.post(f"{args.url}/api/chat", timeout=180, json={
        "model": args.model, "stream": False, "format": "json", "think": False, "keep_alive": "10m",
        "options": {"temperature": temperature, "num_ctx": 4096, "num_predict": tokens},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    })
    if r.status_code == 404:
        raise SystemExit(f"model not installed: ollama pull {args.model}")
    r.raise_for_status()
    try:
        out = json.loads(r.json()["message"]["content"])
        return out if isinstance(out, dict) else {}
    except ValueError:
        return {}


def translate_title(session, args, d, taken):
    """English title from the Chinese title alone: shown the plot, the model names a famous show instead."""
    for attempt in range(3):
        out = chat(session, args, TITLE_SYSTEM, d["zh_title"], 0.1 + 0.3 * attempt, 60)
        name = clean_text(out.get("title_en"), 2, 80)
        if name and taken.get(name.lower(), d["zh_title"]) == d["zh_title"]:
            return name[0].upper() + name[1:]
    # Another version of the same story really can share the name; the year tells them apart.
    return f"{name} ({d['year']})" if name and d["year"] else None


def classify(session, args, d, taken):
    """Best answer in up to 3 tries. None if no try gave a usable era, tags and synopsis."""
    best, stray = {}, False
    for attempt in range(3):
        user = prompt(d)
        if attempt and stray:
            user += "\n\nYour previous summary_en contained Chinese characters. Write every word in English or pinyin."
        elif attempt and "summary_en" not in best:
            user += "\n\nYour previous summary_en did not have two full sentences. Write exactly two."
        elif attempt:
            user += ("\n\nYour previous summary_en was too long or gave away later events. Describe only the "
                     "opening situation: who, where, and the problem they face. Do not say how it is resolved.")
        out = chat(session, args, SYSTEM, user, 0.1 + 0.2 * attempt, 450)
        era = canon(out.get("era"), ERAS)
        if not era and str(out.get("era")).strip() in ("Wuxia", "Xianxia"):
            era = "Xianxia / Wuxia"
        elif not era and attempt == 2:
            era = infer(d)[0]
        raw = out.get("tags") if isinstance(out.get("tags"), list) else []
        tags = list(dict.fromkeys(t for t in (canon(x, TAGS) for x in raw) if t))[:5]
        # Models use this tag for anything historical; keep it only with a period setting and a romance.
        if "Historical Romance" in tags and (era == "Modern" or not re.search(
                ROMANCE, d["summary"] + " ".join(d["bgm_tags"] + d["meta_tags"]))):
            tags.remove("Historical Romance")
        if era == "Modern":
            tags = [t for t in tags if t not in ("Palace Intrigue", "Xianxia", "Wuxia")]
        if era and len(tags) < 3:  # top up from the keyword rules
            tags += [t for t in infer(d)[1] if t not in tags][:3 - len(tags)]
        if era and tags and "era" not in best:
            best.update(era=era, tags=tags)
        if attempt == 2 and "summary_en" not in best and CJK.search(str(out.get("summary_en"))):
            out["summary_en"] = chat(session, args, REPAIR, out["summary_en"], 0.2, 250).get("text")
        written = clean_text(out.get("summary_en"), 60, 900) or ""
        text = two_sentences(written)
        if not text and attempt == 2 and "summary_en" not in best:
            text = written  # a one-line Chinese synopsis may only support one sentence
        stray = bool(CJK.search(str(out.get("summary_en"))))
        good = bool(text) and len(text.split()) <= 70 and not LATE.search(text)
        if text and (good or "summary_en" not in best):
            best["summary_en"] = text
        if "era" in best and good:
            break
    if "era" not in best or "summary_en" not in best:
        return None
    if needs_title(d):
        name = translate_title(session, args, d, taken)
        if name:
            best["title_en"] = name
    return best


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", default=os.environ.get("OLLAMA_MODEL", "gemma4:12b"),
                    help="Ollama tag; defaults to $OLLAMA_MODEL")
    ap.add_argument("--tagger-name", help="how the output credits the model (default: the tag)")
    ap.add_argument("--url", default="http://localhost:11434")
    ap.add_argument("--limit", type=int, help="classify only the first N (smoke test, no final output)")
    ap.add_argument("--ids", type=int, nargs="+", help="classify only these Bangumi ids (smoke test)")
    ap.add_argument("--workers", type=int, default=1, help="parallel requests; needs OLLAMA_NUM_PARALLEL to match")
    args = ap.parse_args()

    dramas = read_jsonl(RAW)
    path = CACHE / f"enrich_{re.sub(r'[^A-Za-z0-9.-]+', '_', args.model)}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                done[row["id"]] = row
            except ValueError:
                pass  # torn last line from an interrupted run
    trial = args.limit or args.ids
    batch = [d for d in dramas if d["id"] in args.ids] if args.ids else dramas[:args.limit]
    todo = [d for d in batch if d["id"] not in done]
    print(f"{len(batch) - len(todo)} cached, {len(todo)} to classify with {args.model}")

    failed, start = [], time.time()
    session = requests.Session()

    taken = {n.lower(): d["zh_title"] for d in dramas for n in [d["title"], *d["aliases"]]}

    def run(d):
        try:
            return d, classify(session, args, d, taken)
        except requests.ConnectionError:
            raise SystemExit("Ollama is not reachable; start it and re-run to resume")
        except requests.RequestException as e:
            print(f"  {d['zh_title']}: {e}")
            return d, None

    with open(path, "a", encoding="utf-8") as f, ThreadPoolExecutor(args.workers) as pool:
        f.write("\n" if path.stat().st_size else "")
        pending = iter(todo)
        # Small groups, so an outage stops the run instead of draining the whole queue.
        i = 0
        while group := list(islice(pending, args.workers * 4)):
            for d, res in pool.map(run, group):
                i += 1
                if res is None:
                    failed.append(d["zh_title"])
                else:
                    done[d["id"]] = row = {"id": d["id"], **res}
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                    if trial:
                        print(f"  {d['zh_title']} | {res.get('title_en') or d['title']} -> {res['era']} | "
                              f"{', '.join(res['tags'])}\n      {res['summary_en']}")
                if i % 50 == 0 or i == len(todo):
                    rate = (time.time() - start) / i
                    print(f"  {i}/{len(todo)}  {rate:.2f}s each, {rate * (len(todo) - i) / 60:.0f} min left", flush=True)
            f.flush()

    if failed:
        print(f"{len(failed)} without a usable answer (re-run to retry): {', '.join(failed[:20])}")
    if trial:
        return
    out = [{**d, **done[d["id"]], "tagger": args.tagger_name or args.model}
           for d in dramas if d["id"] in done]
    # Unclassified dramas stay in the file without era/tags; step 3 uses its rules for them.
    out += [d for d in dramas if d["id"] not in done]
    write_jsonl(ENRICHED, out)
    untagged = sum("era" not in d for d in out)
    print(f"wrote {ENRICHED} ({len(out)} dramas, {untagged} untagged)")


if __name__ == "__main__":
    main()

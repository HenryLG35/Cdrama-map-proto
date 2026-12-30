"""Step 1: Bangumi Archive dump + Wikidata titles -> data/raw_dramas.jsonl

Resumable: the dump, the extracted live-action rows and every Wikidata response
are cached under data/cache/. Use --refresh-dump to move to the newest weekly dump.
"""
import argparse
import collections
import hashlib
import json
import re
import statistics
import time
import unicodedata
import zipfile

import requests
from opencc import OpenCC

from common import CACHE, RAW, read_jsonl, write_atomic, write_jsonl

LATEST = "https://raw.githubusercontent.com/bangumi/Archive/master/aux/latest.json"
SPARQL = "https://query.wikidata.org/sparql"
UA = {"User-Agent": "cdrama-map-proto/0.1 (offline batch job; python-requests)"}
BGM = CACHE / "bangumi"
WD = CACHE / "wikidata"

CN_MARKERS = {"中国", "中国大陆", "大陆", "国产剧", "国产", "大陆剧", "香港", "港剧", "台湾", "台剧", "华语", "华语剧"}
FOREIGN = {"日本", "韩国", "美国", "欧美", "英国", "泰国", "日剧", "韩剧", "美剧", "英剧"}
NOT_DRAMA = {"电影", "综艺", "演出", "广播剧", "有声剧", "电台", "纪录片", "布袋戏", "动画", "音乐", "真人秀", "脱口秀", "晚会", "选秀", "访谈"}
EXCLUDE = {226476}  # The Durrells (UK), filed under 华语剧 on Bangumi
t2s = OpenCC("t2s").convert


# ---------- Bangumi ----------
def fetch_dump(refresh):
    BGM.mkdir(parents=True, exist_ok=True)
    have = sorted(BGM.glob("dump-*.zip"))
    if have and not refresh:
        return have[-1]
    meta = requests.get(LATEST, headers=UA, timeout=60).json()
    dest = BGM / meta["name"]
    if dest.exists():
        return dest
    print(f"downloading {meta['name']} ({meta['size'] / 1e6:.0f} MB)")
    part, sha = dest.with_suffix(".part"), hashlib.sha256()
    with requests.get(meta["browser_download_url"], headers=UA, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(part, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                sha.update(chunk)
    if "sha256:" + sha.hexdigest() != meta["digest"]:
        part.unlink()
        raise SystemExit("dump checksum mismatch; re-run to download again")
    part.replace(dest)
    return dest


def live_action_rows(dump):
    """type == 6 rows, extracted once per dump."""
    cached = BGM / (dump.stem + ".type6.jsonl")
    if not cached.exists():
        keep = []
        with zipfile.ZipFile(dump).open("subject.jsonlines") as f:
            for line in f:
                if b'"type":6' in line or b'"type": 6' in line:
                    d = json.loads(line)
                    if d["type"] == 6:
                        keep.append(d)
        write_jsonl(cached, keep)
    with open(cached, encoding="utf-8") as f:
        return [json.loads(x) for x in f]


def parse_infobox(text):
    out, key = {}, None
    for line in text.replace("\r", "").split("\n"):
        line = line.strip()
        if key is not None:
            if line == "}":
                key = None
            elif line.startswith("[") and line.endswith("]"):
                out[key].append(line[1:-1].strip())
            continue
        m = re.match(r"\|\s*([^=]+?)\s*=\s*(.*)$", line)
        if not m:
            continue
        if m[2] == "{":
            key = m[1]
            out[key] = []
        else:
            out[m[1]] = m[2].strip()
    return out


def region_of(info, tags):
    r = info.get("国家/地区") or ""
    r = r if isinstance(r, str) else " ".join(r)
    for text in (r, " ".join(tags)):
        if re.search(r"大陆|大陸|内地|国产|China", text):
            return "Mainland"
        if re.search(r"香港|港剧", text):
            return "Hong Kong"
        if re.search(r"台湾|台灣|臺灣|台剧|中华民国", text):
            return "Taiwan"
        if "新加坡" in text:
            return "Singapore"
        if re.search(r"中国|中國", text):
            return "Mainland"
    return "Unspecified"


def clean_summary(s):
    s = re.sub(r"[ \t\u3000]+", " ", s.replace("\r", ""))
    return re.sub(r"\s*\n\s*", "\n", s).strip()


def is_latin(s):
    letters = [c for c in s if c.isalpha()]
    return bool(letters) and all("LATIN" in unicodedata.name(c, "") for c in letters)


def to_record(d, args):
    meta = set(d.get("meta_tags") or [])
    tagset = {t["name"] for t in d["tags"]}
    info = parse_infobox(d["infobox"])
    # Variety shows / documentaries are often only marked by a leading user tag or the genre field.
    top = {t["name"] for t in sorted(d["tags"], key=lambda t: -t["count"])[:6]}
    if d["nsfw"] or d["id"] in EXCLUDE or (meta | top) & NOT_DRAMA or re.search("真人秀|综艺|纪录|脱口秀|晚会", str(info.get("类型", ""))):
        return None
    if d["platform"] != 3:  # 3 = 华语剧. Others need explicit "TV drama" + Chinese markers.
        if d["platform"] not in (0, 6001) or "电视剧" not in meta or not meta & CN_MARKERS or (meta | tagset) & FOREIGN:
            return None
    summary = clean_summary(d["summary"])
    if len(summary) < args.min_summary:
        return None
    votes = sum(d["score_details"].values())
    if votes < args.min_votes:
        return None
    region = region_of(info, meta | tagset)
    if args.mainland_only and region != "Mainland":
        return None

    alias = info.get("别名") or []
    alias = [alias] if isinstance(alias, str) else alias
    named_en, aliases = None, []
    for a in alias:
        lang, _, val = a.rpartition("|")
        val = val.strip()
        if not val:
            continue
        if lang.strip().lower() in ("en", "英文", "英文名") and is_latin(val):
            named_en = named_en or val
        aliases.append(val)
    zh = (d["name_cn"] or d["name"]).strip()
    if d["name"].strip() != zh:
        aliases.insert(0, d["name"].strip())
    m = re.match(r"(\d{4})", d.get("date") or "") or re.search(r"((?:19|20)\d\d)", str(info.get("开始", "")))
    imdb = re.search(r"tt\d{6,}", str(info.get("imdb_id", "")))
    return {
        "id": d["id"], "zh_title": zh, "title": zh, "title_source": "zh",
        "aliases": list(dict.fromkeys(a for a in aliases if a != zh)),
        "year": int(m[1]) if m else None, "region": region,
        "rating": d["score"] or None, "votes": votes,
        "summary": summary, "imdb": imdb[0] if imdb else None, "qid": None,
        "bgm_tags": [t["name"] for t in d["tags"]], "meta_tags": sorted(meta),
        "_named_en": named_en,
    }


# ---------- Wikidata (every response cached by request hash) ----------
def cached_get(url, params):
    WD.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1((url + json.dumps(params, sort_keys=True)).encode()).hexdigest()
    path = WD / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    for attempt in range(6):
        try:
            r = requests.post(url, data=params, timeout=90,
                              headers={**UA, "Accept": "application/json"})
            if r.status_code == 200:
                data = r.json()
                if "error" not in data:
                    write_atomic(path, json.dumps(data, ensure_ascii=False))
                    time.sleep(0.3)
                    return data
            wait = int(r.headers.get("Retry-After", 0) or 0) or 5 * 2 ** attempt
        except (requests.RequestException, ValueError):
            wait = 5 * 2 ** attempt
        print(f"  wikidata retry in {wait}s")
        time.sleep(wait)
    raise SystemExit("Wikidata kept failing; re-run to resume from the cache")


def memo(name, keys, size, fetch):
    """Per-key cache, so changing the drama filter never re-queries known keys.

    fetch(part) -> {key: value}; keys without a result are remembered as None."""
    path = WD / f"{name}.jsonl"
    store = dict(read_jsonl(path)) if path.exists() else {}
    todo = [k for k in keys if k not in store]
    for part in chunks(todo, size):
        got = fetch(part)
        with open(path, "a", encoding="utf-8") as f:
            for k in part:
                store[k] = got.get(k)
                f.write(json.dumps([k, store[k]], ensure_ascii=False) + "\n")
    return {k: store[k] for k in keys if store[k]}


def sparql_qids(query):
    rows = cached_get(SPARQL, {"query": query, "format": "json"})["results"]["bindings"]
    return {b["i"]["value"].rsplit("/", 1)[1] for b in rows}


def chunks(xs, n):
    return (xs[i:i + n] for i in range(0, len(xs), n))


def norm(s):
    s = unicodedata.normalize("NFKC", t2s(s)).lower()
    s = re.sub(r"\((?:[^)]*(?:剧|年|版|series|drama|\d{4})[^)]*)\)", "", s)
    return "".join(c for c in s if c.isalnum())


SEASON = re.compile(r"\s*(?:第\s*([一二三四五六七八九十\d]+)\s*[季部]|(?<=\D)([2-9])|(II|III))\s*$")
NUM = {c: i for i, c in enumerate("一二三四五六七八九十", 1)} | {"II": 2, "III": 3}


def split_season(title):
    m = SEASON.search(title)
    if not m:
        return title, None
    n = m[1] or m[2] or m[3]
    n = int(n) if n.isdigit() else NUM.get(n)
    return (title[:m.start()], n) if n and m.start() else (title, None)


def fetch_entities(rows):
    qids = set()
    imdbs = sorted({r["imdb"] for r in rows if r["imdb"]})
    for part in chunks(imdbs, 200):
        qids |= sparql_qids("SELECT DISTINCT ?i WHERE { VALUES ?v { %s } ?i wdt:P345 ?v }"
                            % " ".join(f'"{x}"' for x in part))
    # Bulk list: Chinese-language / Chinese-region television series.
    for prop, vals in (("P495", "wd:Q148 wd:Q8646 wd:Q865 wd:Q334"),
                       ("P364", "wd:Q7850 wd:Q9192 wd:Q727694 wd:Q9186")):
        qids |= sparql_qids("SELECT DISTINCT ?i WHERE { VALUES ?v { %s } ?i wdt:%s ?v . "
                            "?i wdt:P31/wdt:P279* wd:Q5398426 }" % (vals, prop))
    print(f"  {len(qids)} candidate items from ids + bulk lists")
    # Exact-title lookup catches items missing country/language statements.
    titles = sorted({t for r in rows for t in (r["zh_title"], split_season(r["zh_title"])[0])})
    s2t = OpenCC("s2t").convert
    esc = lambda x: x.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

    def by_label(part):
        forms = collections.defaultdict(set)
        for t in part:
            for form in (t, t2s(t), s2t(t)):
                forms[form].add(t)
        vals = " ".join(f'"{esc(f)}"@{l}' for f in forms for l in
                        ("zh", "zh-cn", "zh-hans", "zh-tw", "zh-hant", "zh-hk"))
        found = collections.defaultdict(list)
        q = ("SELECT DISTINCT ?i ?l WHERE { VALUES ?l { %s } ?i rdfs:label ?l . "
             "?i wdt:P31/wdt:P279* wd:Q15416 }" % vals)
        for b in cached_get(SPARQL, {"query": q, "format": "json"})["results"]["bindings"]:
            for t in forms[b["l"]["value"]]:
                found[t].append(b["i"]["value"].rsplit("/", 1)[1])
        return found

    for found in memo("title_items", titles, 60, by_label).values():
        qids |= set(found)
    print(f"  {len(qids)} candidate items after title lookup")
    raw = memo("items", sorted(qids), 400, fetch_details)
    return {q: compact(q, e) for q, e in raw.items()}


def fetch_details(qids):
    """Names, dates and external ids over SPARQL (the entity API throttles hard)."""
    raw = {q: {"labels": {}, "aliases": {}, "years": [], "imdb": [], "bgm": [], "enwiki": None}
           for q in qids}
    langs = '"en","zh","zh-cn","zh-hans","zh-sg","zh-tw","zh-hant","zh-hk"'
    items = " ".join("wd:" + q for q in qids)
    names = ("SELECT ?i ?k ?v WHERE { VALUES ?i { %s } VALUES ?k { rdfs:label skos:altLabel } "
             "?i ?k ?v . FILTER(LANG(?v) IN (%s)) }" % (items, langs))
    facts = ("SELECT ?i ?k ?v WHERE { VALUES ?i { %s } { VALUES ?k { wdt:P580 wdt:P577 wdt:P571 "
             "wdt:P1191 wdt:P345 wdt:P5732 } ?i ?k ?v } UNION { ?a schema:about ?i ; "
             "schema:isPartOf <https://en.wikipedia.org/> ; schema:name ?v . "
             "BIND(schema:name AS ?k) } }" % items)
    for query in (names, facts):
        for b in cached_get(SPARQL, {"query": query, "format": "json"})["results"]["bindings"]:
            e = raw[b["i"]["value"].rsplit("/", 1)[1]]
            k, v = re.split(r"[/#]", b["k"]["value"])[-1], b["v"]["value"]
            if k == "label":
                e["labels"][b["v"]["xml:lang"]] = v
            elif k == "altLabel":
                e["aliases"].setdefault(b["v"]["xml:lang"], []).append(v)
            elif k == "name":
                e["enwiki"] = v
            elif k in ("P345", "P5732"):
                e["imdb" if k == "P345" else "bgm"].append(v)
            elif re.match(r"\d{4}-", v):
                e["years"].append(int(v[:4]))
    return raw


def compact(q, e):
    labels, aliases = e["labels"], e["aliases"]
    # The enwiki sitelink is the common English name; the label is often pinyin.
    label, en = labels.get("en"), e["enwiki"]
    if not (en and is_latin(en)):
        en = label
    if en:
        en = re.sub(r"\s*\((?:[^)]*(?:TV|television|series|drama|\d{4})[^)]*)\)$", "", en).strip()
    zh = [v for k, v in labels.items() if k != "en"] + [a for k, v in aliases.items() if k != "en" for a in v]
    return {"qid": q, "en": en if en and is_latin(en) else None,
            "en_aliases": [a for a in [label or "", *aliases.get("en", [])] if is_latin(a)],
            "zh": list(dict.fromkeys(zh)), "year": min(e["years"]) if e["years"] else None,
            "imdb": e["imdb"], "bgm": e["bgm"]}


def join(rows, ents):
    by_bgm = {b: e for e in ents.values() for b in e["bgm"]}
    by_imdb = {i: e for e in ents.values() for i in e["imdb"]}
    by_title = collections.defaultdict(dict)
    for e in ents.values():
        for t in e["zh"]:
            if norm(t):
                by_title[norm(t)][e["qid"]] = e

    def pick(names, year, season=False):
        for name in names:
            cands = list(by_title.get(norm(name), {}).values()) if norm(name) else []
            if not cands:
                continue
            if year:
                if season:  # the parent series starts in or before this season's year
                    ok = [e for e in cands if e["year"] and 0 <= year - e["year"] <= 12]
                else:
                    ok = [e for e in cands if e["year"] and abs(e["year"] - year) <= 1]
                if ok:
                    return min(ok, key=lambda e: (abs(e["year"] - year), e["en"] is None))
            if not season and len(cands) == 1 and (not year or not cands[0]["year"]):
                return cands[0]
        return None

    how = collections.Counter()
    for r in rows:
        e, season = by_bgm.get(str(r["id"])), None
        via = "bangumi id"
        if not e and r["imdb"] in by_imdb:
            e, via = by_imdb[r["imdb"]], "imdb id"
            far = r["year"] and e["year"] and abs(r["year"] - e["year"]) > 1
            if far and not (split_season(r["zh_title"])[1] or 0) > 1:
                e = None  # sequel / remake sharing the original's IMDb id
        if not e:
            zh_names = [r["zh_title"]] + [a for a in r["aliases"] if not is_latin(a)]
            e, via = pick(zh_names, r["year"]), "title + year"
        base, n = split_season(r["zh_title"])
        if n and n > 1:
            if e and norm(r["zh_title"]) not in {norm(t) for t in e["zh"]}:
                season = n  # an id pointing at the parent series
            elif not e:
                e, via, season = pick([base], r["year"], True), "parent series", n
        bgm_en = r.pop("_named_en") or next(
            (a for a in r["aliases"] if is_latin(a) and (" " in a or len(a) > 3)), None)
        if e:
            how[via] += 1
            r["qid"] = e["qid"]
            r["year"] = r["year"] or (None if season else e["year"])
        if e and e["en"]:
            en = e["en"]
            if season:
                en = re.sub(r"\s*(?:S1|Season 1|1)$", "", en)
                roman = {2: "II", 3: "III", 4: "IV", 5: "V"}.get(season, "~")
                if not re.search(rf"\b(?:{season}|S{season}|{roman})\b", en):
                    en += f" (Season {season})"
            r["title"], r["title_source"] = en, "wikidata"
            r["aliases"] += [a for a in e["en_aliases"]]
        elif bgm_en:
            r["title"], r["title_source"] = bgm_en, "bangumi"
        if e and not season:
            r["aliases"] += e["zh"]
        seen, out = {norm(r["title"]), norm(r["zh_title"])}, []
        for a in r["aliases"]:
            if norm(a) and norm(a) not in seen:
                seen.add(norm(a))
                out.append(a)
        r["aliases"] = out[:12]
    return how


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--min-votes", type=int, default=1)
    ap.add_argument("--min-summary", type=int, default=30, help="characters")
    ap.add_argument("--mainland-only", action="store_true")
    ap.add_argument("--refresh-dump", action="store_true")
    args = ap.parse_args()

    dump = fetch_dump(args.refresh_dump)
    source = live_action_rows(dump)
    rows = [r for r in (to_record(d, args) for d in source) if r]
    rows.sort(key=lambda r: (-r["votes"], r["id"]))
    print(f"{dump.name}: {len(source)} live-action subjects -> {len(rows)} dramas")

    print("joining Wikidata ...")
    how = join(rows, fetch_entities(rows))
    write_jsonl(RAW, rows)

    n = len(rows)
    src = collections.Counter(r["title_source"] for r in rows)
    pct = lambda x: f"{x} ({x / n:.1%})"
    votes = sorted(r["votes"] for r in rows)
    print(f"\nwrote {RAW}\n dramas            {n}")
    print(f" regions           {dict(collections.Counter(r['region'] for r in rows))}")
    print(f" Wikidata matched  {pct(sum(how.values()))}  {dict(how)}")
    print(f" English title     {pct(n - src['zh'])}  = Wikidata {src['wikidata']} + Bangumi alias {src['bangumi']}")
    print(f" votes             median {statistics.median(votes)}, p90 {votes[int(n * .9)]}, max {votes[-1]}")
    print(" at vote floor     " + ", ".join(f"{k}: {sum(v >= k for v in votes)}" for k in (1, 2, 3, 5, 10, 20)))
    print(f" missing year      {sum(not r['year'] for r in rows)}")


if __name__ == "__main__":
    main()

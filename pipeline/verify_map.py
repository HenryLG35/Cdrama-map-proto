"""Checks web/public/dramas.json and prints clusters plus top-8 neighbours of known dramas."""
import collections
import json
import re

import numpy as np

from common import CACHE, WEB_JSON

data = json.loads(WEB_JSON.read_text(encoding="utf-8"))
D = data["dramas"]
xy = np.array([d["p"] for d in D])
labels = [c["label"] for c in data["clusters"]]
checks = {
    "coordinates finite and within [-1, 1]": np.isfinite(xy).all() and np.abs(xy).max() <= 1.0001,
    "every drama has 20 distinct neighbours, never itself":
        all(len(set(d["n"])) == 20 and i not in d["n"] for i, d in enumerate(D)),
    "similarities sorted high to low": all(d["s"] == sorted(d["s"], reverse=True) for d in D),
    "cluster labels unique": len(set(labels)) == len(labels),
    "unique ids": len({d["id"] for d in D}) == len(D),
    "every drama has votes and an overview": all(d["v"] >= 1 and d["o"] for d in D),
}
if data["meta"]["llm_tagged"]:
    cjk = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
    checks["every LLM-tagged drama has an English synopsis without CJK"] = \
        sum(bool(d.get("oe")) for d in D) >= data["meta"]["llm_tagged"] and not any(cjk.search(d.get("oe", "")) for d in D)
    print(f"English synopsis: {sum('oe' in d for d in D)}/{len(D)}; machine-translated titles: "
          f"{sum('mt' in d for d in D)}; still Chinese-only title: {sum(bool(cjk.search(d['t'])) for d in D)}")
files = sorted(CACHE.glob("embeddings_*.npy"), key=lambda p: p.stat().st_mtime)
E = np.load(files[-1]) if files else np.empty((0, 0))
if len(E) == len(D):  # recompute a sample from the full-dimension vectors
    pick = np.random.default_rng(0).choice(len(D), 200, replace=False)
    S = E[pick] @ E.T
    S[np.arange(200), pick] = -1
    want = -np.sort(-S, axis=1)[:, :20]
    got = np.array([D[i]["s"] for i in pick])
    checks[f"neighbours match exact cosine in {E.shape[1]}-D (200 sampled)"] = np.abs(want - got).max() < 2e-3
for name, ok in checks.items():
    print("PASS" if ok else "FAIL", name)

print(f"\n{len(D)} dramas, tagger: {data['meta']['tagger']}")
print("eras:", dict(collections.Counter(data["eras"][d["e"]] for d in D)))
for c in data["clusters"]:
    top = sorted((d for d in D if d["c"] == c["id"]), key=lambda d: -d["v"])[:5]
    print(f"{c['n']:5d} {c['n'] / len(D):6.1%}  {c['label']}: {', '.join(d['t'] for d in top)}")

name = lambda d: d["t"] if d["t"] == d["z"] else f"{d['t']} {d['z']}"
missing = []
for zh in ("墨雨云间", "长月烬明", "柳舟记", "双世宠妃", "琅琊榜"):
    d = next((d for d in D if d["z"] == zh), None)
    if d is None:
        missing.append(zh)
        continue
    print(f"\n{name(d)} [{data['eras'][d['e']]}; {', '.join(data['tags'][t] for t in d['g'])}]")
    print(f"   {d.get('oe', '(no English synopsis)')}")
    for j, s in zip(d["n"][:8], d["s"]):
        print(f"   {s:.3f}  {name(D[j])} [{data['eras'][D[j]['e']]}]")
if missing:
    print("FAIL missing known dramas:", missing)
raise SystemExit(0 if all(checks.values()) and not missing else 1)

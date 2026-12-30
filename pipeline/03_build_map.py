"""Step 3: embeddings -> exact neighbours, 2D map, clusters, labels -> web/public/dramas.json

Uses data/enriched_dramas.jsonl when present, else data/raw_dramas.jsonl with
keyword-rule tags. Embeddings are cached by text, so re-runs are quick.
"""
import argparse
import collections
import hashlib
import json

import numpy as np

from common import CACHE, ENRICHED, ERAS, RAW, TAGS, WEB_JSON, read_jsonl, write_atomic
from fallback_tags import infer

MODEL = "Qwen/Qwen3-Embedding-0.6B"
K = 20
REGIONS = ["Mainland", "Hong Kong", "Taiwan"]  # the site's filter; others show only under All


def load():
    rows = read_jsonl(RAW)
    llm = {}
    if ENRICHED.exists():
        llm = {d["id"]: d for d in read_jsonl(ENRICHED) if d.get("era")}
    models = set()
    for d in rows:
        e = llm.get(d["id"])
        if e:
            d["era"], d["tags"] = e["era"], e["tags"]
            d["summary_en"] = e.get("summary_en")
            if d["title_source"] == "zh" and e.get("title_en"):
                d["title"], d["title_source"] = e["title_en"], "llm"
            models.add(e.get("tagger", "ollama"))
        else:
            d["era"], d["tags"] = infer(d)
    n = sum(d["id"] in llm for d in rows)
    print(f"{len(rows)} dramas: {n} LLM-tagged, {len(rows) - n} rule-tagged")
    return rows, (", ".join(sorted(models)) if n else "keyword rules"), n


def embed_text(d):  # rating and votes are deliberately absent
    head = d["title"] if d["title"] == d["zh_title"] else f"{d['title']} / {d['zh_title']}"
    return f"{head}\nEra: {d['era']}\nTags: {', '.join(d['tags'])}\n{d['summary'][:2000]}"


def embed(texts, batch):
    import torch
    from sentence_transformers import SentenceTransformer

    key = hashlib.sha1((MODEL + "\0".join(texts)).encode()).hexdigest()[:16]
    path = CACHE / f"embeddings_{key}.npy"
    if path.exists():
        return np.load(path)
    if not torch.cuda.is_available():
        raise SystemExit("CUDA is not available; install torch from the cu128 index")
    model = SentenceTransformer(MODEL, device="cuda", model_kwargs={"torch_dtype": torch.float16})
    model.max_seq_length = 1024
    out = model.encode(texts, batch_size=batch, normalize_embeddings=True,
                       convert_to_numpy=True, show_progress_bar=True).astype(np.float32)
    out /= np.linalg.norm(out, axis=1, keepdims=True)  # undo float16 rounding
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, out)
    return out


def neighbours(E):
    S = E @ E.T
    np.fill_diagonal(S, -np.inf)
    idx = np.argsort(-S, axis=1, kind="stable")[:, :K]
    return idx, np.take_along_axis(S, idx, axis=1)


def project(E):
    import umap

    xy = umap.UMAP(n_neighbors=18, min_dist=0.12, metric="cosine", random_state=42,
                   n_jobs=1, compatibility_layout=True).fit_transform(E)
    lo, hi = xy.min(0), xy.max(0)
    return (xy - (lo + hi) / 2) / ((hi - lo).max() / 2)  # one scale: keeps the aspect ratio


def fill_noise(xy, lab, nb, sim):
    """Give HDBSCAN noise points the cluster of their most similar dramas (full-dimension
    neighbours, weighted by similarity), or of the nearest dots when none of those is clustered."""
    from sklearn.neighbors import KNeighborsClassifier

    core = lab >= 0
    out = lab.copy()
    if core.any() and not core.all():
        knn = KNeighborsClassifier(n_neighbors=min(7, core.sum()), weights="distance")
        out[~core] = knn.fit(xy[core], lab[core]).predict(xy[~core])
        for i in np.flatnonzero(~core):
            votes = collections.Counter()
            for j, s in zip(nb[i], sim[i]):
                if core[j]:
                    votes[int(lab[j])] += float(s)
            if votes:
                out[i] = votes.most_common(1)[0][0]
    return out


def cluster(xy, lo=6, hi=8):  # 8 = the number of palette colours
    """HDBSCAN, choosing the setting with `lo`..`hi` clusters, no dominant cluster, and little noise."""
    import hdbscan

    best = None
    for method in ("eom", "leaf"):
        for size in range(20, 121, 5):
            for samples in (3, 5, 10):
                lab = hdbscan.HDBSCAN(min_cluster_size=size, min_samples=samples,
                                      cluster_selection_method=method).fit_predict(xy)
                n, noise = lab.max() + 1, (lab < 0).mean()
                biggest = np.bincount(lab[lab >= 0]).max() / len(lab) if n else 1
                miss = max(lo - n, n - hi, 0)
                score = miss + noise / 2 + max(0, biggest - 0.2) * 2 - 0.04 * n
                if best is None or score < best[0]:
                    best = (score, lab, size, samples, method)
    _, lab, size, samples, method = best
    print(f"clusters: {lab.max() + 1} ({method}, min_cluster_size={size}, min_samples={samples}, "
          f"noise {(lab < 0).mean():.1%} reassigned by similarity)")
    order = np.argsort(-np.bincount(lab[lab >= 0]))
    rank = {int(c): i for i, c in enumerate(order)}
    return np.array([rank.get(int(c), -1) for c in lab])


def label(groups, base, rows, parent_words=()):
    """Tag-lift labels: local_rate / base_rate among tags that are common enough locally.

    `base` is the comparison population; labels stay unique across `groups`."""
    def rates(ids):
        c = collections.Counter(t for i in ids for t in {*rows[i]["tags"], rows[i]["era"]})
        return {t: n / len(ids) for t, n in c.items()}

    glob, used, out = rates(base), set(), {}
    for g, ids in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        loc = rates(ids)
        ranked = sorted((t for t in loc if t != "Other" and t not in parent_words),
                        key=lambda t: -(loc[t] / glob.get(t, 1)) * min(1, loc[t] / 0.35) ** 0.5)
        ranked = [t for t in ranked if loc[t] >= 0.2 and loc[t] / glob.get(t, 1) > 1.1] or ranked[:3]
        for t in list(ranked):  # "Wuxia" already says "Xianxia / Wuxia"
            if any(o != t and o in t.split(" / ") for o in ranked[:3]):
                ranked.remove(t)
        options = [" · ".join(ranked[:2])]
        options += [" · ".join((a, b)) for i, a in enumerate(ranked[:4]) for b in ranked[i + 1:5]]
        region = collections.Counter(rows[i]["region"] for i in ids).most_common(1)[0][0]
        years = [rows[i]["year"] for i in ids if rows[i]["year"]]
        decade = f"{int(np.median(years)) // 10 * 10}s" if years else ""
        options += [f"{options[0]} · {x}" for x in (region, decade)] + [f"{options[0]} · {g}"]
        name = next(o for o in options if o and frozenset(o.split(" · ")) not in used)
        used.add(frozenset(name.split(" · ")))
        out[g] = (name, {t: round(loc[t] / glob.get(t, 1), 2) for t in ranked[:4]})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch", type=int, default=16)
    args = ap.parse_args()

    rows, tagger, n_llm = load()
    E = embed([embed_text(d) for d in rows], args.batch)
    nb, sim = neighbours(E)
    xy = project(E)

    core = cluster(xy)
    top = fill_noise(xy, core, nb, sim)
    everyone = list(range(len(rows)))
    groups = {int(c): np.flatnonzero(top == c).tolist() for c in np.unique(top)}
    names = label(groups, everyone, rows)

    import hdbscan
    sub, subs = np.full(len(rows), -1), []
    for c, ids in groups.items():
        if len(ids) < 60:
            continue
        lab = hdbscan.HDBSCAN(min_cluster_size=max(12, len(ids) // 14), min_samples=3,
                              cluster_selection_method="leaf").fit_predict(xy[ids])
        parts = {int(s): [ids[i] for i in np.flatnonzero(lab == s)] for s in range(lab.max() + 1)}
        if len(parts) < 2:
            continue
        for s, (name, _) in label(parts, ids, rows, names[c][0].split(" · ")).items():
            for i in parts[s]:
                sub[i] = len(subs)
            x, y = np.median(xy[parts[s]], axis=0)
            subs.append({"label": name, "parent": c, "n": len(parts[s]),
                         "x": round(float(x), 4), "y": round(float(y), 4)})

    clusters = []
    for c, ids in groups.items():
        solid = [i for i in ids if core[i] == c]
        x, y = np.median(xy[solid], axis=0)
        clusters.append({"id": c, "label": names[c][0], "lift": names[c][1], "n": len(ids),
                         "x": round(float(x), 4), "y": round(float(y), 4)})
        print(f"  {c:2d} {len(ids):4d}  {names[c][0]}   {names[c][1]}")

    dramas = [{
        "id": d["id"], "t": d["title"], "z": d["zh_title"], "a": d["aliases"], "y": d["year"],
        "r": d["rating"], "v": d["votes"], "e": ERAS.index(d["era"]),
        "g": [TAGS.index(t) for t in d["tags"]], "o": d["summary"], "reg": REGIONS.index(d["region"]) if d["region"] in REGIONS else -1,
        **({"oe": d["summary_en"]} if d.get("summary_en") else {}),
        **({"mt": 1} if d["title_source"] == "llm" else {}),
        "c": int(top[i]), "p": [round(float(v), 4) for v in xy[i]],
        "n": nb[i].tolist(), "s": [round(float(v), 3) for v in sim[i]],
    } for i, d in enumerate(rows)]
    payload = {
        "meta": {"count": len(rows), "tagger": tagger, "llm_tagged": n_llm, "embedding": MODEL,
                 "license": "CC BY-SA", "sources": "Bangumi Archive (CC BY-SA; adapted), Wikidata (CC0)"},
        "eras": ERAS, "regions": REGIONS, "tags": TAGS, "clusters": clusters, "subclusters": subs, "dramas": dramas,
    }
    write_atomic(WEB_JSON, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    print(f"{len(subs)} sub-clusters; wrote {WEB_JSON} ({WEB_JSON.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()

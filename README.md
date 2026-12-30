# C-Drama Map

An interactive 2D map of 1,707 Chinese-language dramas (mostly Mainland, Hong Kong and Taiwan), arranged by
story similarity. It is a static site: no backend and no framework. The hosted version uses Vercel Web Analytics to count visits.

![The map with The Eternal Love selected, its details on the left and its most similar dramas on the right](docs/screenshot.jpg)

## Features

- **Similar dramas:** click a drama to see its 20 closest matches, linked on the map and listed with scores.
  They come from cosine similarity in the full 1,024-dimension embedding space, not from distance on the 2D map.
- **Canvas 2D renderer:** quadtree hit-testing, smooth zoom and pan, and labels that never overlap. Drawing takes
  about 1-3 ms of script time per frame on the development machine. Press `L` to toggle labels.
- **Filters that keep the map still:** search by English title, Chinese title, alias, tag or keyword; filter by era,
  region, tags, Bangumi rating and vote count. Non-matches dim in place.
- **English and Chinese:** English titles and short synopses, with the original Chinese synopsis one click away.

## How it works

| Step | What it does |
|---|---|
| [`01_ingest_bangumi_wikidata.py`](pipeline/01_ingest_bangumi_wikidata.py) | Filters the Bangumi Archive dump to Chinese live-action dramas, then joins English titles and aliases from Wikidata |
| [`02_enrich_tags_ollama.py`](pipeline/02_enrich_tags_ollama.py) | Uses a local LLM to assign era and tags from a fixed vocabulary, write two-sentence English synopses, and translate missing titles |
| [`03_build_map.py`](pipeline/03_build_map.py) | Embeds each drama with `Qwen/Qwen3-Embedding-0.6B`, finds exact nearest neighbours, projects with UMAP, clusters with HDBSCAN, and labels clusters by tag lift |
| [`verify_map.py`](pipeline/verify_map.py) | Checks the exported data and prints clusters and neighbours for well-known titles |

The published data was tagged with a 4-bit Qwen3.5-9B fine-tune.

## Run it locally

    npx serve web/public

To deploy on Vercel, import the repo and set the root directory to `web`.

## Rebuild the data

Needs Python 3.11+, an NVIDIA GPU and [Ollama](https://ollama.com). Run from `pipeline/`, in a virtual environment:

    pip install torch --index-url https://download.pytorch.org/whl/cu128
    pip install -r requirements.txt

    python 01_ingest_bangumi_wikidata.py    # downloads a ~480 MB dump
    ollama pull gemma4:12b                  # or set OLLAMA_MODEL to another tag
    python 02_enrich_tags_ollama.py         # --limit 20 for a trial
    python 03_build_map.py
    python verify_map.py

Every step caches its work and resumes. Step 2 is optional: untagged dramas fall back to keyword rules.

## Limitations

- Tags, synopses and 383 of the English titles are machine-generated, so expect some mistakes and the odd spoiler.
- Many ratings rest on only a few Bangumi votes. The vote filter hides those.
- A handful of talk shows and documentaries filed as dramas on Bangumi are still included.

## Data and attribution

- Titles, synopses and ratings are adapted from [Bangumi Archive](https://github.com/bangumi/Archive), [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/).
- English titles, aliases and some years come from [Wikidata](https://www.wikidata.org/), CC0.
- `web/public/dramas.json` and `pipeline/data/*.jsonl` are adapted from Bangumi data and shared under CC BY-SA 3.0.
- No poster images are used.

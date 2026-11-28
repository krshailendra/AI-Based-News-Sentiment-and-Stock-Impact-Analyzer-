# Trained models

The two classifiers are about 550 MB each, so their folders are gitignored. `manifest.json` (committed) lists the packaged zip of each, with its size and SHA-256.

Without the classifiers the app still runs, and `/api/health` and the Model & data page say which fallback is active:

- event typing uses rules plus the Groq LLM;
- sentiment uses a rule lexicon, labelled uncalibrated.

The impact model (`impact/`, under 1 MB) ships with the seed.

| Folder | Produced by | What it does |
|---|---|---|
| `event_classifier/` | `notebooks/01_event_classifier.ipynb` | Event type for documents the rules leave ambiguous (cascade step 2) |
| `entity_sentiment/` | `notebooks/02_entity_sentiment.ipynb` | Sentiment toward one target company, marked `<t>…</t>` |
| `impact/` | `python -m pipeline.cli train-impact` | Calibrated P(large move) and P(up) per story–company pair |

## Getting the models on a fresh clone

If the zips have been published, for example as GitHub release assets, run this from `backend/`:

```
python -m pipeline.cli fetch-models --base-url https://github.com/<owner>/<repo>/releases/download/models-v1
```

It does four things:

- downloads each zip in `manifest.json` that is not installed yet;
- checks its SHA-256 and refuses a mismatch;
- refuses archive paths that would escape `models/`;
- unpacks the zip here.

Docker mounts this folder, so models fetched on the host are used by the containers after a restart.

## Publishing them (once, from a machine that has the models)

```
python -m pipeline.cli package-models          # writes dist/models/*.zip and updates models/manifest.json
gh release create models-v1 dist/models/event_classifier.zip dist/models/entity_sentiment.zip --title "Trained models v1"
```

Commit the updated `manifest.json`. A release asset can be up to 2 GB, and these zips are about 440 MB each.

## Training them yourself

Run the notebook; its first cell lists the inputs and the steps. Its last cell installs the model here, so these paths exist:

```
models/event_classifier/model/config.json
models/event_classifier/label_map.json
models/event_classifier/temperature.json
models/event_classifier/metrics.json
```

Then check it from `backend/`:

```
python -m pipeline.cli evaluate --task events      # or --task sentiment
```

This reports macro-F1 (and ECE for sentiment) on the gold **test** split; those are the numbers for `docs/EVALUATION.md`, not the notebook's own printout.

After installing or fetching a model, restart the API and the worker: models load once per process, and `/api/health` shows the loaded version.

The registry always loads weights as float32, because transformers 5 otherwise keeps the checkpoint's fp16 dtype, which breaks CPU inference.

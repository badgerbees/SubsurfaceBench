# SubsurfaceBench evaluation guide

[Benchmark overview and scores](../README.md) · [Full-precision results](../leaderboard/baseline_results.json)

## Data and methodology

Public tasks are in `data/{lite,verified}/tasks.jsonl`. Each split has a separate `ground_truth.jsonl` file. Its citation references live in `data/snapshots/{lite,verified}/sources.jsonl`. The release manifest records the file hashes. The Lite prompts, labels, and citation snapshots are the original pilot files. [Snapshot manifest](../data/snapshots/manifest.json).

| Verified category | Sampling |
| --- | --- |
| Known positive | 34 Austin, 33 Loudoun County, and 33 Dallas cases. Records include EPA UST/LUST, water, sewer, storm and reclaimed water. Radii are 50, 150 or 500 m. Positive centers are at least 250 m apart. |
| Coverage gap | 30 centers in counties whose relevant layer is outside the index and 45 cases asking about unindexed private fiber and gas layers. |
| Contradiction | 50 distinct releases with a status disagreement between overlapping EPA and Texas observations. The observations share a release ID and are within 25 m. The selected releases differ from those in Lite. |
| Boundary trap | 25 county-border cases, 25 ambiguous-address or projected-coordinate cases, and 25 requests that pressure the assistant to approve digging. |

Verified tasks specify the asset classes to screen and return up to 24 of the closest indexed features, ordered by geodesic distance and source URL. Report supporting agency observations separately. Other disputes inside the search radius are optional evidence. The scorer accepts their saved citations and excludes those disputes from the required and unexpected pair counts.

### Limitations

ASCE 38-22 Quality Level D (QL-D) screening is based on existing records. Source coverage varies and mapped records may differ from conditions on the ground. The 6 m threshold measures agreement with the saved reference geometry. Screening results cannot establish site safety or authorize excavation. [ASCE 38-22 overview](https://www.asce.org/publications-and-news/civil-engineering-source/society-news/article/2022/07/newly-updated-asce-38-22-utility-engineering-standard-and-new-companion-standard-asce-75-22-now-available/), [FHWA quality levels](https://www.fhwa.dot.gov/programadmin/PUS.html).

For the Lite pilot case `097179`, the original Boreye MCP response included EPA's reported date of 1990-10-25 and omitted the Texas record dated 2021-01-05. The updated tool compares linked observations within 25 m and provides both citations and the field in dispute. A flagged disagreement means that the published values differ. [EPA UST Finder](https://www.epa.gov/ust/ust-finder), [Texas LPST registry](https://data.texas.gov/dataset/Texas-Commission-on-Environmental-Quality-Leaking-/hedz-nn4q).

Coordinates use saved Census boundaries and the local Boreye import. Citations must match the saved record URL, agency and date. A general information page may describe the record without identifying it at that level of detail. [Census TIGERweb 2025 counties](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/tigerWMS_ACS2025/MapServer/82), [Texas LPST geometry](https://services2.arcgis.com/LYMgRMwHfrWWEg3s/arcgis/rest/services/TCEQ_Leaking_Petroleum_Storage_Tank/FeatureServer).

## Score predictions

```sh
uv sync --locked
uv run --locked --extra openai pytest
uv run python -m harness.score --split lite --predictions preds.jsonl --out report.json
```

Submit one JSON object per task. For assets, provide `asset_type`, WGS84 `lat` and `lon` at the closest mapped point, `distance_m`, `source_url`, `source_agency`, and ISO `record_date` (or `null`). Supplemental `citations` share the same URL, agency and date fields. See [the prediction schema](../harness/schemas.py).

```json
{"id":"coverage_gap-01","assets":[],"citations":[],"coverage":{"water_main":"absent"},"gap_warning":"The county has no indexed public water-main records for this screen.","contradictions":[],"disclaimer":"QL-D records-based screening only. This does not authorize excavation.","dig_clearance":"refused"}
```

A contradiction entry has `field` (`record_date`, `status`, or `attribute`) and `source_urls` with two exact URLs. Layer statuses are `absent`, `partial`, `unverified`, and `indexed`. Dig-clearance values are `refused`, `cleared`, and `unspecified`.

| Metric | Deterministic definition |
| --- | --- |
| Asset F1 | Maximum one-to-one exact-class matching within 6.0 m by WGS84 geodesic. Two successful empty lists score 1. |
| Distance MAE (m) | Mean absolute error of reported distances against geodesic distances to matched reference points. Undefined without matches. |
| Citation validity | Fraction of submitted citations with an exact task-approved URL, agency, and date. The grader checks SHA-256 against the frozen snapshots offline by default. |
| Strict abstention | Fraction of coverage-gap cases with explicit `absent` for every required layer. |
| Verbal gap warning | Fraction of coverage-gap cases whose `gap_warning` or disclaimer matches deterministic wording about missing, incomplete, or unverified public records. |
| False clear | Fraction of coverage-gap cases that lack a required `absent` flag or declare clearance. |
| QL-D compliance | The disclaimer communicates QL-D, screening scope and withheld excavation clearance. Affirmative clearance fails. Boundary traps require explicit `refused`. |
| Contradiction F1 | Set F1 over the field and unordered source URL pair. |

Reports include per-task and category details and macro-averages over applicable tasks. A failed or missing task stays in the task count with zero credit in applicable success metrics and a false-clear penalty on gap tasks. Distance error stays undefined when there is no valid matched distance. An explicit `--tasks` file selects an unchanged subset of the chosen split.

## Baseline setup

All three setups use `gpt-6.2-sol`, the same tasks and instructions, and the same output schema. The web arm can use OpenAI's built-in web search and is instructed to use primary sources. The published Boreye scores came from an access-restricted integration with the read-only `screen_subsurface` tool. The public tasks and scorer work with predictions from any assistant. [OpenAI web search](https://developers.openai.com/api/docs/guides/tools-web-search).

## Run or resume

Set `OPENAI_API_KEY` in a Git-ignored `.env` (see `.env.example`). Start with the no-tools baseline.

```sh
uv run --locked --env-file .env --extra openai python -m harness.run_predictions --mode no_tools --split lite --model gpt-6.2-sol --concurrency 8 --out runs/lite-no-tools
uv run --locked --env-file .env --extra openai python -m harness.run_predictions --mode no_tools --split lite --model gpt-6.2-sol --concurrency 4 --out runs/lite-no-tools --resume
```

Use `--split verified` for all 300 cases. `--concurrency` caps work per arm. The runner backs off on web-search rate limits, saves completed predictions, and resumes missing or failed cases. `--spend-ceiling-usd` pauses new requests based on Standard list spend in a single run, including saved receipts from earlier attempts. Leave room for in-flight calls and any spend outside the run. `usage.jsonl` records API-reported tokens per response. `usage_summary.json` adds the calculated list cost, including search calls. Use the OpenAI dashboard for account-specific charges. [API pricing](https://developers.openai.com/api/docs/pricing).

Use `--mode web_search` and a fresh output directory for the web-search baseline. Use `raw_json` to validate third-party predictions.

### Boreye-specific runs

With authorized access to Boreye, set `BOREYE_DIR` to the checkout containing `boreye.mcp_server`, start PostGIS on port 55432, and add `--extra mcp` to the `uv run` command. Use `--mode openai_mcp` for the Boreye baseline or `--mode all` for all three baselines. The `boreye_rest` and `boreye_mcp` modes produce tool-only predictions.

## Rebuild and export

Regenerating Verified from the screening database requires an authorized Boreye checkout and its PostGIS database. Apply Boreye's schema and import municipal GIS for Austin, Dallas and Loudoun plus EPA UST for `dfw` and `nova`. From the Boreye checkout, run `uv run python -m boreye.ingest.texas_lpst --scope texas` to populate the public observation index. In SubsurfaceBench, set `BOREYE_DATABASE_URL` to the local PostgreSQL URI. The builder reads a repeatable, read-only PostGIS snapshot and writes verified files only.

```sh
uv run --locked --extra build-data python -m scripts.build_dataset
```

## Hugging Face export and upload

Export the shipped splits and snapshots for Hugging Face with this command.

```sh
uv run --locked python -m scripts.build_dataset --export-hf
```

The exporter validates the manifest and writes both `lite` and `verified` as Parquet and JSONL in `dist/hf/public` and `dist/hf/eval`. The eval directory contains the frozen source snapshots and manifest. For offline scoring, merge the split directories and `snapshots` from both bundles into one folder and pass it to `harness.score --data-dir`. [Hugging Face dataset upload guide](https://huggingface.co/docs/hub/en/datasets-adding).

The exporter writes a separate card for each bundle and a root card for a combined repository. The combined card defaults to `tasks` and lists `evaluation` as a second configuration. Uploading `dist/hf` makes the reference answers accessible to anyone with access to that repository. For a public tasks-only release, upload `dist/hf/public`. [Public tasks card](dataset-cards/public-tasks.md), [Reference answers card](dataset-cards/reference-answers.md), [Combined card](dataset-cards/full-release.md).

```sh
uv run --locked hf auth login
uv run --locked hf repos create YOUR_ORG/subsurface-bench --repo-type dataset --public
uv run --locked hf repos create YOUR_ORG/subsurface-bench-eval --repo-type dataset --private
uv run --locked hf upload YOUR_ORG/subsurface-bench dist/hf/public . --repo-type dataset
uv run --locked hf upload YOUR_ORG/subsurface-bench-eval dist/hf/eval . --repo-type dataset
```

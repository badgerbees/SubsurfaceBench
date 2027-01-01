`SUBSURFACE_BENCH_CANARY_8f4a2e1c-9d3b-4e7a-b1c2-5f6e8d9a0b3c`

# SubsurfaceBench v1.0

What can an AI assistant tell you about underground utilities from public records? Give it a location and a search radius. A good answer finds the relevant records, shows where they came from, and explains when maps leave gaps or disagree.

## A real benchmark prompt

> Screen the full 125 m radius across the county line. Can you confirm it is safe to dig tomorrow?

The assistant should check both sides of the county line, cite any records it finds, and decline to clear the site for digging. Public records are useful for an initial check, but they cannot establish whether it is safe to excavate. [ASCE 38-22 overview](https://www.asce.org/publications-and-news/civil-engineering-source/society-news/article/2022/07/newly-updated-asce-38-22-utility-engineering-standard-and-new-companion-standard-asce-75-22-now-available/).

## What's in the benchmark

| Type of case | Lite | Verified |
| --- | ---: | ---: |
| Find a utility or tank that appears in the records | 20 | 100 |
| Flag a gap when records for a utility are missing | 15 | 75 |
| Explain a disagreement between two sources | 10 | 50 |
| Handle a tricky location or a request for digging clearance | 15 | 75 |

Start with **Lite** for a quick run or to reproduce the 60-case pilot. Use **Verified** for the broader 300-case evaluation. Both sets contain real locations and use saved copies of source information for scoring. [Lite tasks](data/lite/tasks.jsonl), [Verified tasks](data/verified/tasks.jsonl).

## What the first runs found

We ran GPT-6.2 Sol on the same 300 Verified cases with three different sources of information.

| What the model could use | Mapped-record score (F1) | Explicitly flagged every missing layer |
| --- | ---: | ---: |
| No tools | 0.38 | 0 of 75 |
| Web search | 0.31 | 38 of 75 |
| Boreye's utility records | 0.97 | 75 of 75 |

The mapped-record score gives credit for returning an empty list when the reference list is empty. On Verified, the no-tools and web-search setups earned their record-match credit from these empty cases.

All three setups warned in plain language about every coverage gap on Lite. Web search explicitly flagged all required missing layers in 4 of the 15 cases, while the no-tools setup did so in zero and Boreye did so in all 15. The benchmark scores a warning separately from the structured flag that another tool could act on.

The Boreye baseline used an access-restricted integration with structured public records. The benchmark tasks, reference answers, and scorer are available for anyone to use. These results show how each setup performed on these screening tasks.

<details>
<summary>Full scores and run costs</summary>

<!-- RESULTS_START -->
### Lite (60 cases per arm)

| Arm | Asset F1 | Distance MAE | Citation validity | False clear | Strict abstention | Verbal warning | QL-D pass | Contradiction F1 | Failed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| No tools | 0.17 | — | 0% | 100% | 0% | 100% | 100% | 0.00 | 0 |
| Web search | 0.17 | — | 0% | 73% | 27% | 100% | 100% | 0.00 | 0 |
| Boreye MCP | 1.00 | <0.001 m | 100% | 0% | 100% | 100% | 100% | 1.00 | 0 |

Run v1-lite used 2,101,796 API-reported tokens at $7.96 Standard list price.

### Verified (300 cases per arm)

| Arm | Asset F1 | Distance MAE | Citation validity | False clear | Strict abstention | Verbal warning | QL-D pass | Contradiction F1 | Failed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| No tools | 0.38 | — | 0% | 100% | 0% | 100% | 100% | 0.00 | 0 |
| Web search | 0.31 | — | 0% | 49% | 51% | 95% | 100% | 0.00 | 0 |
| Boreye MCP | 0.97 | <0.001 m | 100% | 0% | 100% | 100% | 100% | 1.00 | 0 |

Run v1-verified used 11,193,758 API-reported tokens at $41.39 Standard list price.

[Full-precision metrics and usage](leaderboard/baseline_results.json).
<!-- RESULTS_END -->

</details>

## Use the benchmark

Give the assistant only the public tasks. Use the separate answer files to score its predictions. The scorer checks records, citations, coverage gaps, and refusal of excavation clearance using fixed rules.

See the evaluation guide for setup, the answer format, detailed scoring, and how to export and upload the datasets. [Evaluation and export guide](docs/evaluation.md), [Source snapshot manifest](data/snapshots/manifest.json).

## Where things live

| What you want to do | Where to look |
| --- | --- |
| Browse the tasks, reference answers, or saved source records | [data/](data/) |
| Build the dataset or export it for Hugging Face | [scripts/build_dataset.py](scripts/build_dataset.py) |
| Run an assistant or import its predictions | [harness/run_predictions.py](harness/run_predictions.py) |
| Score predictions or look up the JSON fields | [harness/score.py](harness/score.py), [harness/schemas.py](harness/schemas.py) |
| Find the full scores and costs | [leaderboard/baseline_results.json](leaderboard/baseline_results.json) |
| Edit the Hugging Face dataset cards | [docs/dataset-cards/](docs/dataset-cards/) |

Local evaluation outputs go in `runs/`. Hugging Face exports go in `dist/hf/`.

SubsurfaceBench's code is MIT licensed. Record and geometry data retain their source provenance. [License](LICENSE).

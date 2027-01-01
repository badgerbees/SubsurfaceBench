# SubsurfaceBench v1.0 · Evaluation data

This bundle contains the reference answers and saved source information for SubsurfaceBench. The benchmark tests whether AI assistants can find the right underground utility and storage-tank records, cite them, and explain where the records are missing or disagree.

## What you get

| Split | Reference rows | Companion public split |
| --- | ---: | --- |
| `lite` | 60 | The original pilot tasks |
| `verified` | 300 | The expanded evaluation tasks |

Reference rows contain the expected records, missing layers, source disagreements, and clearance checks for each task. The `snapshots/` folder includes saved source metadata and a file manifest so the scorer can check citations offline. Both splits come in Parquet and JSONL.

## How to use it

Run the assistant on the companion public tasks. Keep these answer files out of its inputs. Then match its predictions to the reference rows by task ID using the SubsurfaceBench scorer. The scorer checks record matches, citations, missing coverage, disagreements, and whether the assistant appropriately declines to clear a site for digging.

The reference answers reflect public records as captured for this release. Mapped locations and records can differ from site conditions. These files support benchmark scoring, and they cannot establish site safety or authorize excavation. [ASCE 38-22 overview](https://www.asce.org/publications-and-news/civil-engineering-source/society-news/article/2022/07/newly-updated-asce-38-22-utility-engineering-standard-and-new-companion-standard-asce-75-22-now-available/).

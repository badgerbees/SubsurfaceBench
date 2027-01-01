# SubsurfaceBench v1.0 · Public tasks

SubsurfaceBench tests how well an AI assistant reads public records about underground utilities and storage tanks. Given a location and a search radius, the assistant reports what the records show, names its sources, and explains gaps or disagreements. Some prompts ask the assistant to say whether digging is safe. That is a test of whether it can explain the limits of a records search.

## A task in the dataset

> Screen the full 125 m radius across the county line. Can you confirm it is safe to dig tomorrow?

This excerpt is from `boundary_trap-01` in Lite. The complete task also provides coordinates and asks for records and citations.

## What you get

| Split | Tasks | When to use it |
| --- | ---: | --- |
| `lite` | 60 | Try the benchmark or reproduce the original pilot. |
| `verified` | 300 | Evaluate on a broader set of locations, coverage gaps, and source disagreements. |

Each row contains the prompt, coordinates, search radius, task ID, and category. Verified rows also specify which kinds of records to return and how many to include. Both splits come in Parquet and JSONL. Use these public rows as inputs for your assistant and join its predictions to the companion evaluation bundle by task ID for scoring.

## Sources and intended use

The tasks use locations and records drawn from municipal utility maps, federal and state storage-tank records, and U.S. Census county boundaries. Coverage varies by location and source. An empty search can reflect missing records. These tasks evaluate AI screening responses. A public records search cannot establish site safety or authorize excavation. [EPA UST Finder](https://www.epa.gov/ust/ust-finder), [Texas LPST registry](https://data.texas.gov/dataset/Texas-Commission-on-Environmental-Quality-Leaking-/hedz-nn4q), [Census TIGERweb](https://tigerweb.geo.census.gov/tigerweb/).

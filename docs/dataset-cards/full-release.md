# SubsurfaceBench v1.0

SubsurfaceBench checks how well an AI assistant reads public records about underground utilities and storage tanks. Given a location and a search radius, the assistant finds relevant records, cites them, and explains gaps or disagreements.

## Choose what to load

| Configuration | What it contains |
| --- | --- |
| `tasks` | Prompts, coordinates, and search radii. Use this configuration as the assistant's input. |
| `evaluation` | Reference answers for scoring. The source snapshots are under `eval/snapshots/`. |

Both configurations have a `lite` split with 60 pilot cases and a `verified` split with 300 cases. Load `tasks` for inference and join predictions and reference answers by task ID when scoring. Each bundle also includes JSONL copies.

The GitHub repository contains the scorer, evaluation guide, and benchmark results. [SubsurfaceBench on GitHub](https://github.com/badgerbees/SubsurfaceBench).

The tasks use existing records about utilities and storage tanks. These records can be incomplete and may differ from conditions on site. They support this screening benchmark and cannot authorize excavation. [EPA UST Finder](https://www.epa.gov/ust/ust-finder), [Texas LPST registry](https://data.texas.gov/dataset/Texas-Commission-on-Environmental-Quality-Leaking-/hedz-nn4q), [Census TIGERweb](https://tigerweb.geo.census.gov/tigerweb/).

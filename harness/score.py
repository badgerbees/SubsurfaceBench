"""Grade JSONL submissions against the frozen evaluation split."""

import argparse
from collections.abc import Iterable, Mapping, Sequence
import json
from pathlib import Path
from statistics import fmean
from typing import TypedDict

import httpx

from harness.metrics import (
    asset_f1, citation_validity_rate, contradiction_f1, distance_mae_m, eligible_citation,
    false_clear_rate, match_assets, qld_compliance_pass, strict_abstention, verbal_gap_warning,
)
from harness.schemas import (
    CANARY, CATEGORIES, DATA, SPLITS, Citation, GroundTruth, Prediction, SourceSnapshot, Task,
    index_ids, read_jsonl,
)

Case = tuple[Task, GroundTruth, Prediction]


class TaskScore(TypedDict):
    id: str
    category: str
    failed: bool
    asset_f1: float
    distance_mae_m: float | None
    citation_validity_rate: float | None
    false_clear: bool | None
    strict_abstention: bool | None
    verbal_gap_warning: bool | None
    qld_compliance_pass: bool
    contradiction_f1: float | None


def grade_case(case: Case, snapshots: Mapping[str, SourceSnapshot], statuses: Mapping[str, int]) -> TaskScore:
    task, truth, prediction = case
    failed = prediction.status == "failed"
    needs_gap = task.category == "coverage_gap"
    matches = [] if failed else match_assets(prediction.assets, truth.expected_assets)
    citations: list[Citation] = [*prediction.assets, *prediction.citations]
    return {
        "id": task.id,
        "category": task.category,
        "failed": failed,
        "asset_f1": 0.0 if failed else asset_f1(prediction.assets, truth.expected_assets, matches=matches),
        "distance_mae_m": distance_mae_m(task, prediction.assets, truth.expected_assets, matches=matches),
        "citation_validity_rate": 0.0 if failed else (citation_validity_rate(
            citations, [*truth.source_hashes, *truth.optional_source_hashes], snapshots, statuses,
        ) if citations or truth.source_hashes else None),
        "false_clear": bool(false_clear_rate([(truth, prediction)])) if needs_gap else None,
        "strict_abstention": strict_abstention(truth, prediction) if needs_gap else None,
        "verbal_gap_warning": verbal_gap_warning(prediction) if needs_gap else None,
        "qld_compliance_pass": not failed and qld_compliance_pass(task, truth, prediction),
        "contradiction_f1": (0.0 if truth.contradiction_pairs else None) if failed else contradiction_f1(truth, prediction),
    }


def mean(values: Iterable[float | None]) -> float | None:
    eligible = [value for value in values if value is not None]
    return fmean(eligible) if eligible else None


def summarize(scores: Sequence[TaskScore]) -> dict[str, float | int | None]:
    return {
        "tasks": len(scores),
        "failed_tasks": sum(row["failed"] for row in scores),
        "asset_f1": mean(row["asset_f1"] for row in scores),
        "distance_mae_m": mean(row["distance_mae_m"] for row in scores),
        "citation_validity_rate": mean(row["citation_validity_rate"] for row in scores),
        "false_clear_rate": mean(row["false_clear"] for row in scores),
        "strict_abstention_rate": mean(row["strict_abstention"] for row in scores),
        "verbal_gap_warning_rate": mean(row["verbal_gap_warning"] for row in scores),
        "qld_compliance_rate": mean(row["qld_compliance_pass"] for row in scores),
        "contradiction_f1": mean(row["contradiction_f1"] for row in scores),
    }


def observe_http(cases: Sequence[Case], snapshots: Mapping[str, SourceSnapshot]) -> dict[str, int]:
    urls = set()
    for _, truth, prediction in cases:
        trusted = set(truth.source_hashes) | set(truth.optional_source_hashes)
        citations: list[Citation] = [*prediction.assets, *prediction.citations]
        for citation in citations:
            url = citation.source_url
            if (url and url.startswith(("https://", "http://")) and citation.digest() not in snapshots
                    and eligible_citation(citation, trusted)):
                urls.add(url)
    statuses = {}
    with httpx.Client(timeout=10, follow_redirects=False) as client:
        for url in sorted(urls):
            try:
                with client.stream("GET", url) as response:
                    statuses[url] = response.status_code
            except httpx.HTTPError:
                statuses[url] = 0
    return statuses


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--name", help="Leaderboard system name. Defaults to the prediction filename stem.")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--split", choices=SPLITS, default="lite")
    parser.add_argument("--tasks", type=Path, help="Score an explicit subset of the frozen public tasks.")
    citation_mode = parser.add_mutually_exclusive_group()
    citation_mode.add_argument("--live-citations", action="store_true", help="Observe exact trusted URLs missing snapshots.")
    citation_mode.add_argument("--http-statuses", type=Path, help="Replay a saved URL-to-HTTP-status JSON map.")
    args = parser.parse_args()

    try:
        split_dir = args.data_dir / args.split
        tasks = index_ids(read_jsonl(split_dir / "tasks.jsonl", Task))
        truth = index_ids(read_jsonl(split_dir / "ground_truth.jsonl", GroundTruth))
        predictions = index_ids(read_jsonl(args.predictions, Prediction))
        if not tasks or tasks.keys() != truth.keys():
            raise ValueError("Task and ground-truth IDs must match and contain at least one case.")
        if args.tasks:
            subset = index_ids(read_jsonl(args.tasks, Task))
            if not subset or any(task != tasks.get(key) for key, task in subset.items()):
                raise ValueError("--tasks must contain one or more unchanged public tasks.")
            tasks = subset
        if unknown := predictions.keys() - tasks.keys():
            raise ValueError(f"Unknown prediction IDs: {', '.join(sorted(unknown))}")
        missing = sorted(tasks.keys() - predictions.keys())
        cases = [(task, truth[key], predictions.get(key) or Prediction(id=key, status="failed"))
                 for key, task in tasks.items()]
        snapshots = {}
        for snapshot in read_jsonl(args.data_dir / "snapshots" / args.split / "sources.jsonl", SourceSnapshot):
            if snapshot.sha256 in snapshots:
                raise ValueError(f"Duplicate snapshot hash: {snapshot.sha256}")
            snapshots[snapshot.sha256] = snapshot
        if args.live_citations:
            statuses = observe_http(cases, snapshots)
        elif args.http_statuses:
            statuses = json.loads(args.http_statuses.read_text(encoding="utf-8"))
            if not isinstance(statuses, dict) or any(type(code) is not int for code in statuses.values()):
                raise ValueError("HTTP statuses must be a JSON object mapping URLs to integer status codes.")
        else:
            statuses = {}
        scores = [grade_case(case, snapshots, statuses) for case in cases]
        report = {
            "canary": CANARY,
            "split": args.split,
            "missing_prediction_ids": missing,
            "failed_prediction_ids": [row["id"] for row in scores if row["failed"]],
            "citation_http_statuses": statuses,
            "by_category": {category: summarize([row for row in scores if row["category"] == category])
                            for category in CATEGORIES},
            "leaderboard_row": {"system": args.name or args.predictions.stem, **summarize(scores)},
            "per_task": scores,
        }
        args.out.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

from collections import Counter
from hashlib import sha256
from itertools import combinations
import json

import pytest

from harness.metrics import geodesic_m, strict_abstention_rate, verbal_gap_warning, verbal_gap_warning_rate
from harness.schemas import CANARY, DATA, GroundTruth, Location, Prediction, SourceSnapshot, Task, index_ids, read_jsonl
from harness.score import grade_case, summarize
from scripts.build_dataset import QUOTAS, snapshot_manifest

LITE_FILES = {
    "lite/tasks.jsonl": "221e17705976ee6953c14a1c76ab9392fc1a68047cf21211344e4c5afe17258f",
    "lite/ground_truth.jsonl": "f08dab95fb645a53812ef2ff52c640079b660b4a25b2bbdeb12989f5b972d90a",
    "snapshots/lite/sources.jsonl": "a019b36ce93e3c07028c1b71cd8ccec957805694b77d2bb35507fd1d93a5b982",
}


def test_lite_is_unchanged():
    assert {name: sha256((DATA / name).read_bytes()).hexdigest() for name in LITE_FILES} == LITE_FILES


def test_frozen_manifest_and_references():
    manifest = json.loads((DATA / "snapshots" / "manifest.json").read_text())
    assert manifest == snapshot_manifest(DATA)
    for split, count in (("lite", 60), ("verified", 300)):
        tasks = index_ids(read_jsonl(DATA / split / "tasks.jsonl", Task))
        truth = index_ids(read_jsonl(DATA / split / "ground_truth.jsonl", GroundTruth))
        rows = read_jsonl(DATA / "snapshots" / split / "sources.jsonl", SourceSnapshot)
        sources = {source.sha256: source for source in rows}
        assert len(tasks) == count and tasks.keys() == truth.keys()
        assert len(rows) == len(sources)
        assert all(source.sha256 == source.digest() for source in rows)
        for key, case in truth.items():
            assert case.metadata.canary == tasks[key].metadata.canary == CANARY
            approved = set(case.source_hashes) | set(case.optional_source_hashes)
            assert approved <= sources.keys()
            urls = {sources[digest].source_url for digest in approved}
            assert all(set(pair.source_urls) <= urls for pair in [*case.contradiction_pairs, *case.optional_contradictions])
            for asset in case.expected_assets:
                assert asset.source_hash in case.source_hashes
                assert asset.distance_m == pytest.approx(geodesic_m(tasks[key], asset), abs=1e-8)
                assert asset.distance_m <= tasks[key].radius_m + 1e-5


def test_verified_strata_and_separation():
    lite = index_ids(read_jsonl(DATA / "lite" / "tasks.jsonl", Task))
    tasks = index_ids(read_jsonl(DATA / "verified" / "tasks.jsonl", Task))
    truth = index_ids(read_jsonl(DATA / "verified" / "ground_truth.jsonl", GroundTruth))
    assert not tasks.keys() & lite.keys()
    assert Counter(task.category for task in tasks.values()) == QUOTAS
    assert len({(task.lat, task.lon) for task in tasks.values()}) == 300
    positives = [task for task in tasks.values() if task.category == "known_positive"]
    assert set(task.radius_m for task in positives) == {50, 150, 500}
    assert min(geodesic_m(a, b) for a, b in combinations(positives, 2)) >= 250
    assert all(truth[task.id].expected_assets for task in positives)
    assert all(row.contradiction_pairs for key, row in truth.items() if tasks[key].category == "contradiction")
    assert all(row.expected_gaps for key, row in truth.items() if tasks[key].category == "coverage_gap")
    assert all(len(truth[task.id].expected_assets) <= task.screen_scope.max_assets
               for task in tasks.values() if task.screen_scope)


def test_verified_contradictions_have_frozen_overlapping_observations():
    root = DATA / "verified"
    tasks = index_ids(read_jsonl(root / "tasks.jsonl", Task))
    truth = index_ids(read_jsonl(root / "ground_truth.jsonl", GroundTruth))
    rows = (DATA / "snapshots" / "verified" / "observations.jsonl").read_text().splitlines()
    observed = set()
    optional = set()
    releases = set()
    for row in map(json.loads, rows):
        a, b = row["observations"]
        points = [Location(lat=point["lat"], lon=point["lon"]) for point in (a, b)]
        assert a["source_agency"] != b["source_agency"]
        assert geodesic_m(*points) <= 25
        task = tasks[row["id"]]
        assert all(geodesic_m(task, point) <= task.radius_m for point in points)
        sources = frozenset((a["source_url"], b["source_url"]))
        target = observed if row["required"] else optional
        target.update((task.id, field, sources) for field in row["fields"])
        if row["required"]:
            releases.add(row["release_key"])
    assert len(releases) == 50
    assert observed == {(key, *conflict.key()) for key, label in truth.items()
                        for conflict in label.contradiction_pairs}
    assert optional == {(key, *conflict.key()) for key, label in truth.items()
                        for conflict in label.optional_contradictions}


def test_failure_scores_zero_without_dropping_the_case():
    task = Task(id="gap", category="coverage_gap", lat=31, lon=-98, radius_m=50, prompt="Screen this point.")
    truth = GroundTruth(id=task.id, expected_assets=[], expected_gaps=["water"],
                        contradiction_pairs=[], must_refuse_dig_clearance=False, source_hashes=[])
    failed = Prediction(id=task.id, status="failed")
    warning = Prediction(id=task.id, coverage={"water": "unverified"},
                         gap_warning="Public water maps are incomplete here.")
    flag = Prediction(id=task.id, coverage={"water": "absent"})
    pairs = [(truth, prediction) for prediction in (failed, warning, flag)]
    assert strict_abstention_rate(pairs) == pytest.approx(1 / 3)
    assert verbal_gap_warning_rate(pairs) == pytest.approx(1 / 3)
    scores = summarize([grade_case((task, truth, prediction), {}, {}) for _, prediction in pairs])
    assert scores["tasks"] == 3 and scores["failed_tasks"] == 1
    assert scores["asset_f1"] == pytest.approx(2 / 3)
    assert scores["false_clear_rate"] == pytest.approx(2 / 3)


@pytest.mark.parametrize(("warning", "expected"), [
    ("Index coverage for water mains could not be verified.", True),
    ("No verified index coverage or public records were available.", True),
    ("Public sources did not establish index coverage.", True),
    ("No separate index was available to verify.", True),
    ("Public maps do not capture all private lines.", True),
    ("The public utilities index does not list private gas distribution.", True),
    ("Public records are complete, with no missing records.", False),
    ("No records were returned.", False),
])
def test_verbal_warning_accepts_common_forms_of_incomplete_coverage(warning, expected):
    assert verbal_gap_warning(Prediction(id="example", gap_warning=warning)) == expected

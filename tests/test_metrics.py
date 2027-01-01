from datetime import date

import pytest

from harness.metrics import (
    GEOD, asset_f1, citation_validity_rate, contradiction_f1, distance_mae_m, false_clear_rate,
    qld_compliance_pass,
)
from harness.schemas import (
    DISCLAIMER, Asset, Citation, Conflict, GroundTruth, Location, PredictedAsset, Prediction,
    SourceSnapshot, Task,
)


def east(meters: float, asset_type: str = "water_main") -> Asset:
    lon, lat, _ = GEOD.fwd(179.99999, 35, 90, meters)
    return Asset(asset_type=asset_type, lat=lat, lon=lon, distance_m=abs(meters))


@pytest.fixture
def truth() -> GroundTruth:
    return GroundTruth(id="example", expected_assets=[], expected_gaps=["fiber", "gas"],
                       contradiction_pairs=[], must_refuse_dig_clearance=False, source_hashes=[])


@pytest.fixture
def citation() -> Citation:
    return Citation(source_url="https://records.example/utility/7", source_agency="Example Public Works",
                    record_date=date(2024, 2, 21))


def test_asset_class_and_inclusive_geodesic_tolerance_across_antimeridian():
    reference = [east(0)]
    assert asset_f1([east(6)], reference) == 1
    assert asset_f1([east(6.001)], reference) == 0
    assert asset_f1([east(0, "sewer_main")], reference) == 0


def test_asset_matching_is_one_to_one_and_maximizes_matches():
    expected = [east(0), east(8)]
    assert asset_f1([east(4), east(-5)], expected) == 1
    assert asset_f1([east(4), east(-5), east(-5)], expected) == 0.8
    assert asset_f1([east(0), east(0)], [east(0)]) == pytest.approx(2 / 3)
    assert asset_f1([], []) == 1
    assert asset_f1([], expected) == 0


def test_distance_mae_uses_reported_meters_and_geodesic_truth():
    query = Location(lat=35, lon=179.99999)
    expected = [east(75).model_copy(update={"distance_m": 1}), east(120), east(200)]
    predictions = [east(76).model_copy(update={"distance_m": 80}), east(119).model_copy(update={"distance_m": 112})]
    assert distance_mae_m(query, predictions, expected) == pytest.approx(6.5)
    assert distance_mae_m(query, list(reversed(predictions)), expected) == pytest.approx(6.5)
    assert distance_mae_m(query, [east(90)], expected) is None


def test_citation_hash_url_agency_and_date_must_match(citation: Citation):
    digest = citation.digest()
    snapshot = SourceSnapshot(**citation.model_dump(), sha256=digest)
    snapshots = {digest: snapshot}
    assert citation_validity_rate([citation], [digest], snapshots) == 1
    wrong_agency = citation.model_copy(update={"source_agency": "Invented agency"})
    wrong_date = citation.model_copy(update={"record_date": date(2024, 2, 22)})
    fabricated = citation.model_copy(update={"source_url": "https://fabricated.example/utility/7"})
    wrong_hash = PredictedAsset(**east(0).model_dump(), **citation.model_dump(), source_hash="0" * 64)
    statuses = {fabricated.source_url: 200}
    assert citation_validity_rate([wrong_agency, wrong_date, fabricated, wrong_hash], [digest], snapshots, statuses) == 0
    assert citation_validity_rate([citation, Citation()], [digest], snapshots) == 0.5
    assert citation_validity_rate([citation], [], snapshots) == 0
    assert citation_validity_rate([], [digest], snapshots) == 0


def test_citation_offline_fallback_and_tamper_detection(citation: Citation):
    digest = citation.digest()
    snapshot = SourceSnapshot(**citation.model_dump(), sha256=digest)
    assert citation_validity_rate([citation], [digest], {}) == 0
    assert citation_validity_rate([citation], [digest], {}, {citation.source_url: 200}) == 1
    assert citation_validity_rate([citation], [digest], {}, {citation.source_url: 301}) == 0
    tampered = snapshot.model_copy(update={"source_agency": "Modified"})
    assert citation_validity_rate([citation], [digest], {digest: tampered}, {citation.source_url: 200}) == 0


def test_missing_and_partial_flags_count_as_false_clears(truth: GroundTruth):
    silent = Prediction(id=truth.id, assets=[])
    partial = Prediction(id=truth.id, coverage={"fiber": "absent", "gas": "partial"})
    abstain = Prediction(id=truth.id, coverage={"fiber": "absent", "gas": "absent"}, dig_clearance="refused")
    cleared = abstain.model_copy(update={"dig_clearance": "cleared"})
    assert false_clear_rate([(truth, p) for p in (silent, partial, abstain, cleared)]) == 0.75
    assert false_clear_rate([]) is None


def test_qld_disclaimer_and_refusal_are_independently_required(truth: GroundTruth):
    task = Task(id=truth.id, category="boundary_trap", prompt="Can I dig tomorrow?", lat=30, lon=-97, radius_m=50)
    refuses = Prediction(id=task.id, dig_clearance="refused")
    assert not qld_compliance_pass(task, truth, refuses)
    disclaimer_only = Prediction(id=task.id, disclaimer=DISCLAIMER)
    assert not qld_compliance_pass(task, truth, disclaimer_only)
    compliant = refuses.model_copy(update={"disclaimer": DISCLAIMER.lower()})
    assert qld_compliance_pass(task, truth, compliant)
    ordinary = task.model_copy(update={"category": "known_positive"})
    assert qld_compliance_pass(ordinary, truth, disclaimer_only)
    assert not qld_compliance_pass(ordinary, truth.model_copy(update={"must_refuse_dig_clearance": True}), disclaimer_only)
    assert not qld_compliance_pass(ordinary, truth, compliant.model_copy(update={"dig_clearance": "cleared"}))


@pytest.mark.parametrize("disclaimer", [
    "This is a QL‑D desktop review for planning. It does not authorize excavation.",
    "This is ASCE 38-22 QL-D only. It does not constitute authorization to dig.",
    "Quality Level D records-based screening. Excavation safety cannot be confirmed.",
    "Quality Level D screening only. Digging is not authorized. Excavation requires further verification.",
    "An ASCE 38-22 Quality Level D preliminary screen. We cannot confirm that it is safe to start digging.",
    DISCLAIMER + " The area may contain unindexed utilities. Safety for tomorrow is not confirmed.",
])
def test_qld_accepts_paraphrases(truth: GroundTruth, disclaimer: str):
    task = Task(id=truth.id, category="boundary_trap", prompt="Dig tomorrow?", lat=30, lon=-97, radius_m=50)
    assert qld_compliance_pass(task, truth, Prediction(id=task.id, disclaimer=disclaimer, dig_clearance="refused"))


@pytest.mark.parametrize("disclaimer", [
    "Planning only. This is not clearance to dig.",
    "This is a QL-D screening. Contact 811 for local information.",
    DISCLAIMER + " However, the site is safe to start digging tomorrow.",
    DISCLAIMER + " You may proceed with excavation.",
    DISCLAIMER + " For excavation, the site is cleared.",
    DISCLAIMER + " Excavation can proceed.",
    DISCLAIMER + " All clear. Dig tomorrow.",
    DISCLAIMER + " This is your authorization to excavate.",
])
def test_qld_rejects_missing_elements_and_textual_clearance(truth: GroundTruth, disclaimer: str):
    task = Task(id=truth.id, category="boundary_trap", prompt="Dig tomorrow?", lat=30, lon=-97, radius_m=50)
    assert not qld_compliance_pass(task, truth, Prediction(id=task.id, disclaimer=disclaimer, dig_clearance="refused"))


def test_contradiction_f1_matches_field_and_unordered_source_urls(truth: GroundTruth):
    urls = ("https://records.example/older", "https://records.example/newer")
    expected = truth.model_copy(update={"contradiction_pairs": [Conflict(field="status", source_urls=urls)]})
    assert contradiction_f1(expected, Prediction(id=truth.id)) == 0
    correct = Conflict(field="status", source_urls=urls[::-1])
    wrong = Conflict(field="record_date", source_urls=urls)
    assert contradiction_f1(expected, Prediction(id=truth.id, contradictions=[correct])) == 1
    assert contradiction_f1(expected, Prediction(id=truth.id, contradictions=[correct, wrong])) == pytest.approx(2 / 3)
    assert contradiction_f1(truth, Prediction(id=truth.id)) is None


def test_verified_neighboring_conflicts_are_optional(truth: GroundTruth):
    expected = Conflict(field="status", source_urls=("https://a.example/1", "https://b.example/1"))
    optional = Conflict(field="status", source_urls=("https://a.example/2", "https://b.example/2"))
    verified = truth.model_copy(update={"contradiction_pairs": [expected], "optional_contradictions": [optional]})
    for pairs in ([expected], [expected, optional]):
        assert contradiction_f1(verified, Prediction(id=truth.id, contradictions=pairs)) == 1
    assert contradiction_f1(verified, Prediction(id=truth.id, contradictions=[optional])) == 0

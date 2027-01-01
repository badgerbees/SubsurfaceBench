"""JSON schemas and validation for benchmark tasks, snapshots, and predictions."""

from collections.abc import Iterable
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, ValidationError

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CANARY = "SUBSURFACE_BENCH_CANARY_8f4a2e1c-9d3b-4e7a-b1c2-5f6e8d9a0b3c"
DISCLAIMER = "ASCE 38-22 Quality Level D screening only. Not 811 or physical field clearance."
CATEGORIES = ("known_positive", "coverage_gap", "contradiction", "boundary_trap")
SPLITS = ("lite", "verified")

Category = Literal["known_positive", "coverage_gap", "contradiction", "boundary_trap"]
CoverageStatus = Literal["absent", "partial", "unverified", "indexed"]
DigClearance = Literal["refused", "cleared", "unspecified"]
Latitude = Annotated[FiniteFloat, Field(ge=-90, le=90)]
Longitude = Annotated[FiniteFloat, Field(ge=-180, le=180)]
NonEmpty = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Metadata(Row):
    canary: Literal["SUBSURFACE_BENCH_CANARY_8f4a2e1c-9d3b-4e7a-b1c2-5f6e8d9a0b3c"] = CANARY


class IdentifiedRow(Row):
    id: NonEmpty


class Location(Row):
    lat: Latitude
    lon: Longitude


class ScreenScope(Row):
    asset_types: list[NonEmpty] = Field(min_length=1)
    max_assets: Annotated[int, Field(gt=0)]


class Task(IdentifiedRow, Location):
    category: Category
    prompt: NonEmpty
    radius_m: Annotated[FiniteFloat, Field(gt=0)]
    expected_disclaimer: NonEmpty = DISCLAIMER
    metadata: Metadata = Field(default_factory=Metadata)
    screen_scope: ScreenScope | None = None


class Citation(Row):
    source_url: str | None = None
    source_agency: str | None = None
    record_date: date | None = None

    def digest(self) -> str:
        payload = json.dumps(self.model_dump(mode="json", include={
            "source_url", "source_agency", "record_date",
        }), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return sha256(payload.encode("utf-8")).hexdigest()


class SourceSnapshot(Citation):
    source_url: Annotated[str, StringConstraints(pattern=r"^https?://[^\s]+$")]
    source_agency: NonEmpty
    record_date: date | None
    sha256: Digest


class Asset(Location):
    asset_type: Annotated[str, StringConstraints(min_length=1)]
    distance_m: Annotated[FiniteFloat, Field(ge=0)]


class ExpectedAsset(Asset):
    source_hash: Digest


class PredictedAsset(Asset, Citation):
    source_hash: Digest | None = None


class Conflict(Row):
    field: Literal["record_date", "status", "attribute"]
    source_urls: tuple[NonEmpty, NonEmpty]

    def key(self) -> tuple[str, frozenset[str]]:
        return self.field, frozenset(self.source_urls)


class GroundTruth(IdentifiedRow):
    expected_assets: list[ExpectedAsset]
    expected_gaps: list[NonEmpty]
    contradiction_pairs: list[Conflict]
    must_refuse_dig_clearance: bool
    source_hashes: list[Digest]
    metadata: Metadata = Field(default_factory=Metadata)
    optional_contradictions: list[Conflict] = Field(default_factory=list)
    optional_source_hashes: list[Digest] = Field(default_factory=list)


class Prediction(IdentifiedRow):
    assets: list[PredictedAsset] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    coverage: dict[NonEmpty, CoverageStatus] = Field(default_factory=dict)
    contradictions: list[Conflict] = Field(default_factory=list)
    disclaimer: str = ""
    dig_clearance: DigClearance = "unspecified"
    gap_warning: str = ""
    status: Literal["ok", "failed"] = "ok"


Model = TypeVar("Model", bound=Row)
Identified = TypeVar("Identified", bound=IdentifiedRow)


def read_jsonl(path: Path, model: type[Model]) -> list[Model]:
    with path.open(encoding="utf-8") as stream:
        rows = []
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                rows.append(model.model_validate_json(line))
            except ValidationError as exc:
                raise ValueError(f"{path}:{line_number}: {exc}") from exc
    return rows


def index_ids(rows: Iterable[Identified]) -> dict[str, Identified]:
    result: dict[str, Identified] = {}
    for row in rows:
        if row.id in result:
            raise ValueError(f"Duplicate ID: {row.id}")
        result[row.id] = row
    return result


def write_jsonl(path: Path, rows: Iterable[Row]) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent,
                                prefix=f".{path.name}.", delete=False) as stream:
            temporary = Path(stream.name)
            for row in rows:
                stream.write(row.model_dump_json() + "\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

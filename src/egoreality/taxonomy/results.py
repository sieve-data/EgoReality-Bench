"""Run inputs and per-clip results: run metadata outside the annotation."""

from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from egoreality.taxonomy.models import SPEC_SOURCE
from egoreality.taxonomy.records import (
    Availability,
    Interval,
    StrictModel,
)


class Source(StrictModel):
    # Canonical clip interval ID used for pairing inputs and outputs.
    clip_id: str = Field(pattern=r"^[a-zA-Z0-9_.:-]+$")
    uri: str = Field(min_length=1)
    size_bytes: int | None = Field(default=None, gt=0)
    etag: str | None = None
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    assigned_interval: Interval | None = None
    asset_id: str | None = None
    reference_metadata: dict[str, JsonValue] = Field(default_factory=dict)


class Manifest(StrictModel):
    clips: list[Source] = Field(min_length=1)
    expected_count: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def unique(self) -> Self:
        ids = [c.clip_id for c in self.clips]
        spans = [
            (
                c.uri,
                c.assigned_interval.start_s if c.assigned_interval else None,
                c.assigned_interval.end_s if c.assigned_interval else None,
            )
            for c in self.clips
        ]
        if len(ids) != len(set(ids)) or len(spans) != len(set(spans)):
            raise ValueError("duplicate clip ID or source URI")
        if self.expected_count is not None and len(ids) != self.expected_count:
            raise ValueError("manifest count differs from its declared count")
        return self


class FieldOutput(StrictModel):
    """One field's records plus the completion metadata the spec keeps outside
    the annotation."""

    field: str
    availability: Availability
    reason: str
    records: list[dict[str, JsonValue]]
    revision: str
    consumed_revisions: dict[str, str]
    evidence_id: str
    prompt_hash: str
    execution_status: Literal["complete", "failed", "skipped", "budget_limited"]
    error: str | None = None


def sum_known(values: list[int | None]) -> int | None:
    """A total that is unknown when any part is, as the shared VLM usage does."""
    return None if any(v is None for v in values) else sum(v or 0 for v in values)


class Usage(StrictModel):
    calls: int = 0
    input_tokens: int = 0
    # None when a provider did not report its cached tokens; a total is None
    # when any of its calls is (see sum_known).
    cached_tokens: int | None = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float | None = None
    elapsed_s: float = 0


class ClipResult(StrictModel):
    experiment_id: str = Field(default="baseline", pattern=r"^[a-zA-Z0-9_-]+$")
    spec_source: str = SPEC_SOURCE
    source: Source
    run_id: str
    config_hash: str
    status: Literal["complete", "partial", "failed"]
    duration_s: float | None
    fields: dict[str, FieldOutput]
    # What kept the clip from complete: rejected fields, cross-field
    # violations, the clip deadline. A complete clip has none.
    issues: list[str] = Field(default_factory=list)
    # What was accepted but is worth a look: mechanical fixes, fallback
    # answers, tooling fills and review notes. Never changes the status.
    notes: list[str] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)
    reviewed: Literal[False] = False

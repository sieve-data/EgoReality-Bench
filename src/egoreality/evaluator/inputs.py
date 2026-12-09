"""Reading reference and prediction annotations, and the validation gate.

The doc's first shared rule: both annotation files must pass the schema, enum,
reference and consistency rules before any metric runs. An annotation that
fails is non-evaluable: it gets no partial scores, and its clip stays in the
cohort with zero score availability.

The gate uses the taxonomy record models (``m.Annotation``) and cross-record
checks (``validate_annotation``). It does not normalize or repair annotations
before scoring.

- Reference annotations may carry genuine task metadata (supplied_task evidence).
- Record ``id`` is tooling bookkeeping (``<field>:<key>``). It is derived when
  absent; a present id that disagrees with its key is a validation failure.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field

from pydantic import ValidationError
from egoreality.taxonomy import models as m
from egoreality.taxonomy.fields import ANNOTATION_FIELDS, CAPTION_FIELD
from egoreality.taxonomy.records import Interval
from egoreality.taxonomy.results import ClipResult
from egoreality.taxonomy.validation import validate_annotation


FIELD_NAMES = (*ANNOTATION_FIELDS, CAPTION_FIELD)


class InvalidInput(ValueError):
    """A file that cannot be read as an annotation at all."""


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise InvalidInput(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> object:
    raise InvalidInput(f"nonfinite JSON number: {value}")


def strict_json(text: str) -> object:
    """Parse JSON, rejecting duplicate keys and NaN/Infinity."""
    try:
        return json.loads(
            text, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant
        )
    except json.JSONDecodeError as error:
        raise InvalidInput(f"invalid JSON: {error.msg}") from error


# The experiment id of a human annotation pass wrapped as a generator result
# (human_agreement.as_prediction).
HUMAN_PASS_EXPERIMENT = "human-agreement"


@dataclass(frozen=True)
class Side:
    """One annotation of a clip, as read, before validation."""

    raw: Mapping[str, object]
    source: str
    clip: Interval | None = None
    supplied_task_metadata: bool = False
    # The source video's URI, when known (a generator result names it); it
    # identifies the clip's dataset row.
    media_uri: str | None = None
    # The clip's asset, when known; with ``clip`` it pairs a reference with its
    # prediction.
    asset_id: str | None = None


def _export_clip(body: dict[str, object], source: str) -> Side:
    """One clip of a ground-truth export:
    ``{"taxonomy", "source", "clips": [{"clip_id", "metadata", "annotations"}]}``,
    where ``metadata`` holds ``asset_id`` and ``source_interval``."""
    clips = body["clips"]
    if not isinstance(clips, list) or len(clips) != 1:  # pyright: ignore[reportUnknownArgumentType]
        raise InvalidInput("an export reference file holds exactly one clip")
    clip = clips[0]  # pyright: ignore[reportUnknownVariableType]
    if not isinstance(clip, dict):
        raise InvalidInput("an export clip is a JSON object")
    annotation = clip.get("annotations")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    metadata = clip.get("metadata")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if not isinstance(annotation, dict) or not isinstance(metadata, dict):
        raise InvalidInput("an export clip needs annotations and metadata")
    span = metadata.get("source_interval")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if not isinstance(span, dict):
        raise InvalidInput("export metadata needs a source_interval")
    asset = metadata.get("asset_id")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    try:
        interval = Interval.model_validate(span)
    except ValidationError as error:
        raise InvalidInput("export source_interval is {start_s, end_s}") from error
    raw: dict[str, object] = dict(annotation)  # pyright: ignore[reportUnknownArgumentType]
    return Side(
        raw,
        source,
        interval,
        supplied_task_metadata=False,
        asset_id=asset if isinstance(asset, str) else None,
    )


def reference_side(document: object, source: str) -> Side:
    """A reference file: a bare annotation, ``{"annotation", "clip_interval_s",
    "supplied_task_metadata"}``, or a one-clip ground-truth export."""
    if not isinstance(document, dict):
        raise InvalidInput("a reference file is a JSON object")
    body: dict[str, object] = dict(document)  # pyright: ignore[reportUnknownArgumentType]
    if "clips" in body and "taxonomy" in body:
        return _export_clip(body, source)
    clip: Interval | None = None
    supplied = False
    if "annotation" in body:
        span = body.get("clip_interval_s")
        if span is not None:
            clip = _interval(span)
        supplied = body.get("supplied_task_metadata") is True
        annotation = body["annotation"]
        if not isinstance(annotation, dict):
            raise InvalidInput("annotation must be a JSON object")
        body = dict(annotation)  # pyright: ignore[reportUnknownArgumentType]
    return Side(body, source, clip, supplied)


def prediction_side(document: object, source: str) -> Side:
    """A generator ``result.json``: each field's records form the annotation."""
    # Source-run bookkeeping is outside the annotation contract.
    if isinstance(document, dict):
        document = {
            k: v
            for k, v in document.items()
            if k not in {"schema_version", "guide_version"}
        }
    try:
        result = ClipResult.model_validate(document)
    except ValidationError as error:
        raise InvalidInput("not a generator clip result") from error
    raw: dict[str, object] = {
        name: list(output.records) for name, output in result.fields.items()
    }
    clip = result.source.assigned_interval
    if clip is None and result.duration_s is not None and result.duration_s > 0:
        clip = Interval(start_s=0, end_s=result.duration_s)
    return Side(
        raw,
        source,
        clip,
        supplied_task_metadata=False,
        media_uri=result.source.uri,
        asset_id=result.source.asset_id,
    )


def _interval(value: object) -> Interval:
    if (
        isinstance(value, list)
        and len(value) == 2  # pyright: ignore[reportUnknownArgumentType]
        and all(isinstance(v, int | float) for v in value)  # pyright: ignore[reportUnknownVariableType]
    ):
        start, end = value  # pyright: ignore[reportUnknownVariableType]
        return Interval(start_s=float(start), end_s=float(end))  # pyright: ignore[reportUnknownArgumentType]
    raise InvalidInput("clip_interval_s is [start_s, end_s]")


@dataclass
class GateResult:
    """The validated annotation, or the issues that make it non-evaluable."""

    annotation: m.Annotation | None
    issues: list[str] = field(default_factory=list[str])

    @property
    def valid(self) -> bool:
        return self.annotation is not None and not self.issues


def _with_ids(raw: Mapping[str, object], issues: list[str]) -> dict[str, object]:
    """Copy the annotation, deriving each record's ``<field>:<key>`` id."""
    result: dict[str, object] = {}
    for name, records in raw.items():
        if name not in FIELD_NAMES:
            issues.append(f"{name}: not a taxonomy field")
            continue
        if not isinstance(records, list):
            issues.append(f"{name}: a field is a list of records")
            continue
        copied: list[object] = []
        for index, record in enumerate(records):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            if name == CAPTION_FIELD or not isinstance(record, dict):
                copied.append(record)
                continue
            item: dict[str, object] = dict(record)  # pyright: ignore[reportUnknownArgumentType]
            key = item.get("key")
            if isinstance(key, str):
                expected = f"{name}:{key}"
                if item.get("id") is None:
                    item["id"] = expected
                elif item["id"] != expected:
                    issues.append(f"{name}:{key}/id: id must be {expected}")
            else:
                issues.append(f"{name}:{index}/key: missing key")
            copied.append(item)
        result[name] = copied
    return result


def validate_side(side: Side, clip: Interval) -> GateResult:
    """Run the schema models and the taxonomy's cross-record validation."""
    issues: list[str] = []
    raw = _with_ids(side.raw, issues)
    missing = [name for name in FIELD_NAMES if name not in raw]
    issues += [f"{name}: field missing" for name in missing]
    try:
        annotation = m.Annotation.model_validate(raw)
    except ValidationError as error:
        for detail in error.errors(include_url=False, include_input=False):
            path = "/".join(str(part) for part in detail["loc"])
            issues.append(f"{path}: {detail['msg']}")
        return GateResult(None, issues)
    issues += validate_annotation(
        annotation, clip=clip, task_metadata_supplied=side.supplied_task_metadata
    )
    return GateResult(annotation, issues)


def resolve_clip(*sides: Side | None) -> Interval:
    """The clip's assigned interval; every side that states one must agree."""
    stated = [s.clip for s in sides if s is not None and s.clip is not None]
    if not stated:
        raise InvalidInput("no clip interval: give clip_interval_s in the reference")
    first = stated[0]
    for other in stated[1:]:
        if (
            abs(other.start_s - first.start_s) > 1e-3
            or abs(other.end_s - first.end_s) > 1e-3
        ):
            raise InvalidInput("reference and prediction disagree on the clip interval")
    return first

"""Prepare two human annotation passes for evaluation with the benchmark CLI.

Use evaluate in both directions, then compare on the common clip set."""

import copy
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from egoreality.evaluator.inputs import HUMAN_PASS_EXPERIMENT
from egoreality.evaluator.stats import Json
from egoreality.taxonomy.fields import FIELD_NAMES
from egoreality.taxonomy.records import Availability, Interval, digest
from egoreality.taxonomy.results import ClipResult, FieldOutput, Source

PRIMARY, SECOND = "primary", "second"


@dataclass(frozen=True)
class DoubleReviewed:
    clip_id: str
    primary_uri: str
    second_uri: str
    media_uri: str
    sha256: str


def double_reviewed(manifest: Mapping[str, object]) -> list[DoubleReviewed]:
    """The release's clips with a primary and an independent pass."""
    out: list[DoubleReviewed] = []
    for item in manifest.get("clips") or []:  # pyright: ignore[reportUnknownVariableType, reportGeneralTypeIssues]
        if not isinstance(item, dict):
            continue
        passes = item.get("passes") or []  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        roles = {str(p.get("role")): str(p.get("annotation_uri")) for p in passes}  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType, reportUnknownArgumentType]
        if PRIMARY in roles and "independent" in roles:
            out.append(
                DoubleReviewed(
                    str(item["clip_id"]),  # pyright: ignore[reportUnknownArgumentType]
                    roles[PRIMARY],
                    roles["independent"],
                    str(item["gcs_media_uri"]),  # pyright: ignore[reportUnknownArgumentType]
                    str(
                        item.get("normalized_content_sha256")  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
                        or item.get("content_sha256")  # pyright: ignore[reportUnknownMemberType]
                    ),
                )
            )
    return out


def _clip(document: Mapping[str, object]) -> dict[str, object]:
    clips = document.get("clips")
    if not isinstance(clips, list) or len(clips) != 1:  # pyright: ignore[reportUnknownArgumentType]
        raise ValueError("an export reference file holds exactly one clip")
    clip = clips[0]  # pyright: ignore[reportUnknownVariableType]
    if not isinstance(clip, dict):
        raise ValueError("an export clip is a JSON object")
    return clip  # pyright: ignore[reportUnknownVariableType]


def interval_of(document: Mapping[str, object]) -> Interval:
    metadata = _clip(document)["metadata"]
    assert isinstance(metadata, dict)
    return Interval.model_validate(metadata["source_interval"])


def asset_of(document: Mapping[str, object]) -> str:
    metadata = _clip(document)["metadata"]
    assert isinstance(metadata, dict)
    return str(metadata["asset_id"])  # pyright: ignore[reportUnknownArgumentType]


def rekeyed(document: Mapping[str, object], asset_id: str) -> dict[str, object]:
    """The export with its clip filed under ``asset_id``."""
    out: dict[str, object] = copy.deepcopy(dict(document))
    metadata = _clip(out)["metadata"]
    assert isinstance(metadata, dict)
    metadata["original_asset_id"] = metadata.get("asset_id")  # pyright: ignore[reportUnknownMemberType]
    metadata["asset_id"] = asset_id
    return out


def clip_key(asset_id: str, interval: Interval) -> str:
    """The run folder a prediction is filed under (the direct runner's)."""
    return f"{asset_id}:{interval.start_s:.6f}:{interval.end_s:.6f}"


BLANK_REASON = "The source review did not establish a value."


def unanswered_blanks(value: object) -> object:
    """``value`` with every claim the converter wrote for a blank marked
    not_annotated: the annotator gave no answer, which is not a judgment that
    the value is unknown. Both represent missing answers; keep blanks distinct from genuine unknowns."""
    if isinstance(value, list):
        return [unanswered_blanks(v) for v in value]  # pyright: ignore[reportUnknownVariableType]
    if not isinstance(value, dict):
        return value
    claim = {k: unanswered_blanks(v) for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType]
    if claim.get("reason") == BLANK_REASON and claim.get("availability") in (
        Availability.UNKNOWN.value,
        Availability.NOT_ANNOTATED.value,
    ):
        claim["availability"] = Availability.NOT_ANNOTATED.value
    return claim


def as_prediction(
    document: Mapping[str, object],
    *,
    asset_id: str,
    media_uri: str,
    sha256: str,
    run_id: str,
) -> ClipResult:
    """A human pass's records as a pipeline result, on its own clip interval,
    filed under ``asset_id``. Values the review left blank are marked
    not_annotated (``unanswered_blanks``)."""
    annotations = unanswered_blanks(_clip(document)["annotations"])
    assert isinstance(annotations, dict)
    interval = interval_of(document)
    fields: dict[str, FieldOutput] = {}
    for name in FIELD_NAMES:
        records = annotations.get(name)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if not isinstance(records, list):
            raise ValueError(f"the annotation has no {name}")
        fields[name] = FieldOutput(
            field=name,
            availability=Availability.KNOWN,
            reason="",
            records=[r for r in records if isinstance(r, dict)],  # pyright: ignore[reportUnknownVariableType]
            revision=digest({"field": name, "records": records}),
            consumed_revisions={},
            evidence_id="human",
            prompt_hash="",
            execution_status="complete",
        )
    return ClipResult(
        experiment_id=HUMAN_PASS_EXPERIMENT,
        source=Source(
            clip_id=clip_key(asset_id, interval),
            uri=media_uri,
            sha256=sha256 if len(sha256) == 64 else None,
            assigned_interval=interval,
            asset_id=asset_id,
        ),
        run_id=run_id,
        config_hash="human",
        status="complete",
        duration_s=interval.end_s - interval.start_s,
        fields=fields,
        notes=[f"human pass: {run_id}"],
    )


def prepare(
    clips: Sequence[DoubleReviewed],
    read: "ReadJson",
    output_dir: Path,
) -> dict[str, Json]:
    """Write the two reference sets and the two wrapped passes (see module)."""
    written: list[Json] = []
    for clip in clips:
        primary, second = read(clip.primary_uri), read(clip.second_uri)
        asset = asset_of(primary)
        gap = abs(interval_of(primary).end_s - interval_of(second).end_s)
        if (
            gap > 1e-3
            or abs(interval_of(primary).start_s - interval_of(second).start_s) > 1e-3
        ):
            raise ValueError(
                f"{clip.clip_id}: the two passes cover different intervals"
            )
        for folder, document in (
            ("refs-primary", dict(primary)),
            ("refs-second", rekeyed(second, asset)),
        ):
            path = output_dir / folder / f"{clip.clip_id}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(document) + "\n")
        for label, document in ((PRIMARY, primary), (SECOND, second)):
            result = as_prediction(
                document,
                asset_id=asset,
                media_uri=clip.media_uri,
                sha256=clip.sha256,
                run_id=f"human-{label}",
            )
            key = clip_key(asset, interval_of(document))
            path = output_dir / f"pred-{label}" / "clips" / key / "result.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(result.model_dump_json(indent=1) + "\n")
        written.append(
            {"clip_id": clip.clip_id, "asset_id": asset, "interval_gap_s": gap}
        )
    summary: dict[str, Json] = {"clips": written}
    (output_dir / "clips.json").write_text(json.dumps(summary, indent=1) + "\n")
    return summary


class ReadJson:
    """Reads a JSON document from a local path or object storage."""

    def __call__(self, uri: str) -> Mapping[str, object]:
        from egoreality.io import read_bytes

        value = json.loads(read_bytes(uri))
        if not isinstance(value, dict):
            raise ValueError(f"{uri} is not a JSON object")
        return value  # pyright: ignore[reportUnknownVariableType]

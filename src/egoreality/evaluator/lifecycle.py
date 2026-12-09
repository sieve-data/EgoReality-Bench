import hashlib
import json
from pathlib import Path
from collections.abc import Sequence
from dataclasses import dataclass
from egoreality.evaluator.inputs import (
    Side,
    InvalidInput,
    prediction_side,
    reference_side,
    strict_json,
)


def _digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True)
class CohortClip:
    """One reference clip of the fixed cohort, with its prediction if any."""

    clip_id: str
    reference: Side | None
    prediction: Side | None
    reference_sha256: str = ""
    prediction_sha256: str = ""
    prediction_run: str = ""
    prediction_config: str = ""
    problems: tuple[str, ...] = ()


def _read_json(source: str | Path) -> tuple[object, str]:
    """A JSON document and the SHA-256 of its text, read from its source every
    time: a prediction rewritten in place (a fresh start, an exception rerun)
    must never be scored, or digested, from an older local copy."""

    from egoreality import io

    text = io.read_bytes(str(source)).decode()
    return strict_json(text), hashlib.sha256(text.encode()).hexdigest()


def _reference_files(references: str) -> dict[str, str]:
    """Each reference file (a local path or ``gs://`` URI) by clip ID, its name
    without ``.json``. Files are read when scored, never from a local copy."""
    if not references.startswith("gs://"):
        return {p.stem: str(p) for p in sorted(Path(references).glob("*.json"))}
    from google.cloud import storage

    bucket, _, prefix = references.removeprefix("gs://").rstrip("/").partition("/")
    names = sorted(
        blob.name
        for blob in storage.Client().list_blobs(bucket, prefix=f"{prefix}/")
        if blob.name.endswith(".json") and "/" not in blob.name[len(prefix) + 1 :]
    )
    return {Path(name).stem: f"gs://{bucket}/{name}" for name in names}


def _prediction_keys(predictions: str) -> list[str]:
    """The clip folder names under ``<run>/clips/``."""
    root = predictions.rstrip("/")
    if not root.startswith("gs://"):
        clips = Path(root) / "clips"
        return (
            sorted(p.name for p in clips.iterdir() if p.is_dir())
            if clips.is_dir()
            else []
        )
    from google.cloud import storage

    bucket, _, prefix = root.removeprefix("gs://").partition("/")
    listing = storage.Client().list_blobs(
        bucket, prefix=f"{prefix}/clips/", delimiter="/"
    )
    for _page in listing.pages:  # prefixes fill in as the pages are read
        pass
    # ``prefixes`` is set on the iterator by the GCS library, untyped.
    folders: set[str] = listing.prefixes  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
    return sorted(p.rstrip("/").rsplit("/", 1)[-1] for p in folders)


def paired_key(reference: Side, keys: Sequence[str]) -> str | None:
    """The run's clip folder ``<asset_id>:<start>:<end>`` for a reference that
    names its asset and interval, or None when no folder matches."""
    if reference.asset_id is None or reference.clip is None:
        return None
    matches: list[str] = []
    for key in keys:
        asset, _, span = key.partition(":")
        start, _, end = span.partition(":")
        try:
            bounds = float(start), float(end)
        except ValueError:
            continue
        if (
            asset == reference.asset_id
            and abs(bounds[0] - reference.clip.start_s) <= PAIRING_TOLERANCE_S
            and abs(bounds[1] - reference.clip.end_s) <= PAIRING_TOLERANCE_S
        ):
            matches.append(key)
    if len(matches) > 1:
        raise InvalidInput(
            "several predictions match the reference's asset and interval"
        )
    return matches[0] if matches else None


def load_cohort(
    references: str | Path, predictions: str, clip_ids: Sequence[str] | None = None
) -> list[CohortClip]:
    """Reference files fix the cohort. Predictions come from a run directory
    (local path or object-storage prefix): a reference that names its asset and
    interval pairs with the run's ``clips/<asset_id>:<start>:<end>/result.json``;
    any other reference reads ``clips/<clip_id>/result.json``."""
    from egoreality.io import is_remote

    files = _reference_files(str(references))
    ids = list(clip_ids) if clip_ids else sorted(files)
    keys: list[str] | None = None
    cohort: list[CohortClip] = []
    for clip_id in ids:
        problems: list[str] = []
        reference: Side | None = None
        prediction: Side | None = None
        ref_sha = pred_sha = run = config = ""
        try:
            if clip_id not in files:
                raise InvalidInput("no reference file for this clip")
            document, ref_sha = _read_json(files[clip_id])
            reference = reference_side(document, f"{clip_id}.json")
        except (InvalidInput, OSError) as error:
            problems.append(f"reference: {error}")
        folder: str | None = clip_id
        try:
            if reference is not None and reference.asset_id is not None:
                if keys is None:
                    keys = _prediction_keys(predictions)
                folder = paired_key(reference, keys)
            if folder is not None:
                uri = f"{predictions.rstrip('/')}/clips/{folder}/result.json"
                if is_remote(uri) or Path(uri).exists():
                    document, pred_sha = _read_json(uri)
                    prediction = prediction_side(document, uri)
                    if isinstance(document, dict):
                        run = str(document.get("run_id", ""))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
                        config = str(document.get("config_hash", ""))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        except (InvalidInput, OSError) as error:
            problems.append(f"prediction: {error}")
        cohort.append(
            CohortClip(
                clip_id,
                reference,
                prediction,
                ref_sha,
                pred_sha,
                run,
                config,
                tuple(problems),
            )
        )
    return cohort


PAIRING_TOLERANCE_S = 1e-3

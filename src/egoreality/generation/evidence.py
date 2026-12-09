"""Rebuild reference frames once, then freeze them for every model run.

The reference experiment records source identity, preparation settings and
frame timestamps in ``prepared.json``. This module uses ``prepare_interval``
and ``render`` to reconstruct those frames, verifies their identity and
selection, and stores the bytes under ``evidence/<preparation id>/``.

JPEG encoding can differ across codec builds and platforms. Reusing frozen
frames ensures that all compared models receive identical bytes.

A cohort manifest can include clips absent from the reference experiment.
Those clips use the same preparation settings and their own video probe;
the evidence manifest records that no reference preparation was available.
"""

import hashlib
import os
import time
from dataclasses import dataclass

from egoreality.providers.base import FrameSequence, TimestampedJpeg
from egoreality.media.transport import setup_concurrency
from egoreality.media.transport import VideoAsset
from egoreality.taxonomy.config import CallConfig, RunConfig
from egoreality.taxonomy.media import prepare_interval, render
from egoreality.taxonomy.records import Interval, digest
from egoreality.taxonomy.results import Manifest, Source
from egoreality.taxonomy.source import freeze
from egoreality.media.transport import StorageAuthResolver

from egoreality.generation.storage import Store

PREPROCESSOR = "shared-interval-v6"
PREPARE_DEADLINE_S = 900.0


class EvidenceMismatch(Exception):
    """Rebuilt frames do not match the reference run's preparation."""


@dataclass(frozen=True)
class VideoProbe:
    """Video dimensions, duration and timeline origin."""

    width: int
    height: int
    duration_s: float
    pts_origin_s: float


@dataclass(frozen=True)
class ReferenceClip:
    """One clip to annotate: from the reference run, or a cohort clip it lacks."""

    key: str  # <asset_id>:<start>:<end>, the clip's folder in the run
    source: Source
    # The reference run's prepared.json for the clip; None for a cohort clip
    # the reference run did not prepare, which carries its video's probe.
    prepared: dict[str, object] | None
    probe: VideoProbe | None = None

    @property
    def duration_s(self) -> float:
        if self.prepared is not None:
            return float(str(self.prepared["duration_s"]))
        assert self.probe is not None
        return self.probe.duration_s


@dataclass(frozen=True)
class ReferenceRun:
    uri: str
    config_hash: str
    run_config: RunConfig
    clips: tuple[ReferenceClip, ...]
    # The reference's render settings as it stored them, which name its
    # preparation; see load_reference_run.
    render: dict[str, object]


@dataclass(frozen=True)
class Evidence:
    preparation_id: str
    source: Source
    interval: Interval
    frames: FrameSequence
    frame_set_sha256: str
    duration_s: float


def _object(value: object, what: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{what} is not a JSON object")
    return {str(k): v for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


async def load_reference_run(run_uri: str) -> ReferenceRun:
    """A reference run prefix such as ``gs://…/experiments/<id>/runs/run-001``."""
    experiment_uri, _, run_id = run_uri.rstrip("/").rpartition("/runs/")
    if not experiment_uri or not run_id:
        raise ValueError("the reference run is <experiment>/runs/<run_id>")
    experiment = Store(experiment_uri)
    config = _object(await experiment.read_json("config.json"), "config.json")
    settings = _object(config["settings"], "config settings")
    run_config = RunConfig.model_validate(
        {**_frame_settings(settings), "run_id": run_id}
    )
    # Keep stored metadata opaque in the evidence identity. Only the typed
    # frame settings above affect preparation; no provider rules are applied.
    render = run_config.defaults.model_dump(mode="json") | _object(
        settings.get("defaults") or {}, "defaults"
    )
    manifest = Manifest.model_validate(await experiment.read_json("manifest.json"))
    clips: list[ReferenceClip] = []
    for source in manifest.clips:
        prepared = await experiment.read_json(
            f"runs/{run_id}/clips/{source.clip_id}/prepared.json"
        )
        clips.append(
            ReferenceClip(source.clip_id, source, _object(prepared, "prepared.json"))
        )
    return ReferenceRun(
        run_uri, str(config["config_hash"]), run_config, tuple(clips), render
    )


def _frame_settings(settings: dict[str, object]) -> dict[str, object]:
    """Extract frame settings from saved metadata without changing its source."""

    def frame(value: object) -> dict[str, object]:
        return {
            k: v
            for k, v in _object(value, "frame settings").items()
            if k in CallConfig.model_fields
        }

    result = {k: settings[k] for k in ("run_id", "layout") if k in settings}
    result["defaults"] = frame(settings.get("defaults") or {})
    result["overrides"] = {
        name: frame(value)
        for name, value in _object(settings.get("overrides") or {}, "overrides").items()
    }
    if settings.get("repair") is not None:
        repair = _object(settings["repair"], "repair frame settings")
        result["repair"] = {"call": frame(repair["call"])}
    return result


def preparation_id(run: ReferenceRun, clip: ReferenceClip) -> str:
    return digest(
        {
            "source": clip.source.model_dump(mode="json"),
            "preprocessor": PREPROCESSOR,
            "reference_config_hash": run.config_hash,
            "render": run.render,
        }
    )


def _frame_set_sha256(frames: FrameSequence) -> str:
    total = hashlib.sha256()
    for frame in frames.frames:
        total.update(f"{frame.timestamp_s:.6f}".encode())
        total.update(hashlib.sha256(frame.jpeg_bytes).digest())
    return total.hexdigest()


async def _rebuild(run: ReferenceRun, clip: ReferenceClip) -> FrameSequence:
    prepared = clip.prepared
    if prepared is not None:
        video = VideoAsset(
            asset_uri=clip.source.uri,
            width_px=int(str(prepared["width"])),
            height_px=int(str(prepared["height"])),
            total_duration_s=float(str(prepared["duration_s"])),
            pts_origin_s=float(str(prepared["pts_origin_s"])),
        )
    else:
        assert clip.probe is not None
        video = VideoAsset(
            asset_uri=clip.source.uri,
            width_px=clip.probe.width,
            height_px=clip.probe.height,
            total_duration_s=clip.probe.duration_s,
            pts_origin_s=clip.probe.pts_origin_s,
        )
    config = run.run_config
    settings = [config.for_call(n) for n in config.call_names()]
    if config.repair is not None:
        settings.append(config.repair.call)
    os.environ.setdefault("FFMPEG_THREADS", "4")
    ffmpeg = setup_concurrency(
        kind="FFMPEG", threads_env="FFMPEG_THREADS", tune_policy="streaming"
    )
    rebuilt = await prepare_interval(
        clip.source,
        StorageAuthResolver(),
        video,
        settings,
        ffmpeg=ffmpeg,
        deadline=time.monotonic() + PREPARE_DEADLINE_S,
    )
    times = prepared.get("candidate_timestamps") if prepared is not None else None
    if prepared is not None and (
        rebuilt.identity != prepared.get("source_version_identity")
        or not (
            isinstance(times, list)
            and len(times) == len(rebuilt.frames)  # pyright: ignore[reportUnknownArgumentType]
            and all(
                abs(float(str(t)) - f.timestamp_s) < 1e-6
                for t, f in zip(times, rebuilt.frames, strict=True)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            )
        )
    ):
        raise EvidenceMismatch("rebuilt frames differ from the reference run")
    evidence = render(rebuilt, config.defaults)
    if not isinstance(evidence.media, FrameSequence):
        raise EvidenceMismatch("the reference run does not send frames")
    return evidence.media


async def clip_evidence(
    run: ReferenceRun, clip: ReferenceClip, store: Store
) -> Evidence:
    """The clip's frozen frames, rebuilt and frozen on first use."""
    prep_id = preparation_id(run, clip)
    base = f"evidence/{prep_id}"
    interval = clip.source.assigned_interval
    if interval is None:
        raise ValueError("a reference clip needs its assigned interval")
    duration = clip.duration_s
    manifest = await store.read_json(f"{base}/manifest.json")
    if manifest is not None:
        document = _object(manifest, "evidence manifest")
        frames: list[TimestampedJpeg] = []
        for entry in document["frames"]:  # pyright: ignore[reportGeneralTypeIssues, reportUnknownVariableType]
            item = _object(entry, "evidence frame")
            data = await store.read(f"{base}/{item['path']}")
            if data is None or hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise EvidenceMismatch("a frozen frame is missing or changed")
            frames.append(
                TimestampedJpeg(
                    data,
                    float(str(item["timestamp_s"])),
                    label=str(item["label"]) if item.get("label") else None,
                )
            )
        sequence = FrameSequence(frames)
        if _frame_set_sha256(sequence) != document["frame_set_sha256"]:
            raise EvidenceMismatch("the frozen frame set does not match its manifest")
        return Evidence(
            prep_id,
            clip.source,
            interval,
            sequence,
            str(document["frame_set_sha256"]),
            duration,
        )
    sequence = await _rebuild(run, clip)
    entries: list[dict[str, object]] = []
    for index, frame in enumerate(sequence.frames):
        path = f"frames/{index:04d}.jpg"
        await store.write(f"{base}/{path}", frame.jpeg_bytes, "image/jpeg")
        entries.append(
            {
                "path": path,
                "timestamp_s": frame.timestamp_s,
                "label": frame.label,
                "sha256": hashlib.sha256(frame.jpeg_bytes).hexdigest(),
            }
        )
    frame_set = _frame_set_sha256(sequence)
    # The manifest goes last: its presence means the frame set is complete.
    await store.write_json(
        f"{base}/manifest.json",
        {
            "preparation_id": prep_id,
            "preprocessor": PREPROCESSOR,
            "reference_run": run.uri,
            "reference_config_hash": run.config_hash,
            "source": clip.source.model_dump(mode="json"),
            "source_version_identity": (
                clip.prepared.get("source_version_identity") if clip.prepared else None
            ),
            # A cohort clip the reference run never prepared has nothing to match.
            "matches_reference": (
                {"source_identity": True, "timestamps": True}
                if clip.prepared is not None
                else None
            ),
            "video_probe": (
                {
                    "width": clip.probe.width,
                    "height": clip.probe.height,
                    "duration_s": clip.probe.duration_s,
                    "pts_origin_s": clip.probe.pts_origin_s,
                }
                if clip.probe is not None
                else None
            ),
            "render": run.render,
            "frame_set_sha256": frame_set,
            "frames": entries,
        },
    )
    return Evidence(prep_id, clip.source, interval, sequence, frame_set, duration)


# A ground-truth interval's end may be rounded to the millisecond; the video's
# own duration is used when within this much of it (the source clip end).
END_MATCH_S = 0.005
# The evaluator pairs a reference with a prediction folder within 1 ms.
PAIRING_TOLERANCE_S = 1e-3


async def probe_video(uri: str) -> VideoProbe:
    """Width, height, duration and timeline origin, from the video stream."""
    from egoreality.media.transport import probe

    width, height, duration, origin = await probe(uri)
    return VideoProbe(width, height, duration, origin)


def clip_key(asset_id: str, interval: Interval) -> str:
    return f"{asset_id}:{interval.start_s:.6f}:{interval.end_s:.6f}"


async def load_cohort(run_uri: str, cohort_manifest_uri: str) -> ReferenceRun:
    """The clips a ground-truth set's manifest names, prepared with the reference
    run's settings. A clip the reference run prepared (same asset and interval)
    keeps its reference preparation; any other is probed and prepared afresh.
    Each clip's key is its reference annotation's asset and interval, which is
    how the evaluator pairs references with predictions."""
    reference = await load_reference_run(run_uri)
    resolver = StorageAuthResolver()
    root, _, name = cohort_manifest_uri.rpartition("/")
    cohort = Store(root)
    manifest = _object(await cohort.read_json(name), "cohort manifest")
    clips: list[ReferenceClip] = []
    for entry in manifest["clips"]:  # pyright: ignore[reportGeneralTypeIssues, reportUnknownVariableType]
        item = _object(entry, "cohort clip")
        annotation_root, _, annotation_name = str(item["annotation_uri"]).rpartition(
            "/"
        )
        document = _object(
            await Store(annotation_root).read_json(annotation_name),
            "reference annotation",
        )
        clips_list = document["clips"]
        first = clips_list[0] if isinstance(clips_list, list) and clips_list else None  # pyright: ignore[reportUnknownVariableType]
        metadata = _object(_object(first, "reference clip")["metadata"], "metadata")
        asset_id = str(metadata["asset_id"])
        stated = _object(metadata["source_interval"], "source_interval")
        start, end = float(str(stated["start_s"])), float(str(stated["end_s"]))
        known = next(
            (
                c
                for c in reference.clips
                if c.source.asset_id == asset_id
                and c.source.assigned_interval is not None
                and abs(c.source.assigned_interval.start_s - start)
                <= PAIRING_TOLERANCE_S
                and abs(c.source.assigned_interval.end_s - end) <= PAIRING_TOLERANCE_S
            ),
            None,
        )
        if known is not None:
            clips.append(known)
            continue
        uri = str(item["gcs_media_uri"])
        probe = await probe_video(uri)
        if abs(probe.duration_s - end) <= END_MATCH_S:
            end = probe.duration_s
        interval = Interval(start_s=start, end_s=end)
        key = clip_key(asset_id, interval)
        source = Source(
            clip_id=key,
            uri=uri,
            # GT32's manifest names the media hash content_sha256; the final
            # 100-clip release names it normalized_content_sha256.
            sha256=str(item.get("content_sha256") or item["normalized_content_sha256"]),
            assigned_interval=interval,
            asset_id=asset_id,
            reference_metadata={
                "cohort_manifest": cohort_manifest_uri,
                "reference_clip_id": str(item["clip_id"]),
            },
        )
        # Pin the object's size and etag before model calls so preparation
        # reads exactly that version.
        source = await freeze(source, resolver)
        clips.append(ReferenceClip(key, source, None, probe))
    return ReferenceRun(
        reference.uri,
        reference.config_hash,
        reference.run_config,
        tuple(clips),
        reference.render,
    )

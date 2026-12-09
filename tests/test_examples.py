"""Verify the checked-in examples without network access or model calls."""

import hashlib
import json
from pathlib import Path

import av

from egoreality.evaluator.inputs import (
    reference_side,
    resolve_clip,
    strict_json,
    validate_side,
)


ROOT = Path(__file__).resolve().parents[1] / "data" / "examples"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def test_bundled_examples() -> None:
    manifest = json.loads((ROOT / "manifest.json").read_text())
    clips = manifest["clips"]
    require(len(clips) == 8, "expected eight examples")
    require(len({c["asset_id"] for c in clips}) == 8, "duplicate asset IDs")
    total_records = 0
    for clip in clips:
        name = clip["sample_id"]
        video = ROOT / clip["video_path"]
        annotation = ROOT / clip["annotation_path"]
        for path, key in [(video, "video_sha256"), (annotation, "annotation_sha256")]:
            with path.open("rb") as stream:
                actual = hashlib.file_digest(stream, "sha256").hexdigest()
            require(actual == clip[key], f"{name}: {key} mismatch")
        document = strict_json(annotation.read_text())
        side = reference_side(document, str(annotation))
        interval = resolve_clip(side)
        gate = validate_side(side, interval)
        require(gate.valid, f"{name}: {gate.issues}")
        require(side.asset_id == clip["asset_id"], f"{name}: asset ID mismatch")
        require(
            interval.model_dump() == clip["source_interval"],
            f"{name}: interval mismatch",
        )
        records = json.dumps(
            side.raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        require(
            hashlib.sha256(records.encode()).hexdigest()
            == clip["annotation_records_sha256"],
            f"{name}: annotation records differ from source",
        )
        for focus in clip["focus_intervals"]:
            require(
                interval.start_s <= focus["start_s"] < focus["end_s"] <= interval.end_s,
                f"{name}: focus interval outside video",
            )
        with av.open(str(video)) as container:
            require(
                len(container.streams.video) == 1, f"{name}: expected one video stream"
            )
            stream = container.streams.video[0]
            duration = float(stream.duration * stream.time_base)
            require(abs(duration - interval.end_s) < 0.05, f"{name}: duration mismatch")
            require(
                (stream.width, stream.height)
                == (clip["video_width"], clip["video_height"]),
                f"{name}: dimensions mismatch",
            )
            require(
                next(container.decode(stream), None) is not None,
                f"{name}: cannot decode",
            )
            container.seek(int((duration - 0.2) / stream.time_base), stream=stream)
            require(
                any(
                    float(frame.time) >= duration - 0.2
                    for frame in container.decode(stream)
                ),
                f"{name}: cannot decode end of video",
            )
        total_records += sum(len(records) for records in side.raw.values())
        print(f"OK {name}: {duration:.3f}s; valid annotation; hashes match")
    print(f"Verified {len(clips)} examples and {total_records:,} annotation records.")

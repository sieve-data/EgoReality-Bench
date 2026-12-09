"""Prepare assigned intervals with shared VLM primitives and render evidence:
timestamped frames for benchmark models."""

import asyncio
import math
import hashlib
import io
import time
from bisect import bisect_left
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from av.error import InvalidDataError
from PIL import Image, ImageDraw

from egoreality.providers.base import (
    FrameSequence,
    TimestampedJpeg,
)
from egoreality.providers import frame_timestamp_label
from egoreality.media.transport import redact_url_query_credentials
from egoreality.media.transport import ConcurrencyBundle
from egoreality.taxonomy.config import CallConfig
from egoreality.taxonomy.records import Interval, digest
from egoreality.taxonomy.results import Source
from egoreality.media.transport import VideoAsset
from egoreality.media.transport import StorageAuthResolver
from egoreality.media.primitives import frame_sequence
from egoreality.taxonomy.source import freeze


@dataclass(frozen=True)
class PreparedClip:
    sha256: str | None
    duration_s: float
    pts_origin_s: float
    frames: tuple[TimestampedJpeg, ...]
    motion_times: tuple[float, ...]
    decoded_frames: int
    width: int
    height: int
    assigned_interval: Interval | None = None
    source_identity: str | None = None
    sample_fps: float | None = None
    # What preparation recovered from, for the clip's notes.
    notes: tuple[str, ...] = ()

    @property
    def identity(self) -> str:
        if self.source_identity is not None:
            return self.source_identity
        if self.sha256 is None:
            raise ValueError("prepared media needs a version identity")
        return self.sha256


@dataclass(frozen=True)
class EvidenceInput:
    media: FrameSequence
    identity: str
    timestamps: tuple[float, ...]
    target: Interval
    context: Interval
    representation: str


async def prepare_interval(
    source: Source,
    resolver: StorageAuthResolver,
    video: VideoAsset,
    settings: list[CallConfig],
    *,
    ffmpeg: ConcurrencyBundle,
    deadline: float,
) -> PreparedClip:
    """Seek to one assigned interval; never fetch or decode the whole recording.

    Source identity is a pinned object version, not a claimed full-file SHA256.
    Frame timestamps use the normalized source clock.
    """
    bounds = source.assigned_interval
    if bounds is None or bounds.end_s > video.total_duration_s + 1e-6:
        raise ValueError("assigned interval exceeds source video duration")
    if not source.etag or not source.size_bytes:
        raise ValueError("interval preparation requires a pinned source version")
    duration = bounds.end_s - bounds.start_s
    if not settings:
        raise ValueError("interval preparation needs at least one call setting")
    frame_settings = settings
    # Checked before any download, so a configuration that cannot fit its
    # frame cap fails every clip the same way instead of on high motion only.
    for setting in frame_settings:
        if setting.frame_cap(duration) > setting.max_frames:
            raise ValueError(
                "requested evidence exceeds frame cap; change configuration"
            )
    identity = digest(
        {
            "source_version": source.model_dump(mode="json"),
            "preprocessor": "shared-interval-v6",
            "video_cut_max_bytes": None,  # Part of saved frame preparation identities.
        }
    )
    motion_times: list[float] = []
    notes: list[str] = []
    frames: tuple[TimestampedJpeg, ...] = ()
    fps: float | None = None
    async with asyncio.timeout_at(deadline):
        if frame_settings:
            frames, motion_times, fps = await _sample_frames(
                source, bounds, frame_settings, ffmpeg, deadline, notes
            )
        await freeze(source, resolver)
    return PreparedClip(
        sha256=source.sha256,
        duration_s=video.total_duration_s,
        pts_origin_s=video.pts_origin_s,
        frames=frames,
        motion_times=tuple(motion_times),
        decoded_frames=len(frames),
        width=video.width_px,
        height=video.height_px,
        assigned_interval=bounds,
        source_identity=identity,
        sample_fps=fps,
        notes=tuple(notes),
    )


# Below this much time left, a second decode cannot finish; the error stands.
_REOPEN_MIN_S = 5.0


async def reopen_once[T](
    decode: Callable[[], Awaitable[T]], what: str, deadline: float, notes: list[str]
) -> T:
    """Run a decode that streams the source, opening it once more on invalid data.

    A long streamed read can lose its connection. ffmpeg reconnects with the
    headers signed when the source was opened, which the store may reject by
    then, and the demuxer reports the cut-off packet as invalid data. A fresh
    open signs again. A source that is really corrupt fails the second time
    too, and that error stands.
    """
    try:
        return await decode()
    except InvalidDataError as exc:
        if deadline - time.monotonic() < _REOPEN_MIN_S:
            raise
        # ffmpeg's log tells a broken read (tls, connection reset) from a
        # corrupt packet; keep it so a recurrence shows which this was.
        detail = " ".join(str(p) for p in (exc.strerror, exc.log) if p)
        notes.append(
            f"media: reopened the source after invalid data while {what}"
            f" ({redact_url_query_credentials(detail)[:300]})"
        )
        return await decode()


async def _sample_frames(
    source: Source,
    bounds: Interval,
    settings: list[CallConfig],
    ffmpeg: ConcurrencyBundle,
    deadline: float,
    notes: list[str],
) -> tuple[tuple[TimestampedJpeg, ...], list[float], float]:
    """Decode candidate frames once at the highest rate any call samples."""
    motion_times: list[float] = []
    fps = max(
        max(s.fps, s.refinement_fps) if s.sampling == "adaptive" else s.fps
        for s in settings
    )
    async with ffmpeg.limiter.limit(1):
        sequence, _ = await reopen_once(
            lambda: frame_sequence(
                source.uri,
                bounds.start_s,
                bounds.end_s,
                fps=fps,
                max_frames=20000,
                preserve_fps=True,
                max_dimension=max(s.max_dimension for s in settings),
                jpeg_quality=3,
                threads=ffmpeg.threads,
                timeout=max(1, math.ceil(deadline - time.monotonic())),
            ),
            "sampling frames",
            deadline,
            notes,
        )
    frames = tuple(
        f for f in sequence.frames if bounds.start_s <= f.timestamp_s < bounds.end_s
    )
    if not frames:
        raise ValueError("no frames in assigned interval")
    previous = None
    for frame in frames:
        with Image.open(io.BytesIO(frame.jpeg_bytes)) as image:
            values = list(image.convert("L").resize((32, 32)).tobytes())
        if (
            previous is not None
            and sum(abs(a - b) for a, b in zip(values, previous, strict=True))
            / len(values)
            >= 8
        ):
            motion_times.append(frame.timestamp_s)
        previous = values
    return frames, motion_times, fps


def render(clip: PreparedClip, config: CallConfig) -> EvidenceInput:
    """Render only the assigned interval, without creating a cut video file."""
    bounds = clip.assigned_interval or Interval(start_s=0, end_s=clip.duration_s)
    if bounds.end_s > clip.duration_s + 1e-6:
        raise ValueError("assigned interval exceeds decoded video duration")
    selected: list[TimestampedJpeg] = []
    next_time = bounds.start_s
    for frame in clip.frames:
        if not bounds.start_s <= frame.timestamp_s < bounds.end_s:
            continue
        adaptive = config.sampling == "adaptive" and any(
            abs(frame.timestamp_s - t) <= 0.5 for t in clip.motion_times
        )
        rate = config.refinement_fps if adaptive else config.fps
        if frame.timestamp_s + 1e-6 >= next_time:
            selected.append(frame)
            next_time = frame.timestamp_s + 1 / rate
    if clip.sample_fps is not None and config.sampling == "uniform" and clip.frames:
        # The shared decoder selects actual frames nearest a fixed request grid.
        # Do not re-sample by actual PTS + period: fractional-FPS jitter would
        # discard every other frame even when both samplers request 2 FPS.
        candidates = [
            f for f in clip.frames if bounds.start_s <= f.timestamp_s < bounds.end_s
        ]
        times = [f.timestamp_s for f in candidates]
        selected = []
        for index in range(
            math.ceil((bounds.end_s - bounds.start_s) * config.fps - 1e-6)
        ):
            target = bounds.start_s + index / config.fps
            right = bisect_left(times, target)
            neighbors = candidates[max(0, right - 1) : right + 1]
            if neighbors:
                selected.append(
                    min(neighbors, key=lambda f: abs(f.timestamp_s - target))
                )
    if not selected or len(selected) > config.max_frames:
        raise ValueError(
            "requested evidence has no frames or exceeds frame cap; change configuration"
        )
    stamps = tuple(f.timestamp_s for f in selected)
    rendered = []
    for frame in selected:
        image = Image.open(io.BytesIO(frame.jpeg_bytes))
        needs_resize = max(image.size) > config.max_dimension
        if needs_resize:
            image = image.convert("RGB")
            image.thumbnail((config.max_dimension, config.max_dimension))
        if config.representation == "crops":
            crop = config.crop
            if crop is None:
                raise ValueError("crop required")
            w, h = image.size
            cropped = image.crop(
                (
                    round(crop.x * w),
                    round(crop.y * h),
                    round((crop.x + crop.width) * w),
                    round((crop.y + crop.height) * h),
                )
            )
            out = io.BytesIO()
            cropped.save(out, format="JPEG", quality=85)
            rendered.append(
                TimestampedJpeg(
                    out.getvalue(),
                    frame.timestamp_s,
                    label="detail crop; see same-time full frame",
                )
            )
        if needs_resize:
            out = io.BytesIO()
            image.save(out, format="JPEG", quality=85)
            full_frame = TimestampedJpeg(
                out.getvalue(),
                frame.timestamp_s,
                label=frame.label or frame_timestamp_label(frame.timestamp_s),
            )
        elif frame.label:
            full_frame = frame
        else:
            full_frame = TimestampedJpeg(
                frame.jpeg_bytes,
                frame.timestamp_s,
                label=frame_timestamp_label(frame.timestamp_s),
            )
        rendered.append(full_frame)
    if config.representation == "storyboard":
        tiles = []
        for offset in range(0, len(rendered), 9):
            group = rendered[offset : offset + 9]
            tile = Image.new("RGB", (768, 3 * 216), "black")
            draw = ImageDraw.Draw(tile)
            for i, f in enumerate(group):
                im = Image.open(io.BytesIO(f.jpeg_bytes))
                im.thumbnail((256, 192))
                x, y = (i % 3) * 256, (i // 3) * 216
                tile.paste(im, (x, y))
                draw.text((x + 4, y + 194), f"{f.timestamp_s:.3f}s", fill="white")
            out = io.BytesIO()
            tile.save(out, format="JPEG", quality=85)
            tiles.append(
                TimestampedJpeg(
                    out.getvalue(),
                    group[0].timestamp_s,
                    label="timestamped storyboard, row-major",
                )
            )
        rendered = tiles
    media = FrameSequence(rendered)
    identity = digest(
        {
            "source": clip.identity,
            "clip_interval": bounds.model_dump(),
            "representation": config.representation,
            "fps": config.fps,
            "sampling": config.sampling,
            "refinement_fps": config.refinement_fps,
            "timestamps": stamps,
            "dimension": config.max_dimension,
            "crop": config.crop.model_dump() if config.crop else None,
            "rendered_sha256": [
                hashlib.sha256(f.jpeg_bytes).hexdigest() for f in media.frames
            ],
            "preprocessor": "shared-interval-v6",
        }
    )
    return EvidenceInput(media, identity, stamps, bounds, bounds, config.representation)

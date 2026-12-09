import math
from egoreality.providers import FrameSequence, TimestampedJpeg, frame_timestamp_label
from egoreality.media.decode import extract_frames_as_jpeg_bytes_async


async def frame_sequence(
    uri: str,
    start: float,
    end: float,
    *,
    fps: float,
    max_frames: int,
    max_dimension: int | None,
    jpeg_quality: int,
    threads: int,
    timeout: int,
    preserve_fps: bool = False,
) -> tuple[FrameSequence, float]:
    duration = max(end - start, 1e-3)
    effective_fps = fps if preserve_fps else min(fps, max_frames / duration)
    total_frames = max(1, int(math.floor(duration * effective_fps + 1e-6)))
    if preserve_fps and total_frames > max_frames:
        raise ValueError("requested sampling exceeds frame cap; increase max_frames")
    extracted = await extract_frames_as_jpeg_bytes_async(
        uri=uri,
        fps=effective_fps,
        total_frames=total_frames,
        start_time=start,
        end_time=end,
        jpeg_quality=jpeg_quality,
        max_dimension=max_dimension,
        threads=threads,
        timeout=timeout,
    )
    frames = []
    for index, frame in enumerate(extracted):
        timestamp = (
            frame.pts_seconds
            if frame.pts_seconds is not None
            else start + index / effective_fps
        )
        frames.append(
            TimestampedJpeg(
                jpeg_bytes=bytes(frame),
                timestamp_s=timestamp,
                label=frame_timestamp_label(timestamp),
            )
        )
    return FrameSequence(frames=frames), effective_fps

import asyncio
import contextlib
from collections.abc import Iterator, Sequence
from dataclasses import replace
from fractions import Fraction
from typing import cast
import av
import numpy as np
from av.error import FFmpegError
from av.video.codeccontext import VideoCodecContext
from av.video.frame import VideoFrame
from egoreality.errors import ErrorCode, NonRetryableError
from egoreality.media.frame_payloads import (
    FrameTiming,
    TimestampedBytes,
    TimestampedFrameBatch,
    wrap_frames,
)
from egoreality.media.transport import (
    PyAVInput,
    build_pyav_input_async,
    open_input_container,
    run_sync,
)
from egoreality.media.timing import (
    as_fraction_seconds,
    _configure_video_stream,
    seek_stream_to_time,
    frame_timing_from_video_frame,
)

_INTERPOLATION_MAP = {"fast_bilinear": "FAST_BILINEAR"}


def _downscale_to_max_dimension(
    src_width: int, src_height: int, max_dimension: int
) -> tuple[int, int]:
    longest_side = max(src_width, src_height)
    if src_width <= 0 or src_height <= 0 or longest_side <= max_dimension:
        return src_width, src_height
    scale = max_dimension / longest_side
    return max(1, int(src_width * scale)), max(1, int(src_height * scale))


def _resolve_output_dimensions(
    src_width: int,
    src_height: int,
    target_width: int | None,
    target_height: int | None,
) -> tuple[int, int]:
    if target_width is None and target_height is None:
        return src_width, src_height
    if target_width is None:
        if target_height is None or target_height <= 0:
            raise NonRetryableError(
                "target_height must be > 0",
                code=ErrorCode.INVALID_ARGUMENT,
            )
        width = max(1, int(round(src_width * (target_height / src_height))))
        return width, int(target_height)
    if target_height is None:
        if target_width <= 0:
            raise NonRetryableError(
                "target_width must be > 0",
                code=ErrorCode.INVALID_ARGUMENT,
            )
        height = max(1, int(round(src_height * (target_width / src_width))))
        return int(target_width), height
    if target_width <= 0 or target_height <= 0:
        raise NonRetryableError(
            "target dimensions must be > 0",
            code=ErrorCode.INVALID_ARGUMENT,
        )
    return int(target_width), int(target_height)


def _reformat_frame(
    frame: VideoFrame,
    *,
    width: int,
    height: int,
    pix_fmt: str,
    scaling_mode: str,
) -> np.ndarray:
    interpolation = _INTERPOLATION_MAP.get(scaling_mode)
    if interpolation is None:
        raise NonRetryableError(
            "unsupported scaling_mode",
            code=ErrorCode.INVALID_ARGUMENT,
            extra={"scaling_mode": scaling_mode},
        )
    reformatted = frame.reformat(
        width=width,
        height=height,
        format=pix_fmt,
        interpolation=interpolation,
    )
    return reformatted.to_ndarray()


def _target_times_for_fps(
    *,
    start_time: float,
    end_time: float | None,
    fps: float,
    total_frames: int | None = None,
) -> list[float]:
    if fps <= 0:
        raise NonRetryableError(
            "fps must be > 0",
            code=ErrorCode.INVALID_ARGUMENT,
            extra={"fps": fps},
        )
    if end_time is None and total_frames is None:
        raise NonRetryableError(
            "either end_time or total_frames must be provided",
            code=ErrorCode.INVALID_ARGUMENT,
        )
    if total_frames is not None and total_frames <= 0:
        return []

    times: list[float] = []
    index = 0
    while True:
        if total_frames is not None and index >= total_frames:
            break
        timestamp = start_time + (index / fps)
        if end_time is not None and timestamp > end_time + 1e-12:
            break
        times.append(timestamp)
        index += 1
    return times


def _with_requested_time(
    timing: FrameTiming | None,
    requested_time: Fraction,
) -> FrameTiming | None:
    if timing is None:
        return None
    return replace(timing, requested_time=requested_time)


def _choose_closer_frame(
    previous_item: tuple[np.ndarray, FrameTiming] | None,
    current_item: tuple[np.ndarray, FrameTiming],
    requested_time: Fraction,
) -> tuple[np.ndarray, FrameTiming]:
    if previous_item is None:
        return current_item
    previous_delta = abs(
        cast(Fraction, previous_item[1].normalized_seconds_fraction) - requested_time
    )
    current_delta = abs(
        cast(Fraction, current_item[1].normalized_seconds_fraction) - requested_time
    )
    if previous_delta <= current_delta:
        return previous_item
    return current_item


def _decode_video_arrays_sync(
    input_spec: PyAVInput,
    *,
    seek_time: Fraction,
    target_width: int | None,
    target_height: int | None,
    pix_fmt: str,
    threads: int | None,
    io_timeout_s: float,
    scaling_mode: str,
) -> Iterator[tuple[np.ndarray, FrameTiming]]:
    with open_input_container(input_spec, io_timeout_s=io_timeout_s) as container:
        if not container.streams.video:
            raise NonRetryableError(
                "no video stream found",
                code=ErrorCode.VALIDATION_FAILED,
            )
        stream = container.streams.video[0]
        _configure_video_stream(stream, threads=threads)
        if seek_time > 0:
            with contextlib.suppress(FFmpegError):
                seek_stream_to_time(
                    container,
                    stream=stream,
                    target_seconds=seek_time,
                )

        out_width, out_height = _resolve_output_dimensions(
            int(stream.codec_context.width),
            int(stream.codec_context.height),
            target_width,
            target_height,
        )

        for index, frame in enumerate(container.decode(stream)):
            timing = frame_timing_from_video_frame(
                frame,
                stream=stream,
                index=index,
            )
            yield (
                _reformat_frame(
                    frame,
                    width=out_width,
                    height=out_height,
                    pix_fmt=pix_fmt,
                    scaling_mode=scaling_mode,
                ),
                timing,
            )


def _select_requested_video_arrays_sync(
    input_spec: PyAVInput,
    *,
    requested_times: Sequence[float],
    target_width: int | None,
    target_height: int | None,
    pix_fmt: str,
    threads: int | None,
    io_timeout_s: float,
    scaling_mode: str,
    clamp_eof: bool = False,
) -> tuple[list[np.ndarray | None], list[FrameTiming | None]]:
    if not requested_times:
        raise NonRetryableError(
            "no timestamps provided",
            code=ErrorCode.INVALID_ARGUMENT,
        )

    ordered_requests = sorted(
        (
            (original_index, as_fraction_seconds(requested_time))
            for original_index, requested_time in enumerate(requested_times)
        ),
        key=lambda item: item[1],
    )
    first_requested = ordered_requests[0][1]
    arrays: list[np.ndarray | None] = [None] * len(requested_times)
    timings: list[FrameTiming | None] = [None] * len(requested_times)
    previous_item: tuple[np.ndarray, FrameTiming] | None = None
    last_item: tuple[np.ndarray, FrameTiming] | None = None
    next_request_index = 0

    for current_item in _decode_video_arrays_sync(
        input_spec,
        seek_time=first_requested,
        target_width=target_width,
        target_height=target_height,
        pix_fmt=pix_fmt,
        threads=threads,
        io_timeout_s=io_timeout_s,
        scaling_mode=scaling_mode,
    ):
        current_time = current_item[1].normalized_seconds_fraction
        if current_time is None:
            continue
        last_item = current_item

        while (
            next_request_index < len(ordered_requests)
            and current_time >= ordered_requests[next_request_index][1]
        ):
            original_index, requested_time = ordered_requests[next_request_index]
            selected_array, selected_timing = _choose_closer_frame(
                previous_item,
                current_item,
                requested_time,
            )
            arrays[original_index] = selected_array
            timings[original_index] = _with_requested_time(
                selected_timing, requested_time
            )
            next_request_index += 1
        previous_item = current_item
        if next_request_index >= len(ordered_requests):
            break

    if clamp_eof and last_item is not None:
        while next_request_index < len(ordered_requests):
            original_index, requested_time = ordered_requests[next_request_index]
            arrays[original_index] = last_item[0]
            timings[original_index] = _with_requested_time(last_item[1], requested_time)
            next_request_index += 1

    return arrays, timings


def _require_resolved_arrays(
    *,
    arrays: Sequence[np.ndarray | None],
    timings: Sequence[FrameTiming | None],
) -> tuple[list[np.ndarray], list[FrameTiming | None]]:
    missing = [
        index
        for index, (array, timing) in enumerate(zip(arrays, timings, strict=False))
        if array is None or timing is None
    ]
    if missing:
        raise NonRetryableError(
            "failed to resolve one or more requested timestamps",
            code=ErrorCode.NO_FRAMES,
            extra={"missing_indices": missing},
        )
    return [cast(np.ndarray, array) for array in arrays], list(timings)


async def _extract_frames_on_fps_grid_async(
    *,
    uri: str,
    start_time: float,
    end_time: float | None,
    fps: float,
    total_frames: int | None,
    width: int,
    height: int,
    scale_width: int | None = None,
    scale_height: int | None = None,
    pix_fmt: str = "rgb24",
    threads: int | None = None,
    timeout: int = 60,
    scaling_mode: str = "fast_bilinear",
) -> TimestampedFrameBatch:
    timestamps = _target_times_for_fps(
        start_time=start_time,
        end_time=end_time,
        fps=fps,
        total_frames=total_frames,
    )
    input_spec = await build_pyav_input_async(uri=uri)
    arrays, timings = await run_sync(
        _select_requested_video_arrays_sync,
        input_spec,
        requested_times=list(timestamps),
        target_width=(scale_width or width),
        target_height=(scale_height or height),
        pix_fmt=pix_fmt,
        threads=threads,
        io_timeout_s=min(float(timeout), 30.0),
        scaling_mode=scaling_mode,
        clamp_eof=False,
        timeout_s=float(timeout),
    )
    resolved_arrays, resolved_timings = _require_resolved_arrays(
        arrays=arrays,
        timings=timings,
    )
    return wrap_frames(resolved_arrays, resolved_timings)


def _encode_image_bytes(
    array: np.ndarray,
    *,
    fmt: str,
    jpeg_quality: int = 3,
) -> bytes:
    height = int(array.shape[0])
    width = int(array.shape[1])
    codec_name = "mjpeg" if fmt == "jpeg" else "png"
    codec = cast(VideoCodecContext, av.CodecContext.create(codec_name, "w"))
    codec.width = width
    codec.height = height
    codec.pix_fmt = "yuvj420p" if fmt == "jpeg" else "rgb24"
    if fmt == "jpeg":
        codec.options = {"qscale": str(max(1, int(jpeg_quality)))}
    frame = av.VideoFrame.from_ndarray(array, format="rgb24")
    packets = list(codec.encode(frame))
    packets.extend(codec.encode(None))
    return b"".join(bytes(packet) for packet in packets)


async def extract_frames_as_jpeg_bytes_async(
    uri: str,
    fps: float,
    total_frames: int,
    start_time: float = 0.0,
    end_time: float = -1.0,
    jpeg_quality: int = 3,
    threads: int | None = None,
    timeout: int = 60,
    target_width: int | None = None,
    target_height: int | None = None,
    max_dimension: int | None = None,
    scaling_mode: str = "fast_bilinear",
    maintain_aspect_ratio: bool = True,
) -> list[TimestampedBytes]:
    if total_frames <= 0 or fps <= 0:
        raise NonRetryableError(
            "invalid jpeg extraction parameters",
            code=ErrorCode.INVALID_ARGUMENT,
            extra={"total_frames": total_frames, "fps": fps},
        )
    actual_end = end_time if end_time > start_time else None

    async def _run(input_spec: PyAVInput) -> list[TimestampedBytes]:
        source_width = 0
        source_height = 0
        with open_input_container(
            input_spec,
            io_timeout_s=min(float(timeout), 30.0),
        ) as container:
            if not container.streams.video:
                raise NonRetryableError(
                    "no video stream found",
                    code=ErrorCode.VALIDATION_FAILED,
                )
            stream = container.streams.video[0]
            source_width = int(stream.codec_context.width)
            source_height = int(stream.codec_context.height)

        if max_dimension is not None and max_dimension > 0:
            output_width, output_height = _downscale_to_max_dimension(
                source_width, source_height, max_dimension
            )
        elif maintain_aspect_ratio:
            output_width, output_height = _resolve_output_dimensions(
                source_width,
                source_height,
                target_width,
                target_height,
            )
        else:
            output_width = target_width or source_width
            output_height = target_height or source_height

        frames = await _extract_frames_on_fps_grid_async(
            uri=uri,
            start_time=start_time,
            end_time=actual_end,
            fps=fps,
            total_frames=total_frames,
            width=output_width,
            height=output_height,
            scale_width=output_width,
            scale_height=output_height,
            pix_fmt="rgb24",
            threads=threads,
            timeout=timeout,
            scaling_mode=scaling_mode,
        )
        return [
            TimestampedBytes(
                _encode_image_bytes(
                    cast(np.ndarray, frame),
                    fmt="jpeg",
                    jpeg_quality=jpeg_quality,
                ),
                timing=timing,
            )
            for frame, timing in zip(frames, frames.timings, strict=False)
        ]

    input_spec = await build_pyav_input_async(uri=uri)
    return await _run(input_spec)

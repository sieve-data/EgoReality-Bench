from fractions import Fraction
from av.video.frame import VideoFrame
from av.video.stream import VideoStream
from av.audio.stream import AudioStream
from av.container.input import InputContainer
from av.video.codeccontext import VideoCodecContext
from av.codec.context import ThreadType
from egoreality.media.frame_payloads import FrameTiming
from egoreality.errors import ErrorCode, NonRetryableError


def as_fraction_seconds(value: float | Fraction) -> Fraction:
    if isinstance(value, Fraction):
        return value
    return Fraction(str(value))


def fraction_floor(value: Fraction) -> int:
    return value.numerator // value.denominator


def _configure_video_stream(stream: VideoStream, threads: int | None = None) -> None:
    codec_context: VideoCodecContext = stream.codec_context
    codec_context.thread_type = ThreadType.FRAME
    codec_context.thread_count = max(1, int(threads or 1))


def stream_origin_seconds(stream: VideoStream | AudioStream) -> Fraction:
    if stream.start_time is None or stream.time_base is None:
        return Fraction(0, 1)
    return Fraction(int(stream.start_time)) * Fraction(stream.time_base)


def resolve_origin_seconds(
    stream: VideoStream | AudioStream,
    origin_seconds: Fraction | None = None,
) -> Fraction:
    if origin_seconds is not None:
        return origin_seconds
    return stream_origin_seconds(stream)


def frame_timing_from_video_frame(
    frame: VideoFrame,
    *,
    stream: VideoStream,
    index: int,
    requested_time: Fraction | None = None,
    origin_seconds: Fraction | None = None,
) -> FrameTiming:
    frame_pts = getattr(frame, "pts", None)
    if frame_pts is None:
        raise NonRetryableError(
            "decoded video frame is missing pts",
            code=ErrorCode.VALIDATION_FAILED,
        )
    time_base = frame.time_base or stream.time_base
    if time_base is None:
        raise NonRetryableError(
            "decoded video frame is missing time_base",
            code=ErrorCode.VALIDATION_FAILED,
        )
    duration = None
    if frame.duration is not None:
        duration = Fraction(int(frame.duration)) * Fraction(time_base)
    return FrameTiming(
        index=index,
        pts=int(frame_pts),
        dts=(int(frame.dts) if frame.dts is not None else None),
        time_base=Fraction(time_base),
        origin_seconds=resolve_origin_seconds(stream, origin_seconds),
        duration=duration,
        requested_time=requested_time,
        key_frame=bool(getattr(frame, "key_frame", False)),
    )


def seek_stream_to_time(
    container: InputContainer,
    *,
    stream: VideoStream | AudioStream,
    target_seconds: Fraction,
    origin_seconds: Fraction | None = None,
) -> None:
    if stream.time_base is None:
        return
    stream_time_base = Fraction(stream.time_base)
    offset = Fraction(0, 1)
    if target_seconds > 0:
        offset = target_seconds / stream_time_base
    origin = resolve_origin_seconds(stream, origin_seconds)
    origin_pts = fraction_floor(origin / stream_time_base)
    target_pts = origin_pts + fraction_floor(offset)
    container.seek(
        target_pts,
        backward=True,
        any_frame=False,
        stream=stream,
    )

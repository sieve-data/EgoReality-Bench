from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import cast

import numpy as np


@dataclass(frozen=True, slots=True)
class ExactTimestamp:
    pts: int
    time_base: Fraction
    origin_seconds: Fraction = Fraction(0, 1)
    requested_seconds: Fraction | None = None

    @property
    def raw_seconds_fraction(self) -> Fraction:
        return Fraction(self.pts) * self.time_base

    @property
    def normalized_seconds_fraction(self) -> Fraction:
        return self.raw_seconds_fraction - self.origin_seconds

    @property
    def raw_seconds(self) -> float:
        return float(self.raw_seconds_fraction)

    @property
    def normalized_seconds(self) -> float:
        return float(self.normalized_seconds_fraction)

    @property
    def milliseconds(self) -> int:
        millis = self.normalized_seconds_fraction * 1000
        return int(millis.numerator // millis.denominator)


@dataclass(frozen=True, slots=True)
class FrameTiming:
    index: int
    pts: int | None
    dts: int | None
    time_base: Fraction | None
    origin_seconds: Fraction = Fraction(0, 1)
    duration: Fraction | None = None
    requested_time: Fraction | None = None
    key_frame: bool = False

    @property
    def exact_timestamp(self) -> ExactTimestamp | None:
        if self.pts is None or self.time_base is None:
            return None
        return ExactTimestamp(
            pts=self.pts,
            time_base=self.time_base,
            origin_seconds=self.origin_seconds,
            requested_seconds=self.requested_time,
        )

    @property
    def raw_seconds_fraction(self) -> Fraction | None:
        exact_timestamp = self.exact_timestamp
        return None if exact_timestamp is None else exact_timestamp.raw_seconds_fraction

    @property
    def normalized_seconds_fraction(self) -> Fraction | None:
        exact_timestamp = self.exact_timestamp
        if exact_timestamp is None:
            return None
        return exact_timestamp.normalized_seconds_fraction

    @property
    def raw_time_s(self) -> float | None:
        raw_seconds = self.raw_seconds_fraction
        return None if raw_seconds is None else float(raw_seconds)

    @property
    def normalized_time_s(self) -> float | None:
        normalized_seconds = self.normalized_seconds_fraction
        return None if normalized_seconds is None else float(normalized_seconds)

    @property
    def duration_s(self) -> float | None:
        return None if self.duration is None else float(self.duration)

    @property
    def requested_time_s(self) -> float | None:
        return None if self.requested_time is None else float(self.requested_time)


class TimestampedBytes(bytes):
    timing: FrameTiming | None

    def __new__(
        cls,
        data: bytes | bytearray | memoryview,
        *,
        timing: FrameTiming | None = None,
    ) -> "TimestampedBytes":
        obj = super().__new__(cls, bytes(data))
        obj.timing = timing
        return obj

    @property
    def pts_seconds(self) -> float | None:
        return None if self.timing is None else self.timing.normalized_time_s


class StoryboardTileBytes(TimestampedBytes):
    cell_timings: tuple[FrameTiming | None, ...]

    def __new__(
        cls,
        data: bytes | bytearray | memoryview,
        *,
        timing: FrameTiming | None = None,
        cell_timings: Sequence[FrameTiming | None] | None = None,
    ) -> "StoryboardTileBytes":
        obj = cast(StoryboardTileBytes, super().__new__(cls, data, timing=timing))
        obj.cell_timings = tuple(cell_timings or ())
        return obj

    @property
    def cell_pts_seconds(self) -> list[float | None]:
        return [
            None if timing is None else timing.normalized_time_s
            for timing in self.cell_timings
        ]


class TimestampedFrame(np.ndarray):
    timing: FrameTiming | None = None

    def __new__(
        cls,
        array: np.ndarray,
        *,
        timing: FrameTiming | None = None,
    ) -> "TimestampedFrame":
        obj = np.asarray(array).view(cls)
        obj.timing = timing
        return obj

    def __array_finalize__(self, obj: object | None) -> None:
        self.timing = getattr(obj, "timing", None)

    @property
    def pts_seconds(self) -> float | None:
        return None if self.timing is None else self.timing.normalized_time_s


class TimestampedFrameBatch(np.ndarray):
    timings: tuple[FrameTiming | None, ...] = ()

    def __new__(
        cls,
        array: np.ndarray,
        *,
        timings: Sequence[FrameTiming | None] | None = None,
    ) -> "TimestampedFrameBatch":
        obj = np.asarray(array).view(cls)
        obj.timings = tuple(timings or ())
        return obj

    def __array_finalize__(self, obj: object | None) -> None:
        self.timings = tuple(getattr(obj, "timings", ()))

    @property
    def pts_seconds(self) -> list[float | None]:
        return [
            None if timing is None else timing.normalized_time_s
            for timing in self.timings
        ]

    @property
    def requested_times(self) -> list[float | None]:
        return [
            None if timing is None else timing.requested_time_s
            for timing in self.timings
        ]


def wrap_frames(
    arrays: list[np.ndarray] | np.ndarray,
    timings: Sequence[FrameTiming | None],
) -> TimestampedFrameBatch:
    arr = np.asarray(arrays)
    return TimestampedFrameBatch(arr, timings=timings)

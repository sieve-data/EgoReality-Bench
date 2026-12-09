import traceback
from dataclasses import dataclass
from enum import Enum
from typing import Any


class ErrorCode(str, Enum):
    VALIDATION_FAILED = "validation.failed"
    VLM_RESPONSE_VALIDATION_FAILED = "vlm.response_validation_failed"
    INTERNAL = "internal"
    THROTTLED = "throttled"
    INVALID_ARGUMENT = "invalid_argument"
    INVALID_CONFIG = "invalid_config"
    NO_FRAMES = "ffmpeg.no_frames"


@dataclass
class _BaseStageError(Exception):
    message: str
    code: ErrorCode | None = None
    extra: dict[str, Any] | None = None
    # stringified traceback for logging / events
    trace: str | None = None
    cause: BaseException | None = None

    def __post_init__(self) -> None:
        # capture current stack if not provided (so raising this directly still has a trace)
        if self.trace is None:
            self.trace = "".join(traceback.format_stack())
        if self.cause:
            self.__cause__ = self.cause

    def __str__(self) -> str:
        return self.message


@dataclass
class NonRetryableError(_BaseStageError):
    pass


@dataclass
class RetryableError(_BaseStageError):
    pass

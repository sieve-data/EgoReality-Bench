import asyncio
from collections.abc import Awaitable, Callable

from structlog import get_logger
from egoreality.errors import ErrorCode, NonRetryableError, RetryableError

import random

_RETRY_BASE_DELAY_S = 2.0
_RETRY_MAX_DELAY_S = 15.0


def transient_retry_delay_s(
    retry_index: int,
    *,
    random_fraction: float | None = None,
) -> float:
    """Return an equal-jitter delay for a one-based local retry index."""
    if retry_index < 1:
        raise ValueError("retry_index must be at least one")
    if random_fraction is None:
        random_fraction = random.random()
    if not 0.0 <= random_fraction <= 1.0:
        raise ValueError("random_fraction must be between zero and one")
    ceiling_s = min(
        _RETRY_MAX_DELAY_S,
        _RETRY_BASE_DELAY_S * 2 ** (retry_index - 1),
    )
    floor_s = ceiling_s / 2.0
    return floor_s + floor_s * random_fraction


# Retry throttled provider requests within the current operation.
THROTTLE_RETRIES = 12


def throttle_retry_delay_s(
    retry_index: int, *, random_fraction: float | None = None
) -> float:
    """Equal-jitter exponential backoff: 10–20s initially, capped at 60–120s."""
    if retry_index < 1:
        raise ValueError("retry_index must be at least one")
    if random_fraction is None:
        random_fraction = random.random()
    if not 0 <= random_fraction <= 1:
        raise ValueError("random_fraction must be between zero and one")
    ceiling = min(120.0, 20.0 * 2 ** min(retry_index - 1, 3))
    return ceiling / 2 * (1 + random_fraction)


INVALID_RETRIES = 1
_TRANSIENT_400_MESSAGES = (
    "failed to download multimodal content",
    "model output became abnormal",
)


logger = get_logger(__name__)


def _is_transient(error: NonRetryableError) -> bool:
    extra = error.extra or {}
    if extra.get("empty_response") is True:
        return True
    message = str(extra.get("error", "")).lower()
    return extra.get("status_code") == 400 and any(
        known in message for known in _TRANSIENT_400_MESSAGES
    )


async def with_provider_retries[T](
    call: Callable[[], Awaitable[T]], *, retries: int
) -> T | None:
    throttles = transient = invalid = 0
    while True:
        try:
            return await call()
        except RetryableError as error:
            if error.code is ErrorCode.VLM_RESPONSE_VALIDATION_FAILED:
                logger.warning(
                    "vlm_response_invalid",
                    schema=(error.extra or {}).get("schema"),
                    validation_issues=(error.extra or {}).get("validation_issues"),
                    attempt=invalid + 1,
                )
                if invalid >= INVALID_RETRIES:
                    return None
                invalid += 1
                continue
            if error.code is ErrorCode.THROTTLED:
                if throttles >= THROTTLE_RETRIES:
                    raise
                throttles += 1
                delay_s = throttle_retry_delay_s(throttles)
            else:
                if transient >= retries:
                    raise
                transient += 1
                delay_s = transient_retry_delay_s(transient)
        except NonRetryableError as error:
            if not _is_transient(error):
                raise
            if transient >= retries:
                raise RetryableError(
                    "vlm provider failure stayed transient after local retries",
                    code=ErrorCode.INTERNAL,
                    extra={
                        "provider_code": error.code,
                        "status_code": (error.extra or {}).get("status_code"),
                        "retries": transient,
                    },
                ) from error
            transient += 1
            delay_s = transient_retry_delay_s(transient)
        await asyncio.sleep(delay_s)

import json
import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import pydantic

from egoreality.errors import ErrorCode, NonRetryableError, RetryableError
from egoreality.providers.capabilities import ModelInputLimits, model_input_limits


ResponseSchema = type[pydantic.BaseModel] | None
"""A pydantic model for provider-enforced structured output, or None for a
free-form JSON object (validated by the caller). Runtime JSON-schema validation
is the caller's concern, not the client's."""

_RETRYABLE_PROVIDER_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
logger = logging.getLogger(__name__)


def provider_error_is_retryable(exc: BaseException) -> bool:
    status_code = extract_provider_status_code(exc)
    return status_code is None or status_code in _RETRYABLE_PROVIDER_STATUS_CODES


@dataclass(frozen=True)
class TimestampedJpeg:
    jpeg_bytes: bytes
    timestamp_s: float
    mime_type: str = "image/jpeg"
    label: str | None = None


@dataclass(frozen=True)
class FrameSequence:
    frames: list[TimestampedJpeg]


@dataclass(frozen=True)
class VlmUsage:
    input_tokens: int
    output_tokens: int
    thinking_tokens: int
    cost_usd: float | None
    # None means the provider did not report a counter, rather than no cache use.
    cached_tokens: int | None = None
    cache_creation_tokens: int | None = None
    # How cost_usd was estimated; see the COST_BASIS_* names in egoreality.providers.pricing.
    cost_basis: str | None = None


@dataclass(frozen=True)
class VlmResponse:
    parsed: dict[str, Any]
    model_id: str
    usage: VlmUsage
    provider_model_id: str | None = None


@dataclass(frozen=True)
class RawGeneration:
    text: str
    usage: VlmUsage
    provider_model_id: str | None = None
    incomplete_reason: str | None = None
    # The provider's own stop reason when it reports one (e.g. Gemini's
    # finish_reason), so callers can tell a token limit from a safety block.
    finish_reason: str | None = None


# The answer-text callback of the request in progress (see VlmClient.generate).
_TEXT_DELTA: ContextVar[Callable[[str], None] | None] = ContextVar(
    "vlm_text_delta", default=None
)


def text_delta_sink() -> Callable[[str], None] | None:
    """The current request's ``on_text_delta``, or None.

    A client that can stream does so when this is set, calling it with each
    piece of answer text as it arrives; the answer it returns is unchanged.
    Clients that cannot stream ignore it.
    """
    return _TEXT_DELTA.get()


class VlmClient(ABC):
    provider: str
    model: str
    # Provider-preferred content ordering. Gemini documents media-before-text as a
    # best practice; OpenAI/OpenRouter expect text-before-media. Used when the caller
    # does not pass prompt_last explicitly.
    prompt_after_media: bool = False

    def input_limits(self, model: str | None = None) -> ModelInputLimits:
        return model_input_limits(self.provider, model or self.model)

    # Runtime-selected providers cross the abstract dispatch boundary below.
    async def generate(
        self,
        *,
        media: "FrameSequence | None",
        prompt: str,
        system_instruction: str | None,
        response_schema: ResponseSchema,
        temperature: float,
        model: str | None = None,
        max_output_tokens: int | None = None,
        prompt_last: bool | None = None,
        on_response_completed: Callable[[str, VlmUsage], None] | None = None,
        on_raw_response: Callable[[str], None] | None = None,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> VlmResponse:
        if media is not None and not isinstance(media, FrameSequence):
            raise NonRetryableError(
                "benchmark providers accept timestamped frames only",
                code=ErrorCode.INVALID_ARGUMENT,
            )
        resolved_model = model or self.model
        if prompt_last is None:
            prompt_last = self.prompt_after_media
        delta_token = _TEXT_DELTA.set(on_text_delta)
        try:
            raw = await self._generate_raw(
                media=media,
                prompt=prompt,
                system_instruction=system_instruction,
                response_schema=response_schema,
                temperature=temperature,
                model=resolved_model,
                max_output_tokens=max_output_tokens,
                prompt_last=prompt_last,
            )
        except (NonRetryableError, RetryableError):
            raise
        except Exception as exc:
            raise self._map_provider_error(exc, model=resolved_model) from exc
        finally:
            _TEXT_DELTA.reset(delta_token)
        if on_response_completed is not None:
            try:
                on_response_completed(resolved_model, raw.usage)
            except Exception:
                logger.exception("vlm_response_completion_hook_failed")
        if on_raw_response is not None:
            try:
                on_raw_response(raw.text)
            except Exception:
                logger.exception("vlm_raw_response_hook_failed")
        if raw.incomplete_reason is not None:
            _reject_empty_response(
                raw.text,
                incomplete_reason=raw.incomplete_reason,
                finish_reason=raw.finish_reason,
            )
            extra: dict[str, object] = {
                "raw_text": raw.text[:500],
                "incomplete_reason": raw.incomplete_reason,
            }
            if raw.finish_reason is not None:
                extra["finish_reason"] = raw.finish_reason
            raise RetryableError(
                raw.incomplete_reason,
                code=ErrorCode.VLM_RESPONSE_VALIDATION_FAILED,
                extra=extra,
            )
        parsed = parse_structured_response(raw.text, response_schema)
        return VlmResponse(
            parsed=parsed,
            model_id=resolved_model,
            usage=raw.usage,
            provider_model_id=raw.provider_model_id,
        )

    @abstractmethod
    async def _generate_raw(
        self,
        *,
        media: "FrameSequence | None",
        prompt: str,
        system_instruction: str | None,
        response_schema: ResponseSchema,
        temperature: float,
        model: str,
        max_output_tokens: int | None,
        prompt_last: bool,
    ) -> RawGeneration: ...

    @abstractmethod
    async def close(self) -> None: ...

    def _map_provider_error(
        self,
        exc: Exception,
        *,
        model: str | None = None,
    ) -> NonRetryableError | RetryableError:
        resolved_model = model or self.model
        if isinstance(exc, TimeoutError):
            return RetryableError(
                "vlm provider call timed out",
                code=ErrorCode.INTERNAL,
                extra={"model": resolved_model, "error": str(exc)},
            )
        status_code = extract_provider_status_code(exc)
        if status_code == 429:
            return RetryableError(
                "vlm provider throttled request",
                code=ErrorCode.THROTTLED,
                extra={
                    "model": resolved_model,
                    "status_code": status_code,
                    "error": str(exc),
                },
            )
        if status_code in _RETRYABLE_PROVIDER_STATUS_CODES:
            return RetryableError(
                "vlm provider transient failure",
                code=ErrorCode.INTERNAL,
                extra={
                    "model": resolved_model,
                    "status_code": status_code,
                    "error": str(exc),
                },
            )
        if status_code is not None:
            return NonRetryableError(
                "vlm provider rejected request",
                code=ErrorCode.INVALID_ARGUMENT,
                extra={
                    "model": resolved_model,
                    "status_code": status_code,
                    "error": str(exc),
                },
            )
        return RetryableError(
            "vlm provider call failed",
            code=ErrorCode.INTERNAL,
            extra={
                "model": resolved_model,
                "error": str(exc),
                "error_type": type(exc).__name__,
            },
        )


def parse_structured_response(
    raw_text: str, response_schema: ResponseSchema
) -> dict[str, Any]:
    _reject_empty_response(raw_text)
    if response_schema is None:
        return _parse_free_form_json(raw_text)
    try:
        validated = response_schema.model_validate_json(raw_text)
    except pydantic.ValidationError as exc:
        raise RetryableError(
            "vlm response failed schema validation",
            code=ErrorCode.VLM_RESPONSE_VALIDATION_FAILED,
            extra={
                "schema": response_schema.__name__,
                "validation_error": str(exc)[:500],
                "validation_issues": [
                    f"{'.'.join(str(part) for part in issue['loc'])}: "
                    f"{issue['type']}; rejected value {str(issue.get('input'))[:80]!r}"
                    for issue in exc.errors(include_url=False)[:10]
                ],
                "raw_text": raw_text[:500],
            },
        ) from exc
    return validated.model_dump(mode="json")


def _reject_empty_response(
    raw_text: str,
    *,
    incomplete_reason: str | None = None,
    finish_reason: str | None = None,
) -> None:
    stripped = raw_text.strip()
    if stripped:
        try:
            payload: object = json.loads(stripped)
        except json.JSONDecodeError:
            return
        if payload != {} and payload != [] and payload is not None:
            return
    extra: dict[str, object] = {"raw_text": raw_text[:500], "empty_response": True}
    # An answer cut off before any output still reports why, so callers can
    # tell it from a model that chose to answer nothing.
    if incomplete_reason is not None:
        extra["incomplete_reason"] = incomplete_reason
    if finish_reason is not None:
        extra["finish_reason"] = finish_reason
    raise NonRetryableError(
        "vlm returned an empty JSON response; no structured output was produced",
        code=ErrorCode.VLM_RESPONSE_VALIDATION_FAILED,
        extra=extra,
    )


def _parse_free_form_json(raw_text: str) -> dict[str, Any]:
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise RetryableError(
            "vlm response was not valid json",
            code=ErrorCode.VLM_RESPONSE_VALIDATION_FAILED,
            extra={
                "raw_text": raw_text[:500],
                "validation_issues": [f"root: invalid JSON; {exc.msg}"],
            },
        ) from exc
    if not isinstance(payload, dict):
        raise RetryableError(
            "vlm response was not a json object",
            code=ErrorCode.VLM_RESPONSE_VALIDATION_FAILED,
            extra={
                "type": type(payload).__name__,
                "validation_issues": [
                    f"root: expected JSON object; received {type(payload).__name__}"
                ],
            },
        )
    return payload


def strict_json_schema(response_schema: type[pydantic.BaseModel]) -> dict[str, Any]:
    schema = response_schema.model_json_schema()
    _normalize_strict_schema(schema)
    return schema


def _normalize_strict_schema(node: object) -> None:
    if isinstance(node, dict):
        if node.get("type") == "object":
            node["additionalProperties"] = False
            # Required on the wire even when the local model supplies a default.
            # Nullable types already emitted by Pydantic remain nullable.
            node["required"] = list(node.get("properties", {}))
        node.pop("default", None)
        # Property names can themselves be "default", "type", etc.; only visit
        # schema nodes, never treat a property-name map as a schema.
        for key in ("$defs", "definitions", "properties", "patternProperties"):
            children = node.get(key)
            if isinstance(children, dict):
                for child in children.values():
                    _normalize_strict_schema(child)
        for key in (
            "items",
            "additionalProperties",
            "contains",
            "not",
            "if",
            "then",
            "else",
            "propertyNames",
        ):
            _normalize_strict_schema(node.get(key))
        for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
            children = node.get(key)
            if isinstance(children, list):
                for child in children:
                    _normalize_strict_schema(child)


def frame_timestamp_label(timestamp_s: float) -> str:
    minutes = int(timestamp_s // 60)
    seconds = int(timestamp_s % 60)
    milliseconds = int((timestamp_s % 1) * 1000)
    return f"=== timestamp {minutes:02d}:{seconds:02d}.{milliseconds:03d} ==="


_GRPC_STATUS_TO_HTTP = {
    "RESOURCE_EXHAUSTED": 429,
    "UNAVAILABLE": 503,
    "DEADLINE_EXCEEDED": 504,
    "INTERNAL": 500,
    "UNKNOWN": 500,
    "CANCELLED": 499,
    "INVALID_ARGUMENT": 400,
    "FAILED_PRECONDITION": 400,
    "NOT_FOUND": 404,
    "PERMISSION_DENIED": 403,
    "UNAUTHENTICATED": 401,
}


def extract_provider_status_code(exc: BaseException) -> int | None:
    for attribute in ("status_code", "code", "status"):
        if not hasattr(exc, attribute):
            continue
        value = getattr(exc, attribute)
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)

    text = str(exc)
    http_match = re.search(
        r"\b(?:http(?:/\d(?:\.\d)?)?(?:\s+status)?|status(?:_code|\s+code)?)"
        r"\s*[:=]?\s*(\d{3})\b",
        text,
        re.IGNORECASE,
    )
    if http_match:
        return int(http_match.group(1))

    grpc_match = re.search(r"\b([A-Z_]{2,})\b", text)
    if grpc_match:
        return _GRPC_STATUS_TO_HTTP.get(grpc_match.group(1).upper())

    return None

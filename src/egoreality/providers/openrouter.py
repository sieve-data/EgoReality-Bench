import base64
import json
from typing import TYPE_CHECKING, Any

import pydantic

from egoreality.providers.base import (
    FrameSequence,
    RawGeneration,
    ResponseSchema,
    VlmClient,
    VlmUsage,
    extract_provider_status_code,
    strict_json_schema,
    text_delta_sink,
)

if TYPE_CHECKING:
    from openai import AsyncOpenAI

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


class OpenRouterVlmClient(VlmClient):
    provider = "openrouter"

    def __init__(
        self,
        *,
        model: str,
        api_key: str,
        provider_order: tuple[str, ...] = (),
        frame_cache_ttl: str | None = None,
    ):
        from openai import AsyncOpenAI

        self.model = model
        # OpenRouter upstream provider slugs (e.g. "anthropic"). When set, a
        # request goes only to these providers, in order, with no fallback to
        # others; empty leaves routing to OpenRouter.
        self.provider_order = provider_order
        # Mark the end of the frames as a prompt-cache breakpoint ("5m" or "1h"),
        # so requests repeating the same frames (repairs, trials) read them from
        # the provider's cache. Needed by providers that only cache marked
        # prefixes, such as Anthropic; None sends no marker.
        self.frame_cache_ttl = frame_cache_ttl
        # Disable the SDK's own transient retry so 429/5xx propagate to
        # VlmClient.generate -> the stage's rate limiter observes the throttle.
        self._client: "AsyncOpenAI" = AsyncOpenAI(
            base_url=OPENROUTER_BASE_URL,
            api_key=api_key,
            max_retries=0,
        )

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
    ) -> RawGeneration:
        if media is None:
            user_content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        else:
            # The cached prefix is the system prompt plus the frames, so the
            # varying prompt must come after them.
            user_content = _frame_content(
                media,
                prompt,
                prompt_last=prompt_last,
                cache_ttl=self.frame_cache_ttl if prompt_last else None,
            )

        messages: list[Any] = []
        if system_instruction is not None:
            messages.append({"role": "system", "content": system_instruction})
        messages.append({"role": "user", "content": user_content})

        if response_schema is None:
            response_format: dict[str, Any] = {"type": "json_object"}
        else:
            response_format = {
                "type": "json_schema",
                "json_schema": {
                    "name": response_schema.__name__,
                    "strict": True,
                    "schema": strict_json_schema(response_schema),
                },
            }
        extra_body: dict[str, Any] = {"usage": {"include": True}}
        if self.provider_order:
            extra_body["provider"] = {
                "order": list(self.provider_order),
                "allow_fallbacks": False,
            }
        request_kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "response_format": response_format,
            "extra_body": extra_body,
        }
        if max_output_tokens is not None:
            request_kwargs["max_tokens"] = max_output_tokens

        try:
            text, finish_reason, usage, answered = await self._complete(request_kwargs)
        except Exception as exc:
            if response_schema is None or not _rejects_strict_json_schema(exc):
                raise
            text, finish_reason, usage, answered = await self._complete(
                _lenient_json_kwargs(request_kwargs, response_schema)
            )

        return RawGeneration(
            text=_strip_json_fences(text.strip()),
            usage=_extract_usage(usage),
            # A missing finish_reason is not evidence of an early stop; only no
            # choice or an explicit non-stop reason (e.g. length) is.
            incomplete_reason=(
                None
                if answered and finish_reason in (None, "stop")
                else "OpenRouter response did not finish normally"
            ),
            # OpenRouter's normalized reason, e.g. length or content_filter.
            finish_reason=finish_reason,
        )

    async def _complete(
        self, request_kwargs: dict[str, Any]
    ) -> tuple[str, str | None, Any, bool]:
        """(text, finish reason, usage, whether a choice came back). Streams when
        the request has an ``on_text_delta`` callback."""
        sink = text_delta_sink()
        if sink is None:
            response = await self._client.chat.completions.create(**request_kwargs)
            choice = response.choices[0] if response.choices else None
            if choice is None:
                return "", None, response.usage, False
            return (
                choice.message.content or "",
                choice.finish_reason,
                response.usage,
                True,
            )
        stream = await self._client.chat.completions.create(
            **request_kwargs, stream=True, stream_options={"include_usage": True}
        )
        parts: list[str] = []
        finish_reason: str | None = None
        usage: Any = None
        answered = False
        async for chunk in stream:
            for choice in chunk.choices:
                answered = True
                if choice.delta.content:
                    parts.append(choice.delta.content)
                    sink(choice.delta.content)
                if choice.finish_reason is not None:
                    finish_reason = choice.finish_reason
            if chunk.usage is not None:
                usage = chunk.usage
        return "".join(parts), finish_reason, usage, answered

    async def close(self) -> None:
        await self._client.close()


def _frame_content(
    media: FrameSequence,
    prompt: str,
    *,
    prompt_last: bool = False,
    cache_ttl: str | None = None,
) -> list[dict[str, Any]]:
    prompt_part: dict[str, Any] = {"type": "text", "text": prompt}
    content: list[dict[str, Any]] = [] if prompt_last else [prompt_part]
    for frame in media.frames:
        if frame.label is not None:
            content.append({"type": "text", "text": frame.label})
        content.append(
            {
                "type": "image_url",
                "image_url": {
                    "url": _image_data_uri(frame.jpeg_bytes, frame.mime_type)
                },
            }
        )
    if cache_ttl is not None and media.frames:
        content.append(
            {
                "type": "text",
                "text": "End of timestamped visual evidence.",
                "cache_control": {"type": "ephemeral", "ttl": cache_ttl},
            }
        )
    if prompt_last:
        content.append(prompt_part)
    return content


_STRICT_SCHEMA_REJECTION_MARKERS = (
    "json_schema",
    "response_format",
    "structured output",
    "structured_outputs",
    # Anthropic, when a strict schema compiles to too large a grammar.
    "grammar is too large",
)


def _rejects_strict_json_schema(exc: Exception) -> bool:
    status_code = extract_provider_status_code(exc)
    if status_code not in (400, 404, 422):
        return False
    message = str(exc).lower()
    return any(marker in message for marker in _STRICT_SCHEMA_REJECTION_MARKERS)


def _lenient_json_kwargs(
    request_kwargs: dict[str, Any], response_schema: type[pydantic.BaseModel]
) -> dict[str, Any]:
    schema_instruction = {
        "role": "system",
        "content": (
            "Respond with a single JSON object that validates against this "
            "JSON Schema:\n" + json.dumps(strict_json_schema(response_schema))
        ),
    }
    return request_kwargs | {
        "response_format": {"type": "json_object"},
        "messages": [*request_kwargs["messages"], schema_instruction],
    }


def _strip_json_fences(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    stripped = stripped.removeprefix("```json").removeprefix("```").strip()
    return stripped.removesuffix("```").strip()


def _image_data_uri(image_bytes: bytes, mime_type: str) -> str:
    return f"data:{mime_type};base64," + base64.b64encode(image_bytes).decode("ascii")


def _extract_usage(usage: Any) -> VlmUsage:
    if usage is None:
        return VlmUsage(
            input_tokens=0, output_tokens=0, thinking_tokens=0, cost_usd=None
        )
    details = usage.completion_tokens_details
    reasoning_tokens = int(details.reasoning_tokens or 0) if details is not None else 0
    cost = usage.model_extra.get("cost") if usage.model_extra else None
    # Cache reads and writes, both within prompt_tokens; None when not reported.
    prompt_details = usage.prompt_tokens_details
    cached_tokens: int | None = None
    cache_write_tokens: int | None = None
    if prompt_details is not None:
        cached_tokens = int(prompt_details.cached_tokens or 0)
        extra = prompt_details.model_extra or {}
        if extra.get("cache_write_tokens") is not None:
            cache_write_tokens = int(extra["cache_write_tokens"])
    return VlmUsage(
        input_tokens=int(usage.prompt_tokens or 0),
        output_tokens=int(usage.completion_tokens or 0),
        thinking_tokens=reasoning_tokens,
        cost_usd=float(cost) if cost is not None else None,
        cached_tokens=cached_tokens,
        cache_creation_tokens=cache_write_tokens,
    )

import base64
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any


from egoreality.providers.base import (
    FrameSequence,
    RawGeneration,
    ResponseSchema,
    VlmClient,
    VlmUsage,
    strict_json_schema,
    text_delta_sink,
)
from egoreality.providers.pricing import estimate_cost_usd
from egoreality.errors import ErrorCode, NonRetryableError, RetryableError

if TYPE_CHECKING:
    from openai.types.responses import Response

    from openai import AsyncOpenAI


class OpenAIVlmClient(VlmClient):
    provider = "openai"

    def __init__(
        self,
        *,
        model: str,
        api_key: str,
        base_url: str | None = None,
        reasoning_effort: str | None = None,
        store: bool | None = None,
        request_headers: Mapping[str, str] | None = None,
        cache_frames: bool = False,
    ):
        from openai import AsyncOpenAI

        self.model = model
        # Requests that repeat the same frames (for example several repairs of
        # one clip) can read them from OpenAI's prompt cache. An explicit
        # breakpoint after the frames keeps the changing prompt out of the
        # cached prefix and is never written to the cache itself.
        self.cache_frames = cache_frames
        self.reasoning_effort = reasoning_effort
        self.store = store
        self.request_headers = (
            dict(request_headers) if request_headers is not None else None
        )
        # Disable the SDK's own transient retry so 429/5xx propagate to
        # VlmClient.generate -> the stage's rate limiter observes the throttle.
        self._client: "AsyncOpenAI" = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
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
        # The cached prefix must be instructions + frames, so the prompt must
        # follow the frames. Below 1,024 tokens OpenAI does not cache anyway.
        cache_frames = (
            self.cache_frames
            and isinstance(media, FrameSequence)
            and bool(media.frames)
            and prompt_last
        )
        if media is None:
            content: list[dict[str, object]] = (
                [] if prompt_last else [{"type": "input_text", "text": prompt}]
            )
        elif isinstance(media, FrameSequence):
            content = _frame_content(
                media,
                prompt,
                prompt_last=prompt_last,
                cache_breakpoint=cache_frames,
            )
        else:
            raise NonRetryableError(
                "openai vlm client only accepts frame sequences",
                code=ErrorCode.INVALID_ARGUMENT,
            )
        if media is None and prompt_last:
            content.append({"type": "input_text", "text": prompt})

        if response_schema is None:
            text_format: dict[str, Any] = {"type": "json_object"}
        else:
            text_format = {
                "type": "json_schema",
                "name": response_schema.__name__,
                "strict": True,
                "schema": strict_json_schema(response_schema),
            }
        request_kwargs: dict[str, Any] = {
            "model": model,
            "input": [{"role": "user", "content": content}],
            "text": {"format": text_format},
        }
        if self.store is not None:
            request_kwargs["store"] = self.store
        if self.request_headers is not None:
            request_kwargs["extra_headers"] = self.request_headers
        if self.reasoning_effort is not None:
            request_kwargs["reasoning"] = {"effort": self.reasoning_effort}
        if self.reasoning_effort is None or self.provider == "alicloud":
            request_kwargs["temperature"] = temperature
        if system_instruction is not None:
            request_kwargs["instructions"] = system_instruction
        if max_output_tokens is not None:
            request_kwargs["max_output_tokens"] = max_output_tokens
        if cache_frames:
            # Explicit mode: lookups and writes happen only at our breakpoint,
            # so the per-request prompt after it is never billed as a write.
            request_kwargs["extra_body"] = {
                "prompt_cache_options": {"mode": "explicit"}
            }

        response = await self._respond(request_kwargs)
        # status is optional, and compatible endpoints may omit it; only an
        # explicit non-completed status (e.g. incomplete) is unfinished.
        unfinished = response.status is not None and response.status != "completed"

        # A failed response carries the provider's reason; keep it, since the
        # text is empty and nothing else says why.
        error = getattr(response, "error", None)
        reason = "provider response did not finish normally"
        if error is not None:
            reason += (
                f" ({getattr(error, 'code', None)}: {getattr(error, 'message', None)})"
            )
        return RawGeneration(
            text=(response.output_text or "").strip(),
            usage=_extract_usage(response.usage, model, provider=self.provider),
            incomplete_reason=reason if unfinished else None,
            # OpenAI's own reason, e.g. max_output_tokens or content_filter.
            finish_reason=_incomplete_reason(response) if unfinished else None,
        )

    async def _respond(self, request_kwargs: dict[str, Any]) -> "Response":
        """The final response. Streams when the request has an ``on_text_delta``
        callback, passing it each piece of answer text."""
        from openai.types.responses import (
            ResponseCompletedEvent,
            ResponseFailedEvent,
            ResponseIncompleteEvent,
            ResponseTextDeltaEvent,
        )

        sink = text_delta_sink()
        if sink is None:
            return await self._client.responses.create(**request_kwargs)
        stream = await self._client.responses.create(**request_kwargs, stream=True)
        final: "Response | None" = None
        async for event in stream:
            if isinstance(event, ResponseTextDeltaEvent):
                sink(event.delta)
            elif isinstance(
                event,
                ResponseCompletedEvent | ResponseIncompleteEvent | ResponseFailedEvent,
            ):
                final = event.response
        if final is None:
            raise RetryableError(
                "the response stream ended without a final response",
                code=ErrorCode.INTERNAL,
            )
        return final

    async def close(self) -> None:
        await self._client.close()


def _frame_content(
    media: FrameSequence,
    prompt: str,
    *,
    prompt_last: bool = False,
    cache_breakpoint: bool = False,
) -> list[dict[str, Any]]:
    prompt_part: dict[str, Any] = {"type": "input_text", "text": prompt}
    content: list[dict[str, Any]] = [] if prompt_last else [prompt_part]
    for frame in media.frames:
        if frame.label is not None:
            content.append({"type": "input_text", "text": frame.label})
        content.append(
            {
                "type": "input_image",
                "image_url": _image_data_uri(frame.jpeg_bytes, frame.mime_type),
            }
        )
    if cache_breakpoint:
        content.append(
            {
                "type": "input_text",
                "text": "End of timestamped visual evidence.",
                "prompt_cache_breakpoint": {"mode": "explicit"},
            }
        )
    if prompt_last:
        content.append(prompt_part)
    return content


def _image_data_uri(image_bytes: bytes, mime_type: str) -> str:
    return f"data:{mime_type};base64," + base64.b64encode(image_bytes).decode("ascii")


def _extract_usage(usage: Any, model: str, *, provider: str = "openai") -> VlmUsage:
    if usage is None:
        return VlmUsage(
            input_tokens=0, output_tokens=0, thinking_tokens=0, cost_usd=None
        )
    details = usage.output_tokens_details
    reasoning_tokens = int(details.reasoning_tokens or 0) if details is not None else 0
    input_tokens = int(usage.input_tokens or 0)
    output_tokens = int(usage.output_tokens or 0)
    input_details = (
        usage.input_tokens_details if hasattr(usage, "input_tokens_details") else None
    )
    cached_tokens: int | None = None
    if input_details is not None and hasattr(input_details, "cached_tokens"):
        cached_tokens = int(input_details.cached_tokens or 0)
    # Reported only for explicit-cache writes; reads (cached_tokens) exclude them.
    cache_write_tokens: int | None = None
    if input_details is not None and hasattr(input_details, "cache_write_tokens"):
        cache_write_tokens = int(input_details.cache_write_tokens or 0)
    # Responses API output_tokens already include reasoning tokens; billing
    # them again as thinking would double-count.
    cost_usd, basis = estimate_cost_usd(
        provider,
        model,
        input_tokens,
        output_tokens,
        0,
        cached_tokens=cached_tokens or 0,
        cache_write_tokens=cache_write_tokens or 0,
    )
    return VlmUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        thinking_tokens=reasoning_tokens,
        cost_usd=cost_usd,
        cached_tokens=cached_tokens,
        cache_creation_tokens=cache_write_tokens,
        cost_basis=basis,
    )


def _incomplete_reason(response: "Response") -> str | None:
    """Why OpenAI stopped a response early, when it says."""
    details = (
        response.incomplete_details if hasattr(response, "incomplete_details") else None
    )
    return details.reason if details is not None else None

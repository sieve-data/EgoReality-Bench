import base64
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Protocol, cast

import pydantic

from egoreality.providers.base import (
    FrameSequence,
    RawGeneration,
    ResponseSchema,
    VlmUsage,
    strict_json_schema,
    extract_provider_status_code,
    text_delta_sink,
)
from egoreality.providers.openai import OpenAIVlmClient
from egoreality.providers.pricing import (
    estimate_cost_usd,
)
from egoreality.errors import ErrorCode, NonRetryableError, RetryableError


ALICLOUD_BASE_URL = "https://dashscope-us.aliyuncs.com/compatible-mode/v1"
ALICLOUD_REQUEST_HEADERS = {
    "X-DashScope-LoggingConsent": "none",
    "X-DashScope-DataInspection": '{"input":"disable","output":"disable"}',
}


class _ChatMessage(Protocol):
    content: str | None


class _ChatChoice(Protocol):
    message: _ChatMessage
    finish_reason: str | None


class _ChatDelta(Protocol):
    content: str | None


class _ChatChunkChoice(Protocol):
    delta: _ChatDelta
    finish_reason: str | None


class _ChatUsage(Protocol):
    prompt_tokens: int | None
    completion_tokens: int | None
    prompt_tokens_details: "_ChatPromptTokensDetails | None"
    completion_tokens_details: "_ChatCompletionTokensDetails | None"


class _ChatPromptTokensDetails(Protocol):
    cached_tokens: int | None
    cache_creation_input_tokens: int | None


class _ChatCompletionTokensDetails(Protocol):
    reasoning_tokens: int | None


class _ChatResponse(Protocol):
    choices: list[_ChatChoice]
    usage: _ChatUsage | None


class _ChatChunk(Protocol):
    choices: list[_ChatChunkChoice]
    usage: _ChatUsage | None


class _ChatStream(Protocol):
    def __aiter__(self) -> AsyncIterator[_ChatChunk]: ...


class _ChatCompletionsResource(Protocol):
    async def create(self, **kwargs: object) -> _ChatResponse | _ChatStream: ...


class AlicloudVlmClient(OpenAIVlmClient):
    provider = "alicloud"

    def __init__(
        self,
        *,
        model: str,
        api_key: str,
        base_url: str = ALICLOUD_BASE_URL,
        reasoning_effort: str | None = None,
        structured_chat: bool = False,
    ):
        # Send structured requests through Chat Completions, as qwen3.8-flash
        # always does, instead of the Responses API.
        self.structured_chat = structured_chat
        super().__init__(
            model=model,
            api_key=api_key,
            base_url=base_url,
            reasoning_effort=reasoning_effort,
            store=False,
            request_headers=ALICLOUD_REQUEST_HEADERS,
        )

    def _map_provider_error(
        self, exc: Exception, *, model: str | None = None
    ) -> NonRetryableError | RetryableError:
        # Model Studio reports its media-download timeout as InvalidParameter/400.
        # Other 400s still represent invalid requests and must remain terminal.
        if (
            extract_provider_status_code(exc) == 400
            and "download multimodal file timed out" in str(exc).lower()
        ):
            return RetryableError(
                "Alibaba Cloud media download timed out",
                code=ErrorCode.INTERNAL,
                extra={
                    "model": model or self.model,
                    "status_code": 400,
                    "error": str(exc),
                },
            )
        return super()._map_provider_error(exc, model=model)

    async def _generate_raw(
        self,
        *,
        media: FrameSequence | None,
        prompt: str,
        system_instruction: str | None,
        response_schema: ResponseSchema,
        temperature: float,
        model: str,
        max_output_tokens: int | None,
        prompt_last: bool,
    ) -> RawGeneration:
        # The configured Qwen Flash and explicit Chat Completions route use
        # the same structured request transport as the benchmark runs.
        if (
            model == "qwen3.8-flash" or self.structured_chat
        ) and response_schema is not None:
            return await self._generate_chat_raw(
                media=media,
                prompt=prompt,
                system_instruction=system_instruction,
                response_schema=response_schema,
                temperature=temperature,
                model=model,
                max_output_tokens=max_output_tokens,
                prompt_last=prompt_last,
            )
        # Model Studio accepts the Responses API text.format field but some Qwen
        # models do not consistently enforce it. Repeat the schema in the prompt
        # so stage contracts remain portable across Qwen versions.
        if response_schema is not None:
            prompt = _prompt_with_schema(prompt, response_schema)
        raw = await super()._generate_raw(
            media=media,
            prompt=prompt,
            system_instruction=system_instruction,
            response_schema=response_schema,
            temperature=temperature,
            model=model,
            max_output_tokens=max_output_tokens,
            prompt_last=prompt_last,
        )
        return replace(raw, text=_strip_json_fences(raw.text))

    async def _generate_chat_raw(
        self,
        *,
        media: FrameSequence | None,
        prompt: str,
        system_instruction: str | None,
        response_schema: ResponseSchema,
        temperature: float,
        model: str,
        max_output_tokens: int | None,
        prompt_last: bool,
    ) -> RawGeneration:
        if response_schema is None:
            prompt = (
                f"{prompt}\n\nReturn exactly one valid JSON object. Do not use "
                "Markdown fences or include text outside the JSON object."
            )
        else:
            prompt = _prompt_with_schema(prompt, response_schema)

        messages: list[dict[str, object]] = []
        if system_instruction is not None:
            messages.append({"role": "system", "content": system_instruction})
        content = _chat_content(
            media,
            prompt,
            prompt_last=prompt_last,
        )
        messages.append({"role": "user", "content": content})
        request_kwargs: dict[str, object] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "store": False,
            "extra_headers": ALICLOUD_REQUEST_HEADERS,
        }
        if response_schema is None or media is not None:
            # Alibaba silently downgrades multimodal json_schema to json_object.
            # Request the supported mode explicitly.
            request_kwargs["response_format"] = {"type": "json_object"}
        else:
            request_kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": response_schema.__name__,
                    "strict": True,
                    "schema": strict_json_schema(response_schema),
                },
            }
        if self.reasoning_effort is not None:
            request_kwargs["extra_body"] = {"reasoning_effort": self.reasoning_effort}
        if max_output_tokens is not None:
            request_kwargs["max_completion_tokens"] = max_output_tokens

        # Stream when the caller requests text deltas.
        sink = text_delta_sink()
        if sink is not None:
            request_kwargs["stream"] = True
            request_kwargs["stream_options"] = {"include_usage": True}
        response_or_stream = await cast(
            _ChatCompletionsResource, self._client.chat.completions
        ).create(**request_kwargs)
        if sink is not None:
            text_parts: list[str] = []
            usage: _ChatUsage | None = None
            stream_finish: str | None = None
            answered = False
            async for chunk in cast(_ChatStream, response_or_stream):
                for chunk_choice in chunk.choices:
                    answered = True
                    if chunk_choice.delta.content is not None:
                        text_parts.append(chunk_choice.delta.content)
                        if sink is not None:
                            sink(chunk_choice.delta.content)
                    if chunk_choice.finish_reason is not None:
                        stream_finish = chunk_choice.finish_reason
                if chunk.usage is not None:
                    usage = chunk.usage
            return RawGeneration(
                text=_strip_json_fences("".join(text_parts)),
                usage=_extract_chat_usage(
                    usage,
                    model,
                    provider=self.provider,
                ),
                incomplete_reason=(
                    None
                    if answered and stream_finish in (None, "stop")
                    else "Qwen response did not finish normally"
                ),
                finish_reason=stream_finish,
            )

        response = cast(_ChatResponse, response_or_stream)
        choice = response.choices[0] if response.choices else None
        text = (choice.message.content or "") if choice is not None else ""
        return RawGeneration(
            text=_strip_json_fences(text),
            usage=_extract_chat_usage(
                response.usage,
                model,
                provider=self.provider,
            ),
            # A missing finish_reason is not evidence of an early stop; only no
            # choice or an explicit non-stop reason (e.g. length) is.
            incomplete_reason=(
                None
                if choice is not None and choice.finish_reason in (None, "stop")
                else "Qwen response did not finish normally"
            ),
            # Qwen's own reason, e.g. length or content_filter.
            finish_reason=choice.finish_reason if choice is not None else None,
        )


def _chat_content(
    media: FrameSequence | None,
    prompt: str,
    *,
    prompt_last: bool,
) -> list[dict[str, object]]:
    prompt_part: dict[str, object] = {"type": "text", "text": prompt}
    content = [] if prompt_last else [prompt_part]
    if isinstance(media, FrameSequence):
        for frame in media.frames:
            if frame.label is not None:
                content.append({"type": "text", "text": frame.label})
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": _data_uri(frame.jpeg_bytes, frame.mime_type)},
                }
            )
    if prompt_last:
        content.append(prompt_part)
    return content


def _data_uri(payload: bytes, mime_type: str) -> str:
    encoded = base64.b64encode(payload).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def _extract_chat_usage(
    usage: _ChatUsage | None,
    model: str,
    *,
    provider: str,
) -> VlmUsage:
    if usage is None:
        return VlmUsage(
            input_tokens=0,
            output_tokens=0,
            thinking_tokens=0,
            cost_usd=None,
        )
    input_tokens = int(usage.prompt_tokens or 0)
    output_tokens = int(usage.completion_tokens or 0)
    details = usage.prompt_tokens_details
    cached_tokens = (
        details.cached_tokens
        if details is not None and hasattr(details, "cached_tokens")
        else None
    )
    cache_creation_tokens = (
        details.cache_creation_input_tokens
        if details is not None and hasattr(details, "cache_creation_input_tokens")
        else None
    )
    thinking_tokens = 0
    if usage.completion_tokens_details is not None:
        thinking_tokens = int(usage.completion_tokens_details.reasoning_tokens or 0)
    # completion_tokens already include reasoning, so thinking is not billed twice.
    cost_usd, basis = estimate_cost_usd(
        provider,
        model,
        input_tokens,
        output_tokens,
        0,
        cached_tokens=cached_tokens or 0,
        cache_write_tokens=cache_creation_tokens or 0,
    )
    return VlmUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        thinking_tokens=thinking_tokens,
        cost_usd=cost_usd,
        cached_tokens=cached_tokens,
        cache_creation_tokens=cache_creation_tokens,
        cost_basis=basis,
    )


def _prompt_with_schema(prompt: str, response_schema: type[pydantic.BaseModel]) -> str:
    schema = json.dumps(strict_json_schema(response_schema), separators=(",", ":"))
    return (
        f"{prompt}\n\n"
        "OUTPUT CONTRACT: Return exactly one valid JSON object matching the JSON "
        "Schema below. The top-level value must be an object, not an array. Use "
        "JSON lowercase true/false/null. Do not use Markdown fences or include any "
        f"text outside the JSON object.\nJSON Schema: {schema}"
    )


def _strip_json_fences(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    stripped = stripped.removeprefix("```json").removeprefix("```").strip()
    return stripped.removesuffix("```").strip()

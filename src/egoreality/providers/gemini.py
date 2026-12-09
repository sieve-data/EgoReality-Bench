import copy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any


from egoreality.providers.base import (
    FrameSequence,
    RawGeneration,
    ResponseSchema,
    VlmClient,
    VlmUsage,
    extract_provider_status_code,
    text_delta_sink,
)
from egoreality.providers.google_genai_errors import (
    GOOGLE_GENAI_ERROR_SOURCE,
    GOOGLE_GENAI_ERROR_SOURCE_EXTRA_KEY,
    google_genai_error_is_retryable,
)
from egoreality.providers.pricing import estimate_cost_usd
from google.genai import Client as GenaiClient
from google.genai.errors import APIError
from google.genai.types import GenerateContentResponseUsageMetadata
from egoreality.errors import ErrorCode, NonRetryableError, RetryableError

if TYPE_CHECKING:
    from egoreality.providers.pool import ClientMeta, ClientPool
    from google.genai import types


GOOGLE_VERTEX_GENERATIVE_AI_ERROR_DOCS = (
    "https://cloud.google.com/vertex-ai/generative-ai/docs/model-reference/api-errors"
)


@dataclass(frozen=True)
class GeminiGenerationSettings:
    thinking_level: str
    seed: int
    max_output_tokens: int


async def _generate_content(
    client: GenaiClient,
    *,
    model: str,
    contents: "types.ContentListUnion",
    config: "types.GenerateContentConfig",
) -> "tuple[types.GenerateContentResponse, str | None]":
    """The response, and its whole text when streamed (None otherwise).

    Streams when the request has an ``on_text_delta`` callback, passing it each
    piece of answer text; the last chunk carries the usage and finish reason.
    """
    sink = text_delta_sink()
    if sink is None:
        return (
            await client.aio.models.generate_content(
                model=model, contents=contents, config=config
            ),
            None,
        )
    parts: list[str] = []
    last: "types.GenerateContentResponse | None" = None
    stream = await client.aio.models.generate_content_stream(
        model=model, contents=contents, config=config
    )
    async for chunk in stream:
        last = chunk
        piece = chunk.text
        if piece:
            parts.append(piece)
            sink(piece)
    if last is None:
        raise RetryableError(
            "the Gemini stream ended without a response", code=ErrorCode.INTERNAL
        )
    return last, "".join(parts)


@dataclass(frozen=True)
class GeminiHandle:
    """One Vertex client and location shared by related judge requests."""

    client: GenaiClient
    meta: "ClientMeta"


class GeminiVlmClient(VlmClient):
    generation_settings: GeminiGenerationSettings | None = None
    # Set on views from ``bound``; a plain client picks a handle per request.
    _handle: GeminiHandle | None = None
    _json_schema: bool = False
    _owns_pool: bool = True
    # Gemini's image/video understanding guidance is to place the text prompt
    # after the media; default every Gemini request to media-before-text.
    prompt_after_media = True

    def __init__(
        self,
        *,
        model: str,
        project: str | None = None,
        low_res_media: bool = False,
    ):
        from egoreality.providers.pool import ClientPool

        self.provider = "vertex"
        self.model = model
        self.low_res_media = low_res_media
        self._client_pool: "ClientPool | None" = ClientPool(
            mode="vertex", project=project
        )

    async def pin(self) -> GeminiHandle:
        """Choose one pooled client for a group of related requests."""
        if self._client_pool is None:
            raise RetryableError(
                "gemini client pool is closed", code=ErrorCode.INTERNAL
            )
        client, meta = await self._client_pool.get_client()
        return GeminiHandle(client, meta)

    def bound(
        self,
        handle: GeminiHandle,
        *,
        generation_settings: GeminiGenerationSettings | None = None,
        json_schema: bool = False,
    ) -> "GeminiVlmClient":
        """A view of this client for one request's settings.

        The view sends through ``handle`` and shares this client's pool, so
        concurrent requests with different settings never mutate shared state.
        ``json_schema`` sends the response model's
        own JSON schema (``response_json_schema``) instead of letting the SDK
        convert it. Closing a view does nothing.
        """
        view = copy.copy(self)
        view._handle = handle
        view.generation_settings = generation_settings
        view._json_schema = json_schema
        view._owns_pool = False
        return view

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
        from google.genai import types

        if self._client_pool is None:
            raise RetryableError(
                "gemini client pool is closed",
                code=ErrorCode.INTERNAL,
            )

        config_kwargs: dict[str, Any] = {
            "temperature": temperature,
            "response_mime_type": "application/json",
        }
        if response_schema is not None:
            if self._json_schema:
                config_kwargs["response_json_schema"] = (
                    response_schema.model_json_schema()
                )
            else:
                config_kwargs["response_schema"] = response_schema
        if system_instruction is not None:
            config_kwargs["system_instruction"] = system_instruction
        if max_output_tokens is not None:
            config_kwargs["max_output_tokens"] = max_output_tokens
        if self.generation_settings is not None:
            config_kwargs.pop("temperature")
            config_kwargs["seed"] = self.generation_settings.seed
            config_kwargs["max_output_tokens"] = (
                self.generation_settings.max_output_tokens
            )
        if self.low_res_media and hasattr(types, "MediaResolution"):
            config_kwargs["media_resolution"] = (
                types.MediaResolution.MEDIA_RESOLUTION_LOW
            )
        if self.generation_settings is not None:
            if "thinking_level" not in types.ThinkingConfig.model_fields:
                raise NonRetryableError(
                    "installed Gemini SDK cannot set the requested thinking level",
                    code=ErrorCode.INVALID_CONFIG,
                )
            config_kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_level=types.ThinkingLevel(
                    self.generation_settings.thinking_level
                )
            )
        if self._handle is not None:
            client, meta = self._handle.client, self._handle.meta
        else:
            client, meta = await self._client_pool.get_client()
        contents = _build_contents(
            media,
            prompt,
            prompt_last=prompt_last,
        )
        try:
            response, streamed_text = await _generate_content(
                client,
                model=model,
                contents=contents,
                config=types.GenerateContentConfig(**config_kwargs),
            )
        except Exception as exc:
            status_code = extract_provider_status_code(exc)
            if status_code is not None:
                await self._client_pool.record_status(meta, status_code)
            raise
        await self._client_pool.record_status(meta, 200)

        raw_text = (
            streamed_text if streamed_text is not None else (response.text or "")
        ).strip()
        usage = usage_from_metadata(
            response.usage_metadata, self.provider, model, region=meta.location
        )
        # Test doubles and older SDK responses may carry no candidates.
        candidates = response.candidates if hasattr(response, "candidates") else None
        finish_reason = candidates[0].finish_reason if candidates else None
        finish_reason_name = finish_reason.name if finish_reason is not None else None
        if not candidates:
            # A blocked prompt yields no candidates; its reason is on the prompt.
            feedback = (
                response.prompt_feedback
                if hasattr(response, "prompt_feedback")
                else None
            )
            if feedback is not None and feedback.block_reason is not None:
                finish_reason_name = "PROMPT_BLOCKED_" + feedback.block_reason.name
        response_model_version = vars(response).get("model_version")
        return RawGeneration(
            text=raw_text,
            usage=usage,
            provider_model_id=(
                response_model_version.strip()
                if isinstance(response_model_version, str)
                and response_model_version.strip()
                else None
            ),
            finish_reason=finish_reason_name,
            incomplete_reason=(
                "Gemini did not finish the structured response"
                if self.generation_settings is not None
                and (
                    not response.candidates
                    or response.candidates[0].finish_reason != types.FinishReason.STOP
                )
                else None
            ),
        )

    def _map_provider_error(
        self,
        exc: Exception,
        *,
        model: str | None = None,
    ) -> NonRetryableError | RetryableError:
        resolved_model = model or self.model
        status_code = extract_provider_status_code(exc)
        provider_reason = _provider_error_message(exc)
        if status_code == 400 and google_genai_error_is_retryable(exc):
            return RetryableError(
                "Gemini provider rejected a retryable request",
                code=ErrorCode.INTERNAL,
                extra={
                    "model": resolved_model,
                    "status_code": status_code,
                    "error": str(exc),
                    "provider_reason": provider_reason,
                    "error_docs": GOOGLE_VERTEX_GENERATIVE_AI_ERROR_DOCS,
                    GOOGLE_GENAI_ERROR_SOURCE_EXTRA_KEY: GOOGLE_GENAI_ERROR_SOURCE,
                },
            )
        mapped = super()._map_provider_error(exc, model=model)
        if mapped.extra is None:
            mapped.extra = {}
        mapped.extra = mapped.extra | {
            GOOGLE_GENAI_ERROR_SOURCE_EXTRA_KEY: GOOGLE_GENAI_ERROR_SOURCE,
            "provider_reason": provider_reason,
            "error_docs": GOOGLE_VERTEX_GENERATIVE_AI_ERROR_DOCS,
        }
        return mapped

    async def close(self) -> None:
        if self._client_pool is None or not self._owns_pool:
            return
        await self._client_pool.close()
        self._client_pool = None


def usage_from_metadata(
    usage_metadata: GenerateContentResponseUsageMetadata | None,
    provider: str,
    model: str,
    *,
    region: str | None = None,
) -> VlmUsage:
    """Read Gemini token counts and price them, including cached-content reads.

    prompt_token_count includes cached tokens; candidates exclude thinking.
    """
    if usage_metadata is None:
        return VlmUsage(
            input_tokens=0,
            output_tokens=0,
            thinking_tokens=0,
            cost_usd=None,
            cost_basis=None,
        )
    input_tokens = int(usage_metadata.prompt_token_count or 0)
    output_tokens = int(usage_metadata.candidates_token_count or 0)
    thinking_tokens = int(usage_metadata.thoughts_token_count or 0)
    # Gemini omits the cached count when nothing was read from a cache.
    reported_cached = (
        int(usage_metadata.cached_content_token_count or 0)
        if hasattr(usage_metadata, "cached_content_token_count")
        else 0
    )
    cost_usd, basis = estimate_cost_usd(
        provider,
        model,
        input_tokens,
        output_tokens,
        thinking_tokens,
        cached_tokens=reported_cached,
        region=region,
    )
    return VlmUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        thinking_tokens=thinking_tokens,
        cost_usd=cost_usd,
        cached_tokens=reported_cached,
        cost_basis=basis,
    )


def _build_contents(
    media: "FrameSequence | None",
    prompt: str,
    *,
    prompt_last: bool = False,
) -> list[Any]:
    # Keep frame ordering stable; prompt_last controls instruction placement.
    parts: list[Any] = []
    if not prompt_last:
        parts.append(prompt)
    if media is not None:
        parts.extend(_frame_parts(media))
    if prompt_last:
        parts.append(prompt)
    return parts


def _provider_error_message(exc: Exception) -> str:
    if isinstance(exc, APIError) and isinstance(exc.message, str) and exc.message:
        return exc.message
    return str(exc)


def _frame_parts(media: FrameSequence) -> list[Any]:
    from google.genai import types

    parts: list[Any] = []
    for frame in media.frames:
        if frame.label is not None:
            parts.append(types.Part.from_text(text=f"\n\n{frame.label}\n"))
        parts.append(
            types.Part.from_bytes(data=frame.jpeg_bytes, mime_type=frame.mime_type)
        )
    return parts

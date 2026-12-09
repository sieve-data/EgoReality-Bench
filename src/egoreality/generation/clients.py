"""The shared ``egoreality.providers`` client for each configuration's route."""

import asyncio
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, cast, runtime_checkable

from egoreality.providers.alicloud import AlicloudVlmClient
from egoreality.providers.base import VlmClient, VlmUsage
from egoreality.providers.gemini import GeminiVlmClient
from egoreality.providers.openai import OpenAIVlmClient
from egoreality.providers.openrouter import OpenRouterVlmClient
import os

from egoreality.generation.config import DirectConfig, Route

if TYPE_CHECKING:
    import httpx


@dataclass(frozen=True)
class Credentials:
    keys: dict[Route, str]
    vertex_project: str | None


async def load_credentials(
    routes: set[Route],
    *,
    vertex_project: str | None,
) -> Credentials:
    """API keys for the routes in use; Vertex uses application-default credentials."""
    names = {
        "openai": "OPENAI_API_KEY",
        "openrouter": "OPENROUTER_API_KEY",
        "alicloud": "ALICLOUD_API_KEY",
    }
    keys: dict[Route, str] = {}
    for route in sorted(routes):
        if route in names:
            value = os.environ.get(names[route])
            if not value:
                raise ValueError(f"missing environment variable {names[route]}")
            keys[route] = value
    return Credentials(keys, vertex_project or os.environ.get("GOOGLE_CLOUD_PROJECT"))


def make_client(
    config: DirectConfig,
    credentials: Credentials,
    *,
    tap: "GenerationTap | None" = None,
) -> VlmClient:
    """Create one provider client per clip."""
    if config.route == "vertex":
        return GeminiVlmClient(
            model=config.model,
            project=credentials.vertex_project,
            low_res_media=config.low_res_media,
        )
    key = credentials.keys[config.route]
    if config.route == "openai":
        client: OpenAIVlmClient | OpenRouterVlmClient | AlicloudVlmClient = (
            OpenAIVlmClient(
                model=config.model,
                api_key=key,
                reasoning_effort=config.reasoning_effort,
                cache_frames=config.cache_frames,
            )
        )
    elif config.route == "openrouter":
        client = OpenRouterVlmClient(
            model=config.model,
            api_key=key,
            provider_order=config.provider_order,
            frame_cache_ttl=config.frame_cache_ttl if config.cache_frames else None,
        )
    else:
        client = AlicloudVlmClient(
            model=config.model, api_key=key, structured_chat=config.alicloud_chat
        )
    # The OpenAI SDK's default 10-minute read timeout would cut off a long
    # non-streaming answer; the generator enforces its own wall-clock limit.
    client._client = client._client.with_options(timeout=config.request_timeout_s)  # pyright: ignore[reportPrivateUsage]
    sampling = Sampling(top_p=config.top_p, top_k=config.top_k)
    if sampling.active or tap is not None:
        client._client = SampledOpenAI(client._client, sampling, tap)  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return client


OPENROUTER_GENERATION_URL = "https://openrouter.ai/api/v1/generation"


class GenerationTap:
    """The id of the OpenRouter generation a clip's current request started.

    A request the generator stops (timeout, stall, loop, runaway) is cancelled
    before the provider reports its usage, though OpenRouter still charges for
    it. With the id, ``stopped_usage`` reads the charge from OpenRouter's
    generation record instead of leaving the request at $0. One tap per clip:
    a clip's requests run one at a time, and each new request clears the id.
    """

    def __init__(
        self,
        api_key: str,
        *,
        lookups: int = 6,
        wait_s: float = 5.0,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
        transport: "httpx.AsyncBaseTransport | None" = None,
    ) -> None:
        self.api_key = api_key
        self._transport = transport
        self.generation_id: str | None = None
        self._lookups = lookups
        self._wait_s = wait_s
        self._sleep = sleep

    def start(self) -> None:
        self.generation_id = None

    def note(self, generation_id: object) -> None:
        if self.generation_id is None and isinstance(generation_id, str):
            self.generation_id = generation_id

    def wrap(self, result: object) -> object:
        """A streamed answer whose chunks name the generation as they arrive."""
        if isinstance(result, AsyncIterable):
            return _TappedStream(cast(AsyncIterable[object], result), self)
        if isinstance(result, _Identified):
            self.note(result.id)
        return result

    async def stopped_usage(self) -> VlmUsage | None:
        """The stopped request's tokens and charge from OpenRouter, or None when
        no generation id arrived or OpenRouter has no record of it."""
        generation_id, self.generation_id = self.generation_id, None
        if generation_id is None:
            return None
        import httpx

        async with httpx.AsyncClient(timeout=30, transport=self._transport) as http:
            for attempt in range(self._lookups):
                response = await http.get(
                    OPENROUTER_GENERATION_URL,
                    params={"id": generation_id},
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
                if response.status_code == 200:
                    return _generation_usage(response.json())
                if response.status_code != 404:
                    return None
                # The record appears shortly after the generation ends.
                await self._sleep(self._wait_s * (attempt + 1))
        return None


def _generation_usage(payload: object) -> VlmUsage | None:
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return None
    record = cast(dict[str, object], data)

    def count(*names: str) -> int:
        for name in names:
            value = record.get(name)
            if isinstance(value, int | float):
                return int(value)
        return 0

    cost = record.get("total_cost")
    return VlmUsage(
        input_tokens=count("native_tokens_prompt", "tokens_prompt"),
        # Reasoning is billed as output; OpenRouter counts it in completion tokens.
        output_tokens=count("native_tokens_completion", "tokens_completion"),
        thinking_tokens=0,
        cost_usd=float(cost) if isinstance(cost, int | float) else None,
        cached_tokens=count("native_tokens_cached") or None,
    )


@runtime_checkable
class _Identified(Protocol):
    """An SDK response or stream chunk; OpenRouter's ids name the generation."""

    @property
    def id(self) -> object: ...


class _TappedStream:
    def __init__(self, inner: AsyncIterable[object], tap: GenerationTap) -> None:
        self._inner = inner
        self._tap = tap

    def __aiter__(self) -> AsyncIterator[object]:
        return self._chunks()

    async def _chunks(self) -> AsyncIterator[object]:
        async for chunk in self._inner:
            if isinstance(chunk, _Identified):
                self._tap.note(chunk.id)
            yield chunk


@dataclass(frozen=True)
class Sampling:
    """Nucleus and top-k sampling the provider clients do not send themselves.

    ``top_p`` is a standard Chat Completions and Responses field; ``top_k`` is
    not, so it goes in ``extra_body`` (OpenRouter and Alibaba Model Studio both
    read it there), merged with any extra body the client already sends.
    """

    top_p: float | None
    top_k: int | None

    @property
    def active(self) -> bool:
        return self.top_p is not None or self.top_k is not None

    def apply(self, request: Mapping[str, object]) -> dict[str, object]:
        out = dict(request)
        if self.top_p is not None:
            out["top_p"] = self.top_p
        if self.top_k is not None:
            extra = out.get("extra_body")
            body: dict[str, object] = (
                {str(k): v for k, v in extra.items()}
                if isinstance(extra, Mapping)
                else {}
            )
            body["top_k"] = self.top_k
            out["extra_body"] = body
        return out


class _SampledResource:
    """One SDK resource whose ``create`` requests carry the sampling, and whose
    answers name their generation to the tap, when there is one."""

    def __init__(
        self,
        create: Callable[..., Awaitable[object]],
        sampling: Sampling,
        tap: GenerationTap | None = None,
    ) -> None:
        self._create = create
        self._sampling = sampling
        self._tap = tap

    async def create(self, **request: object) -> object:
        if self._tap is not None:
            self._tap.start()
        result = await self._create(**self._sampling.apply(request))
        return self._tap.wrap(result) if self._tap is not None else result


class _Create(Protocol):
    @property
    def create(self) -> Callable[..., Awaitable[object]]: ...


class _Chat(Protocol):
    @property
    def completions(self) -> _Create: ...


class _OpenAIClient(Protocol):
    """The part of ``AsyncOpenAI`` the provider clients use."""

    @property
    def chat(self) -> _Chat: ...

    @property
    def responses(self) -> _Create: ...

    def close(self) -> Awaitable[None]: ...


class _SampledChat:
    def __init__(self, completions: _SampledResource) -> None:
        self.completions = completions


class SampledOpenAI:
    """Stands in for the ``AsyncOpenAI`` client inside an ``egoreality.providers``
    client, so that its Chat Completions and Responses requests carry
    ``top_p``/``top_k`` without changing the provider clients. Those clients use
    only ``chat.completions.create``, ``responses.create`` and ``close``."""

    def __init__(
        self,
        inner: _OpenAIClient,
        sampling: Sampling,
        tap: GenerationTap | None = None,
    ) -> None:
        self._inner = inner
        self.chat = _SampledChat(
            _SampledResource(inner.chat.completions.create, sampling, tap)
        )
        self.responses = _SampledResource(inner.responses.create, sampling, tap)

    async def close(self) -> None:
        await self._inner.close()

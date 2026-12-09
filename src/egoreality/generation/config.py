"""One direct-generation configuration: the model, its route, and request rules.

A configuration is one experiment. Every setting that can change an answer is
part of it, so two experiments with the same configuration hash are runs of the
same thing.
"""

import json
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator
from egoreality.taxonomy.records import StrictModel, digest

from egoreality.generation.oracle import (
    CONDITIONS,
    condition_slug,
)
from egoreality.generation.prompting import (
    oracle_text_digest,
    prompt_text_digest,
)

# Bumped when the generation loop changes in a way that can change answers.
# /3: a repair round also asks again the held-back fields its targets require.
GENERATOR_VERSION = "ego-taxonomy-direct/3"

type Route = Literal["openai", "openrouter", "vertex", "alicloud"]

# Routes whose requests can carry top_p and top_k (see clients.SampledOpenAI).
SAMPLING_ROUTES: frozenset[Route] = frozenset({"openrouter", "alicloud"})


class Pricing(StrictModel):
    """Published list prices, USD per million tokens, with where they came from."""

    input_per_million: float = Field(ge=0)
    output_per_million: float = Field(ge=0)
    long_context_above_input_tokens: int | None = Field(default=None, gt=0)
    long_context_input_per_million: float | None = Field(default=None, ge=0)
    long_context_output_per_million: float | None = Field(default=None, ge=0)
    # Cache reads and writes, both part of the request's input tokens. None
    # prices them as ordinary input.
    cached_input_per_million: float | None = Field(default=None, ge=0)
    cache_write_per_million: float | None = Field(default=None, ge=0)
    source: str = Field(min_length=1)
    checked: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")

    @model_validator(mode="after")
    def _long_context_complete(self) -> Self:
        parts = (
            self.long_context_above_input_tokens,
            self.long_context_input_per_million,
            self.long_context_output_per_million,
        )
        if any(p is not None for p in parts) and any(p is None for p in parts):
            raise ValueError("a long-context tier needs its threshold and both rates")
        return self

    def cost_usd(
        self,
        input_tokens: int,
        billed_output_tokens: int,
        *,
        cached_tokens: int = 0,
        cache_write_tokens: int = 0,
    ) -> float:
        """One request's cost. Cache reads and writes are within input_tokens;
        output includes reasoning tokens, which every provider bills at the
        output rate. Our requests stay below every long-context threshold, so
        the cache rates have no long-context tier."""
        rate_in, rate_out = self.input_per_million, self.output_per_million
        if (
            self.long_context_above_input_tokens is not None
            and self.long_context_input_per_million is not None
            and self.long_context_output_per_million is not None
            and input_tokens > self.long_context_above_input_tokens
        ):
            rate_in = self.long_context_input_per_million
            rate_out = self.long_context_output_per_million
        cached = min(cached_tokens, input_tokens)
        written = min(cache_write_tokens, input_tokens - cached)
        rate_cached = (
            self.cached_input_per_million
            if self.cached_input_per_million is not None
            else rate_in
        )
        rate_write = (
            self.cache_write_per_million
            if self.cache_write_per_million is not None
            else rate_in
        )
        return (
            (input_tokens - cached - written) * rate_in
            + cached * rate_cached
            + written * rate_write
            + billed_output_tokens * rate_out
        ) / 1e6


class OracleSpec(StrictModel):
    """An oracle condition: the fields whose reviewed records each request
    carries (see oracle.py)."""

    condition: str
    fields: tuple[str, ...]

    @model_validator(mode="after")
    def _known_condition(self) -> Self:
        expected = CONDITIONS.get(self.condition)
        if expected is None:
            raise ValueError(f"unknown oracle condition {self.condition!r}")
        if self.fields != expected:
            raise ValueError(
                f"oracle condition {self.condition!r} gives {list(expected)}"
            )
        return self

    @classmethod
    def of(cls, condition: str) -> "OracleSpec":
        if condition not in CONDITIONS:
            raise ValueError(f"unknown oracle condition {condition!r}")
        return cls(condition=condition, fields=CONDITIONS[condition])


class DirectConfig(StrictModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    route: Route
    model: str = Field(min_length=1)
    # Each model's full maximum; the response is never capped below it.
    max_output_tokens: int = Field(gt=0)
    # OpenRouter upstream provider slugs; requests go only to these, no fallback.
    provider_order: tuple[str, ...] = ()
    # OpenAI reasoning effort. The shared OpenAI client leaves temperature out
    # when an effort is set, which reasoning models require.
    reasoning_effort: str | None = None
    # Gemini's low media resolution (fewer tokens per frame).
    low_res_media: bool = False
    # Mark the end of the frames as a prompt-cache breakpoint, so repairs and
    # back-to-back trials read the frames from the provider's cache. OpenAI
    # and Anthropic (via OpenRouter) cache only marked prefixes; Gemini, Qwen,
    # xAI and Meta cache repeated prefixes on their own.
    cache_frames: bool = False
    # How long a marked OpenRouter cache lives. Anthropic's 5-minute cache
    # expires during a long answer, so repairs need "1h" (written at 2x the
    # input price, read at a small fraction of it).
    frame_cache_ttl: Literal["5m", "1h"] = "5m"
    temperature: float = Field(default=0.0, ge=0)
    # Nucleus and top-k sampling, sent only when set, for the routes whose
    # vendors recommend them alongside a temperature (openrouter, alicloud).
    # Vertex ignores sampling settings on Gemini 3.6 Flash and later, and
    # OpenAI reasoning models take none, so those routes reject them.
    top_p: float | None = Field(default=None, gt=0, le=1)
    top_k: int | None = Field(default=None, gt=0)
    # Limits on one request. Answers stream in, so a request is stopped when
    # it runs past request_timeout_s overall (set per model: the time to write
    # its full output budget at its measured speed, plus margin, between 30 and
    # 60 minutes), when no answer text arrives within first_token_timeout_s
    # (hidden reasoning sends none), when text stops arriving for
    # stall_timeout_s, or when the answer starts repeating itself. A stopped
    # request keeps every field it completed; one with none is retried up to
    # timeout_retries times, each counted.
    request_timeout_s: float = Field(default=1800, gt=0)
    first_token_timeout_s: float = Field(default=1200, gt=0)
    stall_timeout_s: float = Field(default=300, gt=0)
    loop_detection: bool = True
    # "prompt" sends the schema in the prompt with plain JSON mode from the
    # first request, instead of the provider's strict structured output; the
    # generator also switches to it when a provider rejects the strict schema.
    schema_mode: Literal["strict", "prompt"] = "strict"
    # Tell the next round when an answer wrote a field that could not be read
    # (and how the answer ended). Without it that round re-sends the previous
    # request unchanged, and a deterministic model repeats the same answer.
    unreadable_answer_feedback: bool = False
    timeout_retries: int = Field(default=1, ge=0, le=3)
    # Retries of a request the provider never answered (429, 5xx, network).
    transport_retries: int = Field(default=2, ge=0, le=5)
    # Same-model rounds that re-ask only the fields still missing or invalid.
    max_repair_rounds: int = Field(default=3, ge=0, le=10)
    # Further rounds, up to this many in all, run only while the round before
    # got at least one field accepted: a clip that is still converging (say,
    # one whose answers keep getting cut off) can finish, and one that is not
    # stops. 0 adds none.
    max_rounds_with_progress: int = Field(default=0, ge=0, le=10)
    # A clip still partial after its repair rounds is discarded and generated
    # again from scratch, up to this many more times; each discarded attempt is
    # kept under experiments/<id>/discarded/<run>/clips/<clip>/attempt-<n>/.
    fresh_starts: int = Field(default=0, ge=0, le=5)
    # Alibaba (route "alicloud"): send structured requests through Chat
    # Completions instead of the Responses API, as qwen3.8-flash always is.
    alicloud_chat: bool = False
    # Reviewed records for some fields, added to every request (oracle.py).
    oracle: OracleSpec | None = None
    pricing: Pricing

    @model_validator(mode="after")
    def _route_settings(self) -> Self:
        if self.provider_order and self.route != "openrouter":
            raise ValueError("provider_order applies only to the openrouter route")
        if self.low_res_media and self.route != "vertex":
            raise ValueError("low_res_media applies only to the vertex route")
        if self.reasoning_effort is not None and self.route != "openai":
            raise ValueError("reasoning_effort applies only to the openai route")
        if (self.top_p is not None or self.top_k is not None) and (
            self.route not in SAMPLING_ROUTES
        ):
            raise ValueError(
                "top_p and top_k apply only to the openrouter and alicloud routes"
            )
        if self.alicloud_chat and self.route != "alicloud":
            raise ValueError("alicloud_chat applies only to the alicloud route")
        if self.max_rounds_with_progress and (
            self.max_rounds_with_progress < self.max_repair_rounds
        ):
            raise ValueError(
                "max_rounds_with_progress counts every round, so it is at least max_repair_rounds"
            )
        if self.cache_frames and self.route not in ("openai", "openrouter"):
            raise ValueError(
                "cache_frames applies to the openai and openrouter routes; the "
                "others cache repeated prefixes on their own"
            )
        return self

    def config_hash(self) -> str:
        """Identity of everything that can change an answer."""
        config = self.model_dump(mode="json")
        # Settings added later are left out at their defaults, which is how
        # earlier configurations behaved, so those keep their identity (and
        # their experiments stay writable).
        for name, default in _ADDED_LATER.items():
            if config[name] == default:
                del config[name]
        identity: dict[str, object] = {
            "config": config,
            "direct_prompt": prompt_text_digest(),
            "generator": GENERATOR_VERSION,
        }
        # Only oracle configurations carry the oracle text, so others keep
        # their identity.
        if self.oracle is not None:
            identity["oracle_prompt"] = oracle_text_digest()
        return digest(identity)


# Settings added after the first experiments, with the default that matches them.
_ADDED_LATER: dict[str, object] = {
    "max_rounds_with_progress": 0,
    "schema_mode": "strict",
    "unreadable_answer_feedback": False,
    "top_p": None,
    "top_k": None,
    "fresh_starts": 0,
    "oracle": None,
    "alicloud_chat": False,
}


def load_config(path: Path) -> DirectConfig:
    return DirectConfig.model_validate(json.loads(path.read_text()))


def with_oracle(config: DirectConfig, condition: str) -> DirectConfig:
    """``config`` under an oracle condition: its own experiment, named
    ``<name>-oracle-<condition>``, otherwise the same settings."""
    if config.oracle is not None:
        raise ValueError(f"{config.name} already has an oracle condition")
    document = config.model_dump(mode="json")
    document["name"] = f"{config.name}-oracle-{condition_slug(condition)}"
    document["oracle"] = OracleSpec.of(condition).model_dump(mode="json")
    return DirectConfig.model_validate(document)

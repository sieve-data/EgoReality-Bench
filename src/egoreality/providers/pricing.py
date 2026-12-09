"""Token-cost estimates for benchmark models with recorded provider rates.

Generation uses the prices in its model configuration. These shared estimates
also account for evaluator usage. Unknown models remain unpriced. The retained
Gemini Flash and Qwen Flash rates are those used by the benchmark runs.
"""

import re
from dataclasses import dataclass
from decimal import Decimal

PRICES = {
    "alicloud": {
        "qwen3.8-flash": {"in": Decimal("1.13E-7"), "out": Decimal("3.82E-7")}
    },
    "vertex": {
        "gemini-3.7-flash": {"in": Decimal("7.5E-7"), "out": Decimal("0.00000375")}
    },
}

ALICLOUD_US_TIERED_PRICES = {}

CACHED_INPUT_PRICES = {"vertex": {"gemini-3.7-flash": Decimal("7.5E-8")}}

VERTEX_REGIONAL_MULTIPLIER = Decimal("1.1")
COST_BASIS_LIST_PRICE = "list_price"
COST_BASIS_CACHE_AWARE = "cache_aware_list_price"
COST_BASIS_NO_CACHE_DISCOUNT = "list_price_without_cache_discount"
COST_BASIS_UNPRICED = "unpriced"

DATED_MODEL_ID_SEGMENT = re.compile(r"-\d{4}-\d{2}-\d{2}(?=-us$|$)")


@dataclass(frozen=True)
class TokenRates:
    """Per-token USD rates. A None rate means no verified price exists."""

    input: Decimal
    output: Decimal
    cached_input: Decimal | None = None
    cache_write: Decimal | None = None


def model_token_rates(
    provider: str,
    model: str,
    *,
    input_tokens: int = 0,
    region: str | None = None,
) -> TokenRates | None:
    """Look up list rates. `region` matters only for Vertex non-global endpoints."""
    normalized_model = DATED_MODEL_ID_SEGMENT.sub("", model)
    rates = _model_rates(provider, normalized_model, input_tokens)
    if rates is None:
        return None
    cached = CACHED_INPUT_PRICES.get(provider, {}).get(normalized_model)
    write = None
    if provider == "vertex":
        write = rates["in"]  # Vertex bills cache creation as ordinary input.
    multiplier = (
        VERTEX_REGIONAL_MULTIPLIER
        if provider == "vertex" and region not in (None, "global")
        else Decimal(1)
    )

    def regional(value: Decimal | None) -> Decimal | None:
        return None if value is None else value * multiplier

    return TokenRates(
        input=rates["in"] * multiplier,
        output=rates["out"] * multiplier,
        cached_input=regional(cached),
        cache_write=regional(write),
    )


def compute_tokens_cost_usd(
    rates: TokenRates,
    *,
    input_tokens: int,
    output_tokens: int,
    thinking_tokens: int = 0,
    cached_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float | None:
    """The one token-cost formula. Cache reads and writes are within input.

    Returns None when a cached or written token has no verified rate, rather
    than pricing it as ordinary input. Thinking tokens bill at the output rate.
    """
    if cached_tokens + cache_write_tokens > input_tokens:
        return None
    if (cached_tokens and rates.cached_input is None) or (
        cache_write_tokens and rates.cache_write is None
    ):
        return None
    uncached = input_tokens - cached_tokens - cache_write_tokens
    cost = (
        Decimal(uncached) * rates.input
        + Decimal(cached_tokens) * (rates.cached_input or Decimal(0))
        + Decimal(cache_write_tokens) * (rates.cache_write or Decimal(0))
        + Decimal(output_tokens + thinking_tokens) * rates.output
    )
    return float(cost)


def estimate_cost_usd(
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    thinking_tokens: int,
    *,
    cached_tokens: int = 0,
    cache_write_tokens: int = 0,
    region: str | None = None,
) -> tuple[float | None, str]:
    """Best available estimate and its basis, for clients and cost events.

    Uses verified cache rates when present. Otherwise it falls back to the list
    price with no cache discount, an upper bound for cache reads, and says so in
    the basis. Unknown models stay unpriced.
    """
    rates = model_token_rates(provider, model, input_tokens=input_tokens, region=region)
    if rates is None:
        return None, COST_BASIS_UNPRICED
    if cached_tokens or cache_write_tokens:
        cached = compute_tokens_cost_usd(
            rates,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            thinking_tokens=thinking_tokens,
            cached_tokens=cached_tokens,
            cache_write_tokens=cache_write_tokens,
        )
        if cached is not None:
            return cached, COST_BASIS_CACHE_AWARE
        if cache_write_tokens:
            # A write can cost more than ordinary input; list price is no bound.
            return None, COST_BASIS_UNPRICED
        listed = compute_tokens_cost_usd(
            rates,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            thinking_tokens=thinking_tokens,
        )
        return listed, COST_BASIS_NO_CACHE_DISCOUNT
    listed = compute_tokens_cost_usd(
        rates,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        thinking_tokens=thinking_tokens,
    )
    return listed, COST_BASIS_LIST_PRICE


def _model_rates(
    provider: str, model: str, input_tokens: int
) -> dict[str, Decimal] | None:
    if provider == "alicloud":
        tiers = ALICLOUD_US_TIERED_PRICES.get(model)
        if tiers is not None:
            return next(
                (rates for maximum, rates in tiers if input_tokens <= maximum),
                None,
            )
    provider_rates = PRICES.get(provider)
    if provider_rates is None:
        return None
    rates = provider_rates.get(model)
    return rates

"""Input token capacity used to size evaluator requests."""

from dataclasses import dataclass
from egoreality.errors import ErrorCode, NonRetryableError


@dataclass(frozen=True)
class ModelInputLimits:
    max_input_tokens: int | None


def model_input_limits(provider: str, model: str) -> ModelInputLimits:
    if provider == "vertex" and model == "gemini-3.7-flash":
        return ModelInputLimits(max_input_tokens=1_048_576)
    raise NonRetryableError(
        "no input-limit profile exists for the configured judge model",
        code=ErrorCode.INVALID_CONFIG,
        extra={"provider": provider, "model": model},
    )

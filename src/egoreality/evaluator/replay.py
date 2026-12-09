"""Reproduce saved Gemini judgments without credentials or provider calls."""

from egoreality.evaluator.judge import (
    Judge,
    DEFAULT_MODEL,
    DEFAULT_THINKING_LEVEL,
    JUDGE_SEED,
    JUDGE_MAX_OUTPUT_TOKENS,
)


class ReplayJudge(Judge):
    def __init__(
        self, model=DEFAULT_MODEL, *, cache=None, thinking_level=DEFAULT_THINKING_LEVEL
    ):
        super().__init__(
            model,
            cache=cache,
            settings={
                "provider": "vertex",
                "thinking_level": thinking_level,
                "seed": JUDGE_SEED,
                "temperature": 0,
                "max_output_tokens": JUDGE_MAX_OUTPUT_TOKENS,
            },
            unsent={"temperature": "not sent (provider default)"},
        )

    def limits(self):
        from egoreality.providers.capabilities import model_input_limits

        return model_input_limits(
            "vertex", self.model
        ).max_input_tokens, JUDGE_MAX_OUTPUT_TOKENS

    async def _call(self, request):
        raise ValueError(
            f"replay cache miss for {request.task}; no provider request was made"
        )

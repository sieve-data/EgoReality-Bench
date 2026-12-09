"""The LLM judge: structured decisions with one retry, a replay cache and a log.

The doc uses an LLM wherever a decision is semantic (entity matching, rubric
grades, action equivalence, criterion units, caption claims). Its rules for all
of them: freeze the model and prompts, retain every decision with its reason,
retry an invalid output once and count the item as unresolved if it fails again,
and never treat a failed judgment as a negative.

``Judge`` implements those rules once. A decision is cached by the digest of
everything that determines it (model, settings, task, prompts, output
schema), so rerunning an evaluation replays saved decisions instead of asking
again, and the decision log is kept with the result for review.

``GeminiJudge`` asks Gemini on Vertex through ``egoreality.providers.gemini``,
which handles structured-output parsing, provider retries and usage accounting.
Every judgment is text only; no judge is sent frames or video. A safety block
is recorded as unresolved and never retried on another model, because a
comparison needs one fixed judge.
"""

import dataclasses
import hashlib
import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

import structlog
from egoreality.providers.base import VlmUsage
from egoreality.errors import ErrorCode, NonRetryableError, RetryableError
from pydantic import BaseModel, ValidationError

if TYPE_CHECKING:
    from egoreality.providers.gemini import GeminiVlmClient

from egoreality.evaluator.stats import Json

logger = structlog.get_logger(__name__)

DEFAULT_MODEL = "gemini-3.7-flash"
DEFAULT_THINKING_LEVEL = "HIGH"
JUDGE_SEED = 20261117
JUDGE_MAX_OUTPUT_TOKENS = 32768
# Output limit for a cleanup-pass retry of a decision that failed: room for an
# answer that was cut off at the default limit.
SETTLE_MAX_OUTPUT_TOKENS = 65536
# Gemini finish reasons that mean the provider declined to answer.
_BLOCKED = {"SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "RECITATION"}

# ``truncated``: the answer was cut off at the output limit. ``too_large``: the
# request exceeded the model's input limit. Both are size failures: a batch that
# hits one is sent again in smaller pieces.
type Status = Literal["ok", "invalid", "refused", "truncated", "too_large"]


@dataclass(frozen=True)
class JudgeRequest[T: BaseModel]:
    task: str
    system: str
    prompt: str
    schema: type[T]
    # Semantic checks the schema cannot express (e.g. one verdict per candidate);
    # returns a problem description, or None when the output is acceptable.
    check: Callable[[T], str | None] = lambda _value: None
    # A larger output limit than the judge's default; None keeps the default.
    # Not part of the cache key: only complete answers are kept.
    max_output_tokens: int | None = None


@dataclass(frozen=True)
class Outcome[T: BaseModel]:
    value: T | None
    status: Status
    detail: str = ""

    @property
    def resolved(self) -> bool:
        return self.value is not None


@dataclass
class JudgeUsage:
    """Judge calls and their provider-reported tokens and cost (M19)."""

    calls: int = 0
    replayed: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cost_usd: float = 0.0
    unpriced_calls: int = 0

    def add(self, usage: VlmUsage) -> None:
        self.calls += 1
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens
        self.thinking_tokens += usage.thinking_tokens
        if usage.cost_usd is None:
            self.unpriced_calls += 1
        else:
            self.cost_usd += usage.cost_usd

    def to_json(self) -> dict[str, Json]:
        return {
            "calls": self.calls,
            "replayed_decisions": self.replayed,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "thinking_tokens": self.thinking_tokens,
            "cost_usd": self.cost_usd,
            "unpriced_calls": self.unpriced_calls,
        }


@dataclass(frozen=True)
class Attempt:
    """What a model call returned: parsed JSON, or why there is none."""

    output: Json
    status: Status
    detail: str = ""
    # Provider-reported use of this attempt's calls, when the judge reports it.
    usage: JudgeUsage | None = None
    # The answer text as returned, also when it failed to parse or was cut off,
    # so a batch caller can keep every complete, valid item.
    raw_text: str | None = None


class Judge:
    """Shared caching, semantic checks and logging; subclasses ask the model."""

    def __init__(
        self,
        model: str,
        cache: dict[str, Json] | None = None,
        settings: dict[str, Json] | None = None,
        unsent: dict[str, Json] | None = None,
    ) -> None:
        self.model = model
        # Generation settings that change answers; part of every decision digest
        # and of the evaluation protocol.
        self.settings: dict[str, Json] = settings or {}
        # Settings in ``settings`` (so in every cache key) that the provider
        # never receives, with what applies instead. Reports and the protocol
        # say so; cache keys keep the setting so saved answers still replay.
        self.unsent: dict[str, Json] = unsent or {}
        # digest -> {"task", "status", "output"}; reused across runs.
        self.cache: dict[str, Json] = cache if cache is not None else {}
        self.log: list[dict[str, Json]] = []
        self.usage = JudgeUsage()
        # Cleanup ("settle") pass: re-ask each judgment still without a valid
        # answer on its own, telling the judge why its last answer was rejected.
        # Valid answers replay from the cache either way.
        self.settle = False
        # This pass's judgments without a valid answer, by task, and the new
        # valid answers it saved.
        self.unresolved = Counter[str]()
        self.new_answers = 0
        # Why each still-unresolved judgment (cache key) was last rejected, so a
        # cleanup pass can say so when it asks again.
        self.last_problems: dict[str, str] = {}
        # One entry per scoring pass over every clip (see ``end_pass``).
        self.passes: list[dict[str, Json]] = []
        self._pass_calls = 0
        self._pass_cost = 0.0

    def identity(self) -> dict[str, Json]:
        """What every saved answer is keyed on. Kept stable: a change here
        re-keys the whole cache."""
        return {"model": self.model, **self.settings}

    def reported_identity(self) -> dict[str, Json]:
        """The judge as reports and the protocol describe it: ``identity()``
        with each setting the provider never receives marked as such."""
        return {**self.identity(), **self.unsent}

    def note_unresolved(self, task: str, key: str, problem: str) -> None:
        """A judgment left without a valid answer in this pass."""
        self.unresolved[task] += 1
        self.last_problems[key] = problem

    def start_pass(self, *, settle: bool) -> None:
        """Reset the per-pass counts before scoring every clip again."""
        self.settle = settle
        self.unresolved = Counter[str]()
        self.new_answers = 0
        self._pass_calls = self.usage.calls
        self._pass_cost = self.usage.cost_usd

    def end_pass(self) -> dict[str, Json]:
        """Record and return this pass's summary."""
        summary: dict[str, Json] = {
            "pass": len(self.passes) + 1,
            "mode": "cleanup" if self.settle else "batched",
            "new_answers": self.new_answers,
            "unresolved_judgments": sum(self.unresolved.values()),
            "unresolved_by_task": dict(sorted(self.unresolved.items())),
            "calls": self.usage.calls - self._pass_calls,
            "cost_usd": self.usage.cost_usd - self._pass_cost,
        }
        self.passes.append(summary)
        return summary

    def settlement(self) -> dict[str, Json]:
        """What is left unresolved after the last pass, and every pass."""
        last = self.passes[-1] if self.passes else None
        return {
            "remaining_unresolved_judgments": last["unresolved_judgments"]
            if last is not None
            else None,
            "remaining_by_task": last["unresolved_by_task"] if last is not None else {},
            "passes": list(self.passes),
        }

    def digest[T: BaseModel](self, request: JudgeRequest[T]) -> str:
        payload = {
            "judge": self.identity(),
            "task": request.task,
            "system": request.system,
            "prompt": request.prompt,
            "schema": request.schema.model_json_schema(),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()

    def accept[T: BaseModel](
        self, request: JudgeRequest[T], output: Json
    ) -> tuple[T | None, str]:
        try:
            value = request.schema.model_validate(output)
        except ValidationError as error:
            return None, f"schema: {error.error_count()} errors"
        problem = request.check(value)
        return (None, problem) if problem else (value, "")

    async def _call[T: BaseModel](self, request: JudgeRequest[T]) -> Attempt:
        raise NotImplementedError

    async def _attempt[T: BaseModel](self, request: JudgeRequest[T]) -> Attempt:
        """Ask, retrying one invalid output (schema or semantic check)."""
        last = Attempt(None, "invalid", "not called")
        for _ in range(2):
            last = await self._call(request)
            if last.status != "ok":
                if last.status == "refused":
                    return last
                continue
            _, problem = self.accept(request, last.output)
            if not problem:
                return last
            last = Attempt(last.output, "invalid", problem)
        return last

    async def decide[T: BaseModel](self, request: JudgeRequest[T]) -> Outcome[T]:
        digest = self.digest(request)
        cached = self._saved(digest, request.task)
        if cached is not None:
            value, problem = self.accept(request, cached.get("output"))
            if value is not None:
                self.usage.replayed += 1
                self._record(request, digest, "ok", cached.get("output"), "", True)
                return Outcome(value, "ok")
            logger.debug(
                "judge_cache_entry_rejected", task=request.task, problem=problem
            )
        attempt = await self._attempt(self._settle_request(request, digest))
        if attempt.status == "ok":
            value, _ = self.accept(request, attempt.output)
            if value is not None:
                self._keep(
                    digest,
                    {"task": request.task, "status": "ok", "output": attempt.output},
                )
                self._record(request, digest, "ok", attempt.output, "", False)
                return Outcome(value, "ok")
        self._record(
            request, digest, attempt.status, attempt.output, attempt.detail, False
        )
        self.note_unresolved(request.task, digest, attempt.detail or attempt.status)
        return Outcome(None, attempt.status, attempt.detail)

    def _settle_request[T: BaseModel](
        self, request: JudgeRequest[T], digest: str
    ) -> JudgeRequest[T]:
        """In a cleanup pass, the request with why the last answer was rejected
        and a larger output limit. The answer is still kept under the original
        request's digest: the question is unchanged."""
        if not self.settle:
            return request
        problem = self.last_problems.get(digest)
        return dataclasses.replace(
            request,
            prompt=_with_problem(request.prompt, problem),
            max_output_tokens=max(
                request.max_output_tokens or 0, SETTLE_MAX_OUTPUT_TOKENS
            ),
        )

    async def ask[T: BaseModel](self, request: JudgeRequest[T]) -> Attempt:
        """One model call, logged, with no decision cache and no retry of an
        invalid answer.

        For batched requests: the caller validates and caches each item on its
        own (``item_key``, ``recall``, ``remember``), keeps every valid item of
        an answer that failed as a whole (``Attempt.raw_text``) and asks again
        only for the rest. Throttling and transient provider errors are still
        retried here.
        """
        attempt = await self._ask_once(request)
        self._record(
            request,
            self.digest(request),
            attempt.status,
            attempt.output,
            attempt.detail,
            False,
            attempt.usage,
        )
        return attempt

    async def _ask_once[T: BaseModel](self, request: JudgeRequest[T]) -> Attempt:
        return await self._call(request)

    def limits(self) -> tuple[int | None, int]:
        """The model's input token limit (when known) and the output limit."""
        return None, JUDGE_MAX_OUTPUT_TOKENS

    def item_key(self, task: str, inputs: Json) -> str:
        """Cache key of one item judgment: the judge, the task and every input
        the answer depends on (texts, times, rubric and answer format)."""
        payload = {"judge": self.identity(), "task": task, "inputs": inputs}
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()

    def _saved(self, key: str, task: str) -> dict[str, Json] | None:
        """The successful cached answer for this judgment, if present."""
        entry = self.cache.get(key)
        return (
            entry if isinstance(entry, dict) and entry.get("status") == "ok" else None
        )

    def _keep(self, key: str, entry: dict[str, Json]) -> None:
        self.cache[key] = entry
        self.new_answers += 1
        self.last_problems.pop(key, None)

    def recall(self, key: str, task: str = "") -> Json:
        """A saved item judgment, or None."""
        saved = self._saved(key, task)
        if saved is not None:
            self.usage.replayed += 1
            return saved.get("output")
        return None

    def remember(self, key: str, task: str, output: Json) -> None:
        self._keep(key, {"task": task, "status": "ok", "output": output})

    def _record[T: BaseModel](
        self,
        request: JudgeRequest[T],
        digest: str,
        status: Status,
        output: Json,
        detail: str,
        replayed: bool,
        usage: JudgeUsage | None = None,
    ) -> None:
        self.log.append(
            {
                "task": request.task,
                "digest": digest,
                "judge": self.reported_identity(),
                "status": status,
                "detail": detail,
                "replayed": replayed,
                "prompt": request.prompt,
                "output": output,
                "usage": usage.to_json() if usage is not None else None,
            }
        )


class GeminiJudge(Judge):
    """Gemini on Vertex through the shared ``GeminiVlmClient``.

    Requests use the stage's provider retry policy: throttling and transient
    provider errors back off and retry, and an invalid structured answer
    (schema or semantic check) is retried once before it counts as unresolved.
    """

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        cache: dict[str, Json] | None = None,
        thinking_level: str = DEFAULT_THINKING_LEVEL,
        project: str | None = None,
        client: "GeminiVlmClient | None" = None,
    ) -> None:
        super().__init__(
            model,
            cache,
            {
                "provider": "vertex",
                "thinking_level": thinking_level,
                "seed": JUDGE_SEED,
                "temperature": 0,
                "max_output_tokens": JUDGE_MAX_OUTPUT_TOKENS,
            },
            # The shared Gemini client drops the temperature whenever generation
            # settings are bound (as here), and Vertex ignores it on Gemini 3.6
            # Flash and later anyway: the judge samples at the provider default,
            # with the seed as a best effort. Its answers are not deterministic;
            # the cache freezes each one once given.
            unsent={"temperature": "not sent (provider default)"},
        )
        from egoreality.providers.gemini import GeminiVlmClient

        self._client = client or GeminiVlmClient(model=model, project=project)
        self._thinking_level = thinking_level

    async def close(self) -> None:
        await self._client.close()

    def limits(self) -> tuple[int | None, int]:
        return (
            self._client.input_limits(self.model).max_input_tokens,
            JUDGE_MAX_OUTPUT_TOKENS,
        )

    async def _view(
        self, max_output_tokens: int = JUDGE_MAX_OUTPUT_TOKENS
    ) -> "GeminiVlmClient":
        from egoreality.providers.gemini import GeminiGenerationSettings

        # The bound settings' output limit replaces any limit given per call.
        return self._client.bound(
            await self._client.pin(),
            generation_settings=GeminiGenerationSettings(
                thinking_level=self._thinking_level,
                seed=JUDGE_SEED,
                max_output_tokens=max_output_tokens,
            ),
            json_schema=True,
        )

    async def _ask_once[T: BaseModel](self, request: JudgeRequest[T]) -> Attempt:
        from egoreality.providers.retry import INVALID_RETRIES, with_provider_retries

        view = await self._view(request.max_output_tokens or JUDGE_MAX_OUTPUT_TOKENS)
        call_usage = JudgeUsage()
        texts: list[str] = []

        def counted(usage: VlmUsage) -> None:
            self.usage.add(usage)
            call_usage.add(usage)

        async def ask() -> dict[str, Json] | RetryableError | NonRetryableError:
            try:
                response = await view.generate(
                    media=None,
                    prompt=request.prompt,
                    system_instruction=request.system,
                    response_schema=request.schema,
                    temperature=0,
                    model=self.model,
                    max_output_tokens=request.max_output_tokens
                    or JUDGE_MAX_OUTPUT_TOKENS,
                    prompt_last=True,
                    on_response_completed=lambda _model, usage: counted(usage),
                    on_raw_response=texts.append,
                )
            except (RetryableError, NonRetryableError) as error:
                # A cut-off or invalid answer is not retried as a whole; the
                # caller keeps its valid items and asks again for the rest.
                if error.code is ErrorCode.VLM_RESPONSE_VALIDATION_FAILED:
                    return error
                raise
            parsed: dict[str, Json] = response.parsed
            return parsed

        try:
            result = await with_provider_retries(ask, retries=INVALID_RETRIES)
        except NonRetryableError as error:
            if _input_too_large(error):
                return Attempt(
                    None,
                    "too_large",
                    "request exceeds the model's input limit",
                    usage=call_usage,
                )
            raise
        text = texts[-1] if texts else None
        if isinstance(result, dict):
            return Attempt(result, "ok", usage=call_usage, raw_text=text)
        if result is None:
            return Attempt(None, "invalid", "no answer", usage=call_usage)
        finish = (result.extra or {}).get("finish_reason")
        finish_name = finish.upper() if isinstance(finish, str) else ""
        status: Status = (
            "refused"
            if finish_name in _BLOCKED
            else "truncated"
            if finish_name == "MAX_TOKENS"
            else "invalid"
        )
        return Attempt(
            None, status, finish_name or "invalid", usage=call_usage, raw_text=text
        )

    async def _attempt[T: BaseModel](self, request: JudgeRequest[T]) -> Attempt:
        from egoreality.providers.retry import INVALID_RETRIES, with_provider_retries

        view = await self._view(request.max_output_tokens or JUDGE_MAX_OUTPUT_TOKENS)
        call_usage = JudgeUsage()

        def counted(usage: VlmUsage) -> None:
            self.usage.add(usage)
            call_usage.add(usage)

        async def ask() -> dict[str, Json]:
            response = await view.generate(
                media=None,
                prompt=request.prompt,
                system_instruction=request.system,
                response_schema=request.schema,
                temperature=0,
                model=self.model,
                max_output_tokens=request.max_output_tokens or JUDGE_MAX_OUTPUT_TOKENS,
                prompt_last=True,
                on_response_completed=lambda _model, usage: counted(usage),
            )
            output: dict[str, Json] = response.parsed
            _, problem = self.accept(request, output)
            if problem:
                # The shared retry policy retries an invalid answer once.
                raise RetryableError(
                    "judge answer failed its semantic check",
                    code=ErrorCode.VLM_RESPONSE_VALIDATION_FAILED,
                    extra={
                        "schema": request.schema.__name__,
                        "validation_issues": problem,
                    },
                )
            return output

        try:
            output = await with_provider_retries(ask, retries=INVALID_RETRIES)
        except NonRetryableError as error:
            finish = (error.extra or {}).get("finish_reason")
            if error.code is ErrorCode.VLM_RESPONSE_VALIDATION_FAILED:
                blocked = isinstance(finish, str) and finish.upper() in _BLOCKED
                return Attempt(
                    None,
                    "refused" if blocked else "invalid",
                    str(finish),
                    usage=call_usage,
                )
            raise
        if output is None:
            return Attempt(
                None, "invalid", "invalid answer after one retry", usage=call_usage
            )
        return Attempt(output, "ok", usage=call_usage)


def _with_problem(prompt: str, problem: str | None) -> str:
    """The prompt with why an earlier answer was rejected: a
    ``previous_answer_problem`` key when the prompt is a JSON object, as in
    batched items, else a closing sentence."""
    if not problem:
        return prompt
    note = (
        f"An earlier answer to this request was rejected: {problem}. Answer "
        "again, following the answer format and every rule exactly."
    )
    try:
        document = json.loads(prompt)
    except json.JSONDecodeError:
        document = None
    if isinstance(document, dict):
        return json.dumps({**document, "previous_answer_problem": note}, indent=1)
    return f"{prompt}\n\n{note}"


def _input_too_large(error: NonRetryableError) -> bool:
    """A 400 rejection that names the input token limit."""
    extra = error.extra or {}
    text = str(extra.get("error", "")).lower()
    return extra.get("status_code") == 400 and "token" in text and "exceed" in text


@dataclass
class ScriptedJudge(Judge):
    """A judge answering from a function: for tests and offline replays.

    ``answer`` returns the parsed answer, None for no answer, or an ``Attempt``
    to script a failure (for example a cut-off answer with its raw text).
    """

    answer: Callable[[JudgeRequest[BaseModel]], Json | Attempt] = field(
        default=lambda _request: None
    )
    calls: list[str] = field(default_factory=list[str])

    def __post_init__(self) -> None:
        super().__init__("scripted")

    async def _call[T: BaseModel](self, request: JudgeRequest[T]) -> Attempt:
        self.calls.append(request.task)
        output = self.answer(request)  # pyright: ignore[reportArgumentType]
        if isinstance(output, Attempt):
            return output
        if output is None:
            return Attempt(None, "invalid", "no scripted answer")
        return Attempt(output, "ok", raw_text=json.dumps(output))

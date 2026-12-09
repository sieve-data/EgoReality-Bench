"""Generate one clip's annotation with one model: a direct request, then repairs.

1. One request asks for all 17 fields. Every field that is complete in the
   answer is kept, even when the answer was cut off (``salvage``).
2. The pipeline's ``accept()`` judges the kept fields one at a time in
   dependency order: normalize, fill keys and ids, parse, validate. A field is
   judged only once every field it requires is accepted (the caption: every
   other field), as the pipeline only calls a field whose prerequisites passed;
   until then it is held back. A field that only reads a rejected field as
   context is judged anyway. (Normalizing a field before its prerequisites
   exist can silently drop its records.)
3. Each repair round asks the same model for the fields that are missing or
   have violations of their own, and again for any field they require that is
   not accepted, with the accepted fields as CONTEXT and the violations listed.
   After ``max_repair_rounds``, further rounds (up to
   ``max_rounds_with_progress`` in all) run only while the round before got a
   field accepted. When the rounds end with every field but the caption
   accepted, the caption is asked once more.
4. After every answer, and once more at the end, the accepted fields are
   checked together (the pipeline runner's final ``validate_annotation``). A
   field that no longer passes with the others is taken back and repaired,
   and fields that require it are held back until it passes again.

There is no other model to fall back to. Answers stream in; a request that
runs past its overall limit, sends no text within the first-token limit,
stalls, or starts repeating itself is stopped, and keeps every field it
completed. One that completed none is retried ``timeout_retries`` times, and a
request the provider never answered ``transport_retries`` times, all counted. A provider
that rejects the strict response schema gets the schema in the prompt instead,
for the rest of the clip.
"""

import asyncio
import json
import math
import time
import traceback
from contextlib import suppress
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal, Protocol

from egoreality.providers.base import FrameSequence, VlmUsage, strict_json_schema
from egoreality.errors import NonRetryableError, RetryableError
from pydantic import BaseModel, JsonValue
from egoreality.taxonomy import models as m
from egoreality.taxonomy.contract import Request, request_model
from egoreality.taxonomy.fields import (
    CAPTION_FIELD,
    FIELD_NAMES,
    FIELDS,
    CallSpec,
)
from egoreality.taxonomy.records import Interval
from egoreality.taxonomy.runner import CallRejected, accept
from egoreality.taxonomy.validation import validate_annotation

from egoreality.generation.config import DirectConfig
from egoreality.generation.prompting import (
    Given,
    PromptRequest,
    direct_request,
    repair_request,
    with_schema_in_prompt,
)
from egoreality.generation.salvage import complete_fields

HELD_BACK = " held back because "
NOT_IN_ANSWER = "not in the answer"
UNREADABLE = (
    " the previous answer wrote this field but it could not be read as JSON;"
    " write the whole field again as valid JSON, closing every bracket in"
    " order. That answer ended with: "
)
UNREADABLE_TAIL_CHARS = 80

type SchemaMode = Literal["strict", "prompt"]
type Outcome = Literal[
    "answered",
    "incomplete",
    "invalid",
    "timeout",
    "stalled",
    "looping",
    "runaway",
    "transport_error",
    "rejected",
    "schema_rejected",
    "error",
]


class Model(Protocol):
    """The part of the shared ``egoreality.providers`` client the generator uses."""

    async def generate(
        self,
        *,
        media: FrameSequence | None,
        prompt: str,
        system_instruction: str | None,
        response_schema: type[BaseModel] | None,
        temperature: float,
        max_output_tokens: int | None = None,
        prompt_last: bool | None = None,
        on_response_completed: Callable[[str, VlmUsage], None] | None = None,
        on_raw_response: Callable[[str], None] | None = None,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> object: ...


@dataclass
class Attempt:
    """One provider request and what came of it."""

    index: int
    purpose: str
    fields: tuple[str, ...]
    schema_mode: SchemaMode
    prompt_hash: str
    started_at: str
    retry_of: int | None = None
    outcome: Outcome = "error"
    latency_s: float = 0.0
    finish_reason: str | None = None
    error: str | None = None
    # The provider's error details (status, reason), when a request failed.
    error_extra: dict[str, str] = field(default_factory=dict)
    raw_text: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cached_tokens: int | None = None
    cache_write_tokens: int | None = None
    reported_cost_usd: float | None = None
    cost_usd: float = 0.0
    # False when the request was stopped before the provider reported usage.
    usage_reported: bool = False
    # Where the tokens and cost come from: "reported" by the provider with the
    # answer; for a stopped request, "provider_lookup" (the provider's record of
    # the generation) or "estimate" (see DirectGenerator._stopped_estimate);
    # "none" when there is nothing to count (a request that never ran).
    cost_basis: str = "none"
    # Fields complete in this answer, and what the generator made of them.
    complete_fields: list[str] = field(default_factory=list)
    accepted_fields: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    def as_json(self) -> dict[str, object]:
        return dict(self.__dict__)


@dataclass
class Generation:
    accepted: dict[str, list[BaseModel]]
    # The prompt hash of the request whose answer each accepted field came from.
    prompt_hash_of: dict[str, str]
    # Why each field that is not accepted is not.
    field_issues: dict[str, list[str]]
    notes: list[str]
    attempts: list[Attempt]
    schema_mode: SchemaMode

    @property
    def complete(self) -> bool:
        return len(self.accepted) == len(FIELD_NAMES)


# Longest first, so a field whose name starts another's is matched whole.
_BY_LENGTH = sorted(FIELD_NAMES, key=len, reverse=True)


def _issue_field(issue: str) -> str | None:
    """The field a cross-field issue names first, if any."""
    for name in _BY_LENGTH:
        if issue.startswith(name) and issue[len(name) : len(name) + 1] in (
            ":",
            "/",
            " ",
        ):
            return name
    return None


def _requires(name: str) -> tuple[str, ...]:
    return FIELDS[name].requires if name in FIELDS else ()


def _waits_for(name: str) -> tuple[str, ...]:
    """What a field must have accepted before it is judged: its required inputs,
    and for the caption, which summarizes the whole annotation, every other
    field (a caption is never judged against a partial annotation)."""
    if name == CAPTION_FIELD:
        return tuple(n for n in FIELD_NAMES if n != CAPTION_FIELD)
    return _requires(name)


def _schema_rejection(config: DirectConfig, exc: Exception) -> bool:
    """Vertex refuses a schema it cannot use with a 400 "Request contains an
    invalid argument.", before any generation; input-size and other refusals
    name their cause. Streamed requests carry the message inside a JSON error
    document, so it is matched anywhere in the reason. (OpenRouter's client
    falls back on its own.)"""
    extra = (
        exc.extra if isinstance(exc, (RetryableError, NonRetryableError)) else None
    ) or {}
    if str(extra.get("status_code")) != "400":
        return False
    if config.route == "vertex":
        return "Request contains an invalid argument." in str(
            extra.get("provider_reason")
        )
    return False


def _cost(config: DirectConfig, usage: VlmUsage) -> float:
    """One request's cost. OpenRouter reports what it charged, cache discounts
    included, so that is used when present; otherwise the configuration's
    prices apply to the reported tokens."""
    if config.route == "openrouter" and usage.cost_usd is not None:
        return usage.cost_usd
    # Gemini reports thinking apart from output tokens; the other clients
    # already include reasoning in output_tokens.
    billed = usage.output_tokens + (
        usage.thinking_tokens if config.route == "vertex" else 0
    )
    return config.pricing.cost_usd(
        usage.input_tokens,
        billed,
        cached_tokens=usage.cached_tokens or 0,
        cache_write_tokens=usage.cache_creation_tokens or 0,
    )


def _schema(call: CallSpec, clip: Interval) -> type[Request]:
    # The pipeline's strict schema for the call; it does not depend on the
    # provider, which request_model only checks against its own list.
    return request_model(call, provider="openai", clip=clip)


# Clip notes for stopped requests start with this, so run summaries count them.
STOPPED_COST_NOTE = "cost: stopped request"
# Characters per output token for pricing streamed JSON when no usage arrives;
# JSON runs about 3-4 characters a token, so 4 errs low.
STREAMED_CHARS_PER_TOKEN = 4

STOP_REASONS: dict[str, str] = {
    "timeout": "no answer within the request's overall wall-clock limit",
    "stalled": "answer text stopped arriving (or never started) within its limit",
    "looping": "the answer started repeating itself",
    "runaway": "the answer kept adding records far past any real annotation",
}

# Nearly every record carries "evidence". Complete answers in the 10-clip pilot
# held at most ~430; Muse's runaway answers passed 2,200 (inventing entities and
# parts of entities, or re-describing the same ones) before the provider's
# output ceiling. Stopping at 1,000 keeps every real annotation and ends a
# runaway at about a third of its cost; repair then asks for the missing fields.
RUNAWAY_EVIDENCE_RECORDS = 1000
# No field of a complete pilot answer ran past ~82K characters (the longest was
# a Qwen4-Max actions list); runaways grew one field without end (Muse's
# entity_description past 1.5M). One field past this size is a runaway.
RUNAWAY_FIELD_CHARS = 150_000


class _FieldScanner:
    """Where the answer's current top-level field began, tracked as text arrives."""

    def __init__(self) -> None:
        self.chars = 0
        self.field_start = 0
        self._depth = 0
        self._in_string = False
        self._escaped = False
        self._expect_key = False

    def feed(self, piece: str) -> None:
        for c in piece:
            if self._in_string:
                if self._escaped:
                    self._escaped = False
                elif c == "\\":
                    self._escaped = True
                elif c == '"':
                    self._in_string = False
            elif c == '"':
                self._in_string = True
                if self._depth == 1 and self._expect_key:
                    self.field_start = self.chars
                    self._expect_key = False
            elif c in "{[":
                self._depth += 1
                if c == "{" and self._depth == 1:
                    self._expect_key = True
            elif c in "}]":
                self._depth -= 1
            elif c == "," and self._depth == 1:
                self._expect_key = True
            self.chars += 1

    @property
    def field_chars(self) -> int:
        return self.chars - self.field_start


# A tail this long that is exactly periodic is a loop, not an annotation.
LOOP_WINDOW_CHARS = 6000
LOOP_MAX_PERIOD_CHARS = 1000
LOOP_CHECK_EVERY_CHARS = 4000


def looping(text: str) -> bool:
    """Whether the end of ``text`` is one short piece repeated over and over."""
    tail = text[-LOOP_WINDOW_CHARS:]
    if len(tail) < LOOP_WINDOW_CHARS:
        return False
    return any(
        tail[period:] == tail[:-period]
        for period in range(1, LOOP_MAX_PERIOD_CHARS + 1)
    )


class _Stream:
    """Answer text as it streams in, and when it last arrived."""

    def __init__(self, started: float, *, loop_detection: bool) -> None:
        self.started = started
        self.last_text: float | None = None
        self.looping = False
        self.runaway = False
        self._fields = _FieldScanner()
        self._parts: list[str] = []
        self._chars = 0
        self._next_check = LOOP_CHECK_EVERY_CHARS
        self._loop_detection = loop_detection

    def add(self, piece: str) -> None:
        self._parts.append(piece)
        self._chars += len(piece)
        if self._loop_detection:
            self._fields.feed(piece)
        self.last_text = time.monotonic()
        if self._loop_detection and self._chars >= self._next_check:
            self._next_check = self._chars + LOOP_CHECK_EVERY_CHARS
            text = self.text()
            self.looping = self.looping or looping(text)
            self.runaway = (
                self.runaway
                or text.count('"evidence"') > RUNAWAY_EVIDENCE_RECORDS
                or self._fields.field_chars > RUNAWAY_FIELD_CHARS
            )

    def text(self) -> str:
        return "".join(self._parts)


def with_requirements(fields: Sequence[str], accepted: Collection[str]) -> list[str]:
    """``fields`` and every field they require, directly or not, that is not
    accepted, in field order.

    A field held back (valid itself, but waiting on a rejected field it reads)
    is neither accepted nor wrong in itself, so it is not a repair target. Asked
    alone, a target that cites it would be told the record is unavailable and
    not to reference it. The pipeline never asks a field before its inputs;
    here the held-back inputs are asked again in the same round instead.
    """
    wanted = set(fields)
    queue = list(fields)
    while queue:
        spec = FIELDS.get(queue.pop())
        for required in spec.requires if spec is not None else ():
            if required not in accepted and required not in wanted:
                wanted.add(required)
                queue.append(required)
    return [n for n in FIELD_NAMES if n in wanted]


class DirectGenerator:
    def __init__(
        self,
        config: DirectConfig,
        model: Model,
        frames: FrameSequence,
        clip: Interval,
        *,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
        on_attempts: Callable[[Sequence[Attempt]], Awaitable[None]] | None = None,
        stopped_usage: Callable[[], Awaitable[VlmUsage | None]] | None = None,
        given: Given | None = None,
    ) -> None:
        self.config = config
        # An oracle condition's reviewed records, added to every request.
        self.given = given
        # The provider's usage for a request this generator stopped, when the
        # provider keeps a record of it (OpenRouter); None otherwise.
        self.stopped_usage = stopped_usage
        self.model = model
        self.frames = frames
        self.clip = clip
        self.sleep = sleep
        # Called with each newly judged batch of attempts, so callers can save
        # progress while the clip is still running.
        self.on_attempts = on_attempts
        self._reported = 0
        # A configuration can start with the schema in the prompt: some
        # providers' strict structured output reorders the fields (Muse writes
        # them alphabetically, describing entities before listing them).
        self.schema_mode: SchemaMode = config.schema_mode
        self.attempts: list[Attempt] = []
        self.accepted: dict[str, list[BaseModel]] = {}
        self.prompt_hash_of: dict[str, str] = {}
        self.written: dict[str, list[JsonValue]] = {}
        self.written_by: dict[str, str] = {}
        self.field_issues: dict[str, list[str]] = {}
        self.issue_history: dict[str, list[str]] = {}
        self.notes: list[str] = []
        # Whether the latest answer got any field accepted.
        self._progress = False

    # --- requests ------------------------------------------------------------

    async def _ask(self, request: PromptRequest) -> tuple[str, Attempt]:
        """The answer text (possibly partial) and its attempt, after retries."""
        timeouts = transports = 0
        retry_of: int | None = None
        while True:
            attempt = await self._request(request, retry_of)
            if attempt.outcome == "schema_rejected":
                self.schema_mode = "prompt"
                self.notes.append(
                    "schema: the provider rejected the strict response schema;"
                    " later requests carry it in the prompt with plain JSON mode"
                )
            elif attempt.outcome in STOP_REASONS:
                if not attempt.usage_reported:
                    self.notes.append(
                        f"unpriced: request {attempt.index} was stopped before the"
                        " provider reported usage"
                    )
                kept = complete_fields(attempt.raw_text, request.call.outputs)
                if kept:
                    # Keep what was written; repair asks only for the rest.
                    self.notes.append(
                        f"{attempt.outcome}: request {attempt.index} was stopped"
                        f" after {len(kept)} complete fields, which were kept"
                    )
                    return attempt.raw_text, attempt
                if timeouts >= self.config.timeout_retries:
                    return attempt.raw_text, attempt
                timeouts += 1
                self.notes.append(
                    f"{attempt.outcome}: request {attempt.index} was stopped with"
                    " no complete field and was retried"
                )
            elif (
                attempt.outcome == "transport_error"
                and transports < self.config.transport_retries
            ):
                transports += 1
                await self.sleep(min(2.0**transports, 30.0))
            else:
                return attempt.raw_text, attempt
            retry_of = attempt.index

    async def _watch(
        self, task: asyncio.Task[object], stream: "_Stream"
    ) -> Outcome | None:
        """Wait for the request; the reason it was stopped, or None if it ended.

        A request is stopped when its answer starts repeating itself or keeps
        adding records far past any real annotation, when it
        runs past the overall limit, when no answer text arrives within the
        first-token limit (hidden reasoning sends none), or when answer text
        stops arriving for the stall limit.
        """
        config = self.config
        interval = max(
            0.01, min(5.0, config.request_timeout_s / 20, config.stall_timeout_s / 20)
        )
        while not task.done():
            await asyncio.wait({task}, timeout=interval)
            if task.done():
                return None
            now = time.monotonic()
            stop: Outcome | None = None
            if stream.looping:
                stop = "looping"
            elif stream.runaway:
                stop = "runaway"
            elif now - stream.started > config.request_timeout_s:
                stop = "timeout"
            elif stream.last_text is None:
                if now - stream.started > config.first_token_timeout_s:
                    stop = "stalled"
            elif now - stream.last_text > config.stall_timeout_s:
                stop = "stalled"
            if stop is not None:
                task.cancel()
                with suppress(BaseException):
                    await task
                return stop
        return None

    async def _request(self, request: PromptRequest, retry_of: int | None) -> Attempt:
        schema = _schema(request.call, self.clip)
        mode = self.schema_mode
        # The system prompt and frames stay the same across a clip's requests,
        # so providers can serve them from cache; anything that varies goes in
        # the prompt, after the frames.
        user = (
            request.user
            if mode == "strict"
            else with_schema_in_prompt(request.user, dict(strict_json_schema(schema)))
        )
        attempt = Attempt(
            index=len(self.attempts) + 1,
            purpose=request.purpose,
            fields=request.call.outputs,
            schema_mode=mode,
            prompt_hash=request.prompt_hash(),
            started_at=datetime.now(timezone.utc).isoformat(),
            retry_of=retry_of,
        )
        self.attempts.append(attempt)
        raw: list[str] = []
        usages: list[VlmUsage] = []
        stream = _Stream(time.monotonic(), loop_detection=self.config.loop_detection)
        task = asyncio.create_task(
            self.model.generate(
                media=self.frames,
                prompt=user,
                system_instruction=request.system,
                response_schema=schema if mode == "strict" else None,
                temperature=self.config.temperature,
                max_output_tokens=self.config.max_output_tokens,
                prompt_last=True,
                on_response_completed=lambda _model, usage: usages.append(usage),
                on_raw_response=raw.append,
                on_text_delta=stream.add,
            )
        )
        start = stream.started
        try:
            stop = await self._watch(task, stream)
            if stop is None:
                await task
                attempt.outcome = "answered"
            else:
                attempt.outcome = stop
                attempt.error = STOP_REASONS[stop]
        except (RetryableError, NonRetryableError) as exc:
            extra = exc.extra or {}
            attempt.error_extra = {
                str(k): str(v)[:1000] for k, v in extra.items() if k != "raw_text"
            }
            finish = extra.get("finish_reason")
            attempt.finish_reason = str(finish) if finish is not None else None
            attempt.error = traceback.format_exc()[-2000:]
            if raw:
                attempt.outcome = (
                    "incomplete" if "incomplete_reason" in extra else "invalid"
                )
            elif mode == "strict" and _schema_rejection(self.config, exc):
                attempt.outcome = "schema_rejected"
            elif isinstance(exc, RetryableError):
                attempt.outcome = "transport_error"
            else:
                attempt.outcome = "rejected"
        except Exception:
            attempt.outcome = "error"
            attempt.error = traceback.format_exc()[-2000:]
        finally:
            if not task.done():
                task.cancel()
        attempt.latency_s = round(time.monotonic() - start, 3)
        # The client's whole answer when it finished; what had streamed in when
        # the request was stopped.
        attempt.raw_text = raw[-1] if raw else stream.text()
        if usages:
            attempt.usage_reported = True
            usage = usages[-1]
            attempt.input_tokens = usage.input_tokens
            attempt.output_tokens = usage.output_tokens
            attempt.thinking_tokens = usage.thinking_tokens
            attempt.cached_tokens = usage.cached_tokens
            attempt.cache_write_tokens = usage.cache_creation_tokens
            attempt.reported_cost_usd = usage.cost_usd
            attempt.cost_usd = _cost(self.config, usage)
            attempt.cost_basis = "reported"
        elif attempt.outcome in STOP_REASONS:
            # Stopped requests are still billed; never leave them at $0.
            looked = await self.stopped_usage() if self.stopped_usage else None
            if looked is not None:
                usage, attempt.cost_basis = looked, "provider_lookup"
            else:
                usage = self._stopped_estimate(attempt.raw_text)
                attempt.cost_basis = "estimate"
            attempt.input_tokens = usage.input_tokens
            attempt.output_tokens = usage.output_tokens
            attempt.cached_tokens = usage.cached_tokens
            attempt.reported_cost_usd = usage.cost_usd
            attempt.cost_usd = _cost(self.config, usage)
            self.notes.append(
                f"{STOPPED_COST_NOTE} {attempt.index} ({attempt.outcome}): "
                f"${attempt.cost_usd:.4f} from {attempt.cost_basis}"
            )
        return attempt

    def _stopped_estimate(self, streamed: str) -> VlmUsage:
        """A stopped request's usage when the provider keeps no record of it:
        the input of this clip's latest request that reported usage (the same
        system prompt and frames; prompts differ only in their repair notes)
        and the answer text that had streamed in. Reasoning that never
        streams cannot be counted, so the output side is a lower bound."""
        prior = next(
            (
                a.input_tokens
                for a in reversed(self.attempts)
                if a.usage_reported and a.input_tokens
            ),
            0,
        )
        return VlmUsage(
            input_tokens=prior,
            output_tokens=math.ceil(len(streamed) / STREAMED_CHARS_PER_TOKEN),
            thinking_tokens=0,
            cost_usd=None,
        )

    # --- judging ---------------------------------------------------------------

    def _annotation(self) -> m.Annotation:
        return m.Annotation().model_copy(update=dict(self.accepted))

    def _absorb(
        self, text: str, request: PromptRequest, attempt: Attempt | None
    ) -> None:
        found = complete_fields(text, request.call.outputs)
        for name in request.call.outputs:
            if name in found:
                self.written[name] = found[name]
                self.written_by[name] = request.prompt_hash()
                self.field_issues.pop(name, None)
            elif name not in self.accepted:
                self.field_issues[name] = [f"{name}: {NOT_IN_ANSWER}"]
        if found and len(found) < len(request.call.outputs) and attempt is not None:
            self.notes.append(
                f"salvage: request {attempt.index} answered {len(found)} of"
                f" {len(request.call.outputs)} fields completely; the rest were asked again"
            )
        accepted_now = self._recheck()
        taken_back = self._reconcile()
        accepted_now = [n for n in accepted_now if n not in taken_back]
        if self.config.unreadable_answer_feedback:
            # Fields the answer started but never finished readably. Their
            # issues so far describe an earlier version, so the next round
            # would otherwise repeat this request word for word.
            tail = json.dumps(text.rstrip()[-UNREADABLE_TAIL_CHARS:])
            for name in request.call.outputs:
                if (
                    name not in found
                    and name not in self.accepted
                    and f'"{name}"' in text
                ):
                    issue = f"{name}:{UNREADABLE}{tail}"
                    self.field_issues.setdefault(name, []).append(issue)
                    self.issue_history.setdefault(name, []).append(issue)
        self._progress = bool(accepted_now)
        if attempt is not None:
            attempt.complete_fields = list(found)
            attempt.accepted_fields = accepted_now
            attempt.issues = [
                issue
                for name in request.call.outputs
                for issue in self.field_issues.get(name, [])
            ]

    def _recheck(self, names: Sequence[str] | None = None) -> list[str]:
        """Judge written fields that are not accepted yet; returns those accepted.

        Fields are judged one at a time in dependency order, each against the
        fields accepted so far. A field waits only for the fields it requires
        (the caption, for every other field): the pipeline calls a field only
        once those have passed, and normalizing it earlier can drop its records
        (for example every rationale, when no task tree exists yet). A field
        that merely reads a rejected field as context is judged anyway, as the
        pipeline does across its calls, and fails only if it cites a record
        that is not there. Judging several fields in one ``accept()`` would hold
        back every field reading a rejected one, so one bad record could stop
        eight fields."""
        written = [
            n
            for n in (names or FIELD_NAMES)
            if n not in self.accepted and n in self.written
        ]
        accepted_now: list[str] = []
        for n in written:
            waiting = [r for r in _waits_for(n) if r not in self.accepted]
            if waiting:
                self.field_issues[n] = [
                    f"{n}:{HELD_BACK}{', '.join(waiting)} is not accepted yet"
                ]
                continue
            call = CallSpec("recheck", (n,))
            payload = json.dumps({n: self.written[n]})
            try:
                result = accept(call, payload, self._annotation(), clip=self.clip)
                records, notes, issues = result.records, result.notes, []
            except CallRejected as rejected:
                partial = rejected.partial
                records = partial.records if partial is not None else {}
                notes = partial.notes if partial is not None else []
                issues = rejected.issues
            if n in records:
                self.accepted[n] = records[n]
                self.prompt_hash_of[n] = self.written_by[n]
                self.field_issues.pop(n, None)
                self.notes += notes
                accepted_now.append(n)
                continue
            self.field_issues[n] = issues or [
                f"{n}: rejected without a field-specific issue"
            ]
            self.issue_history.setdefault(n, []).extend(self.field_issues[n])
        return accepted_now

    def _reconcile(self) -> list[str]:
        """Check the accepted fields together; returns the fields taken back.

        The pipeline's runner ends every clip with ``validate_annotation`` over
        its complete fields. A field accepted against an earlier state can fail
        it, so the same check runs here after every answer: a field with an
        issue of its own is no longer accepted and is repaired with that issue,
        and fields that require it are held back until it passes again.
        """
        if not self.accepted:
            return []
        accepted = [n for n in FIELD_NAMES if n in self.accepted]
        issues = validate_annotation(
            self._annotation(), clip=self.clip, fields=accepted
        )
        by_field: dict[str, list[str]] = {}
        for issue in issues:
            name = _issue_field(issue)
            if name in self.accepted:
                by_field.setdefault(name, []).append(issue)
            else:
                self.notes.append(f"consistency: {issue}")
        if not by_field:
            return []
        taken: list[str] = []
        for name in accepted:
            own = by_field.get(name)
            waiting = [r for r in _requires(name) if r in taken]
            if not own and not waiting:
                continue
            del self.accepted[name]
            self.prompt_hash_of.pop(name, None)
            if own:
                self.field_issues[name] = own
                self.issue_history.setdefault(name, []).extend(own)
            else:
                self.field_issues[name] = [
                    f"{name}:{HELD_BACK}{', '.join(waiting)} is not accepted yet"
                ]
            taken.append(name)
        self.notes.append(
            "consistency: "
            + ", ".join(taken)
            + " no longer passed with the other accepted fields and were taken back"
        )
        return taken

    def _targets(self) -> list[str]:
        """Fields to ask again: not accepted, and missing or wrong in themselves."""
        return [
            n
            for n in FIELD_NAMES
            if n not in self.accepted
            and (
                n not in self.written
                or any(HELD_BACK not in i for i in self.field_issues.get(n, []))
            )
        ]

    # --- the loop ------------------------------------------------------------

    async def _report(self) -> None:
        if self.on_attempts is not None and self._reported < len(self.attempts):
            await self.on_attempts(self.attempts[self._reported :])
            self._reported = len(self.attempts)

    async def _repair(self, name: str, fields: Sequence[str]) -> None:
        """One repair request for ``fields``, with the accepted fields as
        CONTEXT and each field's violations listed."""
        call = CallSpec(name, tuple(fields))
        unavailable = [
            n for n in FIELD_NAMES if n not in self.accepted and n not in fields
        ]
        issues = [i for n in fields for i in self.field_issues.get(n, [])]
        written = {n: self.written[n] for n in fields if n in self.written}
        request = repair_request(
            call,
            self._annotation(),
            self.clip,
            issues=issues,
            payload=json.dumps(written) if written else None,
            earlier=[i for n in fields for i in self.issue_history.get(n, [])],
            unavailable=unavailable,
            given=self.given,
        )
        text, attempt = await self._ask(request)
        self._absorb(text, request, attempt)
        await self._report()

    async def run(self) -> Generation:
        first = direct_request(self.clip, self.given)
        text, attempt = await self._ask(first)
        self._absorb(text, first, attempt)
        await self._report()
        rounds = max(
            self.config.max_repair_rounds, self.config.max_rounds_with_progress
        )
        for round_index in range(1, rounds + 1):
            targets = self._targets()
            if not targets:
                break
            if round_index > self.config.max_repair_rounds and not self._progress:
                self.notes.append(
                    f"repair: stopped before round {round_index}; round"
                    f" {round_index - 1} got no field accepted"
                )
                break
            fields = with_requirements(
                [n for n in targets if n != CAPTION_FIELD] or [CAPTION_FIELD],
                self.accepted,
            )
            await self._repair(f"repair_{round_index}", fields)
        # A last round that gets the last other field accepted leaves no round
        # for the caption, which is asked only once everything else passed.
        # Ask it once more then, from the complete annotation.
        if CAPTION_FIELD not in self.accepted and all(
            n in self.accepted for n in FIELD_NAMES if n != CAPTION_FIELD
        ):
            self.notes.append(
                "repair: the rounds ended with every field but the caption"
                " accepted; the caption was asked once more"
            )
            await self._repair("caption_final", [CAPTION_FIELD])
        self._reconcile()
        return Generation(
            accepted=dict(self.accepted),
            prompt_hash_of=dict(self.prompt_hash_of),
            field_issues={
                n: self.field_issues.get(n, [f"{n}: {NOT_IN_ANSWER}"])
                for n in FIELD_NAMES
                if n not in self.accepted
            },
            notes=list(self.notes),
            attempts=list(self.attempts),
            schema_mode=self.schema_mode,
        )

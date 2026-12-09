"""Batched judge items: many small, independent judgments in few calls.

A field builds items. Each item asks for one or more named parts, for example
``permissible`` and ``equivalence`` for one pair of actions. Every part is
cached on its own, under its rubric and the inputs it depends on. A part
answered once is replayed rather than asked again, and a change to one item
invalidates only that item's parts, never the rest of a batch.

Parts that are not cached go to the judge in batches. The field's context
(for example each action's text) appears once per call, and items refer to it
by id. A batch is closed by an item cap and by token budgets: its estimated
input must stay within a share of the model's input limit, and its expected
answer within a share of the output limit (the rest is room for thinking).

The answer format lists exactly the requested item ids, and every part of
every item is checked on its own: it must parse, be present, carry a one-line
reason unless it is perfect, and pass the part's own check (ranges, ids,
traces). The field's cross-part check (consistency between parts of one item)
can then reject the parts it covers (``check_parts``), keeping the others. Every valid part is kept, also from an
answer that failed as a whole: complete items are read out of an answer cut
off at the output limit. Only parts without a valid answer are asked again:

- after an item-level failure (a bad or missing item, an invalid or refused
  answer) the same items are asked once more, at the same size;
- after a size failure (an answer cut off at the output limit, or a request
  over the input limit) the remaining items are sent again in two halves,
  down to single items. A single item that still does not fit is unresolved.

A part still without a valid answer is unresolved; it is never read as a
negative. At most ``MAX_CONCURRENT_CALLS`` calls of one run are in flight.

In a cleanup pass (``Judge.settle``) every part still without a valid answer
is asked on its own, one item per call, with why its last answer was rejected
(``previous_answer_problem``), and gets one more ask than in a batched pass.
The cache key is unchanged: the question is the same, only the asking differs.
"""

import asyncio
import functools
import hashlib
import json
import operator
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal, Self, get_args

from pydantic import BaseModel, TypeAdapter, ValidationError, create_model

from egoreality.evaluator.answer_formats import (
    ANSWER_FORMATS_BEFORE_KEYING,
)
from egoreality.evaluator.judge import (
    Attempt,
    Judge,
    JudgeRequest,
    JudgeUsage,
)
from egoreality.evaluator.stats import Json

# Asks per item after item-level failures: the first request and one retry.
ROUNDS = 2
# A cleanup pass asks each remaining item once more than that.
SETTLE_ROUNDS = 3
# Token estimates. JSON text runs about 4 characters per token; 3 is cautious.
CHARS_PER_TOKEN = 3
# One answer field with its one-line reason.
OUTPUT_TOKENS_PER_PART = 120
# Shares of the model limits a batch may use. The output share leaves most of
# the output limit for the judge's thinking.
INPUT_SHARE = 0.25
OUTPUT_SHARE = 0.25
SIZE_FAILURES = ("truncated", "too_large")
# Calls of one run in flight at once.
MAX_CONCURRENT_CALLS = 4


@dataclass(frozen=True)
class Part:
    """One named judgment inside an item."""

    name: str
    # Cache namespace; parts with the same task and rubric share answers across
    # batches (a pair's equivalence asked in two stages is one judgment).
    task: str
    rubric: str
    # A value that needs no reason, such as a perfect score.
    perfect: Callable[[Json], bool]
    # The part's own check of its value for an item; returns a problem or None.
    validate: Callable[["Item", Json], str | None] = lambda _item, _value: None


@dataclass(frozen=True)
class Item:
    item_id: str
    # What the judge sees for this item; the requested parts are added.
    prompt: Mapping[str, Json]
    # Part name -> the inputs that part's answer depends on (its cache key).
    parts: Mapping[str, Json]


@dataclass(frozen=True)
class Answer:
    value: Json
    reason: str
    status: Literal["judged", "replayed", "unresolved"]

    @property
    def resolved(self) -> bool:
        return self.status != "unresolved"


@dataclass(frozen=True)
class Batch:
    task: str
    system: str
    parts: Mapping[str, Part]
    # One item's answer: ``item_id`` and, per part, ``<part>`` and
    # ``<part>_reason``. Each call's response format is ``{"items": [...]}``
    # with ``item_id`` limited to that call's items.
    answer: type[BaseModel]
    size: int
    # Shared context shown once per call for these items.
    context: Callable[[Sequence[Item]], Json]
    # The field's cross-part check of one item's values (requested and
    # replayed); a problem rejects the parts it covers that were answered here.
    check: Callable[[Item, Mapping[str, Json]], str | None] = lambda _item, _values: (
        None
    )
    # The parts the cross-part check covers; None means every part.
    check_parts: tuple[str, ...] | None = None


@dataclass
class StageLog:
    """Judge work of one evaluation stage (doc: actions, "Caching and cost")."""

    items_judged: int = 0
    cache_hits: int = 0
    requests: int = 0
    retried_items: int = 0
    # Valid items kept from an answer that failed as a whole.
    salvaged_items: int = 0
    # Batches sent again in smaller pieces after a size failure.
    size_splits: int = 0
    unresolved: int = 0
    failed_calls: Counter[str] = field(default_factory=Counter[str])
    # The largest single call, to check batch sizes against the model limits.
    peak_input_tokens: int = 0
    peak_output_tokens: int = 0
    peak_thinking_tokens: int = 0
    usage: JudgeUsage = field(default_factory=JudgeUsage)

    def note_call(self, attempt: Attempt) -> None:
        self.requests += 1
        if attempt.status != "ok":
            self.failed_calls[attempt.status] += 1
        usage = attempt.usage
        if usage is None:
            return
        self.usage = _sum_usage(self.usage, usage)
        self.peak_input_tokens = max(self.peak_input_tokens, usage.input_tokens)
        self.peak_output_tokens = max(self.peak_output_tokens, usage.output_tokens)
        self.peak_thinking_tokens = max(
            self.peak_thinking_tokens, usage.thinking_tokens
        )

    def merge(self, other: Self, /) -> Self:
        return type(self)(
            self.items_judged + other.items_judged,
            self.cache_hits + other.cache_hits,
            self.requests + other.requests,
            self.retried_items + other.retried_items,
            self.salvaged_items + other.salvaged_items,
            self.size_splits + other.size_splits,
            self.unresolved + other.unresolved,
            self.failed_calls + other.failed_calls,
            max(self.peak_input_tokens, other.peak_input_tokens),
            max(self.peak_output_tokens, other.peak_output_tokens),
            max(self.peak_thinking_tokens, other.peak_thinking_tokens),
            _sum_usage(self.usage, other.usage),
        )

    def to_json(self) -> Json:
        usage = self.usage.to_json()
        return {
            "items_judged": self.items_judged,
            "cache_hits": self.cache_hits,
            "requests": self.requests,
            "retried_items": self.retried_items,
            "salvaged_items": self.salvaged_items,
            "size_splits": self.size_splits,
            "unresolved": self.unresolved,
            "failed_calls": {
                status: self.failed_calls[status]
                for status in ("invalid", "refused", *SIZE_FAILURES)
            },
            "peak_call_tokens": {
                "input": self.peak_input_tokens,
                "output": self.peak_output_tokens,
                "thinking": self.peak_thinking_tokens,
            },
            "provider_calls": usage["calls"],
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
            "thinking_tokens": usage["thinking_tokens"],
            "cost_usd": usage["cost_usd"],
            "unpriced_calls": usage["unpriced_calls"],
        }


def _sum_usage(a: JudgeUsage, b: JudgeUsage) -> JudgeUsage:
    return JudgeUsage(
        calls=a.calls + b.calls,
        replayed=a.replayed + b.replayed,
        input_tokens=a.input_tokens + b.input_tokens,
        output_tokens=a.output_tokens + b.output_tokens,
        thinking_tokens=a.thinking_tokens + b.thinking_tokens,
        cost_usd=a.cost_usd + b.cost_usd,
        unpriced_calls=a.unpriced_calls + b.unpriced_calls,
    )


type Pending = tuple[Item, tuple[str, ...]]


@dataclass(frozen=True)
class ChunkOutcome:
    # Item id -> (why, the parts still without a valid answer).
    problems: dict[str, tuple[str, tuple[str, ...]]]
    size_failure: bool


def answer_format(answer: type[BaseModel], part: str) -> str:
    """Digest of one part's answer format: the types of its value and reason
    fields in the batch's answer model."""
    schema = {
        name: TypeAdapter(answer.model_fields[name].annotation).json_schema()
        for name in (part, f"{part}_reason")
        if name in answer.model_fields
    }
    encoded = json.dumps(schema, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()[:16]


def _key(judge: Judge, batch: Batch, name: str, inputs: Json) -> str:
    """One part's cache key: the judge, the part's task (its namespace, shared
    by every batch that asks the same judgment), its rubric text, its inputs
    and its answer format unless the format is a fixed cache-compatible shape. The batch's system prompt is left out so a judgment
    asked in two stages stays one answer; regression tests pin the prompts."""
    part = batch.parts[name]
    payload: dict[str, Json] = {"rubric": part.rubric, "inputs": inputs}
    fmt = answer_format(batch.answer, name)
    if fmt not in ANSWER_FORMATS_BEFORE_KEYING:
        payload["answer_format"] = fmt
    return judge.item_key(part.task, payload)


async def run(
    judge: Judge, batch: Batch, items: Sequence[Item], log: StageLog
) -> dict[str, dict[str, Answer]]:
    """Every requested part of every item: replayed, judged or unresolved."""
    results: dict[str, dict[str, Answer]] = {i.item_id: {} for i in items}
    pending: list[Pending] = []
    for item in items:
        replayed: dict[str, Answer] = {}
        for name, inputs in item.parts.items():
            saved = judge.recall(
                _key(judge, batch, name, inputs), batch.parts[name].task
            )
            if isinstance(saved, dict) and "value" in saved:
                replayed[name] = Answer(
                    saved["value"], str(saved.get("reason") or ""), "replayed"
                )
        # Saved answers must pass this batch's cross-part check too (a check can
        # read decisions made elsewhere); the parts it covers are asked again.
        if replayed and batch.check(
            item, {name: a.value for name, a in replayed.items()}
        ):
            for name in list(replayed):
                if batch.check_parts is None or name in batch.check_parts:
                    del replayed[name]
        log.cache_hits += len(replayed)
        results[item.item_id].update(replayed)
        missing = [name for name in item.parts if name not in replayed]
        if missing:
            pending.append((item, tuple(missing)))
    log.items_judged += sum(len(parts) for _, parts in pending)

    asks = Counter[str]()
    rounds = SETTLE_ROUNDS if judge.settle else ROUNDS
    # Cleanup pass only: why each item's last answer was rejected, starting from
    # the problems an earlier pass left.
    notes: dict[str, str] = {}
    if judge.settle:
        for item, parts in pending:
            for name in parts:
                problem = judge.last_problems.get(
                    _key(judge, batch, name, item.parts[name])
                )
                if problem:
                    notes[item.item_id] = problem
                    break

    def unresolve(entry: Pending, reason: str) -> None:
        item, parts = entry
        for name in parts:
            log.unresolved += 1
            results[item.item_id][name] = Answer(None, reason, "unresolved")
            judge.note_unresolved(
                batch.parts[name].task,
                _key(judge, batch, name, item.parts[name]),
                reason,
            )

    gate = asyncio.Semaphore(MAX_CONCURRENT_CALLS)

    async def bounded(chunk: Sequence[Pending]) -> ChunkOutcome:
        async with gate:
            return await _ask(judge, batch, chunk, results, log, notes)

    queue = _chunks(judge, batch, pending)
    while queue:
        outcomes = await asyncio.gather(*(bounded(chunk) for chunk in queue))
        sent, queue = queue, []
        retry: list[Pending] = []
        for chunk, outcome in zip(sent, outcomes, strict=True):
            # Only the parts still without a valid answer go again.
            left: list[tuple[Pending, str]] = [
                (
                    (item, outcome.problems[item.item_id][1]),
                    outcome.problems[item.item_id][0],
                )
                for item, _ in chunk
                if item.item_id in outcome.problems
            ]
            if not left:
                continue
            if outcome.size_failure:
                if len(chunk) == 1:
                    ((entry, why),) = left
                    unresolve(entry, f"too large for one call: {why}")
                    continue
                log.size_splits += 1
                entries = [entry for entry, _ in left]
                half = (len(entries) + 1) // 2
                queue += [c for c in (entries[:half], entries[half:]) if c]
                continue
            for entry, why in left:
                item_id = entry[0].item_id
                asks[item_id] += 1
                if asks[item_id] >= rounds:
                    unresolve(entry, why)
                else:
                    log.retried_items += 1
                    retry.append(entry)
                    if judge.settle:
                        notes[item_id] = why
        queue += _chunks(judge, batch, retry)
    return results


def _prompt(
    batch: Batch, chunk: Sequence[Pending], notes: Mapping[str, str] | None = None
) -> str:
    notes = notes or {}
    return json.dumps(
        {
            "context": batch.context([item for item, _ in chunk]),
            "items": [
                {
                    "item_id": item.item_id,
                    **item.prompt,
                    "judge": list(parts),
                    **(
                        {
                            "previous_answer_problem": (
                                "An earlier answer to this item was rejected: "
                                f"{notes[item.item_id]}. Answer again, following "
                                "the answer format and every rule exactly."
                            )
                        }
                        if item.item_id in notes
                        else {}
                    ),
                }
                for item, parts in chunk
            ],
        },
        indent=1,
    )


def _fits(judge: Judge, batch: Batch, chunk: Sequence[Pending]) -> bool:
    """Whether a chunk stays within the item cap and the token budgets."""
    if len(chunk) > batch.size:
        return False
    max_input, max_output = judge.limits()
    answer_tokens = sum(len(parts) for _, parts in chunk) * OUTPUT_TOKENS_PER_PART
    if answer_tokens > max_output * OUTPUT_SHARE:
        return False
    if max_input is None:
        return True
    text = len(batch.system) + len(_prompt(batch, chunk))
    return text / CHARS_PER_TOKEN <= max_input * INPUT_SHARE


def _chunks(
    judge: Judge, batch: Batch, pending: Sequence[Pending]
) -> list[list[Pending]]:
    """Greedy chunks in item order, one set of requested parts per chunk (so
    one response format can require exactly those parts); a single oversized
    item still goes alone. A cleanup pass sends every item alone."""
    if judge.settle:
        return [[entry] for entry in pending]
    by_parts: dict[tuple[str, ...], list[Pending]] = {}
    for entry in pending:
        by_parts.setdefault(entry[1], []).append(entry)
    chunks: list[list[Pending]] = []
    for group in by_parts.values():
        current: list[Pending] = []
        for entry in group:
            if current and not _fits(judge, batch, [*current, entry]):
                chunks.append(current)
                current = []
            current.append(entry)
        if current:
            chunks.append(current)
    return chunks


def _required(annotation: object) -> object:
    """``X | None`` without ``None``: a requested part may not be left empty."""
    args = [a for a in get_args(annotation) if a is not type(None)]
    if type(None) not in get_args(annotation):
        return annotation
    return functools.reduce(operator.or_, args)


def _envelope(
    answer: type[BaseModel], ids: Sequence[str], parts: Sequence[str]
) -> type[BaseModel]:
    """This call's response format: one answer per item, ids limited to this
    call's items, and exactly the requested parts, each required (their
    reasons stay optional). The answer model's own fields leave every part
    optional, so without this the judge may skip a part it was asked for."""
    item_ids = StrEnum("ItemId", [(f"i{n}", item_id) for n, item_id in enumerate(ids)])
    fields: dict[str, tuple[object, object]] = {"item_id": (item_ids, ...)}
    for name in parts:
        fields[name] = (_required(answer.model_fields[name].annotation), ...)
        reason = answer.model_fields.get(f"{name}_reason")
        if reason is not None:
            fields[f"{name}_reason"] = (reason.annotation, None)
    item = create_model(f"{answer.__name__}Item", **fields)  # pyright: ignore[reportCallIssue, reportArgumentType]
    return create_model(f"{answer.__name__}Batch", items=(list[item], ...))  # pyright: ignore[reportInvalidTypeForm]


async def _ask(
    judge: Judge,
    batch: Batch,
    chunk: Sequence[Pending],
    results: dict[str, dict[str, Answer]],
    log: StageLog,
    notes: Mapping[str, str] | None = None,
) -> ChunkOutcome:
    """One call for a chunk; keeps every valid item, even of a failed answer."""
    wanted = {item.item_id: (item, parts) for item, parts in chunk}
    attempt = await judge.ask(
        JudgeRequest(
            task=batch.task,
            system=batch.system,
            prompt=_prompt(batch, chunk, notes),
            schema=_envelope(batch.answer, list(wanted), chunk[0][1]),
        )
    )
    log.note_call(attempt)
    failed = attempt.status != "ok"
    detail = attempt.detail or attempt.status if failed else "no answer"
    problems = {item_id: (detail, parts) for item_id, (_, parts) in wanted.items()}
    output = attempt.output
    answers = (
        output.get("items")
        if not failed and isinstance(output, dict)
        else salvage_items(attempt.raw_text or "")
    )
    seen: set[str] = set()
    for answer in answers if isinstance(answers, list) else []:
        if not isinstance(answer, dict):
            continue
        item_id = answer.get("item_id")
        if not isinstance(item_id, str) or item_id not in wanted:
            continue
        item, parts = wanted[item_id]
        if item_id in seen:
            problems[item_id] = ("more than one answer for the item", parts)
            continue
        seen.add(item_id)
        values, bad = _read(batch, item, parts, answer, results[item_id])
        for name, (value, reason) in values.items():
            judge.remember(
                _key(judge, batch, name, item.parts[name]),
                batch.parts[name].task,
                {"value": value, "reason": reason},
            )
            results[item_id][name] = Answer(value, reason, "judged")
        if values and failed:
            log.salvaged_items += 1
        if bad:
            problems[item_id] = ("; ".join(bad.values()), tuple(bad))
        else:
            del problems[item_id]
    return ChunkOutcome(problems, attempt.status in SIZE_FAILURES)


def salvage_items(text: str) -> list[Json]:
    """The complete answer objects in a response's ``items`` list, also when
    the response was cut off or failed validation as a whole."""
    try:
        document: object = json.loads(text)
    except json.JSONDecodeError:
        document = None
    if isinstance(document, dict):
        items = document.get("items")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        return list(items) if isinstance(items, list) else []  # pyright: ignore[reportUnknownArgumentType]
    start = text.find('"items"')
    bracket = text.find("[", start) if start >= 0 else -1
    if bracket < 0:
        return []
    decoder = json.JSONDecoder()
    found: list[Json] = []
    position = bracket + 1
    while True:
        while position < len(text) and text[position] in " \t\r\n,":
            position += 1
        if position >= len(text) or text[position] == "]":
            return found
        try:
            value, position = decoder.raw_decode(text, position)
        except json.JSONDecodeError:
            return found
        found.append(value)


def _parse(
    batch: Batch, answer: dict[str, Json], parts: tuple[str, ...]
) -> tuple[dict[str, Json], dict[str, str]]:
    """The item's answer as the answer model, dropping only the parts whose
    fields fail to parse (each then counts as invalid)."""
    bad: dict[str, str] = {}
    current = dict(answer)
    for _ in range(len(parts) + 1):
        try:
            return batch.answer.model_validate(current).model_dump(mode="json"), bad
        except ValidationError as error:
            fields = {str(e["loc"][0]) for e in error.errors() if e["loc"]}
            broken = [n for n in parts if n in fields or f"{n}_reason" in fields]
            if not broken:
                return {}, {n: "answer format" for n in parts}
            for name in broken:
                bad[name] = f"{name}: answer format"
                current.pop(name, None)
                current.pop(f"{name}_reason", None)
    return {}, {n: "answer format" for n in parts}


def _read(
    batch: Batch,
    item: Item,
    parts: tuple[str, ...],
    answer: dict[str, Json],
    known: Mapping[str, Answer],
) -> tuple[dict[str, tuple[Json, str]], dict[str, str]]:
    """(valid parts with value and reason, failed parts with their problem)."""
    parsed, bad = _parse(batch, answer, parts)
    values: dict[str, tuple[Json, str]] = {}
    for name in parts:
        if name in bad:
            continue
        value = parsed.get(name)
        if value is None:
            bad[name] = f"{name}: missing"
            continue
        reason = parsed.get(f"{name}_reason")
        text = reason.strip() if isinstance(reason, str) else ""
        part = batch.parts[name]
        if not text and not part.perfect(value):
            bad[name] = f"{name}: a reason is required"
            continue
        problem = part.validate(item, value)
        if problem is not None:
            bad[name] = f"{name}: {problem}"
            continue
        values[name] = (value, text)
    combined: dict[str, Json] = {
        name: a.value for name, a in known.items() if a.resolved
    }
    combined.update({name: v for name, (v, _) in values.items()})
    problem = batch.check(item, combined)
    if problem is not None:
        # An inconsistency rejects only the parts the check covers; the item's
        # other valid parts are kept.
        covered = [
            name
            for name in values
            if batch.check_parts is None or name in batch.check_parts
        ]
        for name in covered:
            bad[name] = problem
            del values[name]
    return values, bad

"""Evaluate one clip, and a cohort of clips, with the EgoReality evaluator."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field

from egoreality.taxonomy.records import Interval

from egoreality.evaluator.batching import StageLog
from egoreality.evaluator.inputs import (
    InvalidInput,
    Side,
    validate_side,
)
from egoreality.evaluator.judge import Judge
from egoreality.evaluator.stats import Json
from egoreality.evaluator.context import Clip
from egoreality.evaluator.entities import match_entities
from egoreality.evaluator.metrics import Board
from egoreality.evaluator.parents import (
    match_actions,
    match_task_nodes,
    pair_criteria,
)
from egoreality.evaluator.scoring import TIMED, Scorer
from egoreality.evaluator.units import (
    SupportMode,
    Units,
    UnitsMode,
)

STAGES = ("actions", "subtasks", "criteria", "units")
# Cleanup passes after the batched pass, at most; they stop early when nothing
# is unresolved or a pass saves no new answer.
DEFAULT_SETTLE_PASSES = 3


@dataclass
class Stages:
    logs: dict[str, StageLog] = field(
        default_factory=lambda: {name: StageLog() for name in STAGES}
    )

    def to_json(self) -> Json:
        return {name: log.to_json() for name, log in self.logs.items()}


@dataclass
class ClipResult:
    clip_id: str
    board: Board | None
    issues: dict[str, list[str]]
    notes: dict[str, Json]

    def to_json(self) -> dict[str, Json]:
        return {
            "clip_id": self.clip_id,
            "evaluable": self.board is not None,
            "issues": {k: list(v) for k, v in self.issues.items()},
            "fields": self.board.to_json() if self.board is not None else None,
            "matching": self.notes,
        }


def clip_interval(reference: Side, prediction: Side) -> Interval:
    """The interval the clip is scored on: the reference's stated interval, else
    the prediction's, else the span of the reference's activity_tags timeline,
    which covers the clip. The two sides may state slightly different ends (a
    pipeline result keeps the video's exact length, an export rounds it)."""
    for stated in (reference.clip, prediction.clip):
        if stated is not None:
            return stated
    spans: list[tuple[float, float]] = []
    records = reference.raw.get("activity_tags")
    for record in records if isinstance(records, list) else []:  # pyright: ignore[reportUnknownVariableType]
        if isinstance(record, dict):
            interval = record.get("interval")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            if isinstance(interval, dict):
                spans.append((float(interval["start_s"]), float(interval["end_s"])))  # pyright: ignore[reportUnknownArgumentType]
    if not spans:
        raise InvalidInput(
            "no clip interval: the reference has no activity_tags timeline"
        )
    return Interval(start_s=min(s for s, _ in spans), end_s=max(e for _, e in spans))


async def evaluate_clip(
    clip_id: str,
    reference: Side,
    prediction: Side,
    judge: Judge,
    units_store: dict[str, Json],
    stages: Stages,
    support: SupportMode = "standard",
    split: UnitsMode = "full",
) -> ClipResult:
    interval = clip_interval(reference, prediction)
    # Each side is checked against the interval it states itself.
    ref_gate = validate_side(reference, reference.clip or interval)
    pred_gate = validate_side(prediction, prediction.clip or interval)
    issues = {"reference": ref_gate.issues, "prediction": pred_gate.issues}
    if not (ref_gate.valid and pred_gate.valid):
        return ClipResult(clip_id, None, issues, {})
    if ref_gate.annotation is None or pred_gate.annotation is None:
        return ClipResult(clip_id, None, issues, {})
    clip = Clip(
        clip_id,
        (interval.start_s, interval.end_s),
        ref_gate.annotation,
        pred_gate.annotation,
        judge,
    )
    await match_entities(clip)
    await match_actions(clip, stages.logs["actions"])
    await match_task_nodes(clip, stages.logs["subtasks"])
    await pair_criteria(clip, stages.logs["criteria"])
    units = Units(units_store, support, split)
    board = Scorer(clip, units).run()
    await units.run(judge, board, TIMED, stages.logs["units"])
    return ClipResult(clip_id, board, issues, clip.notes)


@dataclass(frozen=True)
class ClipPair:
    clip_id: str
    reference: Side
    prediction: Side


@dataclass
class Cohort:
    """The last pass's results and stage logs; the judge's ``settlement()``
    says what each pass asked and what is still unresolved."""

    results: list[ClipResult]
    stages: Stages


async def score_clips(
    clips: Sequence[ClipPair],
    judge: Judge,
    units_store: dict[str, Json],
    *,
    settle_passes: int = DEFAULT_SETTLE_PASSES,
    concurrency: int = 1,
    support: SupportMode = "standard",
    split: UnitsMode = "full",
    on_clip: Callable[[ClipResult], Awaitable[None]] | None = None,
) -> Cohort:
    """Score every clip, then run cleanup passes while judgments stay unresolved.

    A judgment without a valid answer is unresolved, and a link or pairing left
    unresolved scores as not matched. Each cleanup pass therefore scores every
    clip again from the start: saved answers replay, so only the unresolved
    judgments are asked again, each on its own with why its last answer was
    rejected, and any new question a settled answer opens (a pairing that now
    forms) is asked too. The last pass's scores are the result. Passes stop when
    nothing is unresolved or a pass saves no new answer.

    ``support`` picks the rubric free-text units are checked with and
    ``split`` how texts are split into units (see ``units``). ``on_clip`` runs after each clip of every pass, for example to save the
    judge cache so an interrupted run resumes cheaply.
    """
    gate = asyncio.Semaphore(max(1, concurrency))

    async def one_pass(*, settle: bool) -> tuple[list[ClipResult], Stages, Json]:
        stages = Stages()
        judge.start_pass(settle=settle)

        async def one(pair: ClipPair) -> ClipResult:
            async with gate:
                result = await evaluate_clip(
                    pair.clip_id,
                    pair.reference,
                    pair.prediction,
                    judge,
                    units_store,
                    stages,
                    support,
                    split,
                )
                if on_clip is not None:
                    await on_clip(result)
                return result

        results = list(await asyncio.gather(*(one(pair) for pair in clips)))
        return results, stages, judge.end_pass()

    results, stages, last = await one_pass(settle=False)
    for _ in range(settle_passes):
        if not _count(last, "unresolved_judgments"):
            break
        results, stages, last = await one_pass(settle=True)
        if not _count(last, "new_answers"):
            break
    return Cohort(results, stages)


def _count(summary: Json, key: str) -> int:
    value = summary.get(key) if isinstance(summary, dict) else None
    return value if isinstance(value, int) else 0


def pooled(results: Sequence[ClipResult]) -> Board:
    board = Board()
    for r in results:
        if r.board is not None:
            board.merge(r.board)
    return board


def table(board: Board) -> str:
    """The pooled scores as a plain-text table."""

    def pct(value: Json) -> str:
        if isinstance(value, dict):
            v = value.get("value")
            return f"{100 * v:5.1f}" if isinstance(v, int | float) else "    –"
        return "    –"

    rows = [
        f"{'field / label':38} {'L-rec':>6} {'L-prec':>6} {'T-rec':>6} {'T-prec':>6} {'match':>6} {'cover':>6}"
    ]
    data = board.to_json()
    if not isinstance(data, Mapping):
        return ""
    for name, scores in data.items():
        if not isinstance(scores, Mapping):
            continue
        rows.append(
            f"{name:38} {'':>6} {'':>6} {pct(scores.get('temporal_recall')):>6} "
            f"{pct(scores.get('temporal_precision')):>6} {pct(scores.get('prediction_match_rate')):>6} "
            f"{pct(scores.get('coverage')):>6}"
        )
        labels = scores.get("labels")
        if isinstance(labels, Mapping):
            for sub, values in labels.items():
                if isinstance(values, Mapping):
                    rows.append(
                        f"  {sub:36} {pct(values.get('recall')):>6} {pct(values.get('precision')):>6}"
                    )
    return "\n".join(rows)

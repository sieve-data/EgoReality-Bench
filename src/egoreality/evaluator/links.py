"""Pairwise links joined into groups: how actions and subtasks are matched.

Candidates are every reference/prediction pair whose time overlaps by more than
zero; no IoU threshold. For each candidate the judge answers one weak question:
do the two describe the same activity, a piece of it, or share a piece? The
links are then joined: records connected through links form one group, which
can be one to one, one to many, many to one or many to many. There is no
group-level check and one pass. A record with no link is in no group.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from pydantic import BaseModel

from egoreality.evaluator import batching
from egoreality.evaluator.batching import (
    Batch,
    Item,
    Part,
    StageLog,
)
from egoreality.evaluator.judge import Judge
from egoreality.evaluator.stats import Json
from egoreality.evaluator.temporal import Span, overlap
from egoreality.evaluator.context import (
    Grouping,
    as_json,
    join_links,
)

LINK_BATCH = 30


class LinkAnswer(BaseModel):
    item_id: str
    linked: bool | None = None
    linked_reason: str | None = None


@dataclass(frozen=True)
class LinkTask:
    """One field's link question."""

    task: str
    system: str
    rubric: str
    gid_prefix: str


@dataclass(frozen=True)
class Record:
    rid: str
    label: str
    spans: tuple[Span, ...]
    card: Mapping[str, object]


async def link_and_join(
    judge: Judge,
    spec: LinkTask,
    references: Sequence[Record],
    predictions: Sequence[Record],
    log: StageLog,
    *,
    eligible: Callable[[Record, Record], bool] = lambda _r, _p: True,
) -> tuple[Grouping, list[Json]]:
    """Judge every overlapping pair, join the links; also return the decisions."""
    # The judge is told its role and the question; both are in the cache key.
    told = f"{spec.system}\n\n{spec.rubric}"
    part = Part("linked", spec.task, told, lambda v: v is False)
    items: list[Item] = []
    pairs: dict[str, tuple[Record, Record, float]] = {}
    for r in references:
        for p in predictions:
            shared = overlap(r.spans, p.spans)
            if shared <= 0 or not eligible(r, p):
                continue
            item_id = f"{r.label}~{p.label}"
            pairs[item_id] = (r, p, shared)
            items.append(
                Item(
                    item_id,
                    {
                        "reference_id": r.label,
                        "candidate_id": p.label,
                        "overlap_s": round(shared, 2),
                    },
                    {
                        part.name: as_json(
                            {
                                "reference": r.card,
                                "candidate": p.card,
                                "overlap_s": round(shared, 2),
                            }
                        )
                    },
                )
            )
    cards = {r.label: r.card for r in [*references, *predictions]}

    def context(chunk: Sequence[Item]) -> Json:
        shown = sorted(
            {str(i.prompt["reference_id"]) for i in chunk}
            | {str(i.prompt["candidate_id"]) for i in chunk}
        )
        return as_json({"records": [{"id": label, **cards[label]} for label in shown]})

    batch = Batch(
        task=spec.task,
        system=told,
        parts={part.name: part},
        answer=LinkAnswer,
        size=LINK_BATCH,
        context=context,
    )
    answers = await batching.run(judge, batch, items, log)
    links: list[tuple[str, str]] = []
    decisions: list[Json] = []
    for item_id, (r, p, shared) in pairs.items():
        answer = answers.get(item_id, {}).get(part.name)
        linked = answer is not None and answer.value is True
        if linked:
            links.append((r.rid, p.rid))
        decisions.append(
            {
                "reference": r.rid,
                "prediction": p.rid,
                "overlap_s": round(shared, 3),
                "linked": answer.value if answer is not None else None,
                "status": answer.status if answer is not None else "unresolved",
                "reason": answer.reason if answer is not None else "",
            }
        )
    order = {
        rec.rid: min(s for s, _ in rec.spans) for rec in [*references, *predictions]
    }
    return join_links(spec.gid_prefix, links, order), decisions

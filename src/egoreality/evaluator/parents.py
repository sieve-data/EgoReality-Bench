"""Matching the parent fields after entities: actions, task nodes and criteria.

Actions and subtasks use pairwise links joined into groups (``links``). The task
pairs one to one directly, since every clip has exactly one task per side.
Criteria are paired by meaning inside each task-node group, so criterion
results (outcome) and criterion references (action_rationale) can be checked.

Evidence cards hold no graded labels: participant roles, objectives, criteria,
outcomes and rationales never appear on a card.
"""

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel
from egoreality.taxonomy import models as m
from egoreality.taxonomy.records import Availability, Claim

from egoreality.evaluator import batching
from egoreality.evaluator.batching import (
    Batch,
    Item,
    Part,
    StageLog,
)
from egoreality.evaluator.stats import Json
from egoreality.evaluator.context import Clip, Group, Grouping
from egoreality.evaluator.links import (
    LinkTask,
    Record,
    link_and_join,
)

type Side = Literal["reference", "prediction"]

ACTION_LINK = LinkTask(
    task="grouped/actions/link",
    gid_prefix="A",
    system="""You compare action records from two annotations of the same \
egocentric video clip. Each record has a description, its time, evidence notes, the \
entities taking part, the wearer's hands involved, and its neighbouring actions. An entity written "E<n>" is one both \
annotations agree on: the same E<n> on both sides is the same thing; other entities \
are given by name. hand_left and hand_right are the wearer's hands on both sides.""",
    rubric="""Do the reference record and the candidate record describe the same \
activity, a piece of it, or share a piece of it? Answer true when one is the same \
activity as the other, a part of it, contains it, or the two share a part. Annotations \
cut activities differently: one long action against several short ones is normal, and \
their times need not line up. Answer false when they describe different activities that \
merely happen at the same time, or overlap only by a sliver at a boundary. Read the \
descriptions first. The other clues help, but a clue missing on one side is not \
evidence against a link, and different participant lists alone do not rule one out.""",
)

SUBTASK_LINK = LinkTask(
    task="grouped/subtasks/link",
    gid_prefix="S",
    system="""You compare subtask records from two annotations of the same egocentric \
video clip. Each record has a description, its active times, evidence notes, the \
actions it contains, the entities those actions involve, and its neighbouring \
subtasks. An action written "A<n>" is one both annotations agree on: the same A<n> on \
both sides is the same activity. An entity written "E<n>" is likewise shared.""",
    rubric="""Do the reference subtask and the candidate subtask describe the same \
stage of the work, a piece of it, or share a piece of it? Answer true when one is the \
same stage as the other, a part of it, contains it, or the two share a part. \
Annotations cut work into subtasks differently, and times need not line up. Answer \
false when they are different stages that happen at the same time, or overlap only by \
a sliver at a boundary. Shared actions (the same A<n>) are strong evidence; a clue \
missing on one side is not evidence against a link.""",
)

CRITERIA_SYSTEM = """You compare the completion criteria of corresponding task nodes \
in two annotations of the same egocentric video clip."""

CRITERIA_RUBRIC = """Pair each reference criterion with the candidate criterion that \
states the same requirement, judged by meaning, not wording. A pair needs the same \
condition to be checked; a broader or narrower requirement is still a pair when it \
tests the same thing, but two different conditions are not. Each criterion is in at \
most one pair. Leave a criterion out when nothing on the other side states its \
requirement. Answer with the list of pairs as {reference_id, candidate_id}."""


# What the judge is told: its role, then the rule; both are in the cache key.
CRITERIA_INSTRUCTIONS = f"{CRITERIA_SYSTEM}\n\n{CRITERIA_RUBRIC}"


class CriterionPair(BaseModel):
    reference_id: str
    candidate_id: str


class CriteriaAnswer(BaseModel):
    item_id: str
    pairs: list[CriterionPair] | None = None
    pairs_reason: str | None = None


def _text[T](claim: Claim[T]) -> T | None:
    return claim.value if claim.availability == Availability.KNOWN else None


def _sec(start: float, end: float) -> list[float]:
    return [round(start, 1), round(end, 1)]


class Labels:
    """Shared labels for matched entities (E<n>) and action groups (A<n>)."""

    def __init__(self, clip: Clip) -> None:
        self.clip = clip
        self.names = {
            "reference": {
                f"entity_tracks:{t.key}": t.name for t in clip.reference.entity_tracks
            },
            "prediction": {
                f"entity_tracks:{t.key}": t.name for t in clip.prediction.entity_tracks
            },
        }
        self.shared: dict[Side, dict[str, str]] = {"reference": {}, "prediction": {}}
        for n, (ref, pair) in enumerate(sorted(clip.entities.items()), 1):
            fixed = ref.split(":")[1] if ref.split(":")[1] in m.FIXED_KEYS else None
            self.shared["reference"][ref] = fixed or f"E{n}"
            self.shared["prediction"][pair.prediction] = fixed or f"E{n}"

    def entity(self, side: Side, entity: str) -> str:
        name = self.names[side].get(entity, entity)
        label = self.shared[side].get(entity)
        if label is None:
            return name
        return label if label in m.FIXED_KEYS else f"{label} ({name})"


def _annotation(clip: Clip, side: Side) -> m.Annotation:
    return clip.reference if side == "reference" else clip.prediction


def action_cards(clip: Clip, side: Side, labels: Labels) -> list[Record]:
    a = _annotation(clip, side)
    ordered = sorted(a.actions, key=lambda x: (x.interval.start_s, x.key))
    records: list[Record] = []
    prefix = "R" if side == "reference" else "P"
    for index, act in enumerate(ordered):
        hands = sorted(
            {h.hand_ref.split(":")[1] for h in a.hand_role if h.action_ref == act.id}
        )
        before = ordered[index - 1] if index > 0 else None
        after = ordered[index + 1] if index + 1 < len(ordered) else None
        card: dict[str, object] = {
            "description": _text(act.description),
            "interval_s": _sec(act.interval.start_s, act.interval.end_s),
            "evidence": [e.observation for e in act.evidence],
            "participants": sorted(
                {labels.entity(side, p.entity_ref) for p in act.participants}
            ),
            "hands": list(hands),
            "previous_action": _text(before.description)
            if before is not None
            else None,
            "next_action": _text(after.description) if after is not None else None,
        }
        records.append(
            Record(
                act.id or act.key,
                f"{prefix}{index + 1}",
                ((act.interval.start_s, act.interval.end_s),),
                card,
            )
        )
    return records


def subtask_cards(clip: Clip, side: Side, labels: Labels) -> list[Record]:
    a = _annotation(clip, side)
    actions = {x.id: x for x in a.actions}
    grouping = (
        clip.actions.by_reference if side == "reference" else clip.actions.by_prediction
    )
    active = {
        n.id or n.key: m.active_time(n, a) for n in a.task_nodes if n.level == "subtask"
    }
    subtasks = sorted(
        (n for n in a.task_nodes if n.level == "subtask"),
        key=lambda n: (
            active[n.id or n.key][0].start_s if active[n.id or n.key] else 0.0,
            n.key,
        ),
    )
    prefix = "R" if side == "reference" else "P"
    records: list[Record] = []
    for index, node in enumerate(subtasks):
        contained: list[object] = []
        entities: set[str] = set()
        for ref in node.action_refs or []:
            act = actions.get(ref)
            if act is None:
                continue
            group = grouping.get(ref)
            contained.append(
                {
                    "action": group or "unmatched",
                    "description": _text(act.description),
                }
            )
            entities |= {labels.entity(side, p.entity_ref) for p in act.participants}
        before = subtasks[index - 1] if index > 0 else None
        after = subtasks[index + 1] if index + 1 < len(subtasks) else None
        card: dict[str, object] = {
            "description": _text(node.description),
            "active_intervals_s": [
                _sec(i.start_s, i.end_s) for i in active[node.id or node.key]
            ],
            "evidence": [e.observation for e in node.evidence],
            "contained_actions": contained,
            "entities": sorted(entities),
            "previous_subtask": _text(before.description)
            if before is not None
            else None,
            "next_subtask": _text(after.description) if after is not None else None,
        }
        records.append(
            Record(
                node.id or node.key,
                f"{prefix}{index + 1}",
                tuple((i.start_s, i.end_s) for i in active[node.id or node.key]),
                card,
            )
        )
    return records


async def match_actions(clip: Clip, log: StageLog) -> None:
    labels = Labels(clip)
    grouping, decisions = await link_and_join(
        clip.judge,
        ACTION_LINK,
        action_cards(clip, "reference", labels),
        action_cards(clip, "prediction", labels),
        log,
    )
    clip.actions = grouping
    clip.notes["actions"] = {"groups": grouping.to_json(), "links": decisions}


async def match_task_nodes(clip: Clip, log: StageLog) -> None:
    grouping = Grouping()
    ref_task = [n for n in clip.reference.task_nodes if n.level == "task"]
    pred_task = [n for n in clip.prediction.task_nodes if n.level == "task"]
    if len(ref_task) == 1 and len(pred_task) == 1:
        task = Group(
            "T",
            (ref_task[0].id or ref_task[0].key,),
            (pred_task[0].id or pred_task[0].key,),
        )
        grouping.add(task)
        grouping.link(task.references[0], task.predictions[0])
    labels = Labels(clip)
    subtasks, decisions = await link_and_join(
        clip.judge,
        SUBTASK_LINK,
        subtask_cards(clip, "reference", labels),
        subtask_cards(clip, "prediction", labels),
        log,
    )
    for group in subtasks.groups:
        grouping.add(group)
    for r, partners in subtasks.reference_partners.items():
        for p in partners:
            grouping.link(r, p)
    clip.task_nodes = grouping
    clip.notes["task_nodes"] = {"groups": grouping.to_json(), "links": decisions}


async def pair_criteria(clip: Clip, log: StageLog) -> None:
    """Pair criteria by meaning inside each task-node group."""
    nodes: dict[Side, dict[str | None, m.TaskNode]] = {
        "reference": {n.id: n for n in clip.reference.task_nodes},
        "prediction": {n.id: n for n in clip.prediction.task_nodes},
    }
    # Group -> criterion label -> (node id, criterion key).
    lookup: dict[str, dict[str, tuple[str, str]]] = {}

    def listed(gid: str, side: Side, members: Sequence[str], prefix: str) -> list[Json]:
        shown: list[Json] = []
        for node_id in members:
            node = nodes[side].get(node_id)
            if node is None:
                continue
            for c in node.criteria:
                label = f"{prefix}{len(shown) + 1}"
                lookup.setdefault(gid, {})[label] = (node_id, c.key)
                shown.append(
                    {
                        "id": label,
                        "description": c.description,
                        "objective": _text(node.objective),
                    }
                )
        return shown

    def validate(item: Item, value: Json) -> str | None:
        ids = lookup.get(item.item_id, {})
        if not isinstance(value, list):
            return "pairs is a list"
        seen: set[str] = set()
        for pair in value:
            if not isinstance(pair, dict):
                return "each pair is an object"
            r = str(pair.get("reference_id"))
            c = str(pair.get("candidate_id"))
            if (
                r not in ids
                or c not in ids
                or not r.startswith("R")
                or not c.startswith("C")
            ):
                return "unknown criterion id"
            if r in seen or c in seen:
                return "a criterion is in at most one pair"
            seen |= {r, c}
        return None

    part = Part(
        "pairs",
        "grouped/criteria/pair",
        CRITERIA_INSTRUCTIONS,
        lambda _v: True,
        validate,
    )
    items: list[Item] = []
    for group in clip.task_nodes.groups:
        refs = listed(group.gid, "reference", group.references, "R")
        preds = listed(group.gid, "prediction", group.predictions, "C")
        if refs and preds:
            items.append(
                Item(
                    group.gid,
                    {"reference_criteria": refs, "candidate_criteria": preds},
                    {part.name: {"reference": refs, "candidate": preds}},
                )
            )
    batch = Batch(
        task="grouped/criteria/pair",
        system=CRITERIA_INSTRUCTIONS,
        parts={part.name: part},
        answer=CriteriaAnswer,
        size=10,
        context=lambda _chunk: None,
    )
    answers = await batching.run(clip.judge, batch, items, log)
    decisions: dict[str, Json] = {}
    for gid, got in answers.items():
        answer = got.get(part.name)
        if answer is None or not isinstance(answer.value, list):
            decisions[gid] = {"status": "unresolved"}
            continue
        ids = lookup[gid]
        pairs: list[tuple[tuple[str, str], tuple[str, str]]] = []
        for pair in answer.value:
            if isinstance(pair, dict):
                pairs.append(
                    (ids[str(pair["reference_id"])], ids[str(pair["candidate_id"])])
                )
        clip.criteria[gid] = pairs
        decisions[gid] = {
            "status": answer.status,
            "pairs": [[list(r), list(p)] for r, p in pairs],
        }
    clip.notes["criteria"] = decisions

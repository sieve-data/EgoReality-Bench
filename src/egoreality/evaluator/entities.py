"""entity_tracks matching in three passes.

Pass 1, own record: the judge sees each reference entity (A) against every
predicted entity whose existence overlaps it (B1, B2, ... in a shuffled order).
The wearer and the hands pair by key. A pair is locked when the judge calls
exactly one candidate ``same`` and nothing else looks like either side: no other
candidate of A is ``same``, ``probably_same``, ``unsure``, ``member_of`` or
``contains``, and no other reference entity gives B any of those verdicts.
Every other reference entity stays open, with the question pass 1 left (unsure,
part or collection, contested, look-alike), or none when every candidate was
``different``.

Pass 2, all clues: each open reference entity is judged against the open
candidates again, now with clue cards for both sides. Clues are ungraded facts
from downstream fields: which hand touches it and when (hand_contact), that it
moves and when (object_motion), which entities it relates to and when
(spatial_relations: a locked partner shows as matched, with the same label on
both sides, others by name), and the actions it takes part in (by description
and time). Graded labels (kind, class, attributes, relation values, motion
types, contact types, roles) never appear. The judge answers ``same``,
``different`` or ``still_open`` per candidate and names the clue that decided.

Pass 3, upgraded partners: only open entities whose cards changed, because a
relation partner was matched in pass 2. Their open question is pass 2's reason.

Locked pairs are never reopened. ``same`` answers are accepted one to one, by
in-view overlap, then key. A missing clue is not evidence against a match.
"""

import asyncio
import hashlib
import json
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field
from egoreality.taxonomy import models as m

from egoreality.evaluator.judge import JudgeRequest
from egoreality.evaluator.temporal import Span, overlap, union
from egoreality.evaluator.context import (
    Clip,
    EntityPair,
    as_json,
)

FIXED = tuple(f"entity_tracks:{k}" for k in m.FIXED_KEYS)
# Verdicts that make a candidate look like the anchor.
LOOKS_ALIKE = frozenset({"same", "probably_same", "unsure", "member_of", "contains"})
CLUES = ("own_record", "hand_contact", "object_motion", "spatial_relations", "actions")
MAX_CLUES = 12

type OwnVerdict = Literal[
    "same", "probably_same", "unsure", "different", "member_of", "contains"
]
type ClueVerdict = Literal["same", "different", "still_open"]
type Clue = Literal[
    "own_record",
    "hand_contact",
    "object_motion",
    "spatial_relations",
    "actions",
    "none",
]

OWN_SYSTEM = """You align entities between two annotations of the same egocentric \
video clip.

You get one anchor entity from annotation A and candidate entities from annotation B. \
For each candidate decide whether it denotes the same physical thing as the anchor:
- same: certainly the same entity.
- probably_same: very likely the same entity; minor doubt.
- unsure: could be the same, but the records do not settle it.
- different: a different entity.
- member_of: the candidate is one member of the anchor, which is a collection \
(e.g. one leaf of a pile of leaves).
- contains: the candidate is a collection that includes the anchor.

Names need not match ("red cap" can be "red hat"). A record that describes the whole \
group but is marked individual is still "same": a wrong individual/collection status is \
not a granularity difference. Timing (exists_s, in_view_s) is rough context only. Give \
exactly one verdict per candidate with a one-sentence reason."""

CLUE_SYSTEM = """You align entities between two annotations of the same egocentric \
video clip. An earlier look at the entities' own records did not settle these.

You get one anchor entity from annotation A and candidate entities from annotation B. \
Each entity now has a clue card from the rest of its annotation:
- hand_contact: which of the wearer's hands touches it, and when.
- object_motion: when it moves.
- spatial_relations: which entities it is related to, and when. A partner written \
"M<n>" is an entity both annotations already agree on: the same M<n> on both sides is \
the same thing. Other partners are given by name.
- actions: the actions it takes part in, with their descriptions and times.
open_question says why the earlier look did not settle the anchor.

For each candidate answer:
- same: the clues settle that it is the same physical thing as the anchor.
- different: the clues settle that it is a different thing.
- still_open: the clues still do not settle it.
Name the clue that decided (own_record if the records alone decide, none if nothing \
does). Rules: a clue missing on one side is not evidence against a match, since \
annotations differ in detail. Two things used together in the same actions or touching \
each other are not the same thing. Similar timing alone does not make two entities the \
same. Give exactly one answer per candidate with a one-sentence reason."""


class OwnAnswer(BaseModel):
    candidate_id: str
    verdict: OwnVerdict
    reason: str = Field(min_length=1)


class OwnJudgment(BaseModel):
    verdicts: list[OwnAnswer]


class ClueAnswer(BaseModel):
    candidate_id: str
    verdict: ClueVerdict
    deciding_clue: Clue
    reason: str = Field(min_length=1)


class ClueJudgment(BaseModel):
    verdicts: list[ClueAnswer]


@dataclass(frozen=True)
class Verdict:
    reference: str
    prediction: str
    verdict: str
    reason: str
    deciding_clue: str = "own_record"


def existence(track: m.EntityTrack, clip: Span) -> Span:
    start = track.created_at_s if track.created_at_s is not None else clip[0]
    end = track.destroyed_at_s if track.destroyed_at_s is not None else clip[1]
    return (start, end)


def in_view(track: m.EntityTrack) -> list[Span]:
    return union(
        (v.interval.start_s, v.interval.end_s)
        for v in track.visibility
        if v.value is None
        or v.value.availability != m.Availability.KNOWN
        or v.value.value != "out_of_view"
    )


def _ref(track: m.EntityTrack) -> str:
    return f"entity_tracks:{track.key}"


def _seconds(span: Span) -> list[float]:
    return [round(span[0], 1), round(span[1], 1)]


def _own_record(track: m.EntityTrack, opaque_id: str, clip: Span) -> dict[str, object]:
    start, end = existence(track, clip)
    record: dict[str, object] = {
        "id": opaque_id,
        "name": track.name,
        "track_status": track.track_status,
        "exists_s": [round(start, 1), round(end, 1)],
        "in_view_s": [_seconds(s) for s in in_view(track)],
        "evidence": [
            {
                "interval_s": _seconds((e.interval.start_s, e.interval.end_s)),
                "observation": e.observation,
            }
            for e in track.evidence
        ],
    }
    if track.track_status == "collection":
        record["inclusion_reason"] = track.inclusion_reason
    return record


@dataclass
class Cards:
    """Clue cards of one annotation's entities."""

    annotation: m.Annotation
    names: dict[str, str]

    def card(
        self, entity: str, partner_label: Callable[[str], str]
    ) -> dict[str, object]:
        a = self.annotation
        relations = {r.id: r for r in a.spatial_relations}
        contacts: list[object] = []
        for c in a.hand_contact:
            rel = relations.get(c.spatial_relation_ref)
            if rel is None or entity not in (rel.subject_ref, rel.object_ref):
                continue
            hand = rel.object_ref if rel.subject_ref == entity else rel.subject_ref
            if hand in m.HAND_REFS:
                contacts.append(
                    {
                        "hand": hand.split(":")[1],
                        # A contact applies over its parent relation's time.
                        "interval_s": _seconds(
                            (rel.interval.start_s, rel.interval.end_s)
                        ),
                    }
                )
        motions: list[object] = [
            _seconds((o.interval.start_s, o.interval.end_s))
            for o in a.object_motion
            if o.entity_ref == entity
            and not (
                o.type.availability.value == "known" and o.type.value == "stationary"
            )
        ]
        partners: list[object] = []
        for r in a.spatial_relations:
            if entity not in (r.subject_ref, r.object_ref):
                continue
            other = r.object_ref if r.subject_ref == entity else r.subject_ref
            partners.append(
                {
                    "partner": partner_label(other),
                    "interval_s": _seconds((r.interval.start_s, r.interval.end_s)),
                }
            )
        actions: list[object] = [
            {
                "description": act.description.value
                if act.description.availability.value == "known"
                else None,
                "interval_s": _seconds((act.interval.start_s, act.interval.end_s)),
            }
            for act in a.actions
            if any(p.entity_ref == entity for p in act.participants)
        ]
        return {
            "hand_contact": contacts[:MAX_CLUES],
            "object_motion": motions[:MAX_CLUES],
            "spatial_relations": _dedupe(partners)[:MAX_CLUES],
            "actions": actions[:MAX_CLUES],
        }


def _dedupe(items: list[object]) -> list[object]:
    seen: set[str] = set()
    kept: list[object] = []
    for item in items:
        key = json.dumps(item, sort_keys=True)
        if key not in seen:
            seen.add(key)
            kept.append(item)
    return kept


def _shuffled[T](clip_id: str, anchor: str, salt: str, items: Sequence[T]) -> list[T]:
    order = list(items)
    seed = int(
        hashlib.sha256(f"{clip_id}/{anchor}/{salt}".encode()).hexdigest()[:16], 16
    )
    random.Random(seed).shuffle(order)
    return order


class Matcher:
    def __init__(self, clip: Clip) -> None:
        self.clip = clip
        self.references = {_ref(t): t for t in clip.reference.entity_tracks}
        self.predictions = {_ref(t): t for t in clip.prediction.entity_tracks}
        self.ref_cards = Cards(
            clip.reference, {k: t.name for k, t in self.references.items()}
        )
        self.pred_cards = Cards(
            clip.prediction, {k: t.name for k, t in self.predictions.items()}
        )
        self.locked: dict[str, EntityPair] = {}
        self.log: list[object] = []
        self.unresolved: list[object] = []

    # --- helpers ---------------------------------------------------------------

    @property
    def locked_predictions(self) -> set[str]:
        return {p.prediction for p in self.locked.values()}

    def candidates(self, ref: str) -> list[str]:
        span = existence(self.references[ref], self.clip.span)
        taken = self.locked_predictions
        return [
            p
            for p, t in self.predictions.items()
            if p not in taken
            and p not in FIXED
            and overlap([span], [existence(t, self.clip.span)]) > 0
        ]

    def partner_labels(self) -> tuple[Callable[[str], str], Callable[[str], str]]:
        """Shared M<n> labels for locked pairs; names for everything else."""
        labels: dict[str, str] = {}
        inverse: dict[str, str] = {}
        for n, (ref, pair) in enumerate(sorted(self.locked.items()), 1):
            label = ref.split(":")[1] if ref in FIXED else f"M{n}"
            labels[ref] = label
            inverse[pair.prediction] = label

        def ref_label(entity: str) -> str:
            if entity in labels:
                return labels[entity]
            track = self.references.get(entity)
            return track.name if track is not None else entity

        def pred_label(entity: str) -> str:
            if entity in inverse:
                return inverse[entity]
            track = self.predictions.get(entity)
            return track.name if track is not None else entity

        return ref_label, pred_label

    def lock(self, verdicts: Sequence[Verdict], matching_pass: int) -> list[str]:
        """Accept ``same`` verdicts one to one; return the newly locked refs."""

        def view(v: Verdict) -> float:
            return overlap(
                in_view(self.references[v.reference]),
                in_view(self.predictions[v.prediction]),
            )

        accepted: list[str] = []
        for v in sorted(
            (v for v in verdicts if v.verdict == "same"),
            key=lambda v: (-view(v), v.reference, v.prediction),
        ):
            if v.reference in self.locked or v.prediction in self.locked_predictions:
                continue
            self.locked[v.reference] = EntityPair(
                v.reference,
                v.prediction,
                matching_pass,
                v.verdict,
                v.deciding_clue,
                v.reason,
            )
            accepted.append(v.reference)
        return accepted

    # --- pass 1 ----------------------------------------------------------------

    async def own_record(self, ref: str, cands: list[str]) -> list[Verdict] | None:
        order = _shuffled(self.clip.clip_id, ref, "own", cands)
        ids = {f"B{i + 1}": p for i, p in enumerate(order)}
        payload = {
            "anchor": _own_record(self.references[ref], "A", self.clip.span),
            "candidates": [
                _own_record(self.predictions[p], i, self.clip.span)
                for i, p in ids.items()
            ],
        }

        def check(value: OwnJudgment) -> str | None:
            got = [v.candidate_id for v in value.verdicts]
            if sorted(got) != sorted(ids) or len(set(got)) != len(got):
                return "exactly one verdict per candidate"
            return None

        outcome = await self.clip.judge.decide(
            JudgeRequest(
                task="grouped/entities/own_record",
                system=OWN_SYSTEM,
                prompt=json.dumps(payload, indent=1),
                schema=OwnJudgment,
                check=check,
            )
        )
        if outcome.value is None:
            self.unresolved.append({"pass": 1, "reference": ref})
            return None
        return [
            Verdict(ref, ids[v.candidate_id], v.verdict, v.reason)
            for v in outcome.value.verdicts
        ]

    def pass_one(self, table: dict[str, list[Verdict] | None]) -> dict[str, str | None]:
        """Lock confident pairs with no look-alike; return each open reference
        entity's question (None when every candidate was different)."""
        claimed: dict[str, set[str]] = {}
        for ref, verdicts in table.items():
            for v in verdicts or []:
                if v.verdict in LOOKS_ALIKE:
                    claimed.setdefault(v.prediction, set()).add(ref)
        confident: list[Verdict] = []
        questions: dict[str, str | None] = {}
        for ref, verdicts in table.items():
            if verdicts is None:
                questions[ref] = "the own-record judgment failed"
                continue
            alike = [v for v in verdicts if v.verdict in LOOKS_ALIKE]
            same = [v for v in verdicts if v.verdict == "same"]
            if (
                len(same) == 1
                and len(alike) == 1
                and claimed.get(same[0].prediction, set()) == {ref}
            ):
                confident.append(same[0])
                continue
            questions[ref] = self.question(ref, verdicts, claimed)
        self.lock(confident, 1)
        return {r: q for r, q in questions.items() if r not in self.locked}

    def question(
        self, ref: str, verdicts: list[Verdict], claimed: dict[str, set[str]]
    ) -> str | None:
        name = self.references[ref].name

        def pname(p: str) -> str:
            return f'"{self.predictions[p].name}"'

        strong = [v for v in verdicts if v.verdict in ("same", "probably_same")]
        if len(strong) >= 2:
            return f'Several candidates looked like "{name}": ' + ", ".join(
                pname(v.prediction) for v in strong
            )
        shared = [v for v in strong if len(claimed.get(v.prediction, set())) > 1]
        if shared:
            others = sorted(claimed[shared[0].prediction] - {ref})
            return (
                f"{pname(shared[0].prediction)} also looked like another reference "
                "entity: " + ", ".join(f'"{self.references[o].name}"' for o in others)
            )
        part = [v for v in verdicts if v.verdict in ("member_of", "contains")]
        if part:
            v = part[0]
            relation = (
                "one member of"
                if v.verdict == "member_of"
                else "a collection containing"
            )
            return f'{pname(v.prediction)} may be {relation} "{name}": {v.reason}'
        doubt = [
            v for v in verdicts if v.verdict in ("same", "probably_same", "unsure")
        ]
        if doubt:
            return "Own records did not settle it: " + "; ".join(
                f"{pname(v.prediction)} {v.verdict.replace('_', ' ')} ({v.reason})"
                for v in doubt
            )
        return None

    # --- passes 2 and 3 --------------------------------------------------------

    async def with_clues(
        self, ref: str, cands: list[str], question: str | None, matching_pass: int
    ) -> list[Verdict] | None:
        ref_label, pred_label = self.partner_labels()
        order = _shuffled(self.clip.clip_id, ref, f"clues{matching_pass}", cands)
        ids = {f"B{i + 1}": p for i, p in enumerate(order)}
        anchor = _own_record(self.references[ref], "A", self.clip.span)
        anchor["clues"] = self.ref_cards.card(ref, ref_label)
        candidates: list[object] = []
        for i, p in ids.items():
            record = _own_record(self.predictions[p], i, self.clip.span)
            record["clues"] = self.pred_cards.card(p, pred_label)
            candidates.append(record)
        payload: dict[str, object] = {
            "open_question": question,
            "anchor": anchor,
            "candidates": candidates,
        }

        def check(value: ClueJudgment) -> str | None:
            got = [v.candidate_id for v in value.verdicts]
            if sorted(got) != sorted(ids) or len(set(got)) != len(got):
                return "exactly one answer per candidate"
            return None

        outcome = await self.clip.judge.decide(
            JudgeRequest(
                task="grouped/entities/clues",
                system=CLUE_SYSTEM,
                prompt=json.dumps(payload, indent=1),
                schema=ClueJudgment,
                check=check,
            )
        )
        if outcome.value is None:
            self.unresolved.append({"pass": matching_pass, "reference": ref})
            return None
        return [
            Verdict(ref, ids[v.candidate_id], v.verdict, v.reason, v.deciding_clue)
            for v in outcome.value.verdicts
        ]

    def relation_partners(
        self, entity: str, side: Literal["reference", "prediction"]
    ) -> set[str]:
        a = self.clip.reference if side == "reference" else self.clip.prediction
        return {
            (r.object_ref if r.subject_ref == entity else r.subject_ref)
            for r in a.spatial_relations
            if entity in (r.subject_ref, r.object_ref)
        }

    async def run(self) -> None:
        for ref in FIXED:
            if ref in self.references and ref in self.predictions:
                self.locked[ref] = EntityPair(
                    ref, ref, 0, "fixed", "own_record", "fixed key"
                )
        anchors = [
            (ref, self.candidates(ref)) for ref in self.references if ref not in FIXED
        ]
        results = await asyncio.gather(
            *(self.own_record(ref, cands) for ref, cands in anchors if cands)
        )
        table: dict[str, list[Verdict] | None] = {}
        judged = iter(results)
        for ref, cands in anchors:
            table[ref] = next(judged) if cands else []
        self.log += [
            {
                "pass": 1,
                "reference": r,
                "prediction": v.prediction,
                "verdict": v.verdict,
                "reason": v.reason,
            }
            for r, vs in table.items()
            for v in vs or []
        ]
        questions = self.pass_one(table)
        locked_after_one = set(self.locked)

        # Pass 2: every open reference entity, all clues.
        second = [(r, self.candidates(r), q) for r, q in sorted(questions.items())]
        second = [(r, c, q) for r, c, q in second if c]
        answers = await asyncio.gather(
            *(self.with_clues(r, c, q, 2) for r, c, q in second)
        )
        verdicts2 = [v for vs in answers for v in vs or []]
        self.log += [
            {
                "pass": 2,
                "reference": v.reference,
                "prediction": v.prediction,
                "verdict": v.verdict,
                "deciding_clue": v.deciding_clue,
                "reason": v.reason,
            }
            for v in verdicts2
        ]
        newly = set(self.lock(verdicts2, 2))

        # Pass 3: open entities whose cards changed (a relation partner was matched
        # in pass 2), with pass 2's reasons as the open question.
        new_refs = newly
        new_preds = {self.locked[r].prediction for r in newly}
        third: list[tuple[str, list[str], str | None]] = []
        for ref, cands, _ in second:
            if ref in self.locked:
                continue
            cands = self.candidates(ref)
            changed = bool(self.relation_partners(ref, "reference") & new_refs) or any(
                self.relation_partners(p, "prediction") & new_preds for p in cands
            )
            if not (changed and cands):
                continue
            reasons = [
                f'"{self.predictions[v.prediction].name}": {v.reason}'
                for v in verdicts2
                if v.reference == ref
                and v.verdict == "still_open"
                and v.prediction in cands
            ]
            third.append((ref, cands, "; ".join(reasons) or None))
        answers3 = await asyncio.gather(
            *(self.with_clues(r, c, q, 3) for r, c, q in third)
        )
        verdicts3 = [v for vs in answers3 for v in vs or []]
        self.log += [
            {
                "pass": 3,
                "reference": v.reference,
                "prediction": v.prediction,
                "verdict": v.verdict,
                "deciding_clue": v.deciding_clue,
                "reason": v.reason,
            }
            for v in verdicts3
        ]
        self.lock(verdicts3, 3)
        self.clip.entities = dict(sorted(self.locked.items()))
        notes: dict[str, object] = {
            "locked_pass_1": len(locked_after_one),
            "open_after_pass_1": len(questions),
            "judged_pass_2": len(second),
            "locked_pass_2": len(newly),
            "judged_pass_3": len(third),
            "locked_pass_3": sum(
                1 for p in self.locked.values() if p.matching_pass == 3
            ),
            "decided_by_actions": sum(
                1 for p in self.locked.values() if p.deciding_clue == "actions"
            ),
            "unresolved": self.unresolved,
            "pairs": [
                {
                    "reference": r,
                    "prediction": p.prediction,
                    "pass": p.matching_pass,
                    "deciding_clue": p.deciding_clue,
                    "flag_action_clue": p.deciding_clue == "actions",
                }
                for r, p in self.clip.entities.items()
            ],
            "verdicts": self.log,
        }
        self.clip.notes["entities"] = as_json(notes)


async def match_entities(clip: Clip) -> None:
    await Matcher(clip).run()

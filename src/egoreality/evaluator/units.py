"""Free text compared as units.

Each text is split by the judge into its smallest checkable facts (units).
Label recall is the reference units the prediction states or implies, label
precision the predicted units the reference supports, both judged by meaning.
Writing one fact as two sentences earns nothing extra.

Each judgment's instructions (its system text and rubric) are sent to the judge
and are part of the cache key, so changing them asks again. The support check
has three rubrics: ``standard`` (stated or clearly implied), ``strict``
(stated, in any wording, and nothing inferred: a fact the other side only makes
likely, states more vaguely or only in part is not found) and ``lenient`` (the
gist is there: stated, paraphrased, more general, in part or implied; only a
fact the other side does not mention or contradicts is not found).

Texts are split one of two ways: ``full`` (every fact, today's split) or
``key`` (only the facts that carry the point: the operation, its object, the
result, the purpose; identifying details such as colour or which hand are
left out unless the text is about them).

Reference units depend on the reference text and the split alone. They are
kept in a units store keyed by both, so every run scored against the same
references with the same split uses the same units. A reference text whose
parent did not match is not scored (recall counts matched records only).
"""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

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
from egoreality.evaluator.context import as_json
from egoreality.evaluator.metrics import Board

# v2: the extraction rubric is sent to the judge (v1 units were split without it).
UNITS_VERSION = "units-v2"
MAX_UNITS = 40

EXTRACT_SYSTEM = """You split annotation texts about an egocentric video clip into \
units: the smallest facts in the text that can each be checked on their own."""

EXTRACT_RUBRIC = """Split the text into units. A unit is one short, self-contained \
statement of a single fact the text makes: an operation, an object, a property, a \
place, a direction, a manner, a purpose, a condition. Keep the text's meaning and \
specificity; do not add facts, explain, or merge two facts into one unit. A repeated \
fact is one unit. Each unit names what it is about, so it can be read alone (write \
"the person holds the cup", not "holds it")."""

SUPPORT_SYSTEM = """You check facts about an egocentric video clip against another \
annotation's texts about the same thing."""

SUPPORT_RUBRIC = """For each unit, answer found: true when the other side's texts state \
it or clearly imply it, judged by meaning, not wording. A more specific statement on \
the other side supports a more general unit ("the person cuts the onion with a knife" \
supports "the person cuts the onion"); a more general one does not support a more \
specific unit. A unit the other side contradicts, or does not mention, is not found."""


STRICT_SUPPORT_RUBRIC = """For each unit, answer found: true only when the other \
side's texts state the unit's fact, judged by meaning, not wording. A paraphrase or \
synonym states it ("install the battery" states "seat the battery"; "wipe both faces \
of the plate" states "scrub both sides of the plate"). A more specific statement \
states a more general unit ("the mug rests in the same place in the sink" states "the \
mug is back in its starting position"; "the person cuts the onion with a knife" \
states "the person cuts the onion"). Words that only identify an object, such as its \
colour, need not be repeated when the other side clearly means the same object. A \
unit is not found when the other side only makes it likely or lets it be inferred \
("the display is lit" does not state "the phone is switched on"), is vaguer on a \
detail the unit states ("the person cleans the knife" does not state "the person \
rinses the knife under the tap"), states only part of it, contradicts it, or does not \
mention it."""

LENIENT_SUPPORT_RUBRIC = """For each unit, answer found: true when the other side's \
texts carry the unit's gist, judged by meaning, not wording. A paraphrase or \
synonym carries it ("remove the peel from the two mangoes" for "remove the skin \
from both mangoes"). So does a more general statement of the same operation or \
result ("wash the dishes" for "the person scrubs the utensils"; "turn the driver \
at the fastener positions" for "tighten the five case screws"), a statement of \
part of it, or one that clearly implies it. Small details the unit adds, such as \
an exact count, a colour or which hand, need not be repeated when the other side \
describes the same thing. Answer found: false only when the other side does not \
mention the unit's fact at all, or contradicts it."""

type SupportMode = Literal["standard", "strict", "lenient"]
SUPPORT_MODES: tuple[SupportMode, ...] = ("standard", "strict", "lenient")

KEY_EXTRACT_RUBRIC = """Split the text into its key units: the facts that carry its \
point. A key unit is one short, self-contained statement of the operation, the \
object it acts on, the result or state reached, or the purpose. Leave out details \
that only identify or decorate an object or a step (a colour, a material, which \
hand, an exact count, a position on the counter) unless the text is about that \
detail. Merge a repeated or restated fact into one unit. Keep at most three units \
per sentence. Keep the text's meaning; do not add facts or explain. Each unit names \
what it is about, so it can be read alone (write "the person scrubs the plate", not \
"scrubs it")."""

type UnitsMode = Literal["full", "key"]
UNITS_MODES: tuple[UnitsMode, ...] = ("full", "key")


def instructions(system: str, rubric: str) -> str:
    """What the judge is told for one judgment: its role, then its rules."""
    return f"{system}\n\n{rubric}"


def support_rubrics(mode: SupportMode) -> dict[str, str]:
    """The support rubric for each direction: recall checks reference units
    against the prediction, precision predicted units against the reference."""
    rubric = {
        "standard": SUPPORT_RUBRIC,
        "strict": STRICT_SUPPORT_RUBRIC,
        "lenient": LENIENT_SUPPORT_RUBRIC,
    }[mode]
    return {"recall": rubric, "precision": rubric}


class ExtractAnswer(BaseModel):
    item_id: str
    units: list[str] | None = None
    units_reason: str | None = None


class UnitVerdict(BaseModel):
    unit_id: str
    found: bool


class SupportAnswer(BaseModel):
    item_id: str
    support: list[UnitVerdict] | None = None
    support_reason: str | None = None


def text_key(text: str, mode: UnitsMode = "full") -> str:
    """A reference text's key in the units store. ``full`` keeps the key units-v2
    stores were written with (bump UNITS_VERSION when EXTRACT_RUBRIC changes);
    ``key`` units are keyed with their instructions, so a changed rule splits
    again rather than replaying."""
    if mode == "full":
        return hashlib.sha256(f"{UNITS_VERSION}\n{text}".encode()).hexdigest()
    rules = hashlib.sha256(extract_instructions(mode).encode()).hexdigest()
    return hashlib.sha256(
        f"{UNITS_VERSION}\n{mode}\n{rules}\n{text}".encode()
    ).hexdigest()


def _validate_units(_item: Item, value: Json) -> str | None:
    if not isinstance(value, list) or not value:
        return "units is a non-empty list"
    if len(value) > MAX_UNITS:
        return f"at most {MAX_UNITS} units"
    if not all(isinstance(u, str) and u.strip() for u in value):
        return "every unit is non-empty text"
    return None


def _validate_support(item: Item, value: Json) -> str | None:
    wanted = item.prompt.get("units")
    ids = (
        sorted(str(u["id"]) for u in wanted if isinstance(u, dict))
        if isinstance(wanted, list)
        else []
    )
    if not isinstance(value, list):
        return "support is a list"
    got = [str(v.get("unit_id")) for v in value if isinstance(v, dict)]
    if sorted(got) != ids:
        return "exactly one verdict per unit"
    return None


EXTRACT_INSTRUCTIONS = instructions(EXTRACT_SYSTEM, EXTRACT_RUBRIC)


def extract_instructions(mode: UnitsMode) -> str:
    """What the judge is told when splitting texts, for each split."""
    rubric = KEY_EXTRACT_RUBRIC if mode == "key" else EXTRACT_RUBRIC
    return instructions(EXTRACT_SYSTEM, rubric)


def extract_part(mode: UnitsMode) -> Part:
    return Part(
        "units",
        "grouped/units/extract",
        extract_instructions(mode),
        lambda _v: True,
        _validate_units,
    )


EXTRACT = extract_part("full")


def support_part(rubric: str) -> Part:
    return Part(
        "support",
        "grouped/units/support",
        instructions(SUPPORT_SYSTEM, rubric),
        lambda _v: True,
        _validate_support,
    )


@dataclass
class Job:
    field: str
    subfield: str
    references: list[str]
    # None: the parent did not match (the reference units count as missed).
    predictions: list[str] | None
    # both: references and predictions checked against each other; recall: one
    # reference record's units against its link partners' texts; precision: one
    # predicted record's units against its link partners' texts.
    direction: Literal["both", "recall", "precision"] = "both"


@dataclass
class Units:
    """One clip's unit comparisons, run together at the end."""

    store: dict[str, Json]
    support: SupportMode = "standard"
    split: UnitsMode = "full"
    jobs: list[Job] = field(default_factory=list[Job])

    def add(
        self,
        field_name: str,
        subfield: str,
        references: list[str],
        predictions: list[str] | None,
    ) -> None:
        refs = [t for t in references if t.strip()]
        preds = None if predictions is None else [t for t in predictions if t.strip()]
        if refs or (preds is not None and preds):
            self.jobs.append(Job(field_name, subfield, refs, preds))

    def add_linked(
        self,
        field_name: str,
        subfield: str,
        own: list[str],
        partners: list[str],
        direction: Literal["recall", "precision"],
    ) -> None:
        """One record's texts against the texts of the records it was linked
        to, in one direction: a reference record's units for recall, a
        predicted record's units for precision."""
        own = [t for t in own if t.strip()]
        partners = [t for t in partners if t.strip()]
        if not own:
            return
        if direction == "recall":
            self.jobs.append(Job(field_name, subfield, own, partners, "recall"))
        else:
            self.jobs.append(Job(field_name, subfield, partners, own, "precision"))

    async def run(
        self, judge: Judge, board: Board, timed: Mapping[str, bool], log: StageLog
    ) -> None:
        # Reference texts are split for their units unless they are only the
        # other side of a precision check; predicted texts unless they are only
        # the other side of a recall check.
        ref_texts = sorted(
            {t for j in self.jobs if j.direction != "precision" for t in j.references}
        )
        pred_texts = sorted(
            {
                t
                for j in self.jobs
                if j.direction != "recall"
                and j.predictions is not None
                and j.references
                for t in j.predictions
            }
        )
        missing = [t for t in ref_texts if text_key(t, self.split) not in self.store]
        extracted = await self._extract(judge, missing, log)
        for text, units in extracted.items():
            self.store[text_key(text, self.split)] = as_json(
                {"text": text, "split": self.split, "units": units}
            )
        ref_units: dict[str, list[str]] = {}
        for t in ref_texts:
            saved = self.store.get(text_key(t, self.split))
            units = saved.get("units") if isinstance(saved, dict) else None
            ref_units[t] = [str(u) for u in units] if isinstance(units, list) else []
        pred_units = await self._extract(judge, pred_texts, log)

        rubrics = support_rubrics(self.support)
        items: dict[str, list[Item]] = {}
        plan: list[tuple[Job, str, str, int]] = []
        for n, job in enumerate(self.jobs):
            scores = board.field(job.field, timed=timed.get(job.field, False)).label(
                job.subfield
            )
            p_units = [u for t in job.predictions or [] for u in pred_units.get(t, [])]
            asks: list[tuple[str, list[str], list[str]]]
            if job.direction == "precision":
                # Only checked where the linked reference records have text.
                if not p_units or not job.references:
                    continue
                asks = [("precision", p_units, job.references)]
            else:
                r_units = [u for t in job.references for u in ref_units.get(t, [])]
                if not r_units:
                    continue
                said = job.predictions if job.direction == "recall" else p_units
                if not said:
                    scores.recall.add(0, len(r_units))
                    continue
                asks = [("recall", r_units, job.predictions or [])]
                if job.direction == "both":
                    asks.append(("precision", p_units, job.references))
            for direction, units, other in asks:
                item_id = f"j{n}{direction[0]}"
                listed: list[Json] = [
                    {"id": f"u{i + 1}", "text": u} for i, u in enumerate(units)
                ]
                items.setdefault(rubrics[direction], []).append(
                    Item(
                        item_id,
                        {
                            "field": f"{job.field}.{job.subfield}",
                            "units": listed,
                            "other_side": list(other),
                        },
                        {
                            "support": as_json(
                                {"units": units, "other_side": list(other)}
                            )
                        },
                    )
                )
                plan.append((job, direction, item_id, len(units)))
        answers: dict[str, dict[str, batching.Answer]] = {}
        for rubric, asked in items.items():
            part = support_part(rubric)
            batch = Batch(
                task="grouped/units/support",
                system=part.rubric,
                parts={part.name: part},
                answer=SupportAnswer,
                size=12,
                context=lambda _chunk: None,
            )
            answers.update(await batching.run(judge, batch, asked, log))
        for job, direction, item_id, count in plan:
            scores = board.field(job.field, timed=timed.get(job.field, False)).label(
                job.subfield
            )
            answer = answers.get(item_id, {}).get("support")
            found = 0
            if answer is not None and isinstance(answer.value, list):
                found = sum(
                    1
                    for v in answer.value
                    if isinstance(v, dict) and v.get("found") is True
                )
            ratio = scores.recall if direction == "recall" else scores.precision
            ratio.add(found, count)

    async def _extract(
        self, judge: Judge, texts: list[str], log: StageLog
    ) -> dict[str, list[str]]:
        part = extract_part(self.split)
        items = [
            Item(f"t{n}", {"text": text}, {part.name: {"text": text}})
            for n, text in enumerate(texts)
        ]
        batch = Batch(
            task="grouped/units/extract",
            system=part.rubric,
            parts={part.name: part},
            answer=ExtractAnswer,
            size=25,
            context=lambda _chunk: None,
        )
        answers = await batching.run(judge, batch, items, log)
        result: dict[str, list[str]] = {}
        for n, text in enumerate(texts):
            answer = answers.get(f"t{n}", {}).get(part.name)
            if answer is not None and isinstance(answer.value, list):
                result[text] = [str(u) for u in answer.value]
        return result

"""The five metrics and how labels and seconds feed them.

Every field reports the same five numbers:

- label recall: reference labels the prediction got right / reference labels, in
  matched scopes only (a reference label inside a matched scope that the
  prediction did not give, or gave on no overlapping second, counts as missed);
- label precision: predicted labels that are right / predicted labels, in matched
  scopes only;
- temporal recall: reference seconds covered by the prediction in the same scope /
  reference seconds in matched scopes;
- temporal precision: predicted seconds covered by the reference in the same scope
  / predicted seconds in matched scopes;
- prediction match rate: predicted records whose parent (or own group) matched /
  all predicted records.

Seconds are record-seconds: a second counts once for each record marking it, so
two overlapping reference actions count their shared seconds twice whether they
land in one group or in two.

Recall and precision share a base: both count only records whose parent (or own
group) matched. Coverage (reference records whose parent matched / all reference
records) and the prediction match rate report the parent step beside them, and
coverage times recall roughly gives the share of the whole reference recovered.

Labels are tokens. A known claim's token is its value; ``not_applicable`` and
``out_of_vocabulary`` are tokens of their own. ``unknown``, ``unobservable`` and
``not_annotated`` are no token: on the reference side the label is not scored,
on the prediction side it is an abstention (it lowers recall, never precision).
A prediction label is only checked where the reference has a label.

A reference record whose parent did not match is left out of both recalls, as
an unmatched predicted record is left out of both precisions. Inside a matched
scope of a timed field, labels are judged on the seconds both sides marked
only. Label precision is the share right there. Label recall works per
reference record: the record's accuracy where predicted records overlap it,
applied to all of the record's label-seconds, so a run that marked less time
loses nothing in label recall for it. A reference record in a matched scope that
no predicted record overlaps has no accuracy to apply: its labels count as
missed, so a label the prediction never said (the cup "empty" after "full") is
never credited.
Timing is the temporal metrics' job; the label metrics ask whether what was
said where both sides spoke is right, so a timing mistake is counted once.

Inside a group of several records (actions, subtasks), labels are compared
record by record: each reference record against the predicted records it was
linked to, each predicted record against the reference records it was linked
to. Recall therefore counts one question per reference record and precision one
per predicted record, however either side cut the activity.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from egoreality.taxonomy.records import Availability, Claim

from egoreality.evaluator.stats import Json
from egoreality.evaluator.temporal import (
    TOLERANCE_S,
    Span,
)

type Tokens = frozenset[str]
# Per label subfield, the record's tokens; None is no label (see module doc).
type Labels = Mapping[str, Tokens | None]

ABSTAINING = frozenset(
    {Availability.UNKNOWN, Availability.UNOBSERVABLE, Availability.NOT_ANNOTATED}
)


def token[T](claim: Claim[T] | None) -> Tokens | None:
    """A single-valued claim as a one-token set, or None for no label."""
    if claim is None or claim.availability in ABSTAINING:
        return None
    if claim.availability != Availability.KNOWN:
        return frozenset({f"<{claim.availability.value}>"})
    value = claim.value
    return frozenset({str(value).lower() if isinstance(value, bool) else str(value)})


def tokens[T](claim: Claim[list[T]] | None) -> Tokens | None:
    """A list-valued claim as a token set, or None for no label."""
    if claim is None or claim.availability in ABSTAINING:
        return None
    if claim.availability != Availability.KNOWN:
        return frozenset({f"<{claim.availability.value}>"})
    return frozenset(str(v) for v in claim.value or [])


def plain(value: str | None) -> Tokens | None:
    return None if value is None else frozenset({value})


@dataclass
class Ratio:
    hit: float = 0.0
    total: float = 0.0

    def add(self, hit: float, total: float) -> None:
        self.hit += hit
        self.total += total

    def merge(self, other: "Ratio") -> None:
        self.add(other.hit, other.total)

    def to_json(self) -> Json:
        return {
            "value": self.hit / self.total if self.total > 0 else None,
            "hit": round(self.hit, 6),
            "total": round(self.total, 6),
        }


@dataclass
class LabelScores:
    recall: Ratio = field(default_factory=Ratio)
    precision: Ratio = field(default_factory=Ratio)

    def compare(self, reference: Tokens | None, prediction: Tokens | None) -> None:
        """One untimed label: sets compare by overlap, single values exactly."""
        self.recall_one(reference, prediction)
        self.precision_one(reference, prediction)

    def recall_one(self, reference: Tokens | None, prediction: Tokens | None) -> None:
        """One reference record's label against what its partners said."""
        if reference is None:
            return
        shared = len(reference & prediction) if prediction is not None else 0
        self.recall.add(shared, len(reference))

    def precision_one(
        self, reference: Tokens | None, prediction: Tokens | None
    ) -> None:
        """One predicted record's label against what its partners said; only
        checked where the reference has a label."""
        if reference is None or prediction is None:
            return
        self.precision.add(len(reference & prediction), len(prediction))

    def merge(self, other: "LabelScores") -> None:
        self.recall.merge(other.recall)
        self.precision.merge(other.precision)

    def to_json(self) -> Json:
        return {"recall": self.recall.to_json(), "precision": self.precision.to_json()}


@dataclass
class FieldScores:
    """One field: temporal and match metrics for its records, label metrics per
    label subfield."""

    timed: bool
    has_parent: bool = True
    temporal_recall: Ratio = field(default_factory=Ratio)
    temporal_precision: Ratio = field(default_factory=Ratio)
    match: Ratio = field(default_factory=Ratio)
    coverage: Ratio = field(default_factory=Ratio)
    labels: dict[str, LabelScores] = field(default_factory=dict[str, LabelScores])

    def label(self, name: str) -> LabelScores:
        return self.labels.setdefault(name, LabelScores())

    def merge(self, other: "FieldScores") -> None:
        self.temporal_recall.merge(other.temporal_recall)
        self.temporal_precision.merge(other.temporal_precision)
        self.match.merge(other.match)
        self.coverage.merge(other.coverage)
        for name, scores in other.labels.items():
            self.label(name).merge(scores)

    def to_json(self) -> Json:
        def value(ratio: Ratio) -> Json:
            return ratio.to_json()

        result: dict[str, Json] = {
            "temporal_recall": value(self.temporal_recall) if self.timed else None,
            "temporal_precision": value(self.temporal_precision)
            if self.timed
            else None,
            "prediction_match_rate": value(self.match) if self.has_parent else None,
            "coverage": value(self.coverage) if self.has_parent else None,
            "labels": {n: s.to_json() for n, s in sorted(self.labels.items())},
        }
        return result


@dataclass
class Board:
    """Every field's scores for one clip, or pooled over clips."""

    fields: dict[str, FieldScores] = field(default_factory=dict[str, FieldScores])

    def field(self, name: str, *, timed: bool, has_parent: bool = True) -> FieldScores:
        if name not in self.fields:
            self.fields[name] = FieldScores(timed=timed, has_parent=has_parent)
        return self.fields[name]

    def merge(self, other: "Board") -> None:
        for name, scores in other.fields.items():
            mine = self.field(name, timed=scores.timed, has_parent=scores.has_parent)
            mine.merge(scores)

    def to_json(self) -> Json:
        return {name: s.to_json() for name, s in self.fields.items()}


@dataclass(frozen=True)
class Marked:
    """One record on a timeline: its span and its labels."""

    span: Span
    labels: Labels


def _segments(records: Iterable[Marked]) -> list[Span]:
    cuts = sorted({t for r in records for t in r.span})
    return [(a, b) for a, b in zip(cuts, cuts[1:]) if b - a > TOLERANCE_S]


def _active(records: Sequence[Marked], segment: Span) -> list[Marked]:
    mid = (segment[0] + segment[1]) / 2
    return [r for r in records if r.span[0] <= mid < r.span[1]]


def _union(records: Sequence[Marked], name: str) -> Tokens | None:
    """The tokens of the active records; None when none of them has a label."""
    found = [r.labels.get(name) for r in records]
    known = [t for t in found if t is not None]
    if not known:
        return None
    return frozenset().union(*known)


def compare_timelines(
    scores: FieldScores,
    references: Sequence[Marked],
    predictions: Sequence[Marked],
    subfields: Sequence[str],
) -> None:
    """One matched scope. Temporal metrics on marked seconds. Labels are judged
    on the seconds both sides marked only: label precision directly; label
    recall per reference record, as the record's accuracy where predicted
    records overlap it, applied to all of the record's label-seconds. How much
    time either side marked is left to the temporal metrics, and within the
    scope every run's recall total is the same. A reference record no predicted
    record overlaps has no accuracy to apply: its labels count as missed."""
    # Per reference record and label: right and asked label-seconds where a
    # predicted record overlaps it, and all of its label-seconds.
    hit: dict[tuple[int, str], float] = defaultdict(float)
    asked: dict[tuple[int, str], float] = defaultdict(float)
    reference: dict[tuple[int, str], float] = defaultdict(float)
    for segment in _segments([*references, *predictions]):
        length = segment[1] - segment[0]
        ref = _active(references, segment)
        pred = _active(predictions, segment)
        # Seconds count once per record marking them, so records that overlap
        # weigh the same whether they share a scope or not.
        if ref:
            weight = length * len(ref)
            scores.temporal_recall.add(weight if pred else 0.0, weight)
        if pred:
            weight = length * len(pred)
            scores.temporal_precision.add(weight if ref else 0.0, weight)
        active = {id(r) for r in ref}
        for name in subfields:
            p_tokens = _union(pred, name) if pred else None
            for n, r in enumerate(references):
                r_tokens = r.labels.get(name)
                if r_tokens is None or id(r) not in active:
                    continue
                reference[n, name] += len(r_tokens) * length
                if pred:
                    shared = len(r_tokens & p_tokens) if p_tokens is not None else 0
                    hit[n, name] += shared * length
                    asked[n, name] += len(r_tokens) * length
            if not (ref and pred):
                continue
            r_union = _union(ref, name)
            if r_union is not None and p_tokens is not None:
                scores.label(name).precision.add(
                    len(r_union & p_tokens) * length, len(p_tokens) * length
                )
    for (n, name), seconds in reference.items():
        accuracy = hit[n, name] / asked[n, name] if asked[n, name] > 0 else 0.0
        scores.label(name).recall.add(accuracy * seconds, seconds)

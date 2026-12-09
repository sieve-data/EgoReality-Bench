"""Scoring every field once the parents are matched.

Child fields are never matched. Each record is put in the scope its parent
matched to (a matched entity, an entity pair, an action group, a task-node
group), and the two sides are compared inside that scope. A reference record
whose parent did not match is left out of both recalls, as a predicted record
whose parent did not match is left out of both precisions: recall and precision
are both measured on matched records. Unmatched records show in coverage
(reference) and the prediction match rate (prediction).

Inside an action or task-node group, labels are compared record by record
against the records each was linked to (see ``metrics``).

A label that another value forces is not scored again: it is scored only where
the reference value lets it apply. A grasp type counts only where the reference
contact is grasping, a motion direction only where the reference motion is not
stationary, contact regions only on a reference contact relation, cropping only
where the reference entity is visible or partly occluded, and the inspected
region only for the local condition properties (integrity, surface residue,
moisture). The wearer and the hands have fixed classes and track status, so
neither is scored for them.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Literal

from egoreality.taxonomy import models as m
from egoreality.taxonomy.identity import subtask_of_action
from egoreality.taxonomy.records import Availability, Claim, Interval

from egoreality.evaluator.context import (
    Clip,
    Group,
    Grouping,
)
from egoreality.evaluator.metrics import (
    Board,
    FieldScores,
    LabelScores,
    Marked,
    Tokens,
    compare_timelines,
    plain,
    token,
    tokens,
)
from egoreality.evaluator.units import Units

type Side = Literal["reference", "prediction"]

# Field -> whether it is scored on time. environment and activity_tags have time,
# but their timelines always cover the clip, so only their labels are reported.
TIMED: dict[str, bool] = {
    "entity_tracks": True,
    "environment": False,
    "domain": False,
    "activity_tags": False,
    "entity_kind": False,
    "entity_description": False,
    "entity_condition": True,
    "spatial_relations": True,
    "object_motion": True,
    "hand_contact": True,
    "actions": True,
    "lineage": False,
    "hand_role": True,
    "task_nodes": True,
    "outcome": False,
    # A rationale has no time of its own: it applies over its action's.
    "action_rationale": False,
}
NO_PARENT = frozenset({"environment", "domain", "activity_tags"})

# Spatial predicates read from the other entity: the mirror table.
MIRROR = {
    "left_of": "right_of",
    "right_of": "left_of",
    "above": "below",
    "below": "above",
}
SYMMETRIC = frozenset(
    {
        "touching",
        "next_to",
        "parallel_to",
        "perpendicular_to",
        "oblique_to",
        "collinear_with",
        "aligned_with",
    }
)


def _span(interval: Interval) -> tuple[float, float]:
    return (interval.start_s, interval.end_s)


FIXED = frozenset(m.FIXED_REFS)
# A cropped edge can only be seen on an entity that is in view.
_CROP_APPLIES = frozenset({"visible", "partially_occluded"})


def _when[T](applies: bool, value: T | None) -> T | None:
    """A forced label is scored only where the reference value lets it apply."""
    return value if applies else None


def _flatten(records: Sequence[Marked], name: str) -> list[Marked]:
    """One label over a scope's timeline: overlapping records merged into
    stretches of one value, so the label is asked once per stretch however many
    records repeat it."""
    cuts = sorted({t for r in records for t in r.span})
    stretches: list[Marked] = []
    for a, b in zip(cuts, cuts[1:]):
        mid = (a + b) / 2
        found = [
            t
            for r in records
            if r.span[0] <= mid < r.span[1] and (t := r.labels.get(name)) is not None
        ]
        active = any(r.span[0] <= mid < r.span[1] for r in records)
        if not active:
            continue
        value = frozenset().union(*found) if found else None
        last = stretches[-1] if stretches else None
        if last is not None and last.span[1] == a and last.labels.get(name) == value:
            stretches[-1] = Marked((last.span[0], b), {name: value})
        else:
            stretches.append(Marked((a, b), {name: value}))
    return stretches


def _joined(found: Iterable[Tokens | None]) -> Tokens | None:
    """The union of the labels of several records; None when none has one."""
    known = [t for t in found if t is not None]
    return frozenset().union(*known) if known else None


def per_record(
    label: LabelScores,
    grouping: Grouping,
    group: Group,
    reference: Callable[[str], Tokens | None],
    prediction: Callable[[str], Tokens | None],
) -> None:
    """One group's label, record by record: each reference record against the
    predicted records it was linked to (recall), each predicted record against
    the reference records it was linked to (precision)."""
    for r in group.references:
        label.recall_one(
            reference(r),
            _joined(prediction(p) for p in grouping.reference_partners.get(r, ())),
        )
    for p in group.predictions:
        label.precision_one(
            _joined(reference(r) for r in grouping.prediction_partners.get(p, ())),
            prediction(p),
        )


def per_member(
    label: LabelScores,
    grouping: Grouping,
    group: Group,
    reference: Callable[[str], list[str]],
    prediction: Callable[[str], list[str]],
    members: Grouping,
) -> None:
    """A group's membership, one question per listed member: each member of a
    reference record is right when a predicted record linked to it contains one
    of the member's own link partners (recall), and the same the other way
    (precision). A record asks as many questions as it lists members, however
    the other side grouped them. ``members`` holds the members' own links."""
    for r in group.references:
        own = reference(r)
        if not own:
            continue
        theirs = {
            y for p in grouping.reference_partners.get(r, ()) for y in prediction(p)
        }
        hit = sum(1 for a in own if theirs & members.reference_partners.get(a, set()))
        label.recall.add(hit, len(own))
    for p in group.predictions:
        own = prediction(p)
        theirs = {
            y for r in grouping.prediction_partners.get(p, ()) for y in reference(r)
        }
        if not own or not theirs:
            continue
        hit = sum(1 for a in own if theirs & members.prediction_partners.get(a, set()))
        label.precision.add(hit, len(own))


def per_target(
    label: LabelScores,
    grouping: Grouping,
    references: Sequence[tuple[str, Tokens | None]],
    predictions: Sequence[tuple[str, Tokens | None]],
) -> None:
    """Labels attached to grouped records (an outcome on its task node), one
    question per label: each against the labels on the records its own record
    was linked to, not every label in the group."""

    def said(records: Sequence[tuple[str, Tokens | None]], targets: set[str]) -> Tokens:
        return frozenset(v for x, t in records if x in targets and t for v in t)

    for target, r in references:
        if r is None:
            continue
        p = said(predictions, grouping.reference_partners.get(target, set()))
        label.recall.add(1 if p and r <= p else 0, 1)
    for target, p in predictions:
        r = said(references, grouping.prediction_partners.get(target, set()))
        if p is not None and r:
            label.precision.add(1 if p <= r else 0, 1)


# A criterion result of "unknown" is no label, like unknown elsewhere.
UNKNOWN = "unknown"

type Criterion = tuple[str, str]


def criterion_results(
    label: LabelScores,
    pairs: Sequence[tuple[Criterion, Criterion]],
    references: Mapping[Criterion, str],
    predictions: Mapping[Criterion, str],
) -> None:
    """Criterion results through the criterion pairs. Recall: each known
    reference result, right when its paired criterion has the same result (a
    missing, unknown or unpaired one is a miss). Precision: each known predicted
    result whose criterion is paired with a reference criterion that has a known
    result; an unpaired criterion lowers only task_nodes criteria precision."""
    to_pred = dict(pairs)
    to_ref = {p: r for r, p in pairs}
    for key, result in references.items():
        if result == UNKNOWN:
            continue
        other = to_pred.get(key)
        right = other is not None and predictions.get(other) == result
        label.recall.add(1 if right else 0, 1)
    for key, result in predictions.items():
        other = to_ref.get(key)
        theirs = references.get(other) if other is not None else None
        if result == UNKNOWN or theirs is None or theirs == UNKNOWN:
            continue
        label.precision.add(1 if theirs == result else 0, 1)


def _known_text[T](claim: Claim[T] | None) -> str | None:
    if claim is None or claim.availability != Availability.KNOWN or claim.value is None:
        return None
    return str(claim.value)


class Scorer:
    def __init__(self, clip: Clip, units: Units) -> None:
        self.clip = clip
        self.units = units
        self.board = Board()
        self.emap = clip.entity_map
        self.inverse = clip.entity_inverse

    def field(self, name: str) -> FieldScores:
        return self.board.field(
            name, timed=TIMED[name], has_parent=name not in NO_PARENT
        )

    def mapped(self, entity: str) -> str:
        return self.inverse.get(entity, f"unmatched:{entity}")

    def parent_counts(
        self, name: str, references: Iterable[bool], predictions: Iterable[bool]
    ) -> None:
        scores = self.field(name)
        for matched in references:
            scores.coverage.add(1 if matched else 0, 1)
        for matched in predictions:
            scores.match.add(1 if matched else 0, 1)

    def scoped(
        self,
        name: str,
        subfields: Sequence[str],
        references: dict[str, list[Marked]],
        predictions: dict[str, list[Marked]],
    ) -> None:
        """Compare each matched scope's timelines. A reference record whose
        parent did not match has no scope, so it is not scored."""
        scores = self.field(name)
        for scope in sorted(set(references) | set(predictions)):
            compare_timelines(
                scores, references.get(scope, []), predictions.get(scope, []), subfields
            )

    def linked_units(
        self,
        name: str,
        subfield: str,
        grouping: Grouping,
        group: Group,
        reference: Callable[[str], list[str]],
        prediction: Callable[[str], list[str]],
    ) -> None:
        """A group's free text, record by record: each reference record's units
        against the texts of the predicted records it was linked to (recall),
        each predicted record's units against its linked reference records'
        texts (precision), never against the rest of the group."""
        for r in group.references:
            partners = sorted(grouping.reference_partners.get(r, ()))
            self.units.add_linked(
                name,
                subfield,
                reference(r),
                [t for p in partners for t in prediction(p)],
                "recall",
            )
        for p in group.predictions:
            partners = sorted(grouping.prediction_partners.get(p, ()))
            self.units.add_linked(
                name,
                subfield,
                prediction(p),
                [t for r in partners for t in reference(r)],
                "precision",
            )

    # --- parents ---------------------------------------------------------------

    def entity_tracks(self) -> None:
        name = "entity_tracks"
        scores = self.field(name)
        ref = {f"entity_tracks:{t.key}": t for t in self.clip.reference.entity_tracks}
        pred = {f"entity_tracks:{t.key}": t for t in self.clip.prediction.entity_tracks}
        self.parent_counts(
            name, (r in self.emap for r in ref), (p in self.inverse for p in pred)
        )

        def marks(track: m.EntityTrack, side: Side) -> list[Marked]:
            return [
                Marked(
                    _span(v.interval),
                    {
                        "visibility": token(v.value),
                        "cropped_by_frame": _when(
                            side == "prediction"
                            or bool((token(v.value) or frozenset()) & _CROP_APPLIES),
                            token(v.cropped_by_frame),
                        ),
                    },
                )
                for v in track.visibility
            ]

        refs: dict[str, list[Marked]] = {}
        preds: dict[str, list[Marked]] = {}
        for r, track in ref.items():
            if r in self.emap:
                refs[r] = marks(track, "reference")
                preds[r] = marks(pred[self.emap[r]], "prediction")
                if r not in FIXED:
                    scores.label("track_status").compare(
                        plain(track.track_status),
                        plain(pred[self.emap[r]].track_status),
                    )
        self.scoped(name, ("visibility", "cropped_by_frame"), refs, preds)

    # --- fields with no parent -------------------------------------------------

    def environment(self) -> None:
        def marks(a: m.Annotation) -> list[Marked]:
            return [
                Marked(
                    _span(e.interval),
                    {
                        "indoor_outdoor": token(e.indoor_outdoor),
                        "setting": token(e.setting),
                        "room_area": token(e.room_area),
                    },
                )
                for e in a.environment
            ]

        compare_timelines(
            self.field("environment"),
            marks(self.clip.reference),
            marks(self.clip.prediction),
            ("indoor_outdoor", "setting", "room_area"),
        )

    def domain(self) -> None:
        ref = [tokens(d.domains) for d in self.clip.reference.domain]
        pred = [tokens(d.domains) for d in self.clip.prediction.domain]
        r = ref[0] if ref else None
        p = pred[0] if pred else None
        self.field("domain").label("domains").compare(r, p)

    def activity_tags(self) -> None:
        def marks(a: m.Annotation) -> list[Marked]:
            return [
                Marked(_span(t.interval), {"tags": tokens(t.tags)})
                for t in a.activity_tags
            ]

        compare_timelines(
            self.field("activity_tags"),
            marks(self.clip.reference),
            marks(self.clip.prediction),
            ("tags",),
        )

    # --- entity children -------------------------------------------------------

    def by_entity[R](
        self, records: Iterable[R], entity: Callable[[R], str]
    ) -> dict[str, list[R]]:
        grouped: dict[str, list[R]] = defaultdict(list)
        for r in records:
            grouped[entity(r)].append(r)
        return grouped

    def untimed_entity_field[R](
        self,
        name: str,
        ref_records: Sequence[R],
        pred_records: Sequence[R],
        entity: Callable[[R], str],
        labels: Callable[[R], dict[str, Tokens | None]],
    ) -> None:
        """One record per entity: compare labels on matched entities."""
        scores = self.field(name)
        self.parent_counts(
            name,
            (entity(r) in self.emap for r in ref_records),
            (entity(p) in self.inverse for p in pred_records),
        )
        pred_by = {entity(p): p for p in pred_records}
        for r in ref_records:
            mapped = self.emap.get(entity(r))
            if mapped is None:
                continue
            p = pred_by.get(mapped)
            p_labels = labels(p) if p is not None else None
            for sub, value in labels(r).items():
                scores.label(sub).compare(
                    value, p_labels.get(sub) if p_labels else None
                )

    def entity_kind(self) -> None:
        self.untimed_entity_field(
            "entity_kind",
            self.clip.reference.entity_kind,
            self.clip.prediction.entity_kind,
            lambda r: r.entity_ref,
            lambda r: {"kind": token(r.kind)},
        )

    def entity_description(self) -> None:
        def labels(r: m.EntityDescription) -> dict[str, Tokens | None]:
            a = r.attributes
            return {
                # Fixed by the spec for the wearer and the hands (both sides
                # map the fixed keys to each other).
                "class_id": _when(r.entity_ref not in FIXED, token(r.class_id)),
                "color": tokens(a.color),
                "material": tokens(a.material),
                "size": token(a.size),
                "markings": tokens(a.markings),
            }

        self.untimed_entity_field(
            "entity_description",
            self.clip.reference.entity_description,
            self.clip.prediction.entity_description,
            lambda r: r.entity_ref,
            labels,
        )

    def timed_entity_field[R](
        self,
        name: str,
        ref_records: Sequence[R],
        pred_records: Sequence[R],
        scope: Callable[[R, Side], str | None],
        marked: Callable[[R, Side], Marked],
        subfields: Sequence[str],
    ) -> None:
        """Records scoped by their (mapped) entity; ``scope`` returns None when
        the parent did not match."""
        refs: dict[str, list[Marked]] = defaultdict(list)
        preds: dict[str, list[Marked]] = defaultdict(list)
        ref_ok: list[bool] = []
        pred_ok: list[bool] = []
        for r in ref_records:
            key = scope(r, "reference")
            ref_ok.append(key is not None)
            if key is not None:
                refs[key].append(marked(r, "reference"))
        for p in pred_records:
            key = scope(p, "prediction")
            pred_ok.append(key is not None)
            if key is not None:
                preds[key].append(marked(p, "prediction"))
        # A predicted scope the reference never marked still counts: its seconds
        # are uncovered, which lowers temporal precision.
        self.parent_counts(name, ref_ok, pred_ok)
        self.scoped(name, subfields, refs, preds)

    def entity_scope(self, entity: str, side: Side) -> str | None:
        if side == "reference":
            return entity if entity in self.emap else None
        return self.inverse.get(entity)

    def entity_condition(self) -> None:
        def scope(r: m.EntityCondition, side: Side) -> str | None:
            entity = self.entity_scope(r.entity_ref, side)
            return None if entity is None else f"{entity}|{r.property}"

        self.timed_entity_field(
            "entity_condition",
            self.clip.reference.entity_condition,
            self.clip.prediction.entity_condition,
            scope,
            lambda r, _side: Marked(
                _span(r.interval),
                {
                    "state": token(r.state),
                    # Whole-entity properties are always "whole".
                    "inspected_region": _when(
                        r.property not in m.WHOLE_ENTITY_CONDITION_PROPERTIES,
                        plain(r.inspected_region),
                    ),
                },
            ),
            ("state", "inspected_region"),
        )

    def object_motion(self) -> None:
        def marked(r: m.ObjectMotion, side: Side) -> Marked:
            # A stationary record's direction is forced to not_applicable.
            moving = side == "prediction" or token(r.type) != {"stationary"}
            return Marked(
                _span(r.interval),
                {"type": token(r.type), "direction": _when(moving, token(r.direction))},
            )

        self.timed_entity_field(
            "object_motion",
            self.clip.reference.object_motion,
            self.clip.prediction.object_motion,
            lambda r, side: self.entity_scope(r.entity_ref, side),
            marked,
            ("type", "direction"),
        )

    def pair(self, a: str, b: str, side: Side) -> tuple[str, str] | None:
        """Two entities in reference ids, in canonical (sorted) order."""
        if side == "reference":
            if a not in self.emap or b not in self.emap:
                return None
            ra, rb = a, b
        else:
            if a not in self.inverse or b not in self.inverse:
                return None
            ra, rb = self.inverse[a], self.inverse[b]
        first, second = sorted((ra, rb))
        return (first, second)

    def spatial_relations(self) -> None:
        name = "spatial_relations"
        subfields = ("relation", "contact_regions")

        def converted(r: m.SpatialRelation, side: Side) -> tuple[str, Marked] | None:
            pair = self.pair(r.subject_ref, r.object_ref, side)
            if pair is None:
                return None
            subject = (
                r.subject_ref if side == "reference" else self.inverse[r.subject_ref]
            )
            forward = subject == pair[0]
            relation = token(r.relation)
            if relation is not None and not forward:
                (value,) = relation
                if value in MIRROR:
                    relation = frozenset({MIRROR[value]})
                elif value not in SYMMETRIC and not value.startswith("<"):
                    relation = frozenset({f"{value} (reversed)"})
            first_region = (
                r.subject_contact_region if forward else r.object_contact_region
            )
            second_region = (
                r.object_contact_region if forward else r.subject_contact_region
            )
            regions: set[str] = set()
            for prefix, claim in (("first", first_region), ("second", second_region)):
                t = token(claim)
                if t is not None:
                    regions |= {f"{prefix}:{v}" for v in t}
            # Regions are forced to not_applicable on a relation without contact.
            contact = (
                side == "prediction"
                or r.relation_type == "topological_functional"
                and (known := _known_text(r.relation)) is not None
                and known not in m.NON_CONTACT_RELATIONS
            )
            scope = f"{pair[0]}|{pair[1]}|{r.relation_type}"
            return scope, Marked(
                _span(r.interval),
                {
                    "relation": relation,
                    "contact_regions": _when(contact, frozenset(regions) or None),
                },
            )

        refs: dict[str, list[Marked]] = defaultdict(list)
        preds: dict[str, list[Marked]] = defaultdict(list)
        ref_ok: list[bool] = []
        pred_ok: list[bool] = []
        features_ref: dict[str, list[str]] = defaultdict(list)
        features_pred: dict[str, list[str]] = defaultdict(list)
        names = {
            f"entity_tracks:{t.key}": t.name for t in self.clip.reference.entity_tracks
        }
        pnames = {
            f"entity_tracks:{t.key}": t.name for t in self.clip.prediction.entity_tracks
        }

        def feature_texts(r: m.SpatialRelation, side: Side) -> list[str]:
            lookup = names if side == "reference" else pnames
            texts: list[str] = []
            for entity, feature in (
                (r.subject_ref, r.subject_feature),
                (r.object_ref, r.object_feature),
            ):
                if feature:
                    texts.append(f"{lookup.get(entity, entity)}: {feature}")
            return texts

        for r in self.clip.reference.spatial_relations:
            got = converted(r, "reference")
            ref_ok.append(got is not None)
            if got is not None:
                refs[got[0]].append(got[1])
                features_ref[got[0]] += feature_texts(r, "reference")
        for p in self.clip.prediction.spatial_relations:
            got = converted(p, "prediction")
            pred_ok.append(got is not None)
            if got is not None:
                preds[got[0]].append(got[1])
                features_pred[got[0]] += feature_texts(p, "prediction")
        self.parent_counts(name, ref_ok, pred_ok)
        self.scoped(name, subfields, refs, preds)
        for scope in sorted(set(features_ref) | set(features_pred)):
            if features_ref.get(scope):
                self.units.add(
                    name, "features", features_ref[scope], features_pred.get(scope, [])
                )

    def hand_contact(self) -> None:
        relations = {
            "reference": {r.id: r for r in self.clip.reference.spatial_relations},
            "prediction": {r.id: r for r in self.clip.prediction.spatial_relations},
        }

        def scope(c: m.HandContact, side: Side) -> str | None:
            rel = relations[side].get(c.spatial_relation_ref)
            if rel is None:
                return None
            pair = self.pair(rel.subject_ref, rel.object_ref, side)
            return None if pair is None else f"{pair[0]}|{pair[1]}"

        def marked(c: m.HandContact, side: Side) -> Marked:
            # A contact applies over its parent relation's interval.
            parent = relations[side][c.spatial_relation_ref]
            # A grasp type is forced to not_applicable unless the contact grasps.
            grasping = side == "prediction" or token(c.contact_type) == {"grasping"}
            return Marked(
                _span(parent.interval),
                {
                    "contact_type": token(c.contact_type),
                    "grasp_type": _when(grasping, token(c.grasp_type)),
                },
            )

        self.timed_entity_field(
            "hand_contact",
            self.clip.reference.hand_contact,
            self.clip.prediction.hand_contact,
            scope,
            marked,
            ("contact_type", "grasp_type"),
        )

    def lineage(self) -> None:
        """Per result entity: the relations of its derivations, and their
        sources, as two labels."""
        name = "lineage"
        scores = self.field(name)

        def relations(records: Iterable[m.Lineage]) -> Tokens:
            return frozenset(filter(None, (_known_text(r.relation) for r in records)))

        def sources(records: Iterable[m.Lineage], side: Side) -> Tokens:
            return frozenset(
                s if side == "reference" else self.mapped(s)
                for r in records
                for s in r.source_entity_refs
            )

        ref_by = self.by_entity(
            self.clip.reference.lineage, lambda r: r.result_entity_ref
        )
        pred_by = self.by_entity(
            self.clip.prediction.lineage, lambda r: self.mapped(r.result_entity_ref)
        )
        self.parent_counts(
            name,
            (r.result_entity_ref in self.emap for r in self.clip.reference.lineage),
            (r.result_entity_ref in self.inverse for r in self.clip.prediction.lineage),
        )
        for result, records in ref_by.items():
            if result not in self.emap:
                continue
            predicted = pred_by.get(result, [])
            scores.label("relation").compare(
                relations(records) or None, relations(predicted)
            )
            scores.label("sources").compare(
                sources(records, "reference") or None,
                sources(predicted, "prediction"),
            )

    # --- action children -------------------------------------------------------


    def actions(self) -> None:
        name = "actions"
        scores = self.field(name)
        groups = self.clip.actions
        ref = {a.id or a.key: a for a in self.clip.reference.actions}
        pred = {a.id or a.key: a for a in self.clip.prediction.actions}
        self.parent_counts(
            name,
            (r in groups.by_reference for r in ref),
            (p in groups.by_prediction for p in pred),
        )

        def description(a: m.Action) -> list[str]:
            described = _known_text(a.description)
            return [described] if described else []

        def initial_state(a: m.Action) -> list[str]:
            return [a.reset_assessment.initial_state]

        def conditions(a: m.Action) -> list[str]:
            return list(a.reset_assessment.conditions)

        def participants(a: m.Action, side: Side) -> set[str]:
            return {
                f"{p.entity_ref if side == 'reference' else self.mapped(p.entity_ref)}/{p.role}"
                for p in a.participants
            }

        for group in groups.groups:
            r_members = [ref[x] for x in group.references]
            p_members = [pred[x] for x in group.predictions]
            compare_timelines(
                scores,
                [Marked(_span(a.interval), {}) for a in r_members],
                [Marked(_span(a.interval), {}) for a in p_members],
                (),
            )
            for sub, texts in (
                ("description", description),
                ("initial_state", initial_state),
                ("conditions", conditions),
            ):
                self.linked_units(
                    name,
                    sub,
                    groups,
                    group,
                    lambda x, texts=texts: texts(ref[x]),
                    lambda x, texts=texts: texts(pred[x]),
                )
            per_record(
                scores.label("reversibility"),
                groups,
                group,
                lambda x: token(ref[x].reset_assessment.reversibility),
                lambda x: token(pred[x].reset_assessment.reversibility),
            )
            per_record(
                scores.label("participants"),
                groups,
                group,
                lambda x: frozenset(participants(ref[x], "reference")) or None,
                lambda x: frozenset(participants(pred[x], "prediction")) or None,
            )

    def hand_role(self) -> None:
        groups = self.clip.actions

        def scope(h: m.HandRole, side: Side) -> str | None:
            lookup = (
                groups.by_reference if side == "reference" else groups.by_prediction
            )
            gid = lookup.get(h.action_ref)
            return None if gid is None else f"{gid}|{h.hand_ref}"

        self.timed_entity_field(
            "hand_role",
            self.clip.reference.hand_role,
            self.clip.prediction.hand_role,
            scope,
            lambda h, _side: Marked(_span(h.interval), {"role": token(h.role)}),
            ("role",),
        )
        # Coordination describes the action's interaction, which both hands'
        # records give, so it is asked once per stretch of the action.
        refs: dict[str, list[Marked]] = defaultdict(list)
        preds: dict[str, list[Marked]] = defaultdict(list)
        for h in self.clip.reference.hand_role:
            if (gid := groups.by_reference.get(h.action_ref)) is not None:
                refs[gid].append(
                    Marked(_span(h.interval), {"coordination": token(h.coordination)})
                )
        for h in self.clip.prediction.hand_role:
            if (gid := groups.by_prediction.get(h.action_ref)) is not None:
                preds[gid].append(
                    Marked(_span(h.interval), {"coordination": token(h.coordination)})
                )
        once = FieldScores(timed=True)
        for gid in sorted(set(refs) | set(preds)):
            compare_timelines(
                once,
                _flatten(refs.get(gid, []), "coordination"),
                _flatten(preds.get(gid, []), "coordination"),
                ("coordination",),
            )
        self.field("hand_role").label("coordination").merge(once.label("coordination"))

    # --- task-node children ----------------------------------------------------

    def task_nodes(self) -> None:
        name = "task_nodes"
        scores = self.field(name)
        groups = self.clip.task_nodes
        ref = {n.id or n.key: n for n in self.clip.reference.task_nodes}
        pred = {n.id or n.key: n for n in self.clip.prediction.task_nodes}
        # The task pairs directly, without a judgment, so coverage and the match
        # rate count subtasks only, as the temporal metrics do.
        self.parent_counts(
            name,
            (r in groups.by_reference for r, n in ref.items() if n.level != "task"),
            (p in groups.by_prediction for p, n in pred.items() if n.level != "task"),
        )
        action_groups = self.clip.actions

        def members(n: m.TaskNode) -> list[str]:
            """A subtask's contained actions, each listed once. Every subtask
            belongs to the task, so the task has no members to score."""
            return list(dict.fromkeys(n.action_refs or []))

        def marks(nodes: Iterable[m.TaskNode], a: m.Annotation) -> list[Marked]:
            # The task spans the clip on both sides, so its timing is right by
            # construction; only subtasks are timed, over their actions' time.
            return [
                Marked(_span(i), {})
                for n in nodes
                if n.level != "task"
                for i in m.active_time(n, a)
            ]

        paired_ref = {r for pairs in self.clip.criteria.values() for r, _ in pairs}
        paired_pred = {p for pairs in self.clip.criteria.values() for _, p in pairs}
        for group in groups.groups:
            r_nodes = [ref[x] for x in group.references]
            p_nodes = [pred[x] for x in group.predictions]
            is_task = ref[group.references[0]].level == "task"
            if not is_task:
                compare_timelines(
                    scores,
                    marks(r_nodes, self.clip.reference),
                    marks(p_nodes, self.clip.prediction),
                    (),
                )
            for sub, get in (
                ("description", lambda n: n.description),
                ("objective", lambda n: n.objective),
            ):
                self.linked_units(
                    name,
                    sub,
                    groups,
                    group,
                    lambda x, get=get: [t] if (t := _known_text(get(ref[x]))) else [],
                    lambda x, get=get: [t] if (t := _known_text(get(pred[x]))) else [],
                )
            if not is_task:
                per_member(
                    scores.label("members"),
                    groups,
                    group,
                    lambda x: members(ref[x]),
                    lambda x: members(pred[x]),
                    action_groups,
                )
            r_criteria = [(n.id or n.key, c.key) for n in r_nodes for c in n.criteria]
            p_criteria = [(n.id or n.key, c.key) for n in p_nodes for c in n.criteria]
            if r_criteria:
                scores.label("criteria").recall.add(
                    sum(1 for c in r_criteria if c in paired_ref), len(r_criteria)
                )
                if p_criteria:
                    scores.label("criteria").precision.add(
                        sum(1 for c in p_criteria if c in paired_pred), len(p_criteria)
                    )

    def node_group(self, node: str, side: Side) -> str | None:
        lookup = (
            self.clip.task_nodes.by_reference
            if side == "reference"
            else self.clip.task_nodes.by_prediction
        )
        return lookup.get(node)

    def outcome(self) -> None:
        name = "outcome"
        scores = self.field(name)
        ref_by: dict[str | None, list[m.Outcome]] = defaultdict(list)
        pred_by: dict[str | None, list[m.Outcome]] = defaultdict(list)
        for o in self.clip.reference.outcome:
            ref_by[self.node_group(o.target_ref, "reference")].append(o)
        for o in self.clip.prediction.outcome:
            pred_by[self.node_group(o.target_ref, "prediction")].append(o)
        self.parent_counts(
            name,
            (
                self.node_group(o.target_ref, "reference") is not None
                for o in self.clip.reference.outcome
            ),
            (
                self.node_group(o.target_ref, "prediction") is not None
                for o in self.clip.prediction.outcome
            ),
        )

        def outcome_reason(o: m.Outcome) -> list[str]:
            return [o.outcome.reason] if o.outcome.reason else []

        def criterion_reasons(o: m.Outcome) -> list[str]:
            return [
                f"criterion {c.criterion_key}: {c.reason}" for c in o.criteria_result
            ]

        for gid, outcomes in ref_by.items():
            if gid is None:
                continue
            preds = pred_by.get(gid, [])
            per_target(
                scores.label("outcome"),
                self.clip.task_nodes,
                [(o.target_ref, token(o.outcome)) for o in outcomes],
                [(o.target_ref, token(o.outcome)) for o in preds],
            )
            # Criterion results, through the criterion pairs of this group.
            criterion_results(
                scores.label("criteria_result"),
                self.clip.criteria.get(gid, []),
                {
                    (o.target_ref, c.criterion_key): c.result
                    for o in outcomes
                    for c in o.criteria_result
                },
                {
                    (o.target_ref, c.criterion_key): c.result
                    for o in preds
                    for c in o.criteria_result
                },
            )
            for sub, texts in (
                ("outcome_reason", outcome_reason),
                ("criterion_reasons", criterion_reasons),
            ):
                self.linked_units(
                    name,
                    sub,
                    self.clip.task_nodes,
                    self.clip.task_nodes.get(gid),
                    lambda x, texts=texts: [
                        t for o in outcomes if o.target_ref == x for t in texts(o)
                    ],
                    lambda x, texts=texts: [
                        t for o in preds if o.target_ref == x for t in texts(o)
                    ],
                )

    def action_rationale(self) -> None:
        name = "action_rationale"
        scores = self.field(name)
        groups = self.clip.actions
        ref_by: dict[str | None, list[m.ActionRationale]] = defaultdict(list)
        pred_by: dict[str | None, list[m.ActionRationale]] = defaultdict(list)
        for r in self.clip.reference.action_rationale:
            ref_by[groups.by_reference.get(r.action_ref)].append(r)
        for p in self.clip.prediction.action_rationale:
            pred_by[groups.by_prediction.get(p.action_ref)].append(p)
        self.parent_counts(
            name,
            (
                r.action_ref in groups.by_reference
                for r in self.clip.reference.action_rationale
            ),
            (
                p.action_ref in groups.by_prediction
                for p in self.clip.prediction.action_rationale
            ),
        )
        to_ref = {p: r for pairs in self.clip.criteria.values() for r, p in pairs}
        # A rationale's criteria are those of the subtask that lists its action.
        owners: dict[Side, dict[str, str]] = {
            "reference": subtask_of_action(self.clip.reference),
            "prediction": subtask_of_action(self.clip.prediction),
        }

        def criteria(x: m.ActionRationale, side: Side) -> set[str]:
            node = owners[side].get(x.action_ref, f"unowned:{x.action_ref}")
            keys = {(node, k) for k in x.criterion_keys}
            if side == "reference":
                return {f"{n}/{k}" for n, k in keys}
            return {
                f"{to_ref[c][0]}/{to_ref[c][1]}"
                if c in to_ref
                else f"unmatched:{c[0]}/{c[1]}"
                for c in keys
            }

        def criteria_label(x: m.ActionRationale, side: Side) -> Tokens | None:
            return frozenset(criteria(x, side)) or None

        # Rationales by action, to reach a rationale's partners through the
        # action links.
        ref_on: dict[str, list[m.ActionRationale]] = defaultdict(list)
        pred_on: dict[str, list[m.ActionRationale]] = defaultdict(list)
        for x in self.clip.reference.action_rationale:
            ref_on[x.action_ref].append(x)
        for x in self.clip.prediction.action_rationale:
            pred_on[x.action_ref].append(x)

        def partners(x: m.ActionRationale, side: Side) -> list[m.ActionRationale]:
            links = (
                groups.reference_partners
                if side == "reference"
                else groups.prediction_partners
            )
            other = pred_on if side == "reference" else ref_on
            return [y for a in links.get(x.action_ref, ()) for y in other.get(a, [])]

        for gid in ref_by:
            if gid is None:
                continue
            self.linked_units(
                name,
                "rationale",
                groups,
                groups.get(gid),
                lambda a: [
                    t for x in ref_on.get(a, []) if (t := _known_text(x.rationale))
                ],
                lambda a: [
                    t for x in pred_on.get(a, []) if (t := _known_text(x.rationale))
                ],
            )
            for x in ref_by[gid]:
                linked = partners(x, "reference")
                scores.label("criteria").recall_one(
                    criteria_label(x, "reference"),
                    _joined(criteria_label(y, "prediction") for y in linked),
                )
        for gid, p_records in pred_by.items():
            if gid is None:
                continue
            for y in p_records:
                linked = partners(y, "prediction")
                scores.label("criteria").precision_one(
                    _joined(criteria_label(x, "reference") for x in linked),
                    criteria_label(y, "prediction"),
                )

    def run(self) -> Board:
        for step in (
            self.entity_tracks,
            self.environment,
            self.domain,
            self.activity_tags,
            self.entity_kind,
            self.entity_description,
            self.entity_condition,
            self.spatial_relations,
            self.object_motion,
            self.hand_contact,
            self.actions,
            self.lineage,
            self.hand_role,
            self.task_nodes,
            self.outcome,
            self.action_rationale,
        ):
            step()
        return self.board

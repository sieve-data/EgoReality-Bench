"""Cross-record validation for the seventeen-field taxonomy.

``validate_field`` checks one field against already accepted upstream fields, so
a call's output can be repaired before anything downstream reads it. Broken
references are reported, never dropped: the repair prompt lists the valid ids.
"""

from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Sequence
from itertools import combinations

from pydantic import BaseModel, ValidationError

from egoreality.taxonomy import models as m
from egoreality.taxonomy.fields import (
    ANNOTATION_FIELDS,
    CAPTION_FIELD,
    FIELDS,
)
from egoreality.taxonomy.identity import (
    SOURCE_REFS,
    TOOLING_PROPERTIES,
    RawRecord,
    ref_key,
    subtask_of_action,
)
from egoreality.taxonomy.records import (
    Availability,
    Claim,
    Evidence,
    Interval,
)

HAND_REFS = m.HAND_REFS
FIXED_REFS = m.FIXED_REFS
_TOLERANCE_S = 1e-6
# The spec ignores motion changes shorter than half a second, so two motion
# records of one entity may share that much time at a boundary.
_MOTION_CHANGE_S = 0.5


def _known[T](claim: Claim[T]) -> T | None:
    return claim.value if claim.availability == Availability.KNOWN else None


class _Issues:
    def __init__(self, field: str) -> None:
        self.field = field
        self.items: list[str] = []

    def add(self, key: str, path: str, message: str) -> None:
        where = f"{self.field}:{key}" + (f"/{path}" if path else "")
        self.items.append(f"{where}: {message}")


def parse_field(
    field: str, records: Sequence[RawRecord]
) -> tuple[list[BaseModel], list[str]]:
    """Validate raw records into models, one issue per failing location."""
    record_type = m.Caption if field == CAPTION_FIELD else FIELDS[field].record_type
    parsed: list[BaseModel] = []
    issues: list[str] = []
    owned = TOOLING_PROPERTIES.get(field, ())
    source = SOURCE_REFS.get(field)
    for index, raw in enumerate(records):
        try:
            parsed.append(record_type.model_validate(raw))
        except ValidationError as error:
            label = raw.get("key") if isinstance(raw.get("key"), str) else index
            unresolved = False
            for detail in error.errors(include_url=False, include_input=False):
                loc = detail["loc"]
                # Tooling fills these from the source reference, so one is
                # missing only when that reference does not resolve.
                if source and detail["type"] == "missing" and loc[0] in owned:
                    if not unresolved:
                        issues.append(
                            f"{field}:{label}/{source}: does not resolve to an"
                            " existing record"
                        )
                    unresolved = True
                    continue
                path = "/".join(str(part) for part in loc)
                issues.append(f"{field}:{label}/{path}: {detail['msg']}")
    return parsed, issues


def _ids(records: Iterable[m.Record], field: str) -> set[str]:
    return {f"{field}:{r.key}" for r in records}


def _within(inner: Interval, outer: Interval) -> bool:
    return (
        inner.start_s >= outer.start_s - _TOLERANCE_S
        and inner.end_s <= outer.end_s + _TOLERANCE_S
    )


def _overlap(a: Interval, b: Interval) -> float:
    return min(a.end_s, b.end_s) - max(a.start_s, b.start_s)


def _check_ref(
    issues: _Issues,
    key: str,
    path: str,
    ref: str,
    field: str,
    available: set[str],
) -> bool:
    if not ref.startswith(f"{field}:"):
        issues.add(key, path, f"must reference a {field} record")
        return False
    if ref not in available:
        issues.add(key, path, f"unknown {field} reference")
        return False
    return True


def _check_identity(issues: _Issues, records: Sequence[m.Record]) -> None:
    counts = Counter(r.key for r in records)
    for key, count in counts.items():
        if count > 1:
            issues.add(key, "key", "duplicate key")
    for record in records:
        if record.id is not None and record.id != f"{issues.field}:{record.key}":
            issues.add(record.key, "id", "id must be <field>:<key>")


def _check_derived_key(
    issues: _Issues, record: m.Record, source: str, suffix: str = ""
) -> None:
    key = ref_key(source)
    if key is not None and record.key != f"{key}{suffix}":
        issues.add(record.key, "key", "key must be derived from its source record")


def _one_per(issues: _Issues, pairs: Iterable[tuple[str, str]]) -> None:
    """Report records that repeat a source; ``pairs`` is (record key, source)."""
    seen: set[str] = set()
    for key, source in pairs:
        if source in seen:
            issues.add(key, "", "more than one record for the same source")
        seen.add(source)


def _entity_tracks(
    issues: _Issues, records: Sequence[m.EntityTrack], clip: Interval | None
) -> None:
    tracks = {r.key: r for r in records}
    for key in m.FIXED_KEYS:
        who = "wearer" if key == m.WEARER_KEY else "wearer's hand"
        if key not in tracks:
            issues.add(key, "", f"the {who} must be tracked under this key")
        elif tracks[key].track_status != "individual":
            issues.add(key, "track_status", f"the {who} is its own individual track")
    if clip is None:
        return
    # An entity that exists at the clip's start or end is visible-or-not
    # through to that edge; times of creation and destruction lie inside it.
    for r in records:
        for name, at in (
            ("created_at_s", r.created_at_s),
            ("destroyed_at_s", r.destroyed_at_s),
        ):
            if (
                at is not None
                and not clip.start_s - _TOLERANCE_S <= at <= clip.end_s + _TOLERANCE_S
            ):
                issues.add(r.key, name, "must lie inside the clip")
        # Visibility starts at first identification, which may be after the
        # clip starts, but never before it.
        if r.visibility[0].interval.start_s < clip.start_s - _TOLERANCE_S:
            issues.add(r.key, "visibility", "must not start before the clip")
        if (
            r.destroyed_at_s is None
            and clip.end_s - r.visibility[-1].interval.end_s > _TOLERANCE_S
        ):
            issues.add(
                r.key,
                "visibility",
                "must end at the clip end unless destroyed_at_s is set",
            )


def _fixed_described(issues: _Issues, described: set[str], entities: set[str]) -> None:
    """The wearer and each wearer hand have their own record in this field."""
    for ref in FIXED_REFS:
        if ref in entities and ref not in described:
            who = "wearer" if ref == m.WEARER_REF else "wearer's hand"
            issues.add(ref_key(ref) or ref, "", f"the {who} needs a record")


def _entity_kind(
    issues: _Issues, records: Sequence[m.EntityKind], up: m.Annotation
) -> None:
    entities = _ids(up.entity_tracks, "entity_tracks")
    # Known classes that fix the kind; food and unavailable classes leave it
    # to the footage.
    classes = {
        d.entity_ref: known
        for d in up.entity_description
        if (known := _known(d.class_id)) is not None
        and m.kind_of_class(known) is not None
    }
    for r in records:
        _check_ref(issues, r.key, "entity_ref", r.entity_ref, "entity_tracks", entities)
        _check_derived_key(issues, r, r.entity_ref)
        if r.entity_ref in FIXED_REFS and (
            r.kind.availability != Availability.KNOWN or r.kind.value != "agent"
        ):
            issues.add(r.key, "kind", "the wearer and the wearer's hands are agents")
        elif (derived := classes.get(r.entity_ref)) is not None and (
            _known(r.kind) != (kind := m.kind_of_class(derived))
        ):
            issues.add(
                r.key,
                "kind",
                f"class {derived} makes the kind {kind}; kind follows a known class",
            )
    _one_per(issues, ((r.key, r.entity_ref) for r in records))
    _fixed_described(issues, {r.entity_ref for r in records}, entities)


def _entity_description(
    issues: _Issues, records: Sequence[m.EntityDescription], up: m.Annotation
) -> None:
    entities = _ids(up.entity_tracks, "entity_tracks")
    # The attributes follow the entity's kind: the kind its known class fixes,
    # or else an accepted entity_kind.
    kinds = {k.entity_ref: known for k in up.entity_kind if (known := _known(k.kind))}
    for r in records:
        _check_ref(issues, r.key, "entity_ref", r.entity_ref, "entity_tracks", entities)
        _check_derived_key(issues, r, r.entity_ref)
        known_class = (
            r.class_id.value if r.class_id.availability == Availability.KNOWN else None
        )
        if r.entity_ref in HAND_REFS and known_class != "hand":
            issues.add(r.key, "class_id", "a hand's class is hand")
        if r.entity_ref == m.WEARER_REF and known_class != "person":
            issues.add(r.key, "class_id", "the wearer's class is person")
        if r.entity_ref not in HAND_REFS and known_class == "hand":
            # Only the wearer's two hands are tracked.
            issues.add(r.key, "class_id", "only the wearer's hands have class hand")
        kind = (
            m.kind_of_class(known_class) if known_class is not None else None
        ) or kinds.get(r.entity_ref)
        present = r.attributes.present()
        if kind == "agent" and present:
            issues.add(r.key, "attributes", "an agent takes no attributes")
        elif kind is not None:
            missing = [n for n in m.REQUIRED_ATTRIBUTES[kind] if n not in present]
            if missing:
                issues.add(
                    r.key,
                    "attributes",
                    f"a {kind} assesses {', '.join(missing)}",
                )
            if extra := [n for n in m.OMITTED_ATTRIBUTES[kind] if n in present]:
                issues.add(
                    r.key,
                    "attributes",
                    f"a {kind} omits {', '.join(extra)}; leave the key out",
                )
        # Food, plant and animal entities never take a material value: an
        # object's material is not_applicable and a portion leaves it out.
        # Kind may not be known yet, so this does not wait for it.
        material = r.attributes.material
        if (
            known_class in m.NO_MATERIAL_CLASSES
            and material is not None
            and material.availability != Availability.NOT_APPLICABLE
        ):
            issues.add(
                r.key,
                "attributes/material",
                f"a {known_class} entity's material is not_applicable, with a"
                " reason, or left out for a material portion",
            )
    _one_per(issues, ((r.key, r.entity_ref) for r in records))
    _fixed_described(issues, {r.entity_ref for r in records}, entities)


def _entity_condition(
    issues: _Issues, records: Sequence[m.EntityCondition], up: m.Annotation
) -> None:
    entities = _ids(up.entity_tracks, "entity_tracks")
    for r in records:
        _check_ref(issues, r.key, "entity_ref", r.entity_ref, "entity_tracks", entities)
    # Each property of an entity has its own timeline: one state at a time
    # for one region, and for the whole entity when the property describes it
    # as a whole.
    for a, b, same_region in _condition_conflicts(records):
        if b.property in m.WHOLE_ENTITY_CONDITION_PROPERTIES:
            issues.add(
                b.key,
                "state",
                f"overlaps {a.key}, another state of the same property of the"
                f" same entity; {b.property} describes the whole entity, so it"
                " has one state at a time whatever the inspected region",
            )
        elif same_region:
            issues.add(
                b.key,
                "state",
                f"overlaps {a.key}, another state of the same property of the"
                " same entity in the same region; a property has one state at a"
                " time",
            )


def _condition_conflicts(
    records: Sequence[m.EntityCondition],
) -> Iterator[tuple[m.EntityCondition, m.EntityCondition, bool]]:
    """Overlapping records of one entity and property with different known states.

    Yields each pair with whether their regions are the same: equal, or one of
    them is the whole entity. Other pairs may still overlap, such as
    multiple_regions and top, or a region that could not be named (null).
    """
    for a, b in combinations(records, 2):
        first, second = _known(a.state), _known(b.state)
        if (
            a.entity_ref != b.entity_ref
            or a.property != b.property
            or first is None
            or second is None
            or first == second
            or _overlap(a.interval, b.interval) <= _TOLERANCE_S
        ):
            continue
        regions = (a.inspected_region, b.inspected_region)
        yield (
            a,
            b,
            (regions[0] is not None and regions[0] == regions[1]) or "whole" in regions,
        )


def _spatial_relations(
    issues: _Issues, records: Sequence[m.SpatialRelation], up: m.Annotation
) -> None:
    entities = _ids(up.entity_tracks, "entity_tracks")
    for r in records:
        for path, ref in (("subject_ref", r.subject_ref), ("object_ref", r.object_ref)):
            _check_ref(issues, r.key, path, ref, "entity_tracks", entities)


def _object_motion(
    issues: _Issues, records: Sequence[m.ObjectMotion], up: m.Annotation
) -> None:
    entities = _ids(up.entity_tracks, "entity_tracks")
    for r in records:
        _check_ref(issues, r.key, "entity_ref", r.entity_ref, "entity_tracks", entities)
    # Simultaneous motions are separate records, but one motion type of one
    # entity is one continuous record, and a held-steady entity is not moving.
    # Deforming is not moving: the spec's stationary is "held steady while
    # worked on", such as a board kept steady while it is sawn.
    for a, b in combinations(records, 2):
        first, second = _known(a.type), _known(b.type)
        if (
            a.entity_ref != b.entity_ref
            or first is None
            or second is None
            or min(a.interval.end_s, b.interval.end_s)
            - max(a.interval.start_s, b.interval.start_s)
            < _MOTION_CHANGE_S
        ):
            continue
        if first == second:
            issues.add(
                b.key,
                "interval",
                f"overlaps {a.key}, another {first} record of the same entity;"
                " one motion is one record, split only where it changes",
            )
        elif "stationary" in (first, second) and "deform" not in (first, second):
            issues.add(
                b.key,
                "type",
                f"overlaps {a.key} of the same entity; an entity held stationary"
                " is not also moving",
            )


def _hand_contact(
    issues: _Issues, records: Sequence[m.HandContact], up: m.Annotation
) -> None:
    relations = {f"spatial_relations:{r.key}": r for r in up.spatial_relations}
    for r in records:
        if not _check_ref(
            issues,
            r.key,
            "spatial_relation_ref",
            r.spatial_relation_ref,
            "spatial_relations",
            set(relations),
        ):
            continue
        parent = relations[r.spatial_relation_ref]
        if (
            parent.relation.availability != Availability.KNOWN
            or parent.relation.value != "touching"
        ):
            issues.add(
                r.key, "spatial_relation_ref", "parent must be a touching relation"
            )
        if parent.subject_ref not in HAND_REFS:
            issues.add(
                r.key,
                "spatial_relation_ref",
                "parent relation's subject must be a hand",
            )
    # One record per hand–entity contact relation: a change of contact type or
    # grasp splits the parent relation instead.
    seen: dict[str, str] = {}
    for r in records:
        if (first := seen.setdefault(r.spatial_relation_ref, r.key)) != r.key:
            issues.add(
                r.key,
                "spatial_relation_ref",
                f"the parent relation already has hand_contact:{first}; split the"
                " parent relation where the contact type or grasp changes",
            )


def _actions(issues: _Issues, records: Sequence[m.Action], up: m.Annotation) -> None:
    entities = _ids(up.entity_tracks, "entity_tracks")
    for r in records:
        for i, p in enumerate(r.participants):
            _check_ref(
                issues,
                r.key,
                f"participants/{i}/entity_ref",
                p.entity_ref,
                "entity_tracks",
                entities,
            )


def _lineage(issues: _Issues, records: Sequence[m.Lineage], up: m.Annotation) -> None:
    entities = _ids(up.entity_tracks, "entity_tracks")
    for r in records:
        _check_ref(
            issues,
            r.key,
            "result_entity_ref",
            r.result_entity_ref,
            "entity_tracks",
            entities,
        )
        for i, ref in enumerate(r.source_entity_refs):
            _check_ref(
                issues, r.key, f"source_entity_refs/{i}", ref, "entity_tracks", entities
            )
    # Several records may share a result: each is its own derivation. Only a
    # repeated annotation of the same derivation is a duplicate.
    seen: set[str] = set()
    for r in records:
        signature = _lineage_signature(r)
        if signature in seen:
            issues.add(r.key, "", "duplicates another lineage record")
        seen.add(signature)


def _lineage_signature(r: m.Lineage) -> str:
    return "|".join(
        (
            r.result_entity_ref,
            ",".join(sorted(r.source_entity_refs)),
            r.relation.model_dump_json(),
            ",".join(sorted(e.model_dump_json() for e in r.evidence)),
        )
    )


def _hand_role(
    issues: _Issues, records: Sequence[m.HandRole], up: m.Annotation
) -> None:
    actions = {f"actions:{a.key}": a for a in up.actions}
    for r in records:
        if r.hand_ref not in HAND_REFS:
            issues.add(r.key, "hand_ref", "must reference a tracked hand")
        if _check_ref(
            issues, r.key, "action_ref", r.action_ref, "actions", set(actions)
        ):
            if not _within(r.interval, actions[r.action_ref].interval):
                issues.add(r.key, "interval", "must lie inside the referenced action")
    # One hand's records for one action split where its role or coordination
    # changes. Both hands' records for one action describe the same
    # interaction where they overlap: one coordination, and never unimanual.
    for a, b in combinations(records, 2):
        if (
            a.action_ref != b.action_ref
            or _overlap(a.interval, b.interval) <= _TOLERANCE_S
        ):
            continue
        if a.hand_ref == b.hand_ref:
            if any(
                x is not None and y is not None and x != y
                for x, y in (
                    (_known(a.role), _known(b.role)),
                    (_known(a.coordination), _known(b.coordination)),
                )
            ):
                issues.add(
                    b.key,
                    "interval",
                    f"overlaps {a.key}, the same hand in the same action with"
                    " another role or coordination; split where it changes",
                )
            continue
        first, second = _known(a.coordination), _known(b.coordination)
        if first is not None and second is not None and first != second:
            issues.add(
                b.key,
                "coordination",
                f"must agree with {a.key} where both hands take part",
            )
        elif "unimanual" in (first, second):
            issues.add(
                b.key if second == "unimanual" else a.key,
                "coordination",
                "both hands take part here, so it is not unimanual",
            )


def _task_nodes(
    issues: _Issues, records: Sequence[m.TaskNode], up: m.Annotation
) -> None:
    # One task with at least one subtask; every subtask belongs to that task.
    if len([r for r in records if r.level == "task"]) != 1:
        issues.add("", "", "the clip has exactly one task")
    if not any(r.level == "subtask" for r in records):
        issues.add("", "", "the task has at least one subtask")
    actions = _ids(up.actions, "actions")
    owners: Counter[str] = Counter()
    for r in records:
        for i, ref in enumerate(r.action_refs or ()):
            if _check_ref(issues, r.key, f"action_refs/{i}", ref, "actions", actions):
                owners[ref] += 1
    # An action may serve no subtask's objective; it then has no rationale.
    for action in sorted(actions):
        if owners[action] > 1:
            issues.add(
                ref_key(action) or action,
                "",
                "an action belongs to at most one subtask",
            )


def _outcome(issues: _Issues, records: Sequence[m.Outcome], up: m.Annotation) -> None:
    nodes = {f"task_nodes:{n.key}": n for n in up.task_nodes}
    for r in records:
        _check_derived_key(issues, r, r.target_ref, "_outcome")
        if not _check_ref(
            issues, r.key, "target_ref", r.target_ref, "task_nodes", set(nodes)
        ):
            continue
        node = nodes[r.target_ref]
        expected = {c.key for c in node.criteria}
        assessed = [c.criterion_key for c in r.criteria_result]
        if set(assessed) != expected:
            issues.add(
                r.key, "criteria_result", "must assess every criterion of its node once"
            )
        # The outcome judges the objective; with no known objective there is
        # nothing to judge achieved, failed, partial, interrupted or ongoing
        # against.
        if (
            node.objective.availability != Availability.KNOWN
            and r.outcome.availability != Availability.UNKNOWN
        ):
            issues.add(
                r.key,
                "outcome",
                "the node's objective is not known, so the outcome is unknown"
                " (value null) with a reason",
            )
    covered = Counter(r.target_ref for r in records)
    for node in nodes:
        if covered[node] != 1:
            issues.add(f"{ref_key(node)}_outcome", "", "each task node has one outcome")


def _action_rationale(
    issues: _Issues, records: Sequence[m.ActionRationale], up: m.Annotation
) -> None:
    actions = _ids(up.actions, "actions")
    nodes = {f"task_nodes:{n.key}": n for n in up.task_nodes}
    owners = subtask_of_action(up)
    for r in records:
        _check_derived_key(issues, r, r.action_ref)
        if not _check_ref(
            issues, r.key, "action_ref", r.action_ref, "actions", actions
        ):
            continue
        # The objective is that of the subtask whose action_refs include the
        # action; an action in no subtask is reported below.
        if (owner := nodes.get(owners.get(r.action_ref, ""))) is None:
            continue
        if not set(r.criterion_keys) <= {c.key for c in owner.criteria}:
            issues.add(
                r.key,
                "criterion_keys",
                "must be criteria of the subtask that lists the action",
            )
        if _known(owner.objective) is None:
            # No criteria to contribute to, so no supported explanation.
            if _known(r.rationale) is not None:
                issues.add(
                    r.key,
                    "rationale",
                    "the subtask's objective is unknown, so the rationale is"
                    " unknown with a reason",
                )
        elif not r.criterion_keys:
            issues.add(
                r.key,
                "criterion_keys",
                "must list at least one criterion the action contributes to",
            )
    # Only an action listed in a subtask supports an objective.
    covered = Counter(r.action_ref for r in records)
    for action in actions:
        if action not in owners:
            if covered[action]:
                issues.add(
                    ref_key(action) or action,
                    "",
                    "an action in no subtask has no rationale",
                )
        elif covered[action] != 1:
            issues.add(
                ref_key(action) or action,
                "",
                "each action in a subtask has one rationale",
            )


def _covers_clip(
    issues: _Issues,
    records: Sequence[m.ActivityTags] | Sequence[m.Environment],
    clip: Interval | None,
    *,
    disjoint: bool,
) -> None:
    """The intervals cover the clip, with no span left unreviewed."""
    if clip is None:
        return
    reached = clip.start_s
    for r in sorted(records, key=lambda r: r.interval.start_s):
        if r.interval.start_s - reached > _TOLERANCE_S:
            issues.add(
                r.key, "interval", "leaves a gap in the timeline before this interval"
            )
        elif disjoint and reached - r.interval.start_s > _TOLERANCE_S:
            issues.add(r.key, "interval", "overlaps the previous interval")
        reached = max(reached, r.interval.end_s)
    if clip.end_s - reached > _TOLERANCE_S:
        issues.add("", "", "the intervals must cover the timeline to the clip end")


def _only[T](records: Sequence[BaseModel], record_type: type[T]) -> list[T]:
    return [r for r in records if isinstance(r, record_type)]


def validate_field(
    field: str,
    records: Sequence[BaseModel],
    upstream: m.Annotation,
    *,
    clip: Interval | None = None,
    task_metadata_supplied: bool = False,
) -> list[str]:
    """Issues for one field's parsed records against accepted upstream fields.

    ``clip`` adds the checks that need the clip's bounds.
    ``task_metadata_supplied`` allows supplied_task evidence, for annotations
    made with genuine task metadata (e.g. evaluation references).
    """
    issues = _Issues(field)
    if field == CAPTION_FIELD:
        if len(records) != 1:
            issues.add("", "", "the caption is exactly one record")
        return issues.items
    record_type = FIELDS[field].record_type
    if not all(isinstance(r, record_type) for r in records):
        raise TypeError("records do not match the field's record type")
    _check_identity(issues, _only(records, m.Record))
    up = upstream
    match field:
        case "entity_tracks":
            _entity_tracks(issues, _only(records, m.EntityTrack), clip)
        case "entity_kind":
            _entity_kind(issues, _only(records, m.EntityKind), up)
        case "entity_description":
            _entity_description(issues, _only(records, m.EntityDescription), up)
        case "entity_condition":
            _entity_condition(issues, _only(records, m.EntityCondition), up)
        case "spatial_relations":
            _spatial_relations(issues, _only(records, m.SpatialRelation), up)
        case "object_motion":
            _object_motion(issues, _only(records, m.ObjectMotion), up)
        case "hand_contact":
            _hand_contact(issues, _only(records, m.HandContact), up)
        case "actions":
            _actions(issues, _only(records, m.Action), up)
        case "lineage":
            _lineage(issues, _only(records, m.Lineage), up)
        case "hand_role":
            _hand_role(issues, _only(records, m.HandRole), up)
        case "task_nodes":
            _task_nodes(issues, _only(records, m.TaskNode), up)
        case "outcome":
            _outcome(issues, _only(records, m.Outcome), up)
        case "action_rationale":
            _action_rationale(issues, _only(records, m.ActionRationale), up)
        case "activity_tags":
            _covers_clip(issues, _only(records, m.ActivityTags), clip, disjoint=False)
        case "environment":
            # One record per place: split only when the place changes.
            _covers_clip(issues, _only(records, m.Environment), clip, disjoint=True)
        case "domain":
            if len(records) != 1:
                issues.add("", "", "the clip has exactly one domain record")
        case _:
            pass
    # The stage supplies no task metadata, so no evidence comes from it. A
    # reference annotated with genuine task metadata may cite it.
    for r in _only(records, m.Record) if not task_metadata_supplied else ():
        if any(e.modality == "supplied_task" for e in _nested(r, Evidence)):
            issues.add(
                r.key,
                "",
                "no task metadata is supplied, so no evidence is supplied_task",
            )
    if clip is not None:
        # Checked per call, so repair sees it; a model can run past the clip.
        for r in _only(records, m.Record):
            if any(
                i.start_s < clip.start_s - _TOLERANCE_S
                or i.end_s > clip.end_s + _TOLERANCE_S
                for i in _nested(r, Interval)
            ):
                issues.add(
                    r.key,
                    "",
                    f"interval outside the clip ({clip.start_s:.3f} to"
                    f" {clip.end_s:.3f} s)",
                )
    return issues.items


def _nested[T](value: object, kind: type[T]) -> Iterator[T]:
    """Every ``kind`` model in a record, outermost first."""
    if isinstance(value, kind):
        yield value
    elif isinstance(value, BaseModel):
        for item in value.__dict__.values():
            yield from _nested(item, kind)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _nested(item, kind)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _nested(item, kind)


def validate_annotation(
    annotation: m.Annotation,
    *,
    clip: Interval | None = None,
    fields: Collection[str] | None = None,
    task_metadata_supplied: bool = False,
) -> list[str]:
    """Every field against the full annotation, plus ids and clip bounds.

    ``fields`` limits the checks to accepted fields; a field that failed is
    empty and would otherwise report every record that should have been there.
    """
    issues: list[str] = []
    for field in (*ANNOTATION_FIELDS, CAPTION_FIELD):
        if fields is not None and field not in fields:
            continue
        if field == CAPTION_FIELD:
            issues += validate_field(field, annotation.caption, annotation)
            continue
        records = annotation.records(field)
        issues += validate_field(
            field,
            records,
            annotation,
            clip=clip,
            task_metadata_supplied=task_metadata_supplied,
        )
        for record in records:
            if record.id is None:
                issues.append(f"{field}:{record.key}/id: missing id")
    return issues


def review_notes(
    field: str, records: Sequence[BaseModel], upstream: m.Annotation
) -> list[str]:
    """Findings that need a person's review but do not reject the answer."""
    match field:
        case "lineage":
            return _lineage_notes(_only(records, m.Lineage), upstream)
        case "entity_condition":
            return _condition_notes(_only(records, m.EntityCondition), upstream)
        case "hand_contact":
            return _grasp_region_notes(_only(records, m.HandContact), upstream)
        case "hand_role":
            return _coordination_notes(_only(records, m.HandRole))
        case _:
            return []


def _grasp_region_notes(
    records: Sequence[m.HandContact], up: m.Annotation
) -> list[str]:
    """A pinch with the palm involved, or a wrap with fingers only.

    The hand's region is on the parent relation, so a mismatch may be either
    label's error and is flagged for review rather than rejected. A hook allows
    either region.
    """
    relations = {f"spatial_relations:{r.key}": r for r in up.spatial_relations}
    unexpected = {"pinch": "palm_involved", "wrap": "fingers_only"}
    notes: list[str] = []
    for r in records:
        parent = relations.get(r.spatial_relation_ref)
        grasp = _known(r.grasp_type)
        if parent is None or grasp not in unexpected:
            continue
        region = _known(
            parent.subject_contact_region
            if parent.subject_ref in HAND_REFS
            else parent.object_contact_region
        )
        if region == unexpected[grasp]:
            notes.append(
                f"hand_contact:{r.key}: review grasp {grasp} against the parent"
                f" relation's hand region {region}"
            )
    return notes


def _coordination_notes(records: Sequence[m.HandRole]) -> list[str]:
    """A bimanual record with no record for the other hand at that time.

    It may be a missing hand record rather than a wrong coordination.
    """
    notes: list[str] = []
    for r in records:
        if _known(r.coordination) != "bimanual":
            continue
        if not any(
            o.action_ref == r.action_ref
            and o.hand_ref != r.hand_ref
            and _overlap(o.interval, r.interval) > _TOLERANCE_S
            for o in records
        ):
            notes.append(
                f"hand_role:{r.key}: review bimanual with only {r.hand_ref}"
                " recorded for this action at this time"
            )
    return notes


def _condition_notes(
    records: Sequence[m.EntityCondition], up: m.Annotation
) -> list[str]:
    """Different states in different regions of one entity.

    The regions may be separate, such as top and bottom, or overlap, such as
    multiple_regions and top, or a region that could not be named (null).
    """
    notes: list[str] = []
    for a, b, same_region in _condition_conflicts(records):
        if same_region or b.property in m.WHOLE_ENTITY_CONDITION_PROPERTIES:
            continue
        start = max(a.interval.start_s, b.interval.start_s)
        end = min(a.interval.end_s, b.interval.end_s)
        notes.append(
            f"entity_condition:{b.key}: review possible region overlap with"
            f" entity_condition:{a.key}; {b.entity_ref} {b.property} is"
            f" {_known(b.state)} on {b.inspected_region!r} and {_known(a.state)}"
            f" on {a.inspected_region!r} from {start:g} to {end:g} s"
        )
    return notes


def _lineage_notes(records: Sequence[m.Lineage], up: m.Annotation) -> list[str]:
    """Lineage timing that the schema cannot decide.

    Records carry no time of their own and evidence may include context or
    aftermath, so overlap and lifetime findings are flagged, never rejected.
    """
    tracks = {f"entity_tracks:{t.key}": t for t in up.entity_tracks}
    notes: list[str] = []
    groups: dict[tuple[str, str, frozenset[str]], list[m.Lineage]] = {}
    for r in records:
        relation = r.relation.value if r.relation.value is not None else ""
        groups.setdefault(
            (r.result_entity_ref, relation, frozenset(r.source_entity_refs)), []
        ).append(r)
        start = min(e.interval.start_s for e in r.evidence)
        end = max(e.interval.end_s for e in r.evidence)
        for ref in r.source_entity_refs:
            track = tracks.get(ref)
            if (
                track is not None
                and track.destroyed_at_s is not None
                and start > track.destroyed_at_s + _TOLERANCE_S
            ):
                notes.append(
                    f"lineage:{r.key}: review timing; evidence starts after"
                    " a source stopped existing"
                )
        result = tracks.get(r.result_entity_ref)
        # A part split off as its own individual entity comes into existence
        # at the split. A collection, such as a pile, may already be tracked.
        if (
            result is not None
            and _known(r.relation) == "split_from"
            and result.track_status == "individual"
            and result.created_at_s is None
        ):
            notes.append(
                f"lineage:{r.key}: review split_from; the individual result"
                f" {r.result_entity_ref} has no created_at_s"
            )
        if (
            result is not None
            and result.created_at_s is not None
            and end < result.created_at_s - _TOLERANCE_S
        ):
            notes.append(
                f"lineage:{r.key}: review timing; evidence ends before"
                " the result exists"
            )
    for group in groups.values():
        for i, a in enumerate(group):
            for b in group[i + 1 :]:
                if any(
                    x.interval.start_s < y.interval.end_s
                    and y.interval.start_s < x.interval.end_s
                    for x in a.evidence
                    for y in b.evidence
                ):
                    notes.append(
                        f"lineage:{b.key}: possible duplicate of lineage:{a.key};"
                        " same derivation with overlapping evidence"
                    )
    return notes

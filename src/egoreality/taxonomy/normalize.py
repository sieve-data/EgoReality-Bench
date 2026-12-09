"""Mechanical fixes to model output before it is validated.

In 0.5.0 runs most rejected clips failed on format slips, not on what the model
saw: a field prefix on a key, a bare key where an id belongs, a bare value where
a claim belongs. Qwen does not enforce the schema when frames are attached, so
these recur. Each fix here has one reading only; anything ambiguous is left for
validation and repair. Every fix is reported as a note. The only records
dropped are ones the accepted upstream fields leave no valid place for: a
rationale for an action in no subtask, and, after repair failed, a second hand
contact on one relation. Attributes written for an agent
are removed, since the spec gives agents none.
"""

import types
from collections.abc import Iterator, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Union, get_args, get_origin

from pydantic import BaseModel, JsonValue

from egoreality.taxonomy import models as m
from egoreality.taxonomy.fields import CAPTION_FIELD, FIELDS
from egoreality.taxonomy.records import Availability, Claim, Interval

_E = "entity_tracks"

# Reference slots per field: a path ("*" is every list item) and the field the
# reference must name.
REFS: dict[str, dict[str, str]] = {
    "entity_kind": {"entity_ref": _E},
    "entity_description": {"entity_ref": _E},
    "entity_condition": {"entity_ref": _E},
    "spatial_relations": {"subject_ref": _E, "object_ref": _E},
    "object_motion": {"entity_ref": _E},
    "hand_contact": {"spatial_relation_ref": "spatial_relations"},
    "actions": {"participants/*/entity_ref": _E},
    "lineage": {"result_entity_ref": _E, "source_entity_refs/*": _E},
    "hand_role": {"action_ref": "actions", "hand_ref": _E},
    "task_nodes": {"action_refs/*": "actions"},
    "outcome": {"target_ref": "task_nodes"},
    "action_rationale": {"action_ref": "actions"},
}

# The wearer's hands are often named the other way round.
_HAND_ALIASES = {
    "left_hand": "hand_left",
    "right_hand": "hand_right",
    "wearer": "main_agent",
}


@dataclass
class Normalized:
    records: list[dict[str, JsonValue]]
    notes: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)


def _slots(node: JsonValue, parts: list[str]) -> Iterator["_Slot"]:
    """Every container and position the path reaches."""
    if not parts:
        return
    head, rest = parts[0], parts[1:]
    if head == "*":
        if isinstance(node, list):
            for index, child in enumerate(node):
                if rest:
                    yield from _slots(child, rest)
                else:
                    yield node, index
    elif isinstance(node, dict) and head in node:
        if rest:
            yield from _slots(node[head], rest)
        else:
            yield node, head


type _Slot = tuple[dict[str, JsonValue] | list[JsonValue], str | int]


def _get(slot: _Slot) -> JsonValue:
    container, at = slot
    if isinstance(container, dict) and isinstance(at, str):
        return container[at]
    if isinstance(container, list) and isinstance(at, int):
        return container[at]
    return None


def _set(slot: _Slot, value: JsonValue) -> None:
    container, at = slot
    if isinstance(container, dict) and isinstance(at, str):
        container[at] = value
    elif isinstance(container, list) and isinstance(at, int):
        container[at] = value


def _resolve(ref: str, target: str, ids: set[str]) -> str | None:
    """The one id ``ref`` can mean in ``target``, if any."""
    if ref in ids:
        return ref
    key = ref.rsplit(":", 1)[-1]
    if target == _E:
        key = _HAND_ALIASES.get(key, key)
    candidate = f"{target}:{key}"
    return candidate if candidate in ids else None


_AVAILABILITIES = frozenset(a.value for a in Availability)


def _availability_as_value(value: JsonValue) -> str | None:
    """An availability written where a value belongs, such as a bare "unknown"."""
    if isinstance(value, dict):
        if "availability" in value:
            return None
        value = value.get("value")
    return value if isinstance(value, str) and value in _AVAILABILITIES else None


def _wrap_claims(
    value: JsonValue,
    annotation: object,
    notes: list[str],
    where: str,
    issues: list[str],
) -> JsonValue:
    """A bare value where a claim belongs becomes a known claim."""
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        for arg in get_args(annotation):
            if arg is not type(None):
                value = _wrap_claims(value, arg, notes, where, issues)
        return value
    if origin is list and isinstance(value, list):
        (item,) = get_args(annotation)
        return [_wrap_claims(v, item, notes, where, issues) for v in value]
    if origin is dict and isinstance(value, dict):
        _, item = get_args(annotation)
        return {
            k: _wrap_claims(v, item, notes, f"{where}/{k}", issues)
            for k, v in value.items()
        }
    if not isinstance(annotation, type):
        return value
    if issubclass(annotation, Claim):
        # A bare "unknown" has two readings (no value, or the text "unknown");
        # repair writes the claim with the actual reason.
        if (availability := _availability_as_value(value)) is not None:
            issues.append(
                f"{where}: {availability!r} is an availability, not a value; write"
                f' a claim with availability "{availability}", null value and'
                " the reason"
            )
            return value
        if value is not None and not isinstance(value, dict):
            notes.append(f"{where}: wrapped a bare value as a known claim")
            value = {"availability": "known", "value": value}
        if (
            isinstance(value, dict)
            and "availability" not in value
            and value.get("value") is not None
        ):
            notes.append(f"{where}: marked a claim with a value as known")
            value = {"availability": "known", **value}
        if (
            isinstance(value, dict)
            and isinstance(item := value.get("value"), str)
            and _claims_a_list(annotation)
        ):
            notes.append(f"{where}: read a single value as a one-item list")
            value = {**value, "value": [item]}
        return value
    if issubclass(annotation, BaseModel) and isinstance(value, dict):
        return {
            name: _wrap_claims(
                child,
                annotation.model_fields[name].annotation
                if name in annotation.model_fields
                else None,
                notes,
                f"{where}/{name}",
                issues,
            )
            for name, child in value.items()
        }
    return value


def _claims_a_list(claim: type[BaseModel]) -> bool:
    """Whether a claim type's value is a list, such as Claim[list[str]]."""
    annotation = claim.model_fields["value"].annotation
    return any(get_origin(arg) is list for arg in get_args(annotation))


_SNAP_S = 0.5
# Times this close outside the clip, or this close below its end where a field
# must cover the clip, are the clip edge written at a coarser precision.
EDGE_SNAP_S = 0.05
# Fields whose intervals must reach the clip end.
_COVERS_CLIP = ("activity_tags", "environment")


def _intervals_in(node: JsonValue) -> Iterator[dict[str, JsonValue]]:
    """Every {start_s, end_s} object in a raw record, evidence included."""
    if isinstance(node, dict):
        if "start_s" in node and "end_s" in node:
            yield node
        for child in node.values():
            yield from _intervals_in(child)
    elif isinstance(node, list):
        for child in node:
            yield from _intervals_in(child)


def _snap_to_clip(
    record: dict[str, JsonValue], clip: Interval, notes: list[str], where: str
) -> None:
    """Move endpoints a rounding step outside the clip onto its edge."""
    for interval in _intervals_in(record):
        for side, edge in (("start_s", clip.start_s), ("end_s", clip.end_s)):
            value = _number(interval, side)
            if value is None or value == edge:
                continue
            outside = value < edge if side == "start_s" else value > edge
            if outside and abs(value - edge) <= EDGE_SNAP_S:
                interval[side] = edge
                notes.append(
                    f"{where}: moved {side} {value:g} to the clip edge {edge:g}"
                )


def _reach_clip_end(
    records: list[dict[str, JsonValue]], clip: Interval, notes: list[str], name: str
) -> None:
    """A covering field's last interval ending a rounding step early ends at the clip end."""
    ends = [
        (end, interval, record)
        for record in records
        if isinstance(interval := record.get("interval"), dict)
        and (end := _number(interval, "end_s")) is not None
    ]
    if not ends:
        return
    end, interval, record = max(ends, key=lambda item: item[0])
    if end < clip.end_s and clip.end_s - end <= EDGE_SNAP_S:
        interval["end_s"] = clip.end_s
        notes.append(
            f"{name}:{record.get('key', '?')}: moved end_s {end:g} to the clip end"
            f" {clip.end_s:g}"
        )


# Words for an objective's source that the model writes as its availability.
_BASES = ("inferred", "supplied")


def _task_node_shape(
    record: dict[str, JsonValue], notes: list[str], where: str
) -> None:
    """Fix two shapes a task node's strict schema invites.

    Strict output requires every key, so a task sends action_refs; an empty
    list there means none. An objective whose availability is its source
    (inferred or supplied), with a value, is a known objective.
    """
    if record.get("action_refs") == []:
        del record["action_refs"]
        notes.append(f"{where}: read an empty action_refs as none")
    objective = record.get("objective")
    if (
        isinstance(objective, dict)
        and objective.get("availability") in _BASES
        and objective.get("value") is not None
    ):
        notes.append(
            f"{where}/objective: read availability"
            f" {objective['availability']!r} with a value as known"
        )
        objective["availability"] = Availability.KNOWN.value


def _rationales_in_subtasks(
    records: list[dict[str, JsonValue]], upstream: m.Annotation, notes: list[str]
) -> list[dict[str, JsonValue]]:
    """Drop rationales for actions the accepted task tree leaves out of every subtask.

    The spec gives such an action no rationale, and the task tree is fixed by
    the time rationales are written. A reference to no action stays for
    validation to report.
    """
    actions = {f"actions:{a.key}" for a in upstream.actions}
    owned = {ref for node in upstream.task_nodes for ref in node.action_refs or ()}
    kept: list[dict[str, JsonValue]] = []
    for record in records:
        ref = record.get("action_ref")
        if isinstance(ref, str) and ref in actions and ref not in owned:
            notes.append(
                f"action_rationale:{record.get('key', ref)}: dropped the rationale"
                f" for {ref}, which is in no subtask"
            )
            continue
        kept.append(record)
    return kept


def _number(node: JsonValue, *path: str) -> float | None:
    for part in path:
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return (
        float(node)
        if isinstance(node, int | float) and not isinstance(node, bool)
        else None
    )


def _snap_visibility(
    record: dict[str, JsonValue], clip: Interval | None, notes: list[str], where: str
) -> None:
    """Close sub-0.5 s slips between visibility intervals and at the end of
    the entity's existence."""
    visibility = record.get("visibility")
    if not isinstance(visibility, list) or not visibility:
        return
    spans: list[dict[str, JsonValue]] = []
    for entry in visibility:
        interval = entry.get("interval") if isinstance(entry, dict) else None
        if not isinstance(interval, dict) or None in (
            _number(interval, "start_s"),
            _number(interval, "end_s"),
        ):
            return
        spans.append(interval)

    def snap(interval: dict[str, JsonValue], side: str, target: float | None) -> None:
        current = _number(interval, side)
        if target is None or current is None or current == target:
            return
        other = _number(interval, "end_s" if side == "start_s" else "start_s")
        valid = other is not None and (
            target < other if side == "start_s" else target > other
        )
        if abs(current - target) <= _SNAP_S and valid:
            interval[side] = target
            notes.append(f"{where}/visibility: moved {side} {current:g} to {target:g}")

    # Visibility starts at first identification, so the first start is the
    # model's observation and never snapped; only gaps and the end are.
    destroyed = _number(record, "destroyed_at_s")
    end = destroyed if destroyed is not None else clip.end_s if clip else None
    for before, after in zip(spans, spans[1:]):
        snap(after, "start_s", _number(before, "end_s"))
    snap(spans[-1], "end_s", end)


def _upstream_ids(upstream: m.Annotation, target: str) -> set[str]:
    return {f"{target}:{r.key}" for r in upstream.records(target)}


def normalize(
    name: str,
    records: list[JsonValue],
    upstream: m.Annotation,
    produced: Mapping[str, set[str]] | None = None,
    *,
    clip: Interval | None = None,
) -> Normalized:
    """Fix one field's raw records.

    ``produced`` adds ids made in this response; ``clip`` lets times written a
    rounding step past the clip's edges, and visibility, snap to them.
    """
    result = Normalized([])
    record_type = m.Caption if name == CAPTION_FIELD else FIELDS[name].record_type
    for index, raw in enumerate(records):
        if not isinstance(raw, dict):
            result.issues.append(f"{name}:{index}: a record must be a JSON object")
            continue
        record = deepcopy(raw)
        label = record.get("key") if isinstance(record.get("key"), str) else index
        where = f"{name}:{label}"
        if "id" in record:
            del record["id"]
            result.notes.append(f"{where}: dropped an id written by the model")
        key = record.get("key")
        if isinstance(key, str) and key.startswith(f"{name}:"):
            record["key"] = key.removeprefix(f"{name}:")
            result.notes.append(f"{where}: removed the field prefix from the key")
        if name == _E and isinstance(key := record.get("key"), str):
            canonical = _HAND_ALIASES.get(key)
            taken = {
                k
                for r in records
                if isinstance(r, dict) and isinstance(k := r.get("key"), str)
            }
            if canonical and canonical not in taken:
                record["key"] = canonical
                result.notes.append(f"{where}: renamed the hand track to {canonical}")
        if clip is not None:
            _snap_to_clip(record, clip, result.notes, where)
        if name == _E:
            _snap_visibility(record, clip, result.notes, where)
        if name == "task_nodes":
            _task_node_shape(record, result.notes, where)
        wrapped = _wrap_claims(record, record_type, result.notes, where, result.issues)
        if isinstance(wrapped, dict):
            record = wrapped
        result.records.append(record)
    if name == CAPTION_FIELD:
        return result
    if clip is not None and name in _COVERS_CLIP:
        _reach_clip_end(result.records, clip, result.notes, name)
    own = {
        f"{name}:{key}" for r in result.records if isinstance(key := r.get("key"), str)
    }
    for path, target in REFS.get(name, {}).items():
        ids = _upstream_ids(upstream, target) | set((produced or {}).get(target, ()))
        if target == name:
            ids |= own
        for record in result.records:
            where = f"{name}:{record.get('key', '?')}"
            for slot in _slots(record, path.split("/")):
                ref = _get(slot)
                if not isinstance(ref, str):
                    continue
                # An unresolved reference stays for validation to report.
                resolved = _resolve(ref, target, ids)
                if resolved is not None and resolved != ref:
                    _set(slot, resolved)
                    result.notes.append(f"{where}: read reference {ref} as {resolved}")
    if name == "spatial_relations":
        _hand_as_subject(result.records, result.notes)
    if name in _PARENTS:
        _snap_to_parents(name, result.records, upstream, result.notes)
    if name == "action_rationale":
        result.records = _rationales_in_subtasks(result.records, upstream, result.notes)
    if name == "entity_description":
        _drop_agent_attributes(result.records, upstream, result.notes)
    return result


def _hand_as_subject(records: list[dict[str, JsonValue]], notes: list[str]) -> None:
    """Write a touching relation between a hand and a non-hand from the hand's side.

    The spec records a relation that holds both ways, such as touching, once,
    from either side. A hand contact refines a touching relation whose subject
    is the hand, and the relation is frozen by the time contacts are written,
    so a relation with the hand as its object would leave its contacts no
    valid parent. Swapping the participants, with their contact regions, keeps
    the relation's meaning.
    """
    for record in records:
        relation = _claim(record.get("relation"))
        if (
            relation is None
            or relation.get("availability") != Availability.KNOWN.value
            or relation.get("value") != "touching"
            or record.get("object_ref") not in m.HAND_REFS
            or record.get("subject_ref") in m.HAND_REFS
        ):
            continue
        for part in ("ref", "contact_region", "feature"):
            subject, obj = f"subject_{part}", f"object_{part}"
            values = {
                name: record.pop(name) for name in (subject, obj) if name in record
            }
            if subject in values:
                record[obj] = values[subject]
            if obj in values:
                record[subject] = values[obj]
        notes.append(
            f"spatial_relations:{record.get('key', '?')}: made the hand the subject"
            " of the touching relation"
        )


def _drop_agent_attributes(
    records: list[dict[str, JsonValue]], upstream: m.Annotation, notes: list[str]
) -> None:
    """Remove attributes written for an agent; the spec gives agents none.

    The wearer and the wearer's hands are always agents. Another entity is one
    when its known class is an agent class (person, hand, body_part) or an
    accepted entity_kind says so. Models tend to send these as
    not_applicable claims with no reason. Repair then asked for a reason and
    kept the attributes, which the agent rule rejects, so it never converged.
    """
    agents = set(m.FIXED_REFS) | {
        k.entity_ref
        for k in upstream.entity_kind
        if k.kind.availability == Availability.KNOWN and k.kind.value == "agent"
    }
    for record in records:
        ref, attributes = record.get("entity_ref"), record.get("attributes")
        class_id = _claim(record.get("class_id"))
        agent_class = (
            class_id is not None
            and class_id.get("availability") == Availability.KNOWN.value
            and isinstance(value := class_id.get("value"), str)
            and m.KIND_BY_CLASS.get(value) == "agent"
        )
        if (
            (ref in agents or agent_class)
            and isinstance(attributes, dict)
            and attributes
        ):
            record["attributes"] = {}
            notes.append(
                f"entity_description:{record.get('key', ref)}: removed attributes"
                f" written for the agent {ref}"
            )


# A record whose interval lies inside a parent record's, and the reference
# that names the parent.
_PARENTS: dict[str, tuple[str, str]] = {
    "hand_role": ("action_ref", "actions"),
}


def _snap_to_parents(
    name: str,
    records: list[dict[str, JsonValue]],
    upstream: m.Annotation,
    notes: list[str],
) -> None:
    """Move endpoints outside the parent onto its edge.

    The parent is an accepted upstream record, so its interval is fixed. An
    endpoint a rounding step outside snaps; a child mostly inside its parent,
    such as a hand role that starts with the reach before its action, is
    clamped to it. Anything else stays for validation and repair.
    """
    ref_field, parent_field = _PARENTS[name]
    parents: dict[str, Interval] = {}
    for parent in upstream.records(parent_field):
        if isinstance(parent, m.Action):
            parents[f"{parent_field}:{parent.key}"] = parent.interval
    for record in records:
        ref = record.get(ref_field)
        interval = record.get("interval")
        bounds = parents.get(ref) if isinstance(ref, str) else None
        if bounds is None or not isinstance(interval, dict):
            continue
        where = f"{name}:{record.get('key', '?')}"
        clamp = _mostly_inside(interval, bounds)
        for side, edge in (("start_s", bounds.start_s), ("end_s", bounds.end_s)):
            value = _number(interval, side)
            if value is None or value == edge:
                continue
            outside = value < edge if side == "start_s" else value > edge
            if outside and (clamp or abs(value - edge) <= EDGE_SNAP_S):
                interval[side] = edge
                notes.append(
                    f"{where}: moved {side} {value:g} to the edge of {ref} ({edge:g})"
                )


def _mostly_inside(interval: dict[str, JsonValue], parent: Interval) -> bool:
    """Whether at least half of the interval lies inside the parent."""
    start = _number(interval, "start_s")
    end = _number(interval, "end_s")
    if start is None or end is None or end <= start:
        return False
    overlap = min(end, parent.end_s) - max(start, parent.start_s)
    return overlap > 0 and overlap >= (end - start) / 2


def _claim(node: JsonValue) -> dict[str, JsonValue] | None:
    return node if isinstance(node, dict) else None

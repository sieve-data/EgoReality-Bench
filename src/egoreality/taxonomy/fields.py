"""Field registry and the call layouts that produce the seventeen fields.

``requires`` is the spec's "Upstream — required"; ``context`` is its
"grounding/context". A call whose required inputs failed is not sent; a failed
context field is reported to the model as unavailable. A call receives the
union of its fields' inputs that other calls produce.

Two layouts share the same field prompts. ``grouped`` is the spec's fourteen
call types; ``per_field`` gives every field its own call, seventeen in all, so
the grouping can be evaluated against it.
"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from egoreality.taxonomy import models as m


@dataclass(frozen=True)
class FieldSpec:
    name: str
    record_type: type[BaseModel]
    requires: tuple[str, ...] = ()
    context: tuple[str, ...] = ()


@dataclass(frozen=True)
class CallSpec:
    name: str
    outputs: tuple[str, ...]


# The context a rationale is written from; the record cites none of it.
_RATIONALE_CONTEXT = (
    "entity_tracks",
    "entity_kind",
    "entity_description",
    "entity_condition",
    "spatial_relations",
    "object_motion",
    "hand_contact",
    "hand_role",
    "environment",
    "lineage",
)

SPECS = (
    FieldSpec("entity_tracks", m.EntityTrack),
    # Class comes first and kind follows it, so kind reads the description.
    FieldSpec("entity_kind", m.EntityKind, ("entity_tracks",), ("entity_description",)),
    FieldSpec("environment", m.Environment),
    FieldSpec("domain", m.Domain, context=("environment",)),
    FieldSpec("activity_tags", m.ActivityTags),
    FieldSpec("entity_description", m.EntityDescription, ("entity_tracks",)),
    FieldSpec(
        "entity_condition",
        m.EntityCondition,
        ("entity_tracks",),
        ("entity_kind", "entity_description"),
    ),
    FieldSpec("spatial_relations", m.SpatialRelation, ("entity_tracks",)),
    FieldSpec("object_motion", m.ObjectMotion, ("entity_tracks",)),
    # Hand contact inherits its entities through the parent relation.
    FieldSpec(
        "hand_contact",
        m.HandContact,
        ("spatial_relations",),
        ("entity_tracks", "object_motion"),
    ),
    # Relations and motion are context only; actions do not cite them.
    FieldSpec(
        "actions",
        m.Action,
        ("entity_tracks",),
        ("spatial_relations", "object_motion"),
    ),
    FieldSpec(
        "lineage",
        m.Lineage,
        ("entity_tracks",),
        ("entity_kind", "actions", "entity_condition"),
    ),
    FieldSpec(
        "hand_role",
        m.HandRole,
        ("entity_tracks", "actions"),
        ("hand_contact", "object_motion", "spatial_relations"),
    ),
    FieldSpec(
        "task_nodes",
        m.TaskNode,
        ("actions",),
        (
            "entity_tracks",
            "entity_kind",
            "entity_description",
            "entity_condition",
            "spatial_relations",
            "object_motion",
            "environment",
            "domain",
            "activity_tags",
            "lineage",
            "hand_contact",
            "hand_role",
        ),
    ),
    FieldSpec(
        "outcome",
        m.Outcome,
        ("task_nodes",),
        (
            "actions",
            "entity_condition",
            "spatial_relations",
            "object_motion",
            "entity_tracks",
            "entity_kind",
            "entity_description",
            "lineage",
            "hand_contact",
            "hand_role",
            "environment",
        ),
    ),
    FieldSpec(
        "action_rationale",
        m.ActionRationale,
        ("actions", "task_nodes"),
        _RATIONALE_CONTEXT,
    ),
)
FIELDS = {spec.name: spec for spec in SPECS}
ANNOTATION_FIELDS = tuple(FIELDS)
CAPTION_FIELD = "caption"
FIELD_NAMES = (*ANNOTATION_FIELDS, CAPTION_FIELD)

CALLS = (
    CallSpec("entity_discovery", ("entity_tracks",)),
    CallSpec("entity_characterization", ("entity_description", "entity_kind")),
    CallSpec("scene_activity", ("environment", "domain", "activity_tags")),
    CallSpec("entity_conditions", ("entity_condition",)),
    CallSpec("spatial_relations", ("spatial_relations",)),
    CallSpec("object_motion", ("object_motion",)),
    CallSpec("actions", ("actions",)),
    CallSpec("contact_refinement", ("hand_contact",)),
    CallSpec("physical_derivation", ("lineage",)),
    CallSpec("hand_contribution", ("hand_role",)),
    CallSpec("task_organization", ("task_nodes",)),
    CallSpec("outcome_assessment", ("outcome",)),
    CallSpec("action_rationale", ("action_rationale",)),
    CallSpec("caption", (CAPTION_FIELD,)),
)
CALL_FOR_FIELD = {field: call.name for call in CALLS for field in call.outputs}

type Layout = Literal["grouped", "per_field"]
LAYOUTS: tuple[Layout, ...] = ("grouped", "per_field")
PER_FIELD_CALLS = tuple(CallSpec(name, (name,)) for name in FIELD_NAMES)


def calls(layout: Layout = "grouped") -> tuple[CallSpec, ...]:
    return CALLS if layout == "grouped" else PER_FIELD_CALLS


def call_inputs(call: CallSpec) -> tuple[str, ...]:
    """Upstream fields a call receives: everything its outputs read, minus itself.

    The caption call receives every annotation field.
    """
    if call.outputs == (CAPTION_FIELD,):
        return ANNOTATION_FIELDS
    wanted = {
        name
        for output in call.outputs
        for name in (*FIELDS[output].requires, *FIELDS[output].context)
    }
    return tuple(n for n in ANNOTATION_FIELDS if n in wanted and n not in call.outputs)

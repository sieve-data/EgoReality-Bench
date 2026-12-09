from field_order import call_layers

"""Prompts for the seventeen-field taxonomy."""

import hashlib
import json

import jsonschema
import pytest

from egoreality.taxonomy import models as m
from egoreality.taxonomy.records import Interval
from egoreality.taxonomy.fields import (
    ANNOTATION_FIELDS,
    CALLS,
    FIELD_NAMES,
    LAYOUTS,
    Layout,
    calls,
)
from egoreality.taxonomy.prompts import (
    FIELD_RULES,
    SYSTEM,
    context_records,
    render_call,
    response_schema,
)
from egoreality.taxonomy.provider import system_for
from test_taxonomy_schema import assemble, clip

# Pin the shared system text and field rules.
PROMPT_DIGEST = "17d861ab6c93a0318ca72ba8c24d290bfc13a1be68770435416e9bf41514c2be"

VOCABULARIES: dict[str, tuple[object, ...]] = {
    "entity_tracks": (m.VisibilityValue,),
    "entity_kind": (m.EntityKindValue,),
    "entity_description": (m.ClassId, m.Color, m.Material, m.Size, m.Marking),
    "environment": (m.IndoorOutdoor, m.Setting, m.RoomArea),
    "domain": (m.DomainValue,),
    "activity_tags": (m.ActivityTag,),
    "entity_condition": (m.ConditionProperty, m.ConditionState, m.ConditionRegion),
    "spatial_relations": (m.RelationType, m.RelationValue, m.ContactRegion),
    "object_motion": (m.MotionType, m.MotionDirection),
    "hand_contact": (m.ContactType, m.GraspType),
    "actions": (m.ParticipantRole, m.Reversibility),
    "lineage": (m.LineageRelation,),
    "hand_role": (m.HandRoleValue, m.Coordination),
    "outcome": (m.CriterionResultValue, m.OutcomeValue),
}


def _digest() -> str:
    text = json.dumps([SYSTEM, FIELD_RULES], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def test_prompt_text_is_pinned():
    assert _digest() == PROMPT_DIGEST


def test_every_field_has_rules():
    assert set(FIELD_RULES) == set(FIELD_NAMES)


@pytest.mark.parametrize("field", sorted(VOCABULARIES))
def test_rules_list_every_allowed_value(field: str):
    for alias in VOCABULARIES[field]:
        for value in m.literal_values(alias):
            assert value in FIELD_RULES[field], value


@pytest.mark.parametrize("layout", LAYOUTS)
def test_layout_produces_every_field_once(layout: Layout):
    outputs = [field for call in calls(layout) for field in call.outputs]
    assert sorted(outputs) == sorted(FIELD_NAMES)
    assert sorted(n for layer in call_layers(layout) for n in layer) == sorted(
        call.name for call in calls(layout)
    )


def test_per_field_layout_has_a_call_per_field():
    assert len(calls("per_field")) == 17
    assert len(calls("grouped")) == len(CALLS) == 14
    assert all(len(call.outputs) == 1 for call in calls("per_field"))


@pytest.mark.parametrize("layout", LAYOUTS)
def test_every_call_renders_the_same_field_rules(layout: Layout):
    annotation, issues = assemble(clip())
    assert issues == []
    for call in calls(layout):
        prompt = render_call(call, annotation, clip=Interval(start_s=0, end_s=15))
        assert prompt.system == SYSTEM
        assert f"CALL {call.name}" in prompt.instructions
        for field in call.outputs:
            assert FIELD_RULES[field] in prompt.instructions
        for field in set(FIELD_NAMES) - set(call.outputs):
            assert FIELD_RULES[field] not in prompt.instructions
        if prompt.context.startswith("{"):
            context = json.loads(prompt.context)
            assert set(context) <= set(ANNOTATION_FIELDS)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_model_output_matches_the_response_schema(layout: Layout):
    raw = clip()
    for call in calls(layout):
        response = {field: raw[field] for field in call.outputs}
        jsonschema.validate(response, response_schema(call))


@pytest.mark.parametrize(
    ("field", "prop"),
    [
        ("entity_tracks", "id"),
        ("entity_kind", "key"),
        ("outcome", "key"),
        ("action_rationale", "interval"),
    ],
)
def test_response_schema_rejects_tooling_properties(field: str, prop: str):
    raw = clip()
    record = dict(raw[field][0])
    record[prop] = "task_nodes:fold_cloth" if prop != "interval" else {}
    call = next(c for c in calls("per_field") if c.outputs == (field,))
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({field: [record]}, response_schema(call))


def test_contact_refinement_reads_only_hand_touching_parents():
    annotation, _ = assemble(clip())
    call = next(c for c in CALLS if c.name == "contact_refinement")
    context = context_records(call, annotation)
    assert [r.key for r in context["spatial_relations"]] == ["right_hand_touches_cloth"]
    assert [r.key for r in context["entity_tracks"]] == ["hand_right", "cloth_001"]
    assert [r.key for r in context["object_motion"]] == ["cloth_lift_001"]


@pytest.mark.parametrize("layout", LAYOUTS)
def test_entity_description_never_reads_environment(layout: Layout):
    annotation, _ = assemble(clip())
    for call in calls(layout):
        if "entity_description" in call.outputs:
            assert "environment" not in context_records(call, annotation)


def test_caption_reads_every_other_field():
    annotation, _ = assemble(clip())
    call = next(c for c in CALLS if c.name == "caption")
    assert tuple(context_records(call, annotation)) == ANNOTATION_FIELDS


def test_first_calls_read_nothing():
    prompt = render_call(
        CALLS[0], m.Annotation(), clip=Interval(start_s=120, end_s=240)
    )
    assert prompt.context.startswith("None")
    assert "from 120.000 to 240.000 s" in prompt.instructions


def test_clip_bounds_are_never_shown_outside_the_clip():
    # A 119.967 s clip once read "119.97", so copied end times fell outside it.
    call = CALLS[0]
    prompt = render_call(
        call, m.Annotation(), clip=Interval(start_s=0.0004, end_s=119.96666)
    )
    assert "from 0.001 to 119.966 s" in prompt.instructions
    assert "later than 119.966" in prompt.instructions


def test_unavailable_fields_are_named_and_left_out():
    annotation, _ = assemble(clip())
    call = next(c for c in CALLS if c.name == "actions")
    prompt = render_call(
        call, annotation, clip=Interval(start_s=0, end_s=15), missing={"object_motion"}
    )
    assert "unavailable and not in CONTEXT; do not reference them: object_motion" in (
        prompt.instructions
    )
    assert set(json.loads(prompt.context)) == {"entity_tracks", "spatial_relations"}


def test_providers_send_the_shared_system_text():
    assert system_for() == SYSTEM

"""Mechanical fixes to model output."""

import copy

import pytest
from pydantic import JsonValue, TypeAdapter

from egoreality.taxonomy import models as m
from egoreality.taxonomy.fields import FIELD_NAMES
from egoreality.taxonomy.normalize import (
    normalize,
)
from egoreality.taxonomy.identity import assign_identity
from egoreality.taxonomy.records import Interval
from egoreality.taxonomy.validation import parse_field
from test_taxonomy_schema import assemble, clip


def _upstream() -> m.Annotation:
    annotation, issues = assemble(clip())
    assert issues == []
    return annotation


def _raw(field: str) -> list[JsonValue]:
    return TypeAdapter(list[JsonValue]).validate_python(copy.deepcopy(clip()[field]))


def _record(field: str, index: int = 0) -> dict[str, JsonValue]:
    record = _raw(field)[index]
    assert isinstance(record, dict)
    return record


@pytest.mark.parametrize("field", FIELD_NAMES)
def test_valid_output_is_left_alone(field: str):
    raw = _raw(field)
    result = normalize(field, list(raw), _upstream())
    assert result.records == raw
    assert result.notes == []
    assert result.issues == []


def test_key_prefix_and_model_ids_are_removed():
    record = _record("actions")
    record["key"] = "actions:fold_cloth_001"
    record["id"] = "actions:fold_cloth_001"
    result = normalize("actions", [record], _upstream())
    assert result.records[0]["key"] == "fold_cloth_001"
    assert "id" not in result.records[0]
    assert len(result.notes) == 2


def test_bare_and_misprefixed_references_are_qualified():
    record = _record("actions")
    record["participants"] = [
        {"entity_ref": "hand_right", "role": "actor"},
        {"entity_ref": "entity:cloth_001", "role": "target"},
    ]
    result = normalize("actions", [record], _upstream())
    participants = result.records[0]["participants"]
    assert participants == [
        {"entity_ref": "entity_tracks:hand_right", "role": "actor"},
        {"entity_ref": "entity_tracks:cloth_001", "role": "target"},
    ]


def test_hand_aliases_resolve_to_the_tracked_hands():
    record = _record("hand_role")
    record["hand_ref"] = "entity_tracks:right_hand"
    result = normalize("hand_role", [record], _upstream())
    assert result.records[0]["hand_ref"] == "entity_tracks:hand_right"

    tracks = [_record("entity_tracks", i) for i in range(len(clip()["entity_tracks"]))]
    tracks[0]["key"] = "left_hand"
    result = normalize("entity_tracks", list(tracks), m.Annotation())
    assert result.records[0]["key"] == "hand_left"


def test_bare_values_become_known_claims():
    record = _record("entity_tracks")
    visibility = record["visibility"]
    assert isinstance(visibility, list) and isinstance(visibility[0], dict)
    visibility[0]["cropped_by_frame"] = False
    visibility[0]["value"] = {"value": "visible"}
    result = normalize("entity_tracks", [record], m.Annotation())
    fixed = result.records[0]["visibility"]
    assert isinstance(fixed, list) and isinstance(fixed[0], dict)
    assert fixed[0]["cropped_by_frame"] == {"availability": "known", "value": False}
    assert fixed[0]["value"] == {"availability": "known", "value": "visible"}


def test_unresolved_references_are_kept_for_validation():
    record = _record("actions")
    record["participants"] = [
        {"entity_ref": "entity_tracks:missing", "role": "actor"},
        {"entity_ref": "cloth_001", "role": "target"},
    ]
    result = normalize("actions", [record], _upstream())
    participants = result.records[0]["participants"]
    assert isinstance(participants, list)
    # Never dropped: validation reports the hallucinated citation for repair.
    assert [p["entity_ref"] for p in participants if isinstance(p, dict)] == [
        "entity_tracks:missing",
        "entity_tracks:cloth_001",
    ]


def test_non_object_records_are_reported():
    result = normalize("actions", ["fold the cloth"], _upstream())
    assert result.records == []
    assert result.issues == ["actions:0: a record must be a JSON object"]


def test_a_single_value_becomes_a_one_item_list():
    record = _record("entity_description")
    attributes = record["attributes"]
    assert isinstance(attributes, dict)
    attributes["color"] = "blue"
    result = normalize("entity_description", [record], _upstream())
    fixed = result.records[0]["attributes"]
    assert isinstance(fixed, dict)
    assert fixed["color"] == {"availability": "known", "value": ["blue"]}


def _two_spans(
    first: dict[str, float], second: dict[str, float]
) -> dict[str, JsonValue]:
    record = _record("entity_tracks", 3)
    record["visibility"] = TypeAdapter(list[JsonValue]).validate_python(
        [
            {
                "interval": first,
                "value": {"availability": "known", "value": "visible"},
                "cropped_by_frame": {"availability": "known", "value": False},
            },
            {
                "interval": second,
                "value": {
                    "availability": "known",
                    "value": "out_of_view",
                    "reason": "Out of frame.",
                },
                "cropped_by_frame": {
                    "availability": "not_applicable",
                    "value": None,
                    "reason": "Not in view.",
                },
            },
        ]
    )
    return record


def test_small_visibility_slips_close_gaps_and_reach_the_end():
    record = _two_spans(
        {"start_s": 8.3, "end_s": 11.8}, {"start_s": 12.0, "end_s": 14.6}
    )
    result = normalize(
        "entity_tracks", [record], m.Annotation(), clip=Interval(start_s=0, end_s=15)
    )
    fixed = result.records[0]["visibility"]
    assert isinstance(fixed, list)
    # The first start is first identification and stays where the model put it.
    assert [v["interval"] for v in fixed if isinstance(v, dict)] == [
        {"start_s": 8.3, "end_s": 11.8},
        {"start_s": 11.8, "end_s": 15},
    ]
    assert len(result.notes) == 2


def test_large_visibility_gaps_are_left_for_validation():
    record = _two_spans({"start_s": 8.0, "end_s": 10.0}, {"start_s": 11.0, "end_s": 15})
    result = normalize(
        "entity_tracks", [record], m.Annotation(), clip=Interval(start_s=0, end_s=15)
    )
    assert result.notes == []


@pytest.mark.parametrize("bare", ["unknown", "not_applicable"])
def test_a_bare_availability_goes_to_repair(bare: str):
    record = _record("entity_description")
    attributes = record["attributes"]
    assert isinstance(attributes, dict)
    attributes["material"] = bare
    result = normalize("entity_description", [record], _upstream())
    assert result.issues == [
        f"entity_description:0/attributes/material: {bare!r} is an"
        f" availability, not a value; write a claim with availability"
        f' "{bare}", null value and the reason'
    ]
    fixed = result.records[0]["attributes"]
    assert isinstance(fixed, dict)
    assert fixed["material"] == bare


def test_an_availability_as_a_claim_value_goes_to_repair():
    record = _record("entity_description")
    record["class_id"] = {"value": "unknown"}
    result = normalize("entity_description", [record], _upstream())
    assert len(result.issues) == 1
    assert "'unknown' is an availability" in result.issues[0]


# --- clip edges written at a coarser precision --------------------------------

END = 119.96666666666667
EDGE_CLIP = Interval(start_s=0, end_s=END)


def _environment(start: float, end: float) -> dict[str, JsonValue]:
    record = _record("environment")
    record["interval"] = {"start_s": start, "end_s": end}
    record["evidence"] = [
        {
            "interval": {"start_s": start, "end_s": end},
            "observation": "An enclosed room.",
            "modality": "rgb",
        }
    ]
    return record


def test_times_a_rounding_step_past_the_clip_snap_to_its_edges():
    result = normalize(
        "environment", [_environment(-0.004, 119.97)], m.Annotation(), clip=EDGE_CLIP
    )
    record = result.records[0]
    assert record["interval"] == {"start_s": 0, "end_s": END}
    evidence = record["evidence"]
    assert isinstance(evidence, list) and isinstance(evidence[0], dict)
    assert evidence[0]["interval"] == {"start_s": 0, "end_s": END}
    assert len(result.notes) == 4


def test_times_well_past_the_clip_are_left_for_validation():
    result = normalize(
        "environment", [_environment(0, 120.5)], m.Annotation(), clip=EDGE_CLIP
    )
    interval = result.records[0]["interval"]
    assert isinstance(interval, dict) and interval["end_s"] == 120.5
    assert result.notes == []


@pytest.mark.parametrize("field", ["activity_tags", "environment"])
def test_coverage_reaches_the_clip_end_from_a_rounded_end(field: str):
    record = _record(field)
    record["interval"] = {"start_s": 0, "end_s": 119.96}
    result = normalize(field, [record], m.Annotation(), clip=EDGE_CLIP)
    interval = result.records[0]["interval"]
    assert isinstance(interval, dict) and interval["end_s"] == END


def test_other_fields_keep_an_early_end():
    # Only a field that must cover the clip is moved up to its end.
    record = _record("entity_condition")
    record["interval"] = {"start_s": 0, "end_s": 119.96}
    result = normalize("entity_condition", [record], m.Annotation(), clip=EDGE_CLIP)
    interval = result.records[0]["interval"]
    assert isinstance(interval, dict) and interval["end_s"] == 119.96


def test_a_touching_relation_is_written_from_the_hand():
    # Touching holds both ways; a hand contact needs the hand as subject.
    record = _record("spatial_relations")
    record |= {
        "subject_ref": "entity_tracks:cloth_001",
        "object_ref": "entity_tracks:hand_right",
        "subject_contact_region": {"availability": "known", "value": "edge"},
        "object_contact_region": {"availability": "known", "value": "fingers_only"},
    }
    result = normalize("spatial_relations", [record], _upstream())
    assert result.records == [_record("spatial_relations")]
    assert result.notes == [
        "spatial_relations:right_hand_touches_cloth: made the hand the subject of"
        " the touching relation"
    ]


# --- reasons the spec fixes, filled only as a last resort ----------------------


# --- hand roles written a rounding step outside their action -------------------


def _role_at(start: float, end: float) -> dict[str, JsonValue]:
    record = _record("hand_role")
    record["interval"] = {"start_s": start, "end_s": end}
    return record


def test_a_role_mostly_inside_its_action_is_clamped_to_it():
    # The role runs on past fold_cloth_001 (0-8 s), as roles that include the
    # reach before an action did on a real clip.
    result = normalize("hand_role", [_role_at(6, 9)], _upstream())
    assert result.records[0]["interval"] == {"start_s": 6, "end_s": 8.0}
    assert result.notes == [
        "hand_role:fold_right_hand_001: moved end_s 9 to the edge of"
        " actions:fold_cloth_001 (8)"
    ]


def test_a_role_mostly_outside_its_action_is_left_for_validation():
    result = normalize("hand_role", [_role_at(7.5, 10)], _upstream())
    assert result.records[0]["interval"] == {"start_s": 7.5, "end_s": 10}
    assert result.notes == []


# --- task tree shapes the strict schema invites --------------------------------


def test_an_empty_reference_list_is_read_as_none():
    task = _record("task_nodes", 0)
    task["action_refs"] = []
    result = normalize("task_nodes", [task], _upstream())
    assert "action_refs" not in result.records[0]
    assert len(result.notes) == 1


def test_an_empty_subtask_action_list_stays_for_validation():
    subtask = _record("task_nodes", 1)
    subtask["action_refs"] = []
    result = normalize("task_nodes", [subtask], _upstream())
    assert "action_refs" not in result.records[0]
    with pytest.raises(ValueError, match="a subtask lists the actions"):
        m.TaskNode.model_validate(result.records[0])


@pytest.mark.parametrize("basis", ["inferred", "supplied"])
def test_an_objective_whose_availability_is_its_basis_is_known(basis: str):
    task = _record("task_nodes")
    task["objective"] = {"availability": basis, "value": "The cloth is stored."}
    result = normalize("task_nodes", [task], _upstream())
    assert result.records[0]["objective"] == {
        "availability": "known",
        "value": "The cloth is stored.",
    }
    assert len(result.notes) == 1


def test_a_basis_without_a_value_stays_for_validation():
    task = _record("task_nodes")
    task["objective"] = {"availability": "inferred", "value": None}
    result = normalize("task_nodes", [task], _upstream())
    assert result.records[0]["objective"] == {"availability": "inferred", "value": None}
    assert result.notes == []


# --- rationales for actions in no subtask ----------------------------------------


def test_a_rationale_for_an_action_in_no_subtask_is_dropped():
    upstream = _upstream()
    camera = upstream.actions[0].model_copy(update={"key": "adjust_camera_001"})
    upstream = upstream.model_copy(update={"actions": [*upstream.actions, camera]})
    extra = _record("action_rationale")
    extra["action_ref"] = "actions:adjust_camera_001"
    unknown = _record("action_rationale")
    unknown["action_ref"] = "actions:missing_001"
    kept = _record("action_rationale")
    result = normalize("action_rationale", [kept, extra, unknown], upstream)
    assert [r["action_ref"] for r in result.records] == [
        "actions:fold_cloth_001",
        "actions:missing_001",
    ]
    assert result.notes == [
        "action_rationale:actions:adjust_camera_001: dropped the rationale for"
        " actions:adjust_camera_001, which is in no subtask"
    ]


# --- last resort: a second contact on one relation -------------------------------


def test_attributes_written_for_an_agent_are_removed():
    # Qwen sent not_applicable attributes with no reason for the wearer and
    # hands; repair kept them, and the agent rule rejected them every time.
    records = _raw("entity_description")
    agents = 0
    for record in records:
        assert isinstance(record, dict)
        if record["entity_ref"] in m.FIXED_REFS:
            agents += 1
            record["attributes"] = {
                "color": {"availability": "not_applicable", "value": None}
            }
    assert agents == len(m.FIXED_REFS)
    upstream = _upstream()
    result = normalize("entity_description", list(records), upstream)
    described = {r["entity_ref"]: r["attributes"] for r in result.records}
    assert all(described[ref] == {} for ref in m.FIXED_REFS)
    # Other entities keep theirs.
    assert described["entity_tracks:cloth_001"] != {}
    assert len(result.notes) == agents
    assert all("removed attributes written for the agent" in n for n in result.notes)
    keyed = assign_identity(
        "entity_description", [dict(r) for r in result.records], upstream
    )
    _, issues = parse_field("entity_description", keyed)
    assert issues == []

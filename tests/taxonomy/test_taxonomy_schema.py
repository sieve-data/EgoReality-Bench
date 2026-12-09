from field_order import call_layers

"""Contract tests for the seventeen-field taxonomy."""

import copy
import json
from collections.abc import Callable

import pytest

import taxonomy_spec

from egoreality.taxonomy import models as m
from egoreality.taxonomy.records import Interval
from egoreality.taxonomy.fields import (
    ANNOTATION_FIELDS,
    CALL_FOR_FIELD,
    CALLS,
    FIELD_NAMES,
    FIELDS,
    call_inputs,
)
from egoreality.taxonomy.identity import RawRecord, assign_identity
from egoreality.taxonomy.validation import (
    parse_field,
    review_notes,
    validate_annotation,
    validate_field,
)

SPEC = {name: spec.examples for name, spec in taxonomy_spec.load().items()}
CLIP = Interval(start_s=0, end_s=15)
Raw = dict[str, list[RawRecord]]


def _obj(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError("expected a JSON object")
    return {str(k): v for k, v in value.items()}


def _arr(value: object) -> list[object]:
    if not isinstance(value, list):
        raise TypeError("expected a JSON array")
    return value


def _iv(start: float, end: float) -> dict[str, float]:
    return {"start_s": start, "end_s": end}


def _ev(start: float, end: float, text: str) -> list[dict[str, object]]:
    return [{"interval": _iv(start, end), "observation": text, "modality": "rgb"}]


def _known(value: object) -> dict[str, object]:
    return {"availability": "known", "value": value}


def _na(reason: str) -> dict[str, object]:
    return {"availability": "not_applicable", "value": None, "reason": reason}


def _track(key: str, name: str, start: float, end: float) -> RawRecord:
    """A track that exists for the whole clip, first identified at start and in
    view until end; nothing is recorded before first identification."""
    hidden = {
        "value": {
            "availability": "known",
            "value": "out_of_view",
            "reason": "Out of frame.",
        },
        "cropped_by_frame": _na("Not in view."),
    }
    visibility: list[dict[str, object]] = []
    visibility.append(
        {
            "interval": _iv(start, end),
            "value": _known("visible"),
            "cropped_by_frame": _known(False),
        }
    )
    if end < CLIP.end_s:
        visibility.append({"interval": _iv(end, CLIP.end_s), **hidden})
    return {
        "key": key,
        "name": name,
        "track_status": "individual",
        "created_at_s": None,
        "destroyed_at_s": None,
        "visibility": visibility,
        "evidence": _ev(start, end, f"{name} is in view."),
    }


def _reset(initial: str) -> RawRecord:
    return {
        "reversibility": _known("reversible"),
        "initial_state": initial,
        "conditions": ["The cloth stays intact."],
    }


def clip() -> Raw:
    """A coherent clip: the wearer folds a cloth, then puts it on a shelf.

    Records omit what tooling derives: keys of one-to-one fields, the
    rationale's subtask and interval, and every id.
    """
    return {
        "entity_tracks": [
            _track("hand_left", "Wearer's left hand", 0, 15),
            _track("hand_right", "Wearer's right hand", 0, 15),
            _track("cloth_001", "Blue cloth", 0, 15),
            _track("shelf_001", "Shelf", 8, 15),
            _track("main_agent", "Wearer", 0, 15),
        ],
        "entity_kind": [
            {
                "entity_ref": f"entity_tracks:{key}",
                "kind": _known(kind),
                "evidence": _ev(0, 15, "Visible throughout."),
            }
            for key, kind in (
                ("hand_left", "agent"),
                ("hand_right", "agent"),
                ("cloth_001", "physical_object"),
                ("shelf_001", "physical_object"),
                ("main_agent", "agent"),
            )
        ],
        "environment": [
            {
                "key": "room_001",
                "interval": _iv(0, 15),
                "indoor_outdoor": _known("indoor"),
                "setting": {
                    "availability": "unknown",
                    "value": None,
                    "reason": "Home or workplace is not established.",
                },
                "room_area": _known("workshop"),
                "evidence": _ev(0, 15, "A table and shelf in an enclosed room."),
            }
        ],
        "domain": [
            {
                "key": "organization_001",
                "domains": _known(["home_organization"]),
                "evidence": _ev(0, 15, "The person folds and stores a cloth."),
            }
        ],
        "activity_tags": [
            {
                "key": "activity_001",
                "interval": _iv(0, 15),
                "tags": _known(["object_interaction"]),
                "evidence": _ev(0, 15, "The person folds and places the cloth."),
            }
        ],
        "entity_description": [
            {
                "entity_ref": "entity_tracks:cloth_001",
                "class_id": _known("fabric"),
                "attributes": {
                    "color": _known(["blue"]),
                    "material": _known(["fabric"]),
                    "size": _known("one_hand"),
                },
                "evidence": _ev(0, 15, "A blue cloth."),
            },
            {
                "entity_ref": "entity_tracks:hand_right",
                "class_id": _known("hand"),
                "evidence": _ev(0, 15, "The wearer's right hand."),
            },
            {
                "entity_ref": "entity_tracks:hand_left",
                "class_id": _known("hand"),
                "evidence": _ev(0, 15, "The wearer's left hand."),
            },
            {
                "entity_ref": "entity_tracks:main_agent",
                "class_id": _known("person"),
                "evidence": _ev(0, 15, "The wearer's arms are in view."),
            },
        ],
        "entity_condition": [
            {
                "key": "cloth_shape_001",
                "entity_ref": "entity_tracks:cloth_001",
                "property": "shape",
                "interval": _iv(7, 15),
                "state": _known("folded"),
                "inspected_region": "whole",
                "evidence": _ev(7, 15, "Overlapping layers stay doubled over."),
            }
        ],
        "spatial_relations": [
            {
                "key": "right_hand_touches_cloth",
                "relation_type": "topological_functional",
                "subject_ref": "entity_tracks:hand_right",
                "object_ref": "entity_tracks:cloth_001",
                "interval": _iv(0, 12),
                "relation": _known("touching"),
                "subject_contact_region": _known("fingers_only"),
                "object_contact_region": _known("edge"),
                "evidence": _ev(0, 12, "The right fingers hold the cloth edge."),
            },
            {
                "key": "cloth_on_shelf",
                "relation_type": "topological_functional",
                "subject_ref": "entity_tracks:cloth_001",
                "object_ref": "entity_tracks:shelf_001",
                "interval": _iv(12, 15),
                "relation": _known("on"),
                "subject_contact_region": _known("bottom"),
                "object_contact_region": _known("top"),
                "evidence": _ev(12, 15, "The cloth rests on the shelf."),
            },
        ],
        "object_motion": [
            {
                "key": "cloth_lift_001",
                "entity_ref": "entity_tracks:cloth_001",
                "interval": _iv(8, 10),
                "type": _known("translate"),
                "direction": _known("up"),
                "evidence": _ev(8, 10, "The cloth rises off the table."),
            }
        ],
        "hand_contact": [
            {
                "key": "right_hand_cloth_pinch",
                "spatial_relation_ref": "spatial_relations:right_hand_touches_cloth",
                "contact_type": _known("grasping"),
                "grasp_type": _known("pinch"),
                "evidence": _ev(8, 12, "Thumb and index pads close on the cloth."),
            }
        ],
        "actions": [
            {
                "key": "fold_cloth_001",
                "interval": _iv(0, 8),
                "description": _known("The person folds the cloth on the table."),
                "participants": [
                    {"entity_ref": "entity_tracks:hand_right", "role": "actor"},
                    {"entity_ref": "entity_tracks:cloth_001", "role": "target"},
                ],
                "reset_assessment": _reset("The cloth lies flat."),
                "evidence": _ev(0, 8, "One half is brought over the other."),
            },
            {
                "key": "place_cloth_001",
                "interval": _iv(8, 14),
                "description": _known("The person puts the cloth on the shelf."),
                "participants": [
                    {"entity_ref": "entity_tracks:hand_right", "role": "actor"},
                    {"entity_ref": "entity_tracks:cloth_001", "role": "target"},
                ],
                "reset_assessment": _reset("The cloth is on the table."),
                "evidence": _ev(8, 14, "The cloth moves to the shelf."),
            },
        ],
        "lineage": [],
        "hand_role": [
            {
                "key": "fold_right_hand_001",
                "action_ref": "actions:fold_cloth_001",
                "hand_ref": "entity_tracks:hand_right",
                "interval": _iv(0, 8),
                "role": _known("manipulator"),
                "coordination": _known("unimanual"),
                "evidence": _ev(0, 8, "Only the right hand folds the cloth."),
            }
        ],
        "task_nodes": [
            {
                "key": "store_cloth_001",
                "level": "task",
                "description": _known("Fold the cloth and store it on the shelf."),
                "objective": _known("The folded cloth rests on the shelf."),
                "criteria": [
                    {
                        "key": "folded_on_shelf",
                        "description": "The cloth is folded and on the shelf.",
                        "source": "Annotation rubric.",
                    }
                ],
                "evidence": _ev(0, 14, "The cloth is folded, then shelved."),
            },
            {
                "key": "fold_001",
                "level": "subtask",
                "description": _known("Fold the cloth."),
                "action_refs": ["actions:fold_cloth_001"],
                "objective": _known("The cloth holds a fold."),
                "criteria": [
                    {
                        "key": "overlapping_layers",
                        "description": "The cloth has overlapping layers.",
                        "source": "Annotation rubric.",
                    }
                ],
                "evidence": _ev(0, 8, "The cloth is folded."),
            },
            {
                "key": "place_001",
                "level": "subtask",
                "description": _known("Put the cloth on the shelf."),
                "action_refs": ["actions:place_cloth_001"],
                "objective": _known("The cloth rests on the shelf unsupported."),
                "criteria": [
                    {
                        "key": "supported_after_release",
                        "description": "The shelf supports the released cloth.",
                        "source": "Annotation rubric.",
                    }
                ],
                "evidence": _ev(8, 14, "The cloth is placed on the shelf."),
            },
        ],
        "outcome": [
            {
                "target_ref": f"task_nodes:{node}",
                "criteria_result": [
                    {
                        "criterion_key": criterion,
                        "result": "met",
                        "reason": "Observed at the end of the clip.",
                        "evidence": _ev(14, 15, "The folded cloth sits on the shelf."),
                    }
                ],
                "outcome": _known("achieved"),
            }
            for node, criterion in (
                ("store_cloth_001", "folded_on_shelf"),
                ("fold_001", "overlapping_layers"),
                ("place_001", "supported_after_release"),
            )
        ],
        "action_rationale": [
            {
                "action_ref": "actions:fold_cloth_001",
                "criterion_keys": ["overlapping_layers"],
                "rationale": _known("Folding gives the cloth its stored shape."),
            },
            {
                "action_ref": "actions:place_cloth_001",
                "criterion_keys": ["supported_after_release"],
                "rationale": _known("Placing the cloth puts it where it is stored."),
            },
        ],
        "caption": [
            {
                "text": "The wearer folds a blue cloth on a table with the right "
                "hand, lifts it, and leaves it folded on a shelf."
            }
        ],
    }


def assemble(raw: Raw) -> tuple[m.Annotation, list[str]]:
    """Accept fields in call order, as the pipeline will."""
    annotation = m.Annotation()
    issues: list[str] = []
    for layer in call_layers():
        for call in (c for c in CALLS if c.name in layer):
            for field in call.outputs:
                records = raw[field]
                if field != "caption":
                    records = assign_identity(field, records, annotation)
                parsed, parse_issues = parse_field(field, records)
                issues += parse_issues
                issues += validate_field(field, parsed, annotation, clip=CLIP)
                annotation = annotation.model_copy(update={field: parsed})
    return annotation, issues


def mutated(change: Callable[[Raw], None]) -> list[str]:
    raw = copy.deepcopy(clip())
    change(raw)
    return assemble(raw)[1]


# --- the spec itself ---------------------------------------------------------


def test_registry_covers_the_spec():
    assert set(SPEC) == set(FIELD_NAMES)
    assert len(FIELD_NAMES) == 17 and len(CALLS) == 14
    assert set(CALL_FOR_FIELD) == set(FIELD_NAMES)


def test_calls_run_after_everything_they_read():
    produced: set[str] = set()
    for layer in call_layers():
        calls = [c for c in CALLS if c.name in layer]
        for call in calls:
            assert set(call_inputs(call)) <= produced, call.name
        for call in calls:
            produced.update(call.outputs)
    assert produced == set(FIELD_NAMES)


def test_execution_decisions_from_the_spec():
    by_name = {c.name: c for c in CALLS}
    # Relations and motion are separate calls that need only entity tracks.
    for name in ("spatial_relations", "object_motion"):
        assert call_inputs(by_name[name]) == ("entity_tracks",)
    # Hand contact never feeds actions; actions never wait for hand contact.
    assert "hand_contact" not in call_inputs(by_name["actions"])
    # Outcomes assess criteria that task organization already fixed.
    assert "task_nodes" in call_inputs(by_name["outcome_assessment"])
    # The caption sees all sixteen other fields.
    assert call_inputs(by_name["caption"]) == ANNOTATION_FIELDS
    # Every field's structural references come from earlier calls.
    for spec in FIELDS.values():
        call = by_name[CALL_FOR_FIELD[spec.name]]
        assert set(spec.requires) <= set(call_inputs(call)) | set(call.outputs)


# --- a coherent clip ---------------------------------------------------------


def test_coherent_clip_has_no_issues():
    annotation, issues = assemble(clip())
    assert issues == []
    assert validate_annotation(annotation, clip=CLIP) == []


def test_tooling_derives_one_to_one_identity():
    annotation, _ = assemble(clip())
    assert [r.key for r in annotation.entity_kind][:2] == ["hand_left", "hand_right"]
    assert annotation.entity_kind[0].id == "entity_kind:hand_left"
    assert {r.key for r in annotation.outcome} == {
        "store_cloth_001_outcome",
        "fold_001_outcome",
        "place_001_outcome",
    }
    rationale = annotation.action_rationale[1]
    assert rationale.key == "place_cloth_001"


def test_round_trips_as_bare_lists():
    annotation, _ = assemble(clip())
    dumped = json.loads(annotation.model_dump_json())
    assert set(dumped) == set(FIELD_NAMES)
    assert all(isinstance(records, list) for records in dumped.values())
    assert m.Annotation.model_validate(dumped) == annotation


# --- one rule at a time ------------------------------------------------------


def _drop_left_hand(raw: Raw) -> None:
    raw["entity_tracks"] = raw["entity_tracks"][1:]
    raw["entity_kind"] = raw["entity_kind"][1:]


def _hand_is_object(raw: Raw) -> None:
    raw["entity_kind"][0]["kind"] = _known("physical_object")


def _hand_gets_class(raw: Raw) -> None:
    raw["entity_description"][1]["class_id"] = _known("fabric")


def _hand_gets_attributes(raw: Raw) -> None:
    raw["entity_description"][1]["attributes"] = {"color": _known(["beige"])}


def _object_misses_size(raw: Raw) -> None:
    attributes = raw["entity_description"][0]["attributes"]
    assert isinstance(attributes, dict)
    del attributes["size"]


def _no_wearer(raw: Raw) -> None:
    raw["entity_tracks"] = raw["entity_tracks"][:4]


def _wearer_without_description(raw: Raw) -> None:
    raw["entity_description"] = raw["entity_description"][:3]


def _wearer_is_not_a_person(raw: Raw) -> None:
    raw["entity_description"][3]["class_id"] = _known("body_part")


def _contact_parent_not_touching(raw: Raw) -> None:
    raw["hand_contact"][0]["spatial_relation_ref"] = "spatial_relations:cloth_on_shelf"


def _second_contact_on_parent(raw: Raw) -> None:
    second = copy.deepcopy(raw["hand_contact"][0])
    second |= {"key": "right_hand_cloth_press", "contact_type": _known("pressing")}
    second["grasp_type"] = _na("The contact is not a grasp.")
    raw["hand_contact"].append(second)


def _role_for_non_hand(raw: Raw) -> None:
    raw["hand_role"][0]["hand_ref"] = "entity_tracks:cloth_001"


def _dangling_participant(raw: Raw) -> None:
    participant = _obj(_arr(raw["actions"][0]["participants"])[1])
    participant["entity_ref"] = "entity_tracks:towel_009"
    _arr(raw["actions"][0]["participants"])[1] = participant


def _wrong_field_reference(raw: Raw) -> None:
    raw["hand_role"][0]["action_ref"] = "object_motion:cloth_lift_001"


def _second_task(raw: Raw) -> None:
    raw["task_nodes"][1]["level"] = "task"
    del raw["task_nodes"][1]["action_refs"]


def _action_in_two_subtasks(raw: Raw) -> None:
    raw["task_nodes"][2]["action_refs"] = ["actions:fold_cloth_001"]


def _add_unrelated_action(raw: Raw) -> None:
    """An action that serves no subtask's objective, so it is in none."""
    action = copy.deepcopy(raw["actions"][0])
    action |= {
        "key": "adjust_camera_001",
        "interval": _iv(14, 15),
        "description": _known("The person straightens the head camera."),
        "participants": [{"entity_ref": "entity_tracks:hand_right", "role": "actor"}],
        "evidence": _ev(14, 15, "The right hand touches the camera mount."),
    }
    raw["actions"].append(action)


def _rationale_for_an_action_in_no_subtask(raw: Raw) -> None:
    _add_unrelated_action(raw)
    rationale = copy.deepcopy(raw["action_rationale"][0])
    rationale |= {
        "action_ref": "actions:adjust_camera_001",
        "criterion_keys": ["folded_on_shelf"],
    }
    raw["action_rationale"].append(rationale)


def _rationale_without_criteria(raw: Raw) -> None:
    raw["action_rationale"][1]["criterion_keys"] = []


def _unknown_objective(raw: Raw) -> None:
    """The placing subtask's objective is unsupported, so it has no criteria."""
    node = raw["task_nodes"][2]
    node["objective"] = {
        "availability": "unknown",
        "value": None,
        "reason": "Nothing shows what the placement is for.",
    }
    node["criteria"] = []
    raw["outcome"][2] |= {
        "criteria_result": [],
        "outcome": {
            "availability": "unknown",
            "value": None,
            "reason": "The objective is unknown.",
        },
    }
    raw["action_rationale"][1]["criterion_keys"] = []


def _judged_without_objective(value: str) -> Callable[[Raw], None]:
    def change(raw: Raw) -> None:
        _unknown_objective(raw)
        raw["outcome"][2]["outcome"] = _known(value) | {"reason": "The wearer stops."}

    return change


def _left_hand_steadies(coordination: str) -> Callable[[Raw], None]:
    def change(raw: Raw) -> None:
        raw["hand_role"].append(
            {
                "key": "fold_left_hand_001",
                "action_ref": "actions:fold_cloth_001",
                "hand_ref": "entity_tracks:hand_left",
                "interval": _iv(2, 6),
                "role": _known("holder"),
                "coordination": _known(coordination),
                "evidence": _ev(2, 6, "The left hand holds the cloth flat."),
            }
        )

    return change


def _shelf_described(**attributes: RawRecord) -> Callable[[Raw], None]:
    """The shelf is a shelf_rack, so a place, while entity_kind says object."""

    def change(raw: Raw) -> None:
        raw["entity_description"].append(
            {
                "entity_ref": "entity_tracks:shelf_001",
                "class_id": _known("shelf_rack"),
                "attributes": attributes,
                "evidence": _ev(8, 15, "A wall shelf."),
            }
        )

    return change


def _cloth_is_food_with_material(raw: Raw) -> None:
    raw["entity_description"][0]["class_id"] = _known("food")


def _environment_leaves_a_gap(raw: Raw) -> None:
    raw["environment"][0]["interval"] = _iv(0, 12)


def _environment_overlaps(raw: Raw) -> None:
    second = copy.deepcopy(raw["environment"][0])
    second |= {"key": "room_002", "interval": _iv(10, 15)}
    raw["environment"].append(second)


def _two_domains(raw: Raw) -> None:
    second = copy.deepcopy(raw["domain"][0])
    second["key"] = "organization_002"
    raw["domain"].append(second)


def _missing_criterion_result(raw: Raw) -> None:
    _arr(raw["task_nodes"][1]["criteria"]).append(
        {"key": "creased", "description": "A crease is visible.", "source": "Rubric."}
    )


def _missing_rationale(raw: Raw) -> None:
    raw["action_rationale"] = raw["action_rationale"][:1]


def _rationale_criterion_from_other_node(raw: Raw) -> None:
    raw["action_rationale"][0]["criterion_keys"] = ["supported_after_release"]


def _hand_is_a_collection(raw: Raw) -> None:
    raw["entity_tracks"][0]["track_status"] = "collection"
    raw["entity_tracks"][0]["inclusion_reason"] = "Both hands."


def _hand_without_kind(raw: Raw) -> None:
    raw["entity_kind"] = [
        r for r in raw["entity_kind"] if r["entity_ref"] != "entity_tracks:hand_left"
    ]


def _hand_without_description(raw: Raw) -> None:
    raw["entity_description"] = [
        r
        for r in raw["entity_description"]
        if r["entity_ref"] != "entity_tracks:hand_left"
    ]


def _cloth_classed_as_hand(raw: Raw) -> None:
    raw["entity_description"][0]["class_id"] = _known("hand")


def _all_met_but_ongoing(raw: Raw) -> None:
    raw["outcome"][1]["outcome"] = _known("ongoing") | {"reason": "Still folding."}


def _activity_tags_leave_a_gap(raw: Raw) -> None:
    raw["activity_tags"][0]["interval"] = _iv(0, 12)


def _two_captions(raw: Raw) -> None:
    raw["caption"].append({"text": "Another caption."})


def _cloth_also_unfolded(raw: Raw) -> None:
    second = copy.deepcopy(raw["entity_condition"][0])
    second |= {"key": "cloth_shape_002", "state": _known("unfolded")}
    raw["entity_condition"].append(second)


def _right_hand_also_steadies(raw: Raw) -> None:
    second = copy.deepcopy(raw["hand_role"][0])
    second |= {
        "key": "fold_right_hand_002",
        "interval": _iv(2, 6),
        "role": _known("holder"),
    }
    raw["hand_role"].append(second)


def _supplied_task_evidence(raw: Raw) -> None:
    _arr(raw["actions"][0]["evidence"]).append(
        {"interval": _iv(0, 8), "observation": "Fold it.", "modality": "supplied_task"}
    )


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (_drop_left_hand, "entity_tracks:hand_left: the wearer's hand must be tracked"),
        (_hand_is_object, "entity_kind:hand_left/kind: the wearer and the wearer's"),
        (_hand_gets_class, "entity_description:hand_right/class_id: a hand's class"),
        (_hand_gets_attributes, "hand_right/attributes: an agent takes no attributes"),
        (_object_misses_size, "cloth_001/attributes: a physical_object assesses size"),
        (_no_wearer, "entity_tracks:main_agent: the wearer must be tracked"),
        (
            _wearer_without_description,
            "entity_description:main_agent: the wearer needs a record",
        ),
        (_wearer_is_not_a_person, "main_agent/class_id: the wearer's class is person"),
        (_contact_parent_not_touching, "parent must be a touching relation"),
        (
            _second_contact_on_parent,
            "right_hand_cloth_press/spatial_relation_ref: the parent relation already"
            " has hand_contact:right_hand_cloth_pinch",
        ),
        (_role_for_non_hand, "hand_role:fold_right_hand_001/hand_ref: must reference"),
        (_dangling_participant, "participants/1/entity_ref: unknown entity_tracks"),
        (_wrong_field_reference, "action_ref: must reference a actions record"),
        (_second_task, "task_nodes:: the clip has exactly one task"),
        (
            _action_in_two_subtasks,
            "fold_cloth_001: an action belongs to at most one subtask",
        ),
        (
            _action_in_two_subtasks,
            "place_cloth_001: an action in no subtask has no rationale",
        ),
        (
            _rationale_for_an_action_in_no_subtask,
            "adjust_camera_001: an action in no subtask has no rationale",
        ),
        (_missing_criterion_result, "must assess every criterion of its node once"),
        (
            _missing_rationale,
            "place_cloth_001: each action in a subtask has one rationale",
        ),
        (
            _rationale_without_criteria,
            "criterion_keys: must list at least one criterion the action contributes",
        ),
        (
            _unknown_objective,
            "the subtask's objective is unknown, so the rationale is unknown",
        ),
        *(
            (
                _judged_without_objective(value),
                "outcome: the node's objective is not known, so the outcome is unknown",
            )
            for value in ("failed", "interrupted")
        ),
        (
            _left_hand_steadies("bimanual"),
            "fold_left_hand_001/coordination: must agree with fold_right_hand_001",
        ),
        (
            _left_hand_steadies("unimanual"),
            "coordination: both hands take part here, so it is not unimanual",
        ),
        (_environment_leaves_a_gap, "environment:: the intervals must cover"),
        (_environment_overlaps, "room_002/interval: overlaps the previous interval"),
        (_two_domains, "domain:: the clip has exactly one domain record"),
        (
            _rationale_criterion_from_other_node,
            "must be criteria of the subtask that lists the action",
        ),
        (_all_met_but_ongoing, "every criterion is met, so the outcome is achieved"),
        (_two_captions, "caption:: the caption is exactly one record"),
        (_hand_is_a_collection, "hand_left/track_status: the wearer's hand is its own"),
        (_hand_without_kind, "entity_kind:hand_left: the wearer's hand needs a"),
        (
            _hand_without_description,
            "entity_description:hand_left: the wearer's hand needs a record",
        ),
        (_cloth_classed_as_hand, "only the wearer's hands have class hand"),
        (_shelf_described(), "class shelf_rack makes the kind place"),
        (_shelf_described(size=_known("larger")), "a place omits size"),
        (
            _cloth_is_food_with_material,
            "a food entity's material is not_applicable",
        ),
        (_activity_tags_leave_a_gap, "must cover the timeline to the clip end"),
        (_cloth_also_unfolded, "cloth_shape_002/state: overlaps cloth_shape_001"),
        (
            _right_hand_also_steadies,
            "fold_right_hand_002/interval: overlaps fold_right_hand_001, the same hand",
        ),
        (_supplied_task_evidence, "fold_cloth_001: no task metadata is supplied"),
    ],
)
def test_cross_record_rules(change: Callable[[Raw], None], expected: str):
    issues = mutated(change)
    assert any(expected in issue for issue in issues), issues


def test_a_rationale_for_no_action_reports_the_reference():
    def dangling(raw: Raw) -> None:
        raw["action_rationale"][0]["action_ref"] = "actions:made_up"

    issues = mutated(dangling)
    assert "action_rationale:made_up/action_ref: unknown actions reference" in issues
    assert not any("Field required" in issue for issue in issues), issues


def test_an_action_may_serve_no_subtask():
    # It belongs to no subtask and so has no rationale.
    assert mutated(_add_unrelated_action) == []


def test_an_unknown_objective_has_an_unknown_rationale():
    def unknown_rationale(raw: Raw) -> None:
        _unknown_objective(raw)
        raw["action_rationale"][1]["rationale"] = {
            "availability": "unknown",
            "value": None,
            "reason": "The subtask's objective is unknown.",
        }

    assert mutated(unknown_rationale) == []


def test_both_hands_agree_on_coordination():
    def asymmetric(raw: Raw) -> None:
        raw["hand_role"][0]["coordination"] = _known("bimanual")
        _left_hand_steadies("bimanual")(raw)

    assert mutated(asymmetric) == []


def test_achieved_requires_every_criterion_met():
    raw = clip()
    results = _arr(raw["outcome"][1]["criteria_result"])
    results[0] = {**_obj(results[0]), "result": "unmet"}
    assert any("achieved requires every criterion" in i for i in assemble(raw)[1])


def test_intervals_stay_inside_the_clip():
    raw = clip()
    raw["environment"][0]["interval"] = _iv(0, 16)
    annotation, _ = assemble(raw)
    issues = validate_annotation(annotation, clip=CLIP)
    assert issues == [
        "environment:room_001: interval outside the clip (0.000 to 15.000 s)"
    ]


def test_each_call_rejects_times_past_the_clip():
    # Qwen once placed seven actions at 124-160 s in a 120 s clip; the check
    # runs per call so repair can fix it.
    raw = clip()
    action = raw["actions"][1]
    assert isinstance(action, dict)
    action["interval"] = _iv(8, 20)
    upstream, _ = assemble(clip())
    records, parse_issues = parse_field("actions", raw["actions"])
    assert parse_issues == []
    issues = validate_field("actions", records, upstream, clip=CLIP)
    assert issues == [
        "actions:place_cloth_001: interval outside the clip (0.000 to 15.000 s)"
    ]


def test_intervals_start_inside_a_later_window():
    annotation, _ = assemble(clip())
    issues = validate_annotation(annotation, clip=Interval(start_s=5, end_s=15))
    assert (
        "entity_tracks:hand_left: interval outside the clip (5.000 to 15.000 s)"
        in issues
    )


# --- record-local rules -------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "change", "expected"),
    [
        (
            "entity_condition",
            lambda r: r.update(state=_known("open")),
            "not a value of the selected property",
        ),
        (
            "spatial_relations",
            lambda r: r.update(relation=_known("left_of")),
            "not a value of the relation type",
        ),
        (
            "spatial_relations",
            lambda r: r.update(relation=_known("next_to")),
            "because a next_to relation does not describe contact",
        ),
        (
            "spatial_relations",
            lambda r: r.update(
                relation_type="alignment", relation=_known("aligned_with")
            ),
            "name both participant features",
        ),
        (
            "spatial_relations",
            lambda r: r.update(subject_contact_region=_known("edge")),
            "subject_contact_region of a hand is fingers_only or palm_involved",
        ),
        (
            "spatial_relations",
            lambda r: r.update(object_contact_region=_known("fingers_only")),
            "object_contact_region of an entity other than a hand",
        ),
        (
            "hand_contact",
            lambda r: r.update(contact_type=_known(["grasping"])),
            "Input should be 'grasping'",
        ),
        (
            "hand_contact",
            lambda r: r.update(
                contact_type={"availability": "unknown", "value": None, "reason": "?"}
            ),
            "a known grasp type needs contact_type grasping",
        ),
        (
            "object_motion",
            lambda r: r.update(type=_known("stationary")),
            "a stationary record has no direction",
        ),
        (
            "object_motion",
            lambda r: r.update(
                type=_known("stationary"),
                direction={"availability": "unknown", "value": None, "reason": "?"},
            ),
            "a stationary record has no direction",
        ),
        (
            "object_motion",
            lambda r: r.update(direction=_known("clockwise")),
            "translation direction is left, right, up or down",
        ),
        (
            "object_motion",
            lambda r: r.update(type=_known("rotate"), direction=_known("left")),
            "clockwise or counterclockwise",
        ),
        (
            "object_motion",
            lambda r: r.update(components=[]),
            "Extra inputs are not permitted",
        ),
        (
            "hand_contact",
            lambda r: r.update(contact_type=_known("resting_contact")),
            "grasp_type must be not_applicable, with a reason",
        ),
        (
            "entity_tracks",
            lambda r: r.update(track_status="collection"),
            "collection track explains its grouping",
        ),
        (
            "task_nodes",
            lambda r: r.update(action_refs=["actions:fold_cloth_001"]),
            "a task lists no actions; its subtasks do",
        ),
        (
            "task_nodes",
            lambda r: r.update(
                objective={
                    "availability": "unknown",
                    "value": None,
                    "reason": "Unsupported.",
                }
            ),
            "an objective that is not known has no criteria",
        ),
        (
            "task_nodes",
            lambda r: r.update(subtask_refs=["task_nodes:fold_001"]),
            "Extra inputs are not permitted",
        ),
        (
            "activity_tags",
            lambda r: r.update(
                tags={
                    "availability": "not_annotated",
                    "value": None,
                    "reason": "Skipped.",
                }
            ),
            "use unknown with a reason, not not_annotated",
        ),
    ],
)
def test_record_rules(field: str, change: Callable[[RawRecord], None], expected: str):
    record = copy.deepcopy(clip()[field][0])
    change(record)
    _, issues = parse_field(field, [record])
    assert any(expected in issue for issue in issues), issues


def test_active_time_comes_from_the_actions():
    raw = clip()
    # 2.3 - 1.8 is a hair under 0.5 in floating point, so that break is kept.
    for action, (start, end) in zip(raw["actions"], ((0, 1.8), (2.3, 14))):
        action["interval"] = _iv(start, end)
    annotation, _ = assemble(raw)
    task, fold, place = annotation.task_nodes
    spans = [(i.start_s, i.end_s) for i in m.active_time(task, annotation)]
    assert spans == [(0, 1.8), (2.3, 14)]
    assert [(i.start_s, i.end_s) for i in m.active_time(place, annotation)] == [
        (2.3, 14)
    ]
    raw["actions"][1]["interval"] = _iv(2.2, 14)
    annotation, _ = assemble(raw)
    assert [(i.start_s, i.end_s) for i in m.active_time(task, annotation)] == [(0, 14)]
    assert len(m.active_time(fold, annotation)) == 1


def test_keys_are_snake_case():
    record = copy.deepcopy(clip()["environment"][0])
    record["key"] = "Room-1"
    _, issues = parse_field("environment", [record])
    assert issues and issues[0].startswith("environment:Room-1/key")


# --- existence, attributes and lineage (spec of 2026-11-10) -------------------


def _piece(**changes: object) -> dict[str, object]:
    track: dict[str, object] = {
        "key": "piece_001",
        "name": "Cut piece",
        "track_status": "individual",
        "created_at_s": 4.0,
        "destroyed_at_s": 11.0,
        "visibility": [
            {
                "interval": _iv(4, 9),
                "value": _known("visible"),
                "cropped_by_frame": _known(False),
            },
            {
                "interval": _iv(9, 11),
                "value": _known("partially_occluded"),
                "cropped_by_frame": _known(False),
            },
        ],
        "evidence": _ev(4, 5, "The piece comes off the sheet."),
    }
    return track | changes


def test_a_created_and_destroyed_entity_spans_its_existence():
    m.EntityTrack.model_validate(_piece())


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"destroyed_at_s": 4.0}, "destroyed_at_s must be after created_at_s"),
        ({"created_at_s": 5.0}, "visibility must not start before created_at_s"),
        ({"destroyed_at_s": 12.0}, "visibility must end at destroyed_at_s"),
    ],
)
def test_visibility_follows_creation_and_destruction(
    changes: dict[str, object], message: str
):
    with pytest.raises(ValueError, match=message):
        m.EntityTrack.model_validate(_piece(**changes))


def test_visibility_leaves_no_gaps():
    track = _piece()
    visibility = _arr(track["visibility"])
    visibility[1] = {**_obj(visibility[1]), "interval": _iv(9.5, 11)}
    with pytest.raises(ValueError, match="no gaps"):
        m.EntityTrack.model_validate(track)


def test_class_list_matches_the_class_ids():
    assert m.literal_values(m.ClassId) == tuple(c[0] for c in m.CLASSES)
    assert len(m.CLASSES) == 40


def test_attribute_values_come_from_the_lists_only():
    # Spec of 2026-11-13: enum-only values; no typed text.
    for typed in ({"color": _known(["teal"])}, {"size": _known("palm")}):
        with pytest.raises(ValueError, match="Input should be"):
            m.EntityAttributes.model_validate(typed)
    with pytest.raises(ValueError, match="at least one value"):
        m.EntityAttributes.model_validate({"color": _known([])})
    with pytest.raises(ValueError, match="duplicate|unique|repeat"):
        m.EntityAttributes.model_validate({"markings": _known(["dots", "dots"])})
    attributes = m.EntityAttributes.model_validate(
        {
            "material": _known(["plant_fiber", "plaster"]),
            "markings": {
                "availability": "out_of_vocabulary",
                "value": None,
                "reason": "A hammered finish that no listed marking describes.",
            },
            "color": _known(["transparent", "green"]),
        }
    )
    assert attributes.present() == ("color", "material", "markings")
    # Spec of 2026-11-30: the shape attribute is retired.
    with pytest.raises(ValueError, match="Extra inputs"):
        m.EntityAttributes.model_validate({"shape": _known("round")})


@pytest.mark.parametrize(
    ("attributes", "message"),
    [
        (
            {
                "color": {
                    "availability": "out_of_vocabulary",
                    "value": None,
                    "reason": "x",
                }
            },
            "color is never out_of_vocabulary",
        ),
        (
            {
                "size": {
                    "availability": "out_of_vocabulary",
                    "value": None,
                    "reason": "x",
                }
            },
            "size is never out_of_vocabulary",
        ),
        ({"color": _known(["multicolored", "red"])}, "multicolored is recorded alone"),
        (
            {"color": _known(["red", "blue", "green", "white"])},
            "at most three surface colors",
        ),
    ],
)
def test_color_and_size_rules(attributes: RawRecord, message: str):
    with pytest.raises(ValueError, match=message):
        m.EntityAttributes.model_validate(attributes)
    # Transparency does not count toward the three colors.
    m.EntityAttributes.model_validate(
        {"color": _known(["transparent", "red", "blue", "green"])}
    )


def _motion(key: str, kind: str, start: float, end: float) -> RawRecord:
    direction = {"rotate": "clockwise", "stationary": None}.get(kind, "right")
    return {
        "key": key,
        "id": f"object_motion:{key}",
        "entity_ref": "entity_tracks:cloth_001",
        "interval": _iv(start, end),
        "type": _known(kind),
        "direction": _known(direction) if direction else _na("Held still."),
        "evidence": _ev(start, end, f"The cloth is seen to {kind}."),
    }


def _motion_issues(*records: RawRecord) -> list[str]:
    upstream, _ = assemble(clip())
    parsed, issues = parse_field("object_motion", list(records))
    assert issues == []
    return validate_field("object_motion", parsed, upstream, clip=CLIP)


def test_simultaneous_motions_are_separate_overlapping_records():
    # The spec's sample: translation over 10-18 s, rotation only over 13-15 s.
    assert (
        _motion_issues(
            _motion("translate_001", "translate", 1, 9),
            _motion("rotate_001", "rotate", 4, 6),
        )
        == []
    )


def test_one_motion_of_one_entity_is_one_record():
    issues = _motion_issues(
        _motion("translate_001", "translate", 1, 6),
        _motion("translate_002", "translate", 4, 9),
    )
    assert any("translate_002/interval: overlaps translate_001" in i for i in issues)
    # Records meeting at a boundary, or sharing under half a second, do not.
    assert (
        _motion_issues(
            _motion("translate_001", "translate", 1, 6),
            _motion("translate_002", "translate", 5.7, 9),
        )
        == []
    )


def test_a_stationary_entity_is_not_also_moving():
    issues = _motion_issues(
        _motion("hold_001", "stationary", 1, 9),
        _motion("rotate_001", "rotate", 4, 6),
    )
    assert any("rotate_001/type: overlaps hold_001" in i for i in issues)


def test_a_stationary_entity_may_deform():
    # The spec's stationary is "held steady while worked on", such as a board
    # kept steady while it is sawn, or a box whose flaps are folded.
    deform = _motion("fold_001", "deform", 4, 6)
    deform["direction"] = _na("Deforming in place has no direction.")
    assert _motion_issues(_motion("hold_001", "stationary", 1, 9), deform) == []


def test_a_merge_into_an_existing_entity_has_one_source():
    m.Lineage.model_validate(SPEC["lineage"][2])


def test_an_outcome_other_than_achieved_gives_a_reason():
    outcome = {
        "key": "node_outcome",
        "target_ref": "task_nodes:node",
        "criteria_result": [],
        "outcome": _known("interrupted"),
    }
    with pytest.raises(ValueError, match="an outcome of interrupted gives a reason"):
        m.Outcome.model_validate(outcome)
    outcome["outcome"] = _known("interrupted") | {"reason": "The wearer walks off."}
    m.Outcome.model_validate(outcome)


def test_achieved_needs_criteria():
    outcome = {
        "key": "node_outcome",
        "target_ref": "task_nodes:node",
        "criteria_result": [],
        "outcome": _known("achieved"),
    }
    with pytest.raises(ValueError, match="achieved requires every criterion"):
        m.Outcome.model_validate(outcome)


# --- lineage: several derivations per result, duplicates and timing notes ----

_DOUGH = m.Annotation(
    entity_tracks=[
        m.EntityTrack.model_validate(
            _piece(key=key, created_at_s=created, destroyed_at_s=destroyed)
            | {
                "visibility": [
                    {
                        "interval": _iv(created or 0, destroyed or 15),
                        "value": _known("visible"),
                        "cropped_by_frame": _known(False),
                    }
                ]
            }
        )
        for key, created, destroyed in (
            ("dough", None, None),
            ("dough_2", 2.0, None),
            ("piece_2b", None, 9.0),
            ("flour_1", None, 10.0),
        )
    ]
)


def _lineage(
    key: str, result: str, sources: list[str], relation: str, start: float, end: float
) -> m.Lineage:
    return m.Lineage.model_validate(
        {
            "key": key,
            "result_entity_ref": f"entity_tracks:{result}",
            "source_entity_refs": [f"entity_tracks:{s}" for s in sources],
            "relation": _known(relation),
            "evidence": _ev(start, end, "Material moves between the pieces."),
        }
    )


def test_one_result_can_have_several_derivations():
    records = [
        _lineage("dough_2_split", "dough_2", ["dough"], "split_from", 1, 3),
        _lineage("dough_2_merge", "dough_2", ["piece_2b"], "merged_from", 8, 9),
    ]
    assert validate_field("lineage", records, _DOUGH) == []
    assert review_notes("lineage", records, _DOUGH) == []


def test_two_transfers_from_a_continuing_source_are_allowed():
    records = [
        _lineage("flour_in_1", "dough_2", ["flour_1"], "merged_from", 4, 5),
        _lineage("flour_in_2", "dough_2", ["flour_1"], "merged_from", 9, 10),
    ]
    assert validate_field("lineage", records, _DOUGH) == []
    assert review_notes("lineage", records, _DOUGH) == []


def test_a_repeated_derivation_is_a_duplicate():
    records = [
        _lineage("merge_a", "dough_2", ["piece_2b"], "merged_from", 8, 9),
        _lineage("merge_b", "dough_2", ["piece_2b"], "merged_from", 8, 9),
    ]
    assert validate_field("lineage", records, _DOUGH) == [
        "lineage:merge_b: duplicates another lineage record"
    ]


def test_a_grasp_that_disagrees_with_the_hand_region_is_flagged():
    upstream, _ = assemble(clip())
    contact = copy.deepcopy(clip()["hand_contact"][0])
    contact |= {"id": "hand_contact:right_hand_cloth_pinch"}
    contact["grasp_type"] = _known("wrap")
    parsed, _ = parse_field("hand_contact", [contact])
    assert review_notes("hand_contact", parsed, upstream) == [
        "hand_contact:right_hand_cloth_pinch: review grasp wrap against the parent"
        " relation's hand region fingers_only"
    ]
    contact["grasp_type"] = _known("pinch")
    parsed, _ = parse_field("hand_contact", [contact])
    assert review_notes("hand_contact", parsed, upstream) == []


def test_a_bimanual_record_without_the_other_hand_is_flagged():
    upstream, _ = assemble(clip())
    role = copy.deepcopy(clip()["hand_role"][0]) | {
        "id": "hand_role:fold_right_hand_001"
    }
    role["coordination"] = _known("bimanual")
    parsed, _ = parse_field("hand_role", [role])
    assert review_notes("hand_role", parsed, upstream) == [
        "hand_role:fold_right_hand_001: review bimanual with only"
        " entity_tracks:hand_right recorded for this action at this time"
    ]


def test_a_split_off_individual_without_a_creation_time_is_flagged():
    records = [_lineage("dough_split", "dough", ["dough_2"], "split_from", 4, 5)]
    assert validate_field("lineage", records, _DOUGH) == []
    assert review_notes("lineage", records, _DOUGH) == [
        "lineage:dough_split: review split_from; the individual result"
        " entity_tracks:dough has no created_at_s"
    ]


def test_overlapping_evidence_is_flagged_not_rejected():
    records = [
        _lineage("merge_a", "dough_2", ["piece_2b"], "merged_from", 7, 9),
        _lineage("merge_b", "dough_2", ["piece_2b"], "merged_from", 8, 9.5),
    ]
    assert validate_field("lineage", records, _DOUGH) == []
    assert review_notes("lineage", records, _DOUGH) == [
        "lineage:merge_b: possible duplicate of lineage:merge_a; same derivation"
        " with overlapping evidence"
    ]


def test_lifetime_timing_is_flagged_not_rejected():
    records = [
        _lineage("late_merge", "dough_2", ["piece_2b"], "merged_from", 12, 13),
        _lineage("early_split", "dough_2", ["dough"], "split_from", 0.5, 1.5),
    ]
    assert validate_field("lineage", records, _DOUGH) == []
    assert review_notes("lineage", records, _DOUGH) == [
        "lineage:late_merge: review timing; evidence starts after a source stopped"
        " existing",
        "lineage:early_split: review timing; evidence ends before the result exists",
    ]


# --- entity_condition: contradictions are region-aware -----------------------

_KNIFE = m.Annotation(
    entity_tracks=[
        m.EntityTrack.model_validate(
            _piece(
                key="knife_001",
                name="Kitchen knife",
                created_at_s=None,
                destroyed_at_s=None,
                visibility=[
                    {
                        "interval": _iv(0, 15),
                        "value": _known("visible"),
                        "cropped_by_frame": _known(False),
                    }
                ],
            )
        )
    ]
)


def _condition(
    key: str, prop: str, state: str, region: str | None, start: float, end: float
) -> m.EntityCondition:
    return m.EntityCondition.model_validate(
        {
            "key": key,
            "entity_ref": "entity_tracks:knife_001",
            "property": prop,
            "interval": _iv(start, end),
            "state": _known(state),
            "inspected_region": region,
            "evidence": _ev(start, end, "The knife is in view."),
        }
    )


@pytest.mark.parametrize(
    ("prop", "states", "regions", "message"),
    [
        (
            "surface_residue",
            ("residue_visible", "no_residue_visible"),
            ("working_end", "working_end"),
            "in the same region",
        ),
        (
            "surface_residue",
            ("residue_visible", "no_residue_visible"),
            ("working_end", "whole"),
            "in the same region",
        ),
        (
            "shape",
            ("bent", "unbent"),
            ("whole", "whole"),
            "shape describes the whole entity",
        ),
    ],
)
def test_condition_states_of_one_region_contradict(
    prop: str, states: tuple[str, str], regions: tuple[str, str], message: str
):
    records = [
        _condition("first", prop, states[0], regions[0], 2, 6),
        _condition("second", prop, states[1], regions[1], 4, 8),
    ]
    issues = validate_field("entity_condition", records, _KNIFE)
    assert len(issues) == 1, issues
    assert issues[0].startswith("entity_condition:second/state: overlaps first")
    assert message in issues[0]
    assert review_notes("entity_condition", records, _KNIFE) == []


@pytest.mark.parametrize("second", ["handle", "multiple_regions", None])
def test_condition_states_of_different_regions_are_flagged(second: str | None):
    records = [
        _condition("blade", "surface_residue", "residue_visible", "working_end", 2, 6),
        _condition("other", "surface_residue", "no_residue_visible", second, 4, 8),
    ]
    assert validate_field("entity_condition", records, _KNIFE) == []
    assert review_notes("entity_condition", records, _KNIFE) == [
        "entity_condition:other: review possible region overlap with"
        " entity_condition:blade; entity_tracks:knife_001 surface_residue is"
        f" no_residue_visible on {second!r} and residue_visible on 'working_end'"
        " from 4 to 6 s"
    ]


@pytest.mark.parametrize("region", ["top", None])
def test_a_whole_entity_property_is_assessed_for_the_whole_entity(
    region: str | None,
):
    with pytest.raises(ValueError, match="inspected_region is whole"):
        _condition("bent", "shape", "bent", region, 2, 6)


# --- visibility revision of 2026-11-11 ---------------------------------------


def test_visibility_starts_at_first_identification():
    # Created at 4 s but first identified at 6 s: nothing is recorded before.
    track = _piece()
    visibility = _arr(track["visibility"])
    visibility[0] = {**_obj(visibility[0]), "interval": _iv(6, 9)}
    m.EntityTrack.model_validate(track)


def _out_of_view(**claim: object) -> dict[str, object]:
    track = _piece()
    visibility = _arr(track["visibility"])
    visibility[1] = {
        **_obj(visibility[1]),
        "value": {"availability": "known", "value": "out_of_view", **claim},
        "cropped_by_frame": _na("Not in view."),
    }
    return track


def test_out_of_view_is_recorded_with_a_reason():
    m.EntityTrack.model_validate(_out_of_view(reason="Carried behind the wearer."))
    with pytest.raises(ValueError, match="an out_of_view value needs a reason"):
        m.EntityTrack.model_validate(_out_of_view())


def test_out_of_view_is_never_cropped():
    track = _out_of_view(reason="Left the frame.")
    visibility = _arr(track["visibility"])
    visibility[1] = {**_obj(visibility[1]), "cropped_by_frame": _known(False)}
    with pytest.raises(ValueError, match="cropped_by_frame must be not_applicable"):
        m.EntityTrack.model_validate(track)


def test_a_known_claim_without_a_reason_omits_the_key():
    annotation, _ = assemble(clip())
    dumped = annotation.entity_kind[0].model_dump(mode="json")
    assert dumped["kind"] == {"availability": "known", "value": "agent"}


# --- revision of 2026-11-11 (20:58) -------------------------------------------


def test_a_reset_assessment_states_its_conditions():
    reset = _reset("The cloth is unfolded.") | {"conditions": []}
    with pytest.raises(ValueError, match="at least 1 item"):
        m.ResetAssessment.model_validate(reset)


def _contact(**changes: object) -> dict[str, object]:
    record: dict[str, object] = {
        "key": "grip_001",
        "spatial_relation_ref": "spatial_relations:hand_on_cloth",
        "contact_type": _known("grasping"),
        "grasp_type": _known("pinch"),
        "evidence": _ev(1, 2, "The thumb and finger pads close on the cloth."),
    }
    return record | changes


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {
                "contact_type": _known("other_visible_contact"),
                "grasp_type": _na("No grasp."),
            },
            "other_visible_contact says in its reason",
        ),
        (
            {"grasp_type": _known("other_visible_grasp")},
            "other_visible_grasp says in its reason",
        ),
    ],
)
def test_a_catch_all_contact_or_grasp_says_what_it_is(
    changes: dict[str, object], message: str
):
    with pytest.raises(ValueError, match=message):
        m.HandContact.model_validate(_contact(**changes))
    named = {
        key: (value | {"reason": "Two fingers hook under the rim."})
        if isinstance(value, dict)
        and value.get("value") in ("other_visible_contact", "other_visible_grasp")
        else value
        for key, value in changes.items()
    }
    m.HandContact.model_validate(_contact(**named))

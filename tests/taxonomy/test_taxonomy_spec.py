"""The code against the checked-in spec snapshot: vocabularies, dependencies and
sample records. A spec revision that the code does not follow fails here."""

import pytest

import taxonomy_spec
from egoreality.taxonomy import models as m
from egoreality.taxonomy.fields import (
    ANNOTATION_FIELDS,
    CAPTION_FIELD,
    FIELD_NAMES,
    FIELDS,
)
from egoreality.taxonomy.validation import parse_field

SPEC = taxonomy_spec.load()

# Each enumerated subfield in the spec and the vocabulary the code uses for it.
VOCABULARIES: dict[tuple[str, str], tuple[str, ...]] = {
    ("entity_tracks", "track_status"): ("individual", "collection"),
    ("entity_tracks", "visibility[].value.value"): m.literal_values(m.VisibilityValue),
    ("entity_kind", "kind.value"): m.literal_values(m.EntityKindValue),
    ("environment", "indoor_outdoor.value"): m.literal_values(m.IndoorOutdoor),
    ("environment", "setting.value"): m.literal_values(m.Setting),
    ("environment", "room_area.value"): m.literal_values(m.RoomArea),
    ("domain", "domains.value"): m.literal_values(m.DomainValue),
    ("activity_tags", "tags.value"): m.literal_values(m.ActivityTag),
    ("entity_description", "class_id.value"): m.literal_values(m.ClassId),
    ("entity_description", "attributes"): tuple(m.ATTRIBUTE_VALUES),
    ("entity_description", "attributes.color.value"): m.literal_values(m.Color),
    ("entity_description", "attributes.material.value"): m.literal_values(m.Material),
    ("entity_description", "attributes.size.value"): m.literal_values(m.Size),
    ("entity_description", "attributes.markings.value"): m.literal_values(m.Marking),
    ("entity_condition", "property"): m.literal_values(m.ConditionProperty),
    ("spatial_relations", "relation_type"): m.literal_values(m.RelationType),
    ("object_motion", "type.value"): m.literal_values(m.MotionType),
    ("object_motion", "direction.value"): m.literal_values(m.MotionDirection),
    ("hand_contact", "contact_type.value"): m.literal_values(m.ContactType),
    ("hand_contact", "grasp_type.value"): m.literal_values(m.GraspType),
    ("actions", "participants[].role"): m.literal_values(m.ParticipantRole),
    ("actions", "reset_assessment.reversibility.value"): m.literal_values(
        m.Reversibility
    ),
    ("lineage", "relation.value"): m.literal_values(m.LineageRelation),
    ("hand_role", "role.value"): m.literal_values(m.HandRoleValue),
    ("hand_role", "coordination.value"): m.literal_values(m.Coordination),
    ("task_nodes", "level"): ("task", "subtask"),
    ("outcome", "criteria_result[].result"): m.literal_values(m.CriterionResultValue),
    ("outcome", "outcome.value"): m.literal_values(m.OutcomeValue),
}

# Rows whose code values are not a plain value list: booleans, a cross-reference,
# the class list's grouping notes, and two rows grouped by property or type that
# are checked below.
NOT_VOCABULARIES = {
    ("entity_condition", "state.value"),
    ("spatial_relations", "relation.value"),
    ("entity_tracks", "visibility[].cropped_by_frame.value"),
    ("entity_tracks", "destroyed_at_s"),
    # The class-to-kind lookup's rows, checked below.
    ("entity_kind", "agent"),
    ("entity_kind", "place"),
    ("entity_kind", "material_portion"),
}

# Context the code offers beyond the spec's grounding line, with the spec's words.
EXTRA_CONTEXT = {
    # "entity_tracks identities are inherited through the parent relation";
    # grounding includes "the parent relation and entity context".
    ("hand_contact", "entity_tracks"),
}
# Context the spec's grounding line names that the code does not offer. Class is
# assessed "first without requiring entity_kind"; kind is then derived from it,
# so kind reads the description and not the other way round.
OMITTED_CONTEXT = {("entity_description", "entity_kind")}


def test_the_spec_and_the_code_name_the_same_fields() -> None:
    assert tuple(SPEC) == FIELD_NAMES


@pytest.mark.parametrize("field,subfield", sorted(VOCABULARIES))
def test_vocabularies_match_the_spec(field: str, subfield: str) -> None:
    assert set(SPEC[field].values[subfield]) == set(VOCABULARIES[(field, subfield)])


def test_every_enumerated_subfield_is_checked() -> None:
    listed = {(f.name, s) for f in SPEC.values() for s in f.values}
    assert listed - NOT_VOCABULARIES == set(VOCABULARIES)


def _row_codes(subfield: str) -> tuple[str, ...]:
    """Every value a subfield's row lists, for rows that state a rule first."""
    (row,) = (
        line
        for line in taxonomy_spec.SNAPSHOT.read_text().splitlines()
        if line.startswith(f"| <code>{subfield}</code> |")
    )
    return taxonomy_spec.codes(row.rsplit("|", 2)[1])


def test_region_vocabularies_match_the_spec() -> None:
    for side in ("subject", "object"):
        assert set(_row_codes(f"{side}_contact_region.value")) == set(
            m.literal_values(m.ContactRegion)
        )
    assert set(m.literal_values(m.HandRegion)) | set(
        m.literal_values(m.EntityRegion)
    ) == set(m.literal_values(m.ContactRegion))
    assert set(_row_codes("inspected_region")) == {
        *m.literal_values(m.ConditionRegion),
        "null",
    }


def test_the_kind_lookup_matches_the_spec() -> None:
    lookup = SPEC["entity_kind"].cell_values
    for kind in ("agent", "place", "material_portion"):
        assert set(lookup[kind]) == {c for c, k in m.KIND_BY_CLASS.items() if k == kind}
    assert m.KIND_FROM_FOOTAGE_CLASSES == {"food"}
    assert {m.kind_of_class(c) for c in m.literal_values(m.ClassId)} == {
        *m.literal_values(m.EntityKindValue),
        None,
    }


def test_condition_states_and_relations_match_the_spec() -> None:
    states = SPEC["entity_condition"].cell_values["state.value"]
    relations = SPEC["spatial_relations"].cell_values["relation.value"]
    # Each row lists every group followed by its values.
    assert set(states) == set(m.CONDITION_STATES) | {
        s for values in m.CONDITION_STATES.values() for s in values
    }
    assert set(relations) == set(m.RELATIONS) | {
        r for values in m.RELATIONS.values() for r in values
    }


@pytest.mark.parametrize("field", ANNOTATION_FIELDS)
def test_required_inputs_match_the_spec(field: str) -> None:
    assert set(FIELDS[field].requires) == taxonomy_spec.required(
        SPEC[field], ANNOTATION_FIELDS
    )


@pytest.mark.parametrize("field", ANNOTATION_FIELDS)
def test_context_inputs_match_the_spec(field: str) -> None:
    spec = SPEC[field]
    offered = taxonomy_spec.context(spec, ANNOTATION_FIELDS) - set(
        FIELDS[field].requires
    )
    extra = {name for f, name in EXTRA_CONTEXT if f == field}
    omitted = {name for f, name in OMITTED_CONTEXT if f == field}
    assert set(FIELDS[field].context) == (offered | extra) - omitted
    assert not set(FIELDS[field].context) & taxonomy_spec.excluded(spec)


@pytest.mark.parametrize("field", FIELD_NAMES)
def test_every_spec_example_parses(field: str) -> None:
    examples = SPEC[field].examples
    assert examples
    # Examples carry the tooling-owned id; parsing accepts it.
    _, issues = parse_field(field, examples)
    assert issues == []


def test_the_class_list_matches_the_spec() -> None:
    text = taxonomy_spec.SNAPSHOT.read_text()
    table = text.split("<b>Class list</b>")[1].split("<b>Class list end</b>")[0]
    rows: list[tuple[str, str, str, str]] = []
    group = ""
    for line in table.splitlines():
        # The snapshot escapes underscores in prose, such as material\_portion.
        cells = [
            c.strip().replace("\\_", "_") for c in line.strip().strip("|").split("|")
        ]
        if len(cells) != 4 or not cells[1].startswith("<code>"):
            continue
        group = cells[0] or group
        class_id = cells[1].removeprefix("<code>").removesuffix("</code>")
        rows.append((class_id, cells[2], cells[3], group))
    assert tuple(rows) == m.CLASSES


def test_the_caption_has_no_required_inputs() -> None:
    assert CAPTION_FIELD not in FIELDS
    assert taxonomy_spec.required(SPEC[CAPTION_FIELD], ANNOTATION_FIELDS) == set()

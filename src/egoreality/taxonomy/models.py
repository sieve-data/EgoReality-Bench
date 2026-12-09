"""Record models for the seventeen retained taxonomy fields.

Each field is a bare list of records. Field completion, skips and errors live in
pipeline metadata, never inside the annotation. Record-local invariants are
checked here; references between records are checked in ``validation``.
"""

from typing import Annotated, Literal, Self, get_args

from pydantic import Field, StringConstraints, model_validator

from egoreality.taxonomy.records import (
    Availability,
    Claim,
    Evidence,
    Interval,
    NonEmptyText,
    StrictModel,
)

SPEC_SOURCE = "docs/taxonomy-spec.md"

# The wearer and the wearer's hands are always tracked under these fixed keys;
# the hands are the only tracked hands.
WEARER_KEY = "main_agent"
HAND_KEYS = ("hand_left", "hand_right")
FIXED_KEYS = (WEARER_KEY, *HAND_KEYS)
WEARER_REF = f"entity_tracks:{WEARER_KEY}"
HAND_REFS = tuple(f"entity_tracks:{key}" for key in HAND_KEYS)
FIXED_REFS = (WEARER_REF, *HAND_REFS)

Key = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]+$", max_length=100)]
Ref = Annotated[str, StringConstraints(pattern=r"^[a-z_]+:[a-z0-9_]+$")]

VisibilityValue = Literal[
    "visible", "partially_occluded", "fully_occluded", "out_of_view"
]
EntityKindValue = Literal["agent", "physical_object", "material_portion", "place"]
IndoorOutdoor = Literal["indoor", "outdoor", "mixed"]
Setting = Literal["home", "workplace", "public", "vehicle", "outdoor_natural"]
# Room list approved 2026-11-10. With no specific room (e.g. inside a vehicle),
# room_area is not_applicable.
RoomArea = Literal[
    "kitchen",
    "laundry_area",
    "bedroom",
    "bathroom",
    "living_area",
    "dining_area",
    "balcony",
    "garage",
    "workshop",
    "office",
    "retail_space",
    "warehouse",
    "factory_floor",
    "construction_site",
    "garden",
    "yard",
    "farm",
    "street",
    "sidewalk",
]
DomainValue = Literal[
    "cleaning",
    "food_preparation",
    "laundry_garment",
    "home_organization",
    "manufacturing",
    "construction",
    "repair_maintenance",
    "craft",
    "retail_logistics",
    "vehicle_operation",
    "agriculture_gardening",
    "leisure_games",
]
ActivityTag = Literal[
    "object_interaction",
    "observation_or_inspection",
    "communication",
    "locomotion",
    "waiting",
    "camera_setup",
]
# The approved class list (2026-11-10): id, the label workers see, what it
# includes, and its group. class_id stores the id.
CLASSES: tuple[tuple[str, str, str, str], ...] = (
    ("person", "person", "wearer, coworkers", "People"),
    ("hand", "hand", "the wearer's left or right hand", "People"),
    (
        "body_part",
        "other body part",
        "another part of the wearer's body used on something, e.g. a foot pushing a box",
        "People",
    ),
    (
        "floor",
        "floor / ground",
        "floor, outdoor ground, stairs, walkways",
        "Places and surfaces",
    ),
    (
        "work_surface",
        "table / counter / workbench",
        "tables, counters, workbenches, cutting and ironing boards, purpose-built"
        " work mats; furniture clearly used as a supporting work surface follows"
        " the whole-track override in Field 2; height alone does not decide",
        "Places and surfaces",
    ),
    (
        "furniture",
        "furniture",
        "chairs, beds, sofas, cabinets, unless clearly used as a supporting work"
        " surface under Field 2; being assembled or repaired does not itself"
        " trigger the override",
        "Places and surfaces",
    ),
    (
        "shelf_rack",
        "shelf / rack",
        "shelves, drying racks, dish racks",
        "Places and surfaces",
    ),
    ("sink", "sink", "sinks, wash basins", "Fixtures"),
    ("faucet", "faucet", "taps", "Fixtures"),
    ("door_drawer", "door / drawer", "doors, drawers, cabinet doors", "Fixtures"),
    (
        "control",
        "button / switch / knob",
        "buttons, switches, knobs, pedals, control panels",
        "Fixtures",
    ),
    (
        "box_container",
        "box / jar / container",
        "boxes, jars and cartons, whether open or closed; a lid alone does not"
        " make a tub or tray a box",
        "Containers",
    ),
    (
        "open_container",
        "tray / basket / bin",
        "trays, baskets, buckets, tubs, crates and bins, even with a lid;"
        " ambiguous bowl-versus-tray dishes follow the boundary rule above",
        "Containers",
    ),
    ("bag", "bag / sack", "bags, plastic bags, sacks", "Containers"),
    ("bottle", "bottle", "bottles, whether capped or uncapped", "Containers"),
    ("lid", "lid / cap", "lids, caps, covers", "Containers"),
    ("plate", "plate", "plates", "Dishes and cookware"),
    (
        "bowl",
        "bowl",
        "bowls, including shallow bowls; for ambiguous bowl-versus-tray dishes,"
        " a continuous basin-like interior favors bowl without overriding"
        " recognizable plates, cups or cookware",
        "Dishes and cookware",
    ),
    ("cup", "cup / mug / glass", "cups, mugs, drinking glasses", "Dishes and cookware"),
    ("cookware", "pot / pan", "pots, pans, pressure cookers", "Dishes and cookware"),
    (
        "cutting_tool",
        "cutting tool",
        "manual edged cutting tools: knives, scissors, box cutters, axes,"
        " hatchets, saws and peelers; preserve explicit assignments to other"
        " specific tool classes",
        "Tools",
    ),
    ("cleaning_tool", "cleaning tool", "sponges, brooms, mops, scrub brushes", "Tools"),
    (
        "kitchen_utensil",
        "kitchen utensil",
        "spoons, forks, spatulas, ladles, graters",
        "Tools",
    ),
    (
        "other_tool",
        "other tool",
        "handheld power tools including angle grinders, drills and powered saws;"
        " trowels, hoes, shovels, hammers, screwdrivers, needles, molds, irons"
        " and pens",
        "Tools",
    ),
    (
        "machine",
        "machine / appliance",
        "stationary machines and appliances by designed type: sewing machines,"
        " presses, looms, stoves, washing machines; not handheld power tools"
        " merely resting in place",
        "Machines and devices",
    ),
    (
        "electronic_device",
        "electronic device",
        "phones, laptops, scales, power strips",
        "Machines and devices",
    ),
    (
        "fabric",
        "fabric / cloth",
        "textile cloths, fabric, cut pieces, towels and bedding, whether"
        " reusable or discarded after use",
        "Textiles",
    ),
    (
        "clothing",
        "clothing / shoes",
        "anything wearable, including gloves and clothes being folded",
        "Textiles",
    ),
    ("cord", "thread / rope / cable", "thread, yarn, rope, cords, cables", "Textiles"),
    (
        "food",
        "food",
        "whole food units and food portions, including fruit, vegetables, bread"
        " rolls, biscuits, dough and scraps; kind follows the food convention in"
        " Field 2",
        "Materials",
    ),
    ("liquid", "liquid", "water, oil, soap, paint, glue", "Materials"),
    (
        "granular_material",
        "powder / sand / clay",
        "powder, sand, soil, clay, cement; loose stones, rocks and clods by"
        " explicit convention, mapping to material_portion; not the ground"
        " surface or all stone-made objects",
        "Materials",
    ),
    (
        "raw_stock",
        "sheet / bar / plank",
        "material supplied for further fabrication: stock metal sheets, rods,"
        " pipes, wood planks and leather; stock need not be unshaped",
        "Materials",
    ),
    (
        "paper",
        "paper / card / label",
        "paper, cardboard sheets, labels, stickers, playing cards, paper tissues"
        " and paper towels; material rather than disposability decides",
        "Materials",
    ),
    (
        "plastic_wrap",
        "plastic wrap / tape",
        "wrappers, plastic film, tape",
        "Materials",
    ),
    (
        "product_part",
        "product part",
        "identifiable components without a more specific class: batteries, back"
        " covers, frame rails, chair seats during assembly, shoe soles, machine"
        " parts and wheels",
        "Parts",
    ),
    (
        "fastener",
        "screw / nail / button",
        "screws, nuts, nails, bolts, buttons, zippers and fastening pins, even"
        " when part of a larger product",
        "Parts",
    ),
    ("plant", "plant / leaves", "plants, flowers, leaves, tobacco", "Other"),
    ("animal", "animal", "animals", "Other"),
    ("vehicle", "vehicle / cart", "cars, bikes, carts", "Other"),
)
ClassId = Literal[
    "person",
    "hand",
    "body_part",
    "floor",
    "work_surface",
    "furniture",
    "shelf_rack",
    "sink",
    "faucet",
    "door_drawer",
    "control",
    "box_container",
    "open_container",
    "bag",
    "bottle",
    "lid",
    "plate",
    "bowl",
    "cup",
    "cookware",
    "cutting_tool",
    "cleaning_tool",
    "kitchen_utensil",
    "other_tool",
    "machine",
    "electronic_device",
    "fabric",
    "clothing",
    "cord",
    "food",
    "liquid",
    "granular_material",
    "raw_stock",
    "paper",
    "plastic_wrap",
    "product_part",
    "fastener",
    "plant",
    "animal",
    "vehicle",
]
# Kind follows a known, valid class (approved 2026-11-30). food is the
# exception: its kind is judged from the footage (an amount handled as material
# is a material_portion, a whole unit handled whole a physical_object). Every
# other class not listed is a physical_object.
KIND_BY_CLASS: dict[str, str] = {
    "person": "agent",
    "hand": "agent",
    "body_part": "agent",
    "floor": "place",
    "work_surface": "place",
    "shelf_rack": "place",
    "sink": "place",
    "liquid": "material_portion",
    "granular_material": "material_portion",
}
KIND_FROM_FOOTAGE_CLASSES = frozenset({"food"})


def kind_of_class(class_id: str) -> str | None:
    """The kind a known, valid class fixes, or None when footage decides."""
    if class_id in KIND_FROM_FOOTAGE_CLASSES:
        return None
    return KIND_BY_CLASS.get(class_id, "physical_object")


# Physical objects of these classes have material not_applicable.
NO_MATERIAL_CLASSES = frozenset({"food", "plant", "animal"})
# Attribute lists (2026-11-10, expanded 2026-11-13; shape retired 2026-11-30).
# Values are enum-only. Color and size never use out_of_vocabulary; markings
# and material may, when an established value is not listed.
Color = Literal[
    "black",
    "white",
    "grey",
    "silver",
    "brown",
    "beige",
    "red",
    "orange",
    "yellow",
    "green",
    "blue",
    "purple",
    "pink",
    "transparent",
    "multicolored",
]
Material = Literal[
    "metal",
    "plastic",
    "wood",
    "fabric",
    "paper",
    "glass",
    "ceramic",
    "rubber",
    "foam",
    "leather",
    "stone",
    "clay",
    "silicone",
    "plaster",
    "asphalt",
    "soil",
    "plant_fiber",
]
Size = Literal["tiny", "one_hand", "two_hands", "larger"]
Marking = Literal[
    "stripes",
    "checks",
    "floral",
    "printed",
    "text",
    "logo",
    "dots",
    "woven",
    "perforated",
    "embossed",
    "studded",
]
ATTRIBUTE_VALUES: dict[str, object] = {
    "color": Color,
    "material": Material,
    "size": Size,
    "markings": Marking,
}
# Labels workers see where they differ from the stored value.
ATTRIBUTE_LABELS = {
    "silver": "silver / silver-colored metallic",
    "beige": "beige / cream",
    "transparent": "transparent / clear / translucent",
    "paper": "paper / cardboard",
    "foam": "foam / sponge",
    "stone": "stone / concrete",
    "plaster": "plaster / gypsum",
    "plant_fiber": "plant fiber / wicker / straw",
    "tiny": "tiny (under 5 cm)",
    "one_hand": "5 cm to under 25 cm",
    "two_hands": "25–50 cm inclusive",
    "larger": "over 50 cm",
    "printed": "other printed pattern",
    "dots": "dots / spots",
    "text": "text or numbers",
}
# Attributes each entity kind must assess, and those it never takes. markings
# is optional. A place takes color and markings when visible and material when
# applicable, never size. Agents take none: their clothing is its own entity.
REQUIRED_ATTRIBUTES: dict[str, tuple[str, ...]] = {
    "physical_object": ("color", "material", "size"),
    "material_portion": ("color", "size"),
    "place": (),
    "agent": (),
}
OMITTED_ATTRIBUTES: dict[str, tuple[str, ...]] = {
    "physical_object": (),
    "material_portion": ("material",),
    "place": ("size",),
    "agent": tuple(ATTRIBUTE_VALUES),
}
# Attributes whose values cover every case, so they are never out_of_vocabulary.
CLOSED_ATTRIBUTES = ("color", "size")
ConditionProperty = Literal[
    "integrity",
    "shape",
    "surface_residue",
    "moisture",
    "contents_presence",
    "openness",
    "activation",
]
CONDITION_STATES: dict[str, tuple[str, ...]] = {
    "integrity": ("intact", "separated", "damaged"),
    "shape": ("folded", "unfolded", "bent", "unbent"),
    "surface_residue": ("residue_visible", "no_residue_visible"),
    "moisture": ("wet_visible", "dry_verified"),
    "contents_presence": ("empty", "nonempty"),
    "openness": ("open", "closed", "partly_open"),
    "activation": ("on", "off"),
}
# Condition properties that describe the entity as a whole (approved
# 2026-11-30): their inspected_region is always whole, which names the scope of
# the assessment, not complete visibility. integrity, surface_residue and
# moisture are local and can differ from region to region: residue on a blade
# and none on its handle are compatible.
WHOLE_ENTITY_CONDITION_PROPERTIES: frozenset[str] = frozenset(
    {"shape", "contents_presence", "openness", "activation"}
)
# Where a condition assessment applies, and where a non-hand entity is touched.
EntityRegion = Literal[
    "top",
    "bottom",
    "side",
    "edge",
    "multiple_regions",
    "handle",
    "working_end",
    "interior",
]
ConditionRegion = Literal[
    "whole",
    "top",
    "bottom",
    "side",
    "edge",
    "handle",
    "working_end",
    "interior",
    "multiple_regions",
]
HandRegion = Literal["fingers_only", "palm_involved"]
ContactRegion = Literal[
    "fingers_only",
    "palm_involved",
    "top",
    "bottom",
    "side",
    "edge",
    "multiple_regions",
    "handle",
    "working_end",
    "interior",
]
ConditionState = Literal[
    "intact",
    "separated",
    "damaged",
    "folded",
    "unfolded",
    "bent",
    "unbent",
    "residue_visible",
    "no_residue_visible",
    "wet_visible",
    "dry_verified",
    "empty",
    "nonempty",
    "open",
    "closed",
    "partly_open",
    "on",
    "off",
]
RelationType = Literal[
    "topological_functional", "directional", "relative_orientation", "alignment"
]
RELATIONS: dict[str, tuple[str, ...]] = {
    "topological_functional": (
        "inside",
        "on",
        "supported_by",
        "attached_to",
        "touching",
        "next_to",
        "part_of",
    ),
    "directional": ("left_of", "right_of", "above", "below"),
    "relative_orientation": (
        "parallel_to",
        "perpendicular_to",
        "oblique_to",
        "faces_toward",
        "faces_away_from",
    ),
    "alignment": ("centered_on", "collinear_with", "aligned_with"),
}
RelationValue = Literal[
    "inside",
    "on",
    "supported_by",
    "attached_to",
    "touching",
    "next_to",
    "part_of",
    "left_of",
    "right_of",
    "above",
    "below",
    "parallel_to",
    "perpendicular_to",
    "oblique_to",
    "faces_toward",
    "faces_away_from",
    "centered_on",
    "collinear_with",
    "aligned_with",
]
# Orientation and alignment are read against named geometry on each participant.
FEATURE_RELATION_TYPES = ("relative_orientation", "alignment")
# Topological relations that hold without the two touching.
NON_CONTACT_RELATIONS = ("next_to",)
MotionType = Literal["translate", "rotate", "deform", "falling", "stationary"]
MotionDirection = Literal[
    "left", "right", "up", "down", "clockwise", "counterclockwise"
]
# In precedence order: when several apply at once, record the first.
ContactType = Literal[
    "grasping",
    "supporting",
    "pressing",
    "sliding",
    "tapping",
    "resting_contact",
    "other_visible_contact",
]
GraspType = Literal["hook", "pinch", "wrap", "other_visible_grasp"]
ParticipantRole = Literal["actor", "target", "tool"]
Reversibility = Literal["reversible", "irreversible"]
LineageRelation = Literal["derived_from", "split_from", "merged_from"]
HandRoleValue = Literal["manipulator", "holder", "receiver"]
# In precedence order: when several apply, take the first.
Coordination = Literal["multi_agent", "handoff", "bimanual", "unimanual"]
CriterionResultValue = Literal["met", "unmet", "unknown"]
OutcomeValue = Literal["achieved", "failed", "interrupted", "ongoing", "partial"]


TOLERANCE_S = 1e-6
# A shorter break between a task node's actions is not an interruption.
INTERRUPTION_S = 0.5


def _absent() -> None:
    """An optional field that is omitted from output when unset, not nulled."""
    return Field(default=None, exclude_if=lambda value: value is None)


def _known[T](claim: Claim[T]) -> T | None:
    return claim.value if claim.availability == Availability.KNOWN else None


def _unique(values: list[str], what: str) -> None:
    if len(set(values)) != len(values):
        raise ValueError(f"{what} must not repeat")


def _ordered_disjoint(intervals: list[Interval], what: str) -> None:
    ordered = sorted(intervals, key=lambda i: i.start_s)
    if ordered != intervals:
        raise ValueError(f"{what} must be in time order")
    for before, after in zip(intervals, intervals[1:]):
        if after.start_s < before.end_s:
            raise ValueError(f"{what} must not overlap")


class Record(StrictModel):
    key: Key
    # Tooling sets ``<field>:<key>``; the model never invents it.
    id: Ref | None = _absent()


class Grounded(Record):
    evidence: list[Evidence] = Field(min_length=1)


class Visibility(StrictModel):
    interval: Interval
    value: Claim[VisibilityValue]
    cropped_by_frame: Claim[bool]


class EntityTrack(Grounded):
    name: NonEmptyText
    track_status: Literal["individual", "collection"]
    inclusion_reason: str = ""
    # Set only for an entity created or destroyed within the clip; leaving
    # view is not destruction.
    created_at_s: float | None = Field(default=None, ge=0)
    destroyed_at_s: float | None = Field(default=None, ge=0)
    visibility: list[Visibility] = Field(min_length=1)

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.track_status == "collection" and not self.inclusion_reason.strip():
            raise ValueError("a collection track explains its grouping")
        intervals = [v.interval for v in self.visibility]
        _ordered_disjoint(intervals, "visibility")
        created, destroyed = self.created_at_s, self.destroyed_at_s
        if created is not None and destroyed is not None and destroyed <= created:
            raise ValueError("destroyed_at_s must be after created_at_s")
        # Visibility runs from first identification to the end of existence,
        # without gaps, and nothing is recorded outside existence.
        if any(
            b.start_s - a.end_s > TOLERANCE_S for a, b in zip(intervals, intervals[1:])
        ):
            raise ValueError("visibility must leave no gaps after first identification")
        if created is not None and intervals[0].start_s < created - TOLERANCE_S:
            raise ValueError("visibility must not start before created_at_s")
        if destroyed is not None and abs(intervals[-1].end_s - destroyed) > TOLERANCE_S:
            raise ValueError("visibility must end at destroyed_at_s")
        for entry in self.visibility:
            if _known(entry.value) == "out_of_view":
                if not entry.value.reason:
                    raise ValueError(
                        "an out_of_view value needs a reason; keep out_of_view and add one"
                    )
                if entry.cropped_by_frame.availability != Availability.NOT_APPLICABLE:
                    raise ValueError(
                        "cropped_by_frame must be not_applicable, with a reason,"
                        " because the visibility is out_of_view"
                    )
        return self


class EntityKind(Grounded):
    entity_ref: Ref
    kind: Claim[EntityKindValue]


class Environment(Grounded):
    interval: Interval
    indoor_outdoor: Claim[IndoorOutdoor]
    setting: Claim[Setting]
    room_area: Claim[RoomArea]


class Domain(Grounded):
    domains: Claim[list[DomainValue]]

    @model_validator(mode="after")
    def check(self) -> Self:
        if (values := _known(self.domains)) is not None:
            if not values:
                raise ValueError("known domains list at least one domain")
            _unique(list(values), "domains")
        return self


class ActivityTags(Grounded):
    interval: Interval
    tags: Claim[list[ActivityTag]]

    @model_validator(mode="after")
    def check(self) -> Self:
        # Every span of the timeline is reviewed: supported or uncertain.
        if self.tags.availability == Availability.NOT_ANNOTATED:
            raise ValueError(
                "every interval is reviewed; use unknown with a reason,"
                " not not_annotated"
            )
        if (values := _known(self.tags)) is not None:
            if not values:
                raise ValueError("known tags list at least one tag")
            _unique(list(values), "tags")
        return self


def _check_list[V: str](claim: Claim[list[V]] | None, name: str) -> None:
    if claim is None or (values := _known(claim)) is None:
        return
    if not values:
        raise ValueError(f"a known {name} lists at least one value")
    _unique(list(values), name)


class EntityAttributes(StrictModel):
    """Fixed keys; each is a claim whose value comes from its list only.

    A material or marking no listed value fits is out_of_vocabulary, with a
    reason. Color and size cover every case and are unknown when unclear."""

    color: Claim[list[Color]] | None = _absent()
    material: Claim[list[Material]] | None = _absent()
    size: Claim[Size] | None = _absent()
    markings: Claim[list[Marking]] | None = _absent()

    @model_validator(mode="after")
    def check(self) -> Self:
        _check_list(self.color, "color")
        _check_list(self.material, "material")
        _check_list(self.markings, "markings")
        for name in CLOSED_ATTRIBUTES:
            claim = self.__dict__[name]
            if (
                isinstance(claim, Claim)
                and claim.availability == Availability.OUT_OF_VOCABULARY
            ):
                raise ValueError(
                    f"{name} is never out_of_vocabulary; map it to the listed"
                    " values, or use unknown with a reason"
                )
        if self.color is not None and (colors := _known(self.color)) is not None:
            if "multicolored" in colors and len(colors) > 1:
                raise ValueError("multicolored is recorded alone")
            if len([c for c in colors if c != "transparent"]) > 3:
                raise ValueError(
                    "color lists at most three surface colors; use multicolored"
                    " alone when three cannot cover the entity"
                )
        return self

    def present(self) -> tuple[str, ...]:
        return tuple(n for n in ATTRIBUTE_VALUES if self.__dict__[n] is not None)


class EntityDescription(Grounded):
    entity_ref: Ref
    class_id: Claim[ClassId]
    attributes: EntityAttributes = Field(default_factory=EntityAttributes)


class EntityCondition(Grounded):
    entity_ref: Ref
    property: ConditionProperty
    interval: Interval
    state: Claim[ConditionState]
    # Required key: one region, or null when the region cannot be established
    # or no value expresses it without broadening the assessment.
    inspected_region: ConditionRegion | None

    @model_validator(mode="after")
    def check(self) -> Self:
        state = _known(self.state)
        if state is not None and state not in CONDITION_STATES[self.property]:
            raise ValueError("state is not a value of the selected property")
        if (
            self.property in WHOLE_ENTITY_CONDITION_PROPERTIES
            and self.inspected_region != "whole"
        ):
            raise ValueError(
                f"{self.property} describes the whole entity, so"
                " inspected_region is whole"
            )
        return self


class SpatialRelation(Grounded):
    relation_type: RelationType
    subject_ref: Ref
    object_ref: Ref
    interval: Interval
    relation: Claim[RelationValue]
    subject_contact_region: Claim[ContactRegion]
    object_contact_region: Claim[ContactRegion]
    subject_feature: NonEmptyText | None = _absent()
    object_feature: NonEmptyText | None = _absent()

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.subject_ref == self.object_ref:
            raise ValueError("a relation needs two distinct participants")
        relation = _known(self.relation)
        if relation is not None and relation not in RELATIONS[self.relation_type]:
            raise ValueError("relation is not a value of the relation type")
        if self.relation_type in FEATURE_RELATION_TYPES and not (
            self.subject_feature and self.object_feature
        ):
            raise ValueError(
                "orientation and alignment relations name both participant features"
            )
        # The relation that does not describe contact, if this one is such.
        named: str | None = None
        if relation is not None and relation in NON_CONTACT_RELATIONS:
            named = relation
        elif self.relation_type != "topological_functional":
            named = self.relation_type
        if named is not None and any(
            c.availability != Availability.NOT_APPLICABLE
            for c in (self.subject_contact_region, self.object_contact_region)
        ):
            raise ValueError(
                f"contact regions must be not_applicable, with a reason, because a"
                f" {named} relation does not describe contact"
            )
        # The vocabulary follows the participant: a hand's region is
        # fingers_only or palm_involved; any other entity's is a part of it.
        for name, ref, claim in (
            ("subject_contact_region", self.subject_ref, self.subject_contact_region),
            ("object_contact_region", self.object_ref, self.object_contact_region),
        ):
            region = _known(claim)
            if region is None:
                continue
            is_hand_region = region in get_args(HandRegion)
            if ref in HAND_REFS and not is_hand_region:
                raise ValueError(f"{name} of a hand is fingers_only or palm_involved")
            if ref not in HAND_REFS and is_hand_region:
                raise ValueError(
                    f"{name} of an entity other than a hand is one of"
                    f" {', '.join(get_args(EntityRegion))}"
                )
        return self


class ObjectMotion(Grounded):
    """One independently timed motion of one entity (spec 2026-11-30).

    Simultaneous motions are separate records whose intervals may overlap."""

    entity_ref: Ref
    interval: Interval
    type: Claim[MotionType]
    direction: Claim[MotionDirection]

    @model_validator(mode="after")
    def check(self) -> Self:
        kind = _known(self.type)
        direction = _known(self.direction)
        if (
            kind == "stationary"
            and self.direction.availability != Availability.NOT_APPLICABLE
        ):
            raise ValueError(
                "a stationary record has no direction; it is not_applicable,"
                " with a reason"
            )
        if kind == "translate" and direction in ("clockwise", "counterclockwise"):
            raise ValueError("translation direction is left, right, up or down")
        if kind == "rotate" and direction not in (
            None,
            "clockwise",
            "counterclockwise",
        ):
            raise ValueError("rotation direction is clockwise or counterclockwise")
        return self


class HandContact(Grounded):
    """The contact type and grasp of one hand–entity contact relation.

    It has no interval of its own: it applies over its parent relation's
    interval. A change of contact type or grasp splits the parent relation."""

    spatial_relation_ref: Ref
    # The first that applies, in the order of ``ContactType``.
    contact_type: Claim[ContactType]
    grasp_type: Claim[GraspType]

    @model_validator(mode="after")
    def check(self) -> Self:
        # A catch-all value says in its reason what the contact or grasp is.
        if (
            _known(self.grasp_type) == "other_visible_grasp"
            and not (self.grasp_type.reason or "").strip()
        ):
            raise ValueError("other_visible_grasp says in its reason what the grasp is")
        contact = _known(self.contact_type)
        if contact is None:
            if _known(self.grasp_type) is not None:
                raise ValueError("a known grasp type needs contact_type grasping")
            return self
        if (
            contact == "other_visible_contact"
            and not (self.contact_type.reason or "").strip()
        ):
            raise ValueError(
                "other_visible_contact says in its reason what the contact is"
            )
        not_applicable = self.grasp_type.availability == Availability.NOT_APPLICABLE
        if contact == "grasping" and not_applicable:
            raise ValueError("a grasping contact assesses its grasp type")
        if contact != "grasping" and not not_applicable:
            raise ValueError(
                "grasp_type must be not_applicable, with a reason, because the"
                " contact is not a grasp"
            )
        return self


class Participant(StrictModel):
    entity_ref: Ref
    role: ParticipantRole


class ResetAssessment(StrictModel):
    reversibility: Claim[Reversibility]
    initial_state: NonEmptyText
    # At least one defines the restored state.
    conditions: list[NonEmptyText] = Field(min_length=1)


class Action(Grounded):
    interval: Interval
    description: Claim[str]
    participants: list[Participant] = Field(min_length=1)
    reset_assessment: ResetAssessment

    @model_validator(mode="after")
    def check(self) -> Self:
        _unique([f"{p.entity_ref}/{p.role}" for p in self.participants], "participants")
        return self


class Lineage(Grounded):
    result_entity_ref: Ref
    source_entity_refs: list[Ref] = Field(min_length=1)
    relation: Claim[LineageRelation]

    @model_validator(mode="after")
    def check(self) -> Self:
        _unique(self.source_entity_refs, "source entities")
        # A merge result may be an existing entity that keeps its identity, so
        # one merged-in source is enough.
        if self.result_entity_ref in self.source_entity_refs:
            raise ValueError("a result entity is not its own source")
        return self


class HandRole(Grounded):
    action_ref: Ref
    hand_ref: Ref
    interval: Interval
    role: Claim[HandRoleValue]
    coordination: Claim[Coordination]


class Criterion(StrictModel):
    key: Key
    description: NonEmptyText
    source: NonEmptyText


class TaskNode(Grounded):
    """The clip's one task, or one of its subtasks.

    Every subtask belongs to the single task, so the task lists none. A node's
    active time is not annotated: it comes from its actions (``active_time``).
    An objective from supplied task metadata cites it as supplied_task
    evidence."""

    level: Literal["task", "subtask"]
    description: Claim[str]
    action_refs: list[Ref] | None = _absent()
    objective: Claim[str]
    criteria: list[Criterion] = Field(default_factory=list)

    @model_validator(mode="after")
    def check(self) -> Self:
        _unique([c.key for c in self.criteria], "criterion keys")
        if self.level == "task":
            if self.action_refs is not None:
                raise ValueError("a task lists no actions; its subtasks do")
        else:
            if not self.action_refs:
                raise ValueError("a subtask lists the actions that do its work")
            _unique(self.action_refs, "action references")
        if _known(self.objective) is not None and not self.criteria:
            raise ValueError("a known objective defines its completion criteria")
        if _known(self.objective) is None and self.criteria:
            raise ValueError("an objective that is not known has no criteria")
        return self


class CriterionResult(StrictModel):
    criterion_key: Key
    result: CriterionResultValue
    reason: NonEmptyText
    evidence: list[Evidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.result != "unknown" and not self.evidence:
            raise ValueError("a met or unmet criterion cites evidence")
        return self


class Outcome(Record):
    target_ref: Ref
    criteria_result: list[CriterionResult]
    outcome: Claim[OutcomeValue]

    @model_validator(mode="after")
    def check(self) -> Self:
        _unique([r.criterion_key for r in self.criteria_result], "criterion results")
        # Without criteria there is nothing to have achieved: an unsupported
        # objective stays unknown.
        met = bool(self.criteria_result) and all(
            r.result == "met" for r in self.criteria_result
        )
        if _known(self.outcome) == "achieved" and not met:
            raise ValueError("achieved requires every criterion to be met")
        # Decision order, first rule: every criterion met is achieved. A check
        # narrower than the objective is fixed by adding the missing check.
        if met and _known(self.outcome) != "achieved":
            raise ValueError(
                "every criterion is met, so the outcome is achieved; if the"
                " objective is not yet reached, a criterion is missing"
            )
        known = _known(self.outcome)
        if known not in (None, "achieved") and not (self.outcome.reason or "").strip():
            raise ValueError(f"an outcome of {known} gives a reason")
        return self


class ActionRationale(Record):
    """How one action could contribute to its subtask's objective.

    It applies over its action's interval and explains against the subtask
    whose action_refs include the action; it cites no grounding records."""

    action_ref: Ref
    criterion_keys: list[Key] = Field(default_factory=list)
    rationale: Claim[str]

    @model_validator(mode="after")
    def check(self) -> Self:
        _unique(self.criterion_keys, "criterion keys")
        return self


class Caption(StrictModel):
    text: NonEmptyText


class Annotation(StrictModel):
    """One clip's annotation: every field maps directly to its records."""

    entity_tracks: list[EntityTrack] = Field(default_factory=list)
    entity_kind: list[EntityKind] = Field(default_factory=list)
    environment: list[Environment] = Field(default_factory=list)
    domain: list[Domain] = Field(default_factory=list)
    activity_tags: list[ActivityTags] = Field(default_factory=list)
    entity_description: list[EntityDescription] = Field(default_factory=list)
    entity_condition: list[EntityCondition] = Field(default_factory=list)
    spatial_relations: list[SpatialRelation] = Field(default_factory=list)
    object_motion: list[ObjectMotion] = Field(default_factory=list)
    hand_contact: list[HandContact] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)
    lineage: list[Lineage] = Field(default_factory=list)
    hand_role: list[HandRole] = Field(default_factory=list)
    task_nodes: list[TaskNode] = Field(default_factory=list)
    outcome: list[Outcome] = Field(default_factory=list)
    action_rationale: list[ActionRationale] = Field(default_factory=list)
    caption: list[Caption] = Field(default_factory=list)

    def records(self, field: str) -> list[Record]:
        """The keyed records of one annotation field (not the caption)."""
        value = self.__dict__.get(field)
        if field == "caption" or not isinstance(value, list):
            raise KeyError(field)
        return [r for r in value if isinstance(r, Record)]


def active_time(node: TaskNode, annotation: Annotation) -> list[Interval]:
    """A task node's active intervals, which come from its actions.

    A subtask is active over the union of its actions' intervals and the task
    over the union of its subtasks'. A break shorter than ``INTERRUPTION_S`` is
    joined: it is not an interruption.
    """
    actions = {f"actions:{a.key}": a.interval for a in annotation.actions}
    nodes = [n for n in annotation.task_nodes if n.level == "subtask"]
    refs = [
        ref
        for n in (nodes if node.level == "task" else [node])
        for ref in n.action_refs or ()
    ]
    spans = sorted(
        (actions[ref] for ref in refs if ref in actions),
        key=lambda i: (i.start_s, i.end_s),
    )
    joined: list[Interval] = []
    for span in spans:
        if joined and span.start_s - joined[-1].end_s < INTERRUPTION_S - TOLERANCE_S:
            last = joined[-1]
            if span.end_s > last.end_s:
                joined[-1] = Interval(start_s=last.start_s, end_s=span.end_s)
        else:
            joined.append(span)
    return joined


def literal_values(alias: object) -> tuple[str, ...]:
    """Expand a ``Literal`` alias for prompts and documentation."""
    return tuple(str(v) for v in get_args(alias))

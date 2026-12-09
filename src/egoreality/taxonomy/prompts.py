"""Prompts for the seventeen-field taxonomy.

A call's prompt has three parts. ``SYSTEM`` is the same for every call, so a
provider can cache it with the video. The instructions hold each output field's
rules, written once per field so both call layouts send the same field text.
The context holds the accepted upstream records the call reads, by id.

Vocabularies are rendered from the models, so a prompt cannot drift from the
values validation accepts. The response schema is the record models minus the
properties tooling fills.
"""

import json
import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from pydantic import JsonValue, TypeAdapter

from egoreality.taxonomy import models as m
from egoreality.taxonomy.fields import (
    CAPTION_FIELD,
    FIELDS,
    CallSpec,
    call_inputs,
)
from egoreality.taxonomy.identity import TOOLING_PROPERTIES
from egoreality.taxonomy.records import Availability, Interval


def _values(alias: object) -> str:
    return ", ".join(m.literal_values(alias))


_VISIBILITY = _values(m.VisibilityValue)

SYSTEM = f"""You annotate egocentric (first-person) video for the EgoReality taxonomy. The wearer is the person whose head-mounted camera records the video. Each request names one or more taxonomy fields. Return only those fields, as JSON matching the response schema.

TIME
- Times are seconds on the source video's clock, the clock of the frame timestamp labels. The request states the clip's start and end; annotate only that span.
- An interval is {{start_s, end_s}} with end_s greater than start_s, inside the clip.

CLAIMS
A claim is {{availability, value, reason}}.
- known: value is set and the footage supports it. Give a reason only when the judgment needs explaining; otherwise use null, never an empty string.
- unknown: the property applies, but the footage does not settle it (ambiguous, too brief, conflicting cues).
- unobservable: the property applies, but it cannot be seen (hidden, out of frame, too dark, blurred).
- not_applicable: the property does not apply to this record.
- not_annotated: deliberately not assessed. Use it only where a field's rules allow it.
- out_of_vocabulary: the concept is clear, but no allowed value fits. The reason names the concept.
Every availability except known has value null and a reason that names the actual uncertainty. Never write an availability, such as "unknown", where a value belongs. Unknown is not false: never turn missing evidence into a negative value such as empty, dry, off or unmet.

EVIDENCE
evidence lists {{interval, observation, modality}}. The observation describes the visible cue (what is seen, where and when), not the label or an inferred explanation. modality is rgb. Evidence intervals lie inside the clip and, for a record with its own interval, overlap it.

KEYS AND REFERENCES
- A key is lowercase snake_case ([a-z0-9_], at most 100 characters), unique within its field, and descriptive, such as cup_001 or pour_water_into_cup_001.
- Never write id. Tooling sets every record's id to <field>:<key>.
- Reference another record by its exact id, such as entity_tracks:cup_001. Reference only records listed in CONTEXT, or records of this response where a field's rules say so. Never invent an id or point a reference at the wrong field. If a record you need does not exist, do not reference it; say what is missing in a reason or an observation.

THE WEARER
- The wearer is tracked as entity_tracks:main_agent and the wearer's two hands as entity_tracks:hand_left and entity_tracks:hand_right. Every reference to the wearer or a hand uses one of these ids. Tell the hands apart by the arm each belongs to, not only by where it is in the frame; hands can cross.
- Another part of the wearer's body is tracked only when the wearer uses it on something, such as a foot pushing a box; walking does not count.
- Other people are tracked as whole people. Their hands and other body parts are never tracked.

VIEW
- Directions are in the wearer's camera image: left, right, up and down as seen in the frame, and clockwise or counterclockwise as seen. They are not an object's own sides.
- Head or camera movement is not object motion. Judge motion against the background.

OBSERVATION, NOT ASSUMPTION
Annotate what the footage shows. Never infer private intent, unseen contact, hidden states, success or causation from what is typical for the activity. A missing record does not prove something did not happen."""


def _classes() -> str:
    groups: dict[str, list[str]] = {}
    for class_id, label, includes, group in m.CLASSES:
        groups.setdefault(group, []).append(f'{class_id} "{label}" ({includes})')
    return "\n".join(
        f"   - {group}: {'; '.join(items)}" for group, items in groups.items()
    )


def _attribute_values(alias: object) -> str:
    return ", ".join(
        f"{v} ({m.ATTRIBUTE_LABELS[v]})" if v in m.ATTRIBUTE_LABELS else v
        for v in m.literal_values(alias)
    )


def _states() -> str:
    return "; ".join(
        f"{prop}: {', '.join(states)}" for prop, states in m.CONDITION_STATES.items()
    )


def _relations() -> str:
    return "; ".join(
        f"{kind}: {', '.join(values)}" for kind, values in m.RELATIONS.items()
    )


FIELD_RULES: dict[str, str] = {
    "entity_tracks": f"""FIELD entity_tracks: a stable identity for every entity other fields may need to reference.
1. Always return the wearer as key main_agent (name "wearer") and the wearer's hands as hand_left (name "left hand") and hand_right (name "right hand"), each an individual track, even when rarely visible. Keys are assigned once and never change.
2. Track what the wearer touches, uses or works on, even by accident, including a tool held for the whole clip; things the wearer only looks at when the task needs them; containers whose contents change; the people the wearer interacts with; and the surfaces those things rest on or the wearer walks on. Track another part of the wearer's body only when the wearer uses it on something. Leave out things that are only in view, people in the background, and the room itself, which environment covers.
3. Keep one track per physical identity for the whole clip. An entity that leaves view and comes back keeps its key. When a small piece comes off an entity, the rest keeps its key and only the piece is a new track. When an entity splits into comparable parts, each part is a new track and the original ends at the split (destroyed_at_s). A new mixture or assembly is a new track; an entity that something is merged into keeps its track.
4. track_status is individual for a single entity. Use collection for a relevant group deliberately represented as one entity: distinct items handled together, such as dough balls, screws, peel strips, scraps or a pile of leaves, that form an identifiable source or destination of transfers, not merely items near each other. Material handled as an amount, such as a soil heap, a puddle or a scoop of powder, is one individual track, not a collection. The container is its own track: a screw tray and the screws in it are different tracks. Give a member its own individual track when it is handled separately at any point or needs its own annotation, such as screws inserted one at a time; the collection and its individually tracked members can coexist. Uncertain identity is never a reason for collection: when you lose track of which look-alike is which, its visibility value is unknown. inclusion_reason says why the group is a collection, where its membership ends, and its source or destination role when it has one; it is "" for an individual track.
5. created_at_s is when the entity comes into existence during the clip, such as a piece cut off or a mixture formed. destroyed_at_s is when it stops existing, such as a piece pressed into another entity, a sheet cut up with nothing left, or something used up. Use null when the entity already exists at the clip start, or still exists at its end. Leaving view is not destruction. A collection that starts to accumulate during the clip is created when its first member arrives. It keeps its key while members come and go, even down to one, and is destroyed only when the footage shows its last member leave; hiding or leaving view is not emptying. A group that forms again after being emptied is a new track. Taking a member from a group, or returning it, does not create or destroy that member.
6. visibility lists intervals in time order, without gaps or overlaps. It starts when the entity is first identified in the footage and runs to the end of its existence: destroyed_at_s, or the clip end. Record nothing before first identification. Start a new interval when the visibility value or cropped_by_frame changes; ignore occlusion shorter than 0.5 s. An interval's end_s is the first frame on which its state no longer holds.
7. value and cropped_by_frame are claims. value is one of: {_VISIBILITY}.
   - visible: some of the entity is directly in view. partially_occluded: another object blocks part of it. fully_occluded: it is in the camera's view but entirely hidden behind something, and the footage supports where it is. out_of_view: none of it is in the camera's view.
   - After first identification, any time the entity is not visible, partially occluded or fully occluded is out_of_view, with a reason.
   - Every out_of_view value, and every value or cropped_by_frame claim that is not known, has a reason that says why, such as "carried behind the wearer", "inside the closed bag" or "not in view". Check every visibility entry for this before returning.
   - When you lose track of which look-alike is which, value is unknown with a reason.
   - cropped_by_frame is true when some of the entity is visible but the frame edge cuts off part of it; an entity can be both partially occluded and cropped. It is not_applicable when value is out_of_view, with the reason "Out of view: nothing is in the frame to cut off.", and unknown for fully_occluded unless the footage establishes it.
   - The wearer is visible when a body part that clearly belongs to the wearer is in view, partially occluded when that part is partly blocked by an object, and out_of_view when none is in view; operating the camera alone does not make the wearer visible. An arm crossing the frame edge makes the wearer cropped. Hands are judged independently of the wearer.
   - A collection is visible while any identifiable portion is in view and out_of_view only when none of it is. Fewer members in view is not by itself occlusion or cropping.
8. evidence says when and where the entity is clearly seen and what identifies it.""",
    "entity_kind": f"""FIELD entity_kind: the broad type of each tracked entity, which follows its class.
1. Return one record for every entity_tracks record in CONTEXT, including both hands, with entity_ref, kind and evidence. Do not write key; tooling uses the entity's key.
2. kind is one of: {_values(m.EntityKindValue)}. Class comes first: take the entity's class_id from entity_description, in CONTEXT or in this same response. A known class fixes the kind:
   - agent: person, hand, body_part. main_agent and both hands are always agent.
   - place: floor, work_surface, shelf_rack, sink, even when the entity can be moved.
   - material_portion: liquid, granular_material.
   - physical_object: every other class except food.
3. food follows the footage. An amount of food handled as material is material_portion, even when formed into a shape: dough, dough balls, batter, peels, slices, chopped pieces, scraps and food waste. A whole natural item or finished food unit handled whole is physical_object: a whole fruit or vegetable, an egg, a bread roll, a biscuit. Packaging does not decide; it is its own entity.
4. When the class is not known, judge kind from the footage: agent is a person or a part of the wearer's body; physical_object a separate thing that can be moved or used, such as an unidentified tool; material_portion an amount of a material; place a surface or area things are put on or moved through. If the kind itself cannot be established, use unknown with a reason.
5. Every record has at least one evidence observation, with its interval, describing what the class and kind are based on.""",
    "entity_description": f"""FIELD entity_description: the class and visible attributes of each tracked entity.
1. Return one record for every entity_tracks record in CONTEXT, with entity_ref, class_id, attributes and evidence. Do not write key; tooling uses the entity's key.
2. class_id is the id of the most specific class that fits. Classes by group, as id "label" (includes):
{_classes()}
   The wearer (main_agent) and other people are person, the wearer's hands are hand, and another tracked part of the wearer's body is body_part. Use out_of_vocabulary only when no class fits, naming the item in reason; never when a listed class covers it. Use unknown when the identity is unclear.
3. Class boundaries:
   - A specific class comes before product_part: a removable lid is lid, a cable is cord, a drawer is door_drawer, and a screw, nut or bolt is fastener, even as part of a larger product. product_part is an identifiable component with no more specific class, such as a battery, a back cover, a frame rail or a chair seat during assembly. raw_stock is material supplied for further fabrication, such as stock sheets, rods, pipes and planks, even when already shaped. A complete item takes its own class: an assembled chair is furniture. Keep the class the same for the whole track.
   - Tools by designed type, not where they are or how they are used at the moment. Manual edged cutting tools (knives, scissors, box cutters, axes, hatchets, saws, peelers) are cutting_tool, but a grater stays kitchen_utensil and a sponge cleaning_tool. Handheld power tools (angle grinders, drills, powered saws) and digging or striking tools (trowels, hoes, shovels, hammers) are other_tool, even when they cut. machine is a stationary machine or appliance; a handheld tool resting on a bench is not a machine.
   - Containers by what they are, not whether they are open or lidded: a bottle stays bottle uncapped; boxes, jars and cartons stay box_container when open; tubs, buckets, trays and baskets stay open_container with a lid. Recognizable plates, cups and cookware keep their class. For an ambiguous dish, a continuous basin-like interior is bowl, including a shallow bowl; a broad flat platform with a shallow rim is open_container. Curved corners alone do not make a tray a bowl. Use unknown when the footage cannot tell.
   - floor is the floor or ground of the place, including stairs and outdoor ground. work_surface is a table, counter, workbench or purpose-built work surface such as a cutting board, ironing board or work mat, even on the floor. Furniture clearly used as the supporting work surface at any point is work_surface for its whole track, such as a bed a duvet is folded on; assembling or repairing it, or touching it in passing, does not count. Other things keep their class: a cloth under a project is not a work surface. Loose material on the ground, such as a soil pile, is its own granular_material entity.
   - Loose stones, rocks and clods are granular_material. A stone worktop or wall keeps its own class.
   - Paper towels and tissues are paper; textile cloths are fabric, even when thrown away after use.
   - Waste takes the class of what it is: food scraps stay food. Use unknown when that cannot be established.
4. attributes has fixed keys, each a claim. Values come only from each list, written exactly as listed; never write a value of your own.
   - color: the smallest set of up to three colors that together cover roughly 80% of the entity's own surface, judged over clear views across the clip, and for a collection over the whole group. Values: {_attribute_values(m.Color)}. Count paint, dye and print by the area they cover: a small floral border on a white plate adds no color, but a blue print over half the plate does. Leave out dirt, residue, contents and reflections. Use multicolored alone when three colors cannot cover about 80%; never list it with another value. Pale and dark tints take their base hue. With no visible hue, choose black, grey or white by lightness, allowing for the lighting. Off-white is white; cream, ivory, tan and khaki are beige; gold and brass are yellow; maroon and burgundy are red; navy is blue; copper and bronze are brown; teal and turquoise are blue or green, whichever they look closer to. silver is a silver-colored metallic look, such as stainless steel; judge the look, not the material. transparent covers see-through and translucent material: clear material is transparent alone, tinted material adds its tint (transparent and green for green translucent plastic), and transparent does not count toward the three colors. Do not list two colors to hedge. Color is never out_of_vocabulary; use unknown with a reason when lighting, blur, occlusion or dirt prevents a judgment.
   - material: the materials of the entity's distinct exposed parts, such as its blade, handle, body or frame, across representative views. Values: {_attribute_values(m.Material)}. paper includes cardboard; fabric includes woven or knitted textiles such as wool and velvet; stone includes concrete; ceramic includes fired tiles and bricks; plant_fiber is non-textile plant fiber such as cane, rattan, wicker or straw; wood includes bamboo-like stock; plaster includes gypsum; asphalt is bituminous surfacing; soil is earth; silicone is separate from rubber when the footage supports it. List a material only when the footage tells it apart from plausible alternatives; shine, transparency or thickness alone usually do not, so a plain white plate that could be plastic or ceramic is unknown. Never infer a material from the class, the name or how such things are usually made: recognizing a sponge, battery or scrubber does not establish its material. Leave out hidden internals and small fittings and labels; a separately tracked part gets its own material. A partial list is fine: a knife with a clearly metal blade and an unclear handle is known ["metal"], with the handle explained in evidence. When no listed material is supported but an established material is not listed, use out_of_vocabulary with a reason naming it; when none can be established, use unknown.
   - size: one value for the largest supported longest overall dimension of the entity during its tracked lifetime in the clip: tiny is under 5 cm, one_hand 5 cm to under 25 cm, two_hands 25 to 50 cm inclusive, larger over 50 cm. Use a reliable scale, usually the wearer's hand, which is approximate. Another moment of the clip can show the full extent of a partly visible entity. A collection's size is the group's overall extent, not one member's; a cloth being unfolded takes its largest extent. Judge physical dimensions, not weight or the number of hands used. Size is never out_of_vocabulary; use unknown with a reason when the scale or extent cannot be established or the estimate straddles a cutoff.
   - markings (optional): a list of the distinct patterns or printing that tell look-alikes apart. Values: {_attribute_values(m.Marking)}. dots are repeated dots or spots, woven a visible weave, perforated a pattern of holes, embossed a raised or recessed design, studded a pattern of attached protrusions. Judge the visible pattern, not how it was made; a single functional opening is not perforated. Give every marking that applies: an embossed logo is both logo and embossed. Use printed only for a printed pattern none of stripes, checks, floral, dots, text or logo describes. Give markings only when at least one listed marking is visible, and then list it; when the entity has none, leave the markings key out. A known markings is never an empty list []. When an established marking fits no listed value, use out_of_vocabulary with a reason.
5. The keys to give follow the entity's kind, which its class fixes (see entity_kind). A physical_object gives color, material and size; a food, plant or animal object gives material not_applicable, with a reason such as "Material is not assessed for food items." A material_portion gives color and size and no material key, food portions included. A place gives color and markings when they are visible, material when it applies, and never size. An agent, a person or one of the wearer's body parts, gives no attributes: attributes is {{}}, with no keys and no not_applicable claims, and its clothing is its own entity. Leave out keys that do not apply instead of writing them as not_applicable, except a food, plant or animal object's material. A required key is always present, but it need not be known. Every attribute claim that is not known has a reason, never null: a not_applicable claim says why the attribute does not apply, and an unknown claim says what cannot be told, such as "The footage does not show whether it is glass or clear plastic." A known claim has a value, and a known color, material or markings lists at least one value. Check every attribute claim for this before returning.
6. Record only what is visible: no hidden properties such as weight, temperature or unseen contents, and no states that change during the clip, such as open, wet or folded; those belong to entity_condition.
7. Every record has at least one evidence observation, with its interval, describing what the class and attributes are based on.""",
    "environment": f"""FIELD environment: where the activity takes place.
1. Return one record for each place interval, usually a single record covering the whole clip. Intervals are in time order, do not overlap and cover the clip. Start a new record when the wearer moves to a different place, including from indoors to outdoors, not when the camera turns to another part of the same place.
2. Judge indoor_outdoor, setting and room_area independently: none proves another, and a room can be known while the setting is unknown.
3. indoor_outdoor is one of: {_values(m.IndoorOutdoor)}. indoor is enclosed, such as a garage with its door open; outdoor is open to the sky. mixed is only for a covered, largely open-sided workspace, or work that occupies both sides of an indoor/outdoor threshold at the same time. Walking through a doorway is two records, not mixed, and mixed never means that you cannot tell.
4. setting is one of: {_values(m.Setting)}. Weigh all five on the scene evidence; it is not a choice between home and workplace. A workstation, a domestic-looking object or an open field alone does not establish a setting.
5. room_area is one of: {_values(m.RoomArea)}. Describe the physical place, not the work done there: washing dishes does not make a kitchen. An outdoor wash area is laundry_area (which includes utility and wash areas), balcony (which includes terraces) or yard only when the space itself shows it. Potting or planting alone does not make a garden, and bare ground alone does not make a farm. Use not_applicable inside a vehicle.
6. A known value needs enough scene context to rule out plausible alternatives. A bed, sofa, stove, workbench, crop rows or uniforms are evidence to weigh, not proof; a partly visible room can still be recognized. The activity alone does not establish the place. Use unknown with a reason when the evidence is insufficient, and out_of_vocabulary with a reason naming the place when it is clear but not listed.
7. Each record has at least one evidence observation describing the scene cues that are seen.""",
    "domain": f"""FIELD domain: the kinds of work the clip shows, by their purpose.
1. Return exactly one record for the clip, with domains and at least one evidence observation describing the work that is seen.
2. domains lists one or more of: {_values(m.DomainValue)}. Each value is a distinct goal the observed activity supports; goals may overlap in time and need not be completed on camera. Several values are never alternative guesses, or labels for intermediate steps. Location alone does not establish a domain; a kitchen alone does not establish food_preparation.
3. A step takes the purpose it serves. Disassembly and reassembly alone add no domain and do not establish an unseen cleaning or repair goal. Wiping a utensil while cooking does not add cleaning; cooking followed by a separate washing-up is food_preparation and cleaning.
4. Boundaries between domains:
   - repair_maintenance: assembling ready-made parts into a usable item, such as flat-pack furniture or a chair; installing equipment; restoring or maintaining how something works.
   - cleaning: cleaning any object or space, including equipment. Taking a fan apart to clean its blades is cleaning only.
   - craft: making an item by hand from materials, including furniture from raw stock, unless an established production workflow makes it manufacturing.
   - construction: structural building work. It comes before repair_maintenance for the same goal.
   - manufacturing: only when the footage establishes a production workflow for products; a workstation, a batch or repeated units alone are not enough. For one goal, give manufacturing or the activity's own domain, such as craft or food_preparation, never both.
   - home_organization: arranging, storing and tidying. Assembling a shelf is not organization because the shelf will later store things.
   - leisure_games: card games, toys and exercise equipment.
5. Use unknown when the purpose cannot be established, and out_of_vocabulary with the work named in reason when it is clear but no value covers it.""",
    "activity_tags": f"""FIELD activity_tags: what the wearer is broadly doing over time.
1. Return records whose intervals are in time order, do not overlap and together cover the whole clip. Start a new record when the set of tags changes.
2. tags lists every one of these that holds throughout the interval: {_values(m.ActivityTag)}. Several can hold at once, such as object_interaction during communication. camera_setup means adjusting or positioning the camera itself.
3. Stillness alone is not waiting or observation_or_inspection. Waiting needs a visible cue that the wearer is waiting for something; inspection needs visible looking at, turning over or checking something.
4. Every span is reviewed. Use unknown, with a reason, for a span whose activity cannot be told; never not_annotated.
5. Each record has at least one evidence observation describing what is seen.""",
    "entity_condition": f"""FIELD entity_condition: timelines of entity states. Each record is one property of one entity over one interval.
1. property and its states: {_states()}.
2. Record a property for an entity when the activity uses or changes it. For each entity and property, give records in time order, starting a new record when the state changes. The interval covers the time the state is seen; for a single glance use a short interval around that moment.
3. inspected_region is required: the part of the entity the assessment applies to, not where the camera looked. It is one of {_values(m.ConditionRegion)}, or null.
   - shape, contents_presence, openness and activation describe the whole entity: their region is always whole, even when the state is unknown.
   - integrity, surface_residue and moisture take the one region the evidence supports. Use whole only when the evidence covers the whole entity: seeing the top of a plate dry does not show the whole plate is dry, so that record is top. Use multiple_regions for one assessment over several regions but not the whole entity; never add up regions seen at different times. Different states on different regions are separate records.
   - top, bottom and side follow the entity's natural upright, otherwise physical up during the interval, not image up. edge is a rim, lip or corner. handle, working_end (the part of a tool that does its work, such as a blade or tip) and interior (an inside surface) each name one functional region.
   - Use null when the region cannot be established, or no value expresses it without widening the claim, such as only the tip of a handle being wet; say why in evidence.
   Every record has at least one evidence observation over the condition's interval.
4. Unknown is not empty, dry or off. Use unknown or unobservable when the state cannot be seen. dry_verified needs a clear view that the surface is dry; no visible moisture alone is not enough.
5. separated means the entity is in pieces or parts that have come apart; it is not automatically damage. contents_presence says only whether a container holds anything. Identify the contents themselves as entities with inside relations, not here. Record no temperature or quantity.""",
    "spatial_relations": f"""FIELD spatial_relations: positive pairwise spatial states between tracked entities.
1. relation_type and its relations: {_relations()}.
   - inside (dough in the bowl), on (a plate on the scale), supported_by (a broom leaning on a wall), attached_to (a label on a jar), touching (two dough balls side by side), next_to (right beside it, not touching), part_of (a drawer's handle).
   - inside means the subject occupies a container's interior, including a shallow tray or dish, even when not fully below the rim; on means it rests on a supporting surface without occupying an interior. The configuration decides, not the class: a mango in a fruit dish is inside it, a fan on a chair seat is on it.
   - attached_to holds while a physical connection still joins the two, including a fitting being loosened; end it when the connection is released and record what holds then. A lid simply resting on a pot is on it; one joined by a hinge or fastening is attached_to. Support, containment or contact alone is not attachment.
   - left_of, right_of, above, below: where the subject appears relative to the object in the camera view. parallel_to, perpendicular_to, oblique_to: how the named features' directions compare. faces_toward, faces_away_from: where the subject's named front points. centered_on: the subject's center is over the object's center; collinear_with: the features lie on one line; aligned_with: the features' edges or axes line up.
2. Record only relations that hold; never record a relation's absence (there is no no_contact). Record a relation that holds both ways, such as touching, next_to or parallel_to, once, from either side. For the wearer (main_agent), record only what the wearer is on or in, such as sitting on a chair. Ignore insignificant changes shorter than 0.5 s, but never to drop a distinct touch or to bridge a real release. End the interval when either entity leaves the frame. When an obscured rim or connection prevents a judgment, use unknown with a reason rather than forcing a relation.
3. Hand contact: for every period a hand touches a thing, return one record with subject_ref the hand, relation_type topological_functional and relation touching. Contact by a worn glove or similar hand covering is the hand's contact. Contact through a held cloth or tool, or a tool attached to the hand, is not hand contact with what the cloth or tool touches. The record runs from first contact until the hand lets go; a release, even a brief one, ends it, and so does a change in either contact region or in how the hand touches, such as a hold turning into a press or a pinch becoming a wrap. Keep every separately observable touch, however short, with its actual interval; do not stretch it to 0.5 s. Several taps are separate records. A later call gives each of these records one contact type and one grasp, so do not miss short touches and do not merge separate touches.
4. Also record placements and containment (on, inside, supported_by), and attachments and parts the activity uses or changes. Record directional, orientation and alignment relations only for pairs the wearer brings together or works with relative to each other, such as a portion and the plate it is set on, a lid and its jar, or a cloth lined up with a table edge; not for every pair in view. Pick the relation that says the most: a plate on the scale is on it, not also touching it.
5. Contact, containment and support need physical evidence; image overlap alone is not enough.
6. left_of means the subject appears left of the object in the frame. Split or end a directional record when the relation changes in the view, even through camera movement.
7. subject_contact_region and object_contact_region appear in every record. Each gives that participant's own touching region, from the list for that participant:
   - A hand: fingers_only when only fingers touch (the thumb counts as a finger); palm_involved when any of the palm touches, such as a flat palm under a plate. Do not assume fingers_only when palm contact cannot be ruled out.
   - Any other entity: handle; working_end, the part of a tool that does its work, such as a blade, axe head, tip or grinding disc (a container's tip is not one); interior, an inside surface actually touched (containment alone is not contact); edge for contact on a rim, lip or corner only; multiple_regions for contact across distinct parts at once, such as handle and working end, or across several faces or wrapped around a curved surface, such as a hand around a ball; otherwise top, bottom or side for one surface. Contact within one functional region is handle, working_end or interior even when several of its faces are touched. A plate on a counter has plate bottom and counter top.
   - top, bottom and side follow the object's natural upright when it has one, even when it turns; otherwise physical up during the interval, not image up. Regions touched one after another are not multiple_regions; split the record where the region changes.
   A region that cannot be seen is unobservable; one that cannot be told, including when the orientation cannot be established, is unknown; one that is clear but has no listed value is out_of_vocabulary; each with a reason. Use not_applicable when the relation does not describe contact, including every non-topological relation, with a reason such as "The next_to relation does not describe a contact interface."
8. subject_feature and object_feature name the geometry compared, such as long edge, handle axis or front face. Give them only for relative_orientation and alignment, and omit them otherwise.
9. One record per subject, object and relation at a time; split it when the relation changes. Every record has at least one evidence observation, with its interval, describing what is seen.""",
    "object_motion": f"""FIELD object_motion: motions of tracked entities, as seen in the camera image. Each record is one independently timed motion of one entity, with one type and one direction.
1. Record motion of things the activity moves, and stationary holds that matter, such as a board kept steady while it is sawn. Record a hand's own motion only when it matters without an object, such as a press or a wave.
2. A record's interval is one continuous span over which its type and direction stay the same, apart from back-and-forth episodes (rule 6). Start at the first frame that supports it; end it when the motion stops, its type or direction changes, the entity leaves the frame, or the clip ends. When the motion goes on with a changed direction, start a new record at that moment. Ignore changes shorter than 0.5 s. Separate episodes are separate records; never bridge a gap.
3. Motions that happen at the same time are separate records whose intervals may overlap. An object that changes place and turns at the same time gets a translate record and a rotate record. When a block translates right from 10 to 18 s and also rotates clockwise from 13 to 15 s, return one translate record for 10-18 s and one rotate record for 13-15 s; do not split the translation where the rotation starts or stops.
4. type is one value: {_values(m.MotionType)}.
   - translate: the entity changes place, including lifting, lowering, pushing, pulling and sliding it.
   - rotate: it changes orientation, turning or tipping around an axis or pivot, such as tilting to pour.
   - deform: it changes shape, such as pressed flat or torn.
   - falling: it drops without support. Do not add a translate record for the same drop; a rotation while it falls is its own record.
   - stationary: held steady while worked on, only when that matters. Never record stationary for an entity over a time it is moving, and do not record stationary just because no motion is recorded.
5. direction is one value: {_values(m.MotionDirection)}, in the camera image: left, right, up and down follow the image axes, even on rotated or upside-down footage, and clockwise or counterclockwise follow the rotation as seen.
   - translate and falling: left, right, up or down when the footage supports it. A clearly established motion purely toward or away from the camera is out_of_vocabulary; when motion in depth is not established, use unknown. Never turn toward or away into down or up.
   - rotate: clockwise or counterclockwise when the turn's direction in the image is established; not_applicable when the rotation has no meaningful clockwise or counterclockwise in the view, such as a clear out-of-plane flip; unknown or unobservable when the direction cannot be established. Uncertainty is not not_applicable.
   - stationary: not_applicable. deform: a listed direction only when it meaningfully describes the deformation, otherwise not_applicable.
   Every type or direction claim that is not known has value null and a reason, such as "Deforming in place has no direction."
6. A continuous back-and-forth episode, such as scrubbing or sawing, is one record with direction not_applicable and a reason naming the back-and-forth motion, even when it drifts gradually; do not split it at each reversal. Choose the type from the motion: translate for back-and-forth displacement, rotate for turning back and forth. Add a separate translate record only when the entity is also carried somewhere, such as a tool still oscillating while it is carried to another workstation, not for the gradual drift of the strokes.
7. Camera movement alone is not motion. Judge motion against the background.
8. Every record has at least one evidence observation describing what is seen, with timestamps supporting the motion over the record's interval.""",
    "hand_contact": f"""FIELD hand_contact: the contact type and grasp of each hand's touching relation.
1. CONTEXT lists the touching relations whose subject is a hand; they are the parents. Return exactly one record per parent, referencing it in spatial_relation_ref. A record has no interval of its own: it applies over its parent's interval. The hand, the object and the contact regions come from the parent; do not restate them.
2. The parents are already split where the contact type or grasp changes, so classify the one contact that holds over each parent's interval, even a brief or accidental touch.
3. Describe contact by the hand, including a worn glove or similar hand covering: a gloved hand gripping a grinder is grasping the grinder. A hand gripping a cloth is grasping the cloth; the cloth sliding over a table is not hand contact with the table.
4. contact_type is one value when known: the first of these that applies, in this order: {_values(m.ContactType)}. Grasping while pressing is grasping. The order chooses among types at the same time only.
   - grasping: the fingers close around or onto the entity, including carrying a tray by gripping its rims.
   - supporting: holds it up from below without the fingers closing, such as a plate on a flat palm.
   - pressing: pushes into it. Choose it only with visible evidence of pushing; the force of any touch is not enough.
   - sliding: the hand's contacting surface moves along the entity's surface, such as wiping a table. A held tool sliding while the hand moves is not the hand sliding.
   - tapping: a brief touch followed by immediate withdrawal, with no sustained push or movement along the surface. A brief touch with visible pushing is pressing.
   - resting_contact: lies on it without pushing or holding, such as fingers resting on a bowl rim.
   - other_visible_contact only for a clearly seen contact no type fits; its reason says what the contact is. Never use it for uncertainty.
   Classify from what the footage shows, not from the activity's name. A contact_type claim that is not known has value null.
5. grasp_type is one of: {_values(m.GraspType)}. Check hook first, then tell pinch from wrap, from the hand's configuration rather than the object's shape.
   - hook: fingers hooked around or over the object without the thumb opposing them, as when carrying a bag by its handle; the palm may touch.
   - pinch: the thumb opposes one or more fingers, with no palm contact with the object.
   - wrap: the fingers close around the object with palm contact. Palm contact alone is not a wrap.
   - other_visible_grasp only for a clearly seen grasp none of these fit, with a reason saying what it is.
   A known grasp_type needs contact_type grasping. When contact_type is known and not grasping, grasp_type is not_applicable, with a reason such as "The fingertips rest on the rim without grasping it." Use unobservable when the grip cannot be seen and unknown when it cannot be classified; uncertain contact is not automatically a non-grasp.
6. When the hand is hidden for a parent, give contact_type and grasp_type unobservable.
7. Every record has at least one evidence observation, with its interval, describing the contact itself, such as "the thumb and index-finger pads close on opposite sides of the handle while the palm stays clear".""",
    "actions": f"""FIELD actions: the observable operations in the clip, each with its reset assessment.
Coverage:
1. Walk the clip from its first frame to its last in windows of about 5 s. For each window, list every hand action seen before writing records; short actions under 1 s count, such as picking up, putting down or pushing something back into place. Do not skip the first or last seconds. Actions may cover activity that the spatial relations and motion records missed.
2. One action is one observable operation on one focal target. Start a new action when the operation or the focal target changes. Repeated strokes of the same operation on the same target are one action, and brief pauses do not split it: several wipes of one fan blade, or several strokes smoothing a duvet, are one action. Incidental grip adjustments and preparatory reaches belong to the operation they serve.
3. A continuous transfer is one action: picking up, carrying and placing are its phases, not separate actions. It runs from taking the object until releasing it or until a distinct operation starts on it, and it can begin with the object already in hand. Picking up a mug, scrubbing it and putting it down is three actions: a transfer that ends when scrubbing starts, the scrub, and a transfer that starts when the mug moves toward its destination and ends at release. Each completed scoop-and-delivery is its own transfer, even with the same source and destination. A reach that fetches something from elsewhere is part of that fetching transfer. Switching tools starts a new action when work resumes with the new tool; putting the old tool down and fetching the new one are their own transfers.
4. Only independent operations at the same time are separate, overlapping actions, such as each hand doing its own task. A hand steadying a mug while the other scrubs it is part of the scrubbing action; different hand movements alone do not make different actions. In most clips something is happening at every moment, so each action usually starts where the previous one ended; leave a gap only when the wearer really does nothing.
5. Use the touching relations in CONTEXT as boundary cues: a hand's contact usually starts near the start of a pick up or grasp and ends near a place or release. A contact change with no action near it means an action is missing.
Fields:
6. description: one plain sentence naming the operation and what it acts on. Name the specific part or material handled, never just "operate the machine".
7. participants: every tracked entity involved, each with a role ({_values(m.ParticipantRole)}). actor is who performs the action; target is what is acted on, including where it comes from or goes to, such as the bowl dough is scooped from; tool is what the actor holds or operates to act on the target. When a member moves to or from a collection, the member and the source or destination collections are all targets, and the description says which is which; record the transfer once. The surface or place where the work happens is not a participant.
8. reset_assessment classifies the action's relevant observed effects, including accidental ones, using the action, the scene and general physical knowledge; no footage of a reset is needed.
   - reversibility ({_values(m.Reversibility)}): reversible when the relevant effects are only changes of configuration, or leave no lasting change: position, orientation, open or closed, fastened or unfastened, an intact object moved into or out of a container, or loose material moved or rearranged without changing it. irreversible when they include a material change: coating or applying material, removing residue or material, using material up, cutting, breaking, fusing or permanently reshaping. A material change outweighs the configuration changes that come with it: moving a glove while accidentally cutting it is irreversible. Do not infer a material change from the action's name: pouring, rinsing, soaping or mixing is irreversible only when the material effect, such as residue removed or soap applied to a sponge, is established. Applied glue counts whether or not it has cured. The label classifies the change; it does not claim the change can or cannot physically be undone.
   - initial_state: the setup before the action that restoration is described against, such as "The zipper is open halfway."; not a narration of the action.
   - conditions: one or more statements of what would count as restored and the assumptions the label relies on, such as "Restoration means the slider is at its original halfway-open position." and "The zipper teeth and slider remain undamaged." Describe a state, never an instruction such as "open the zipper again". Never leave out an observed material effect to make the label reversible.
   - Use unknown, with a reason, when an unresolved premise could change the label, such as whether a part was only moved or also broken.
9. Every action has at least one evidence observation, with its interval, describing what is seen rather than restating the description.""",
    "lineage": f"""FIELD lineage: the physical origin of entities that come from other tracked entities.
1. Each record is one derivation: one resulting entity from one or more sources, with result_entity_ref, source_entity_refs, relation and evidence. A result can have several records, such as a piece split from a ball that later has another piece pressed into it, or two separate pours from the same source into one mixture. Never record the same derivation twice. Return [] when no tracked entity comes from another.
2. relation is one of: {_values(m.LineageRelation)}.
   - split_from: the result is a piece separated from one source, such as a slice cut from bread. When a small piece comes off, the source keeps existing; when the source splits into comparable parts, each part is a new entity and the source ends at the split.
   - merged_from: the result is formed by combining sources, such as a mixture or an assembly. The result may be an entity that existed before and keeps its identity, such as a piece pressed into an existing ball; then list only the pieces merged into it. A new mixture lists all its sources.
   - derived_from: the result comes from its sources in another physical way, such as juice pressed from a fruit.
3. Lineage carries no time of its own. A result the event creates has created_at_s on its track, and a source that stops existing has destroyed_at_s on its track; the tracks in CONTEXT show these times. A later merge into an existing result does not change when the result was created. A source cannot take part after it stops existing. Evidence covers the derivation itself.
4. Record lineage only between distinct tracked entities when the footage shows or clearly establishes the origin. Every record has at least one evidence observation of the derivation, describing what is seen. Two sightings of the same identity are not lineage. A resulting piece can be intact.
5. Actions and conditions in CONTEXT help find transformations, but the footage must show the physical origin.
6. A member entering or leaving a collection is a change of membership, not lineage: a screw taken from a tray was not split from it. Forming, emptying or refilling a collection creates no split_from or merged_from record.""",
    "hand_role": f"""FIELD hand_role: what each hand contributes to each action.
1. Each record has action_ref, hand_ref (entity_tracks:hand_left or entity_tracks:hand_right), interval, role, coordination and evidence. The interval lies inside the action's. evidence has at least one observation describing what the hand is seen doing.
2. For every action, give records for each hand that contributes, over the part of the action where it contributes. A hand contributes when it performs or supports the action's operation: using a tool, steadying a support or carrying a relevant object, even when it does not move. Touch alone, even accidental, is not contribution, and a hand holding an unrelated object gets no record. If a hand clearly takes part but its role cannot be told, give role unknown with a reason. If it cannot be seen whether a hand takes part at all, give that hand no record.
3. Split a record when the role or coordination changes; coordination can change within one action.
4. role is one of: {_values(m.HandRoleValue)}. Judge the hand's contribution to this action, not its movement alone.
   - manipulator: performs or actively assists the action's operation, directly on the target or through a tool, such as the hand scrubbing a plate with a sponge, even when the plate stays still. In a pick up, placement or carry, the hand doing that movement is the manipulator, and both hands are when they do it together.
   - holder: supports, steadies or carries a relevant object without performing the operation, such as the hand steadying the plate while the other scrubs. A hand steadying a bowl stays a holder for stirring even when the bowl moves as the wearer walks.
   - receiver: takes control of an object passed from another hand or person, during the receiving only; afterwards, judge its new contribution and split the record.
5. coordination describes this action's interaction, judged from what each hand is seen contributing, not from whether their roles match. It is one of: {_values(m.Coordination)}. When several fit, take the first that applies in this order:
   1. multi_agent: another person contributes to the same interaction with the wearer, including passing something between them. Someone nearby or doing unrelated work does not count.
   2. handoff: an object passes from one of the wearer's hands to the other, and holding or controlling it shifts from one to the other, even though both hands briefly hold it.
   3. bimanual: both of the wearer's hands contribute to the same interaction at the same time, such as one steadying a bowl, even motionless, while the other stirs, or both lifting a box.
   4. unimanual: exactly one hand contributes, and the footage shows the other does not.
   Two hands doing unrelated actions do not make either action bimanual. Where both hands' records for one action overlap, they give the same coordination and it is not unimanual; a bimanual record has a record for the other hand at the same time. If the footage cannot tell which value applies, including whether the second hand takes part, use unknown with a reason; never default to unimanual.""",
    "task_nodes": """FIELD task_nodes: the clip's task and its subtasks, each with one objective and its completion criteria.
1. Return exactly one record with level task and one or more with level subtask. A clip with a single action still has one task and one subtask.
2. Every subtask belongs to the task, so the task lists neither subtasks nor actions: its action_refs is null.
3. Each subtask's action_refs lists the actions that do its work. Each action in CONTEXT belongs to at most one subtask. Leave out of every subtask only an action that serves none of their objectives, such as an unrelated adjustment of the camera; it then gets no rationale.
4. Use one subtask per object or batch worked on, finished or not, and separate subtasks for stages with distinct intermediate objectives, such as the stages of assembling a shelf. An action at a boundary belongs to the subtask whose objective it advances. A node's active time is not written: it comes from its actions.
5. description says what the node's work is, in plain words.
6. objective is the single result the node aims at, stated as a desired end state rather than an activity: "The soil between the rows is broken up.", not "Work the soil." No objective is supplied here: infer it from the supported activity and context; how other finished items were treated can support it but is not proof. It needs evidence that the wearer is working toward the result, not that the result was reached, and evidence of an operation is not evidence of its result: seeing scrubbing does not by itself make a clean surface the objective. Do not change the objective or leave out a requirement to fit how the item ended up. Use unknown when the footage supports no objective; activity context alone does not substitute. An unknown objective has no criteria: give [].
7. criteria are required for a known objective: one check per required end-state property, covering every requirement of the objective and nothing merely nice to have. Each has a key unique within the node (such as edges_aligned), a description of a visible end state written as object, state, and location or required condition where relevant, such as "The mug rests on the left counter without hand support.", and a source. The source says why this end state is a requirement of the node's objective: name the specific behaviour seen, such as purposeful positioning, repeated attempts or corrections, and how it shows the state is required, such as, if observed, "The wearer smooths and re-aligns the edges twice before setting the cloth down, so aligned edges are part of folding it neatly, not an incidental result." Merely reporting a result or its causal sequence is insufficient unless the described behaviour also supports why that state belongs to the objective; do not make every incidental result a criterion, and do not infer requirements from hidden intentions or from what is typical for the activity. Describe a state one could see, not the action: "the screw is turned" is not a criterion, "the screw head is flush with the surface" is. A criterion stays valid when the wearer fails to reach it; write what completing the objective requires, not how the clip happened to end.
8. evidence has at least one observation describing what is seen that supports the grouping and the objective.""",
    "outcome": f"""FIELD outcome: an assessment of every task node's objective against its criteria.
1. Return one record per task_nodes record in CONTEXT, with target_ref, criteria_result and outcome. Do not write key; tooling derives it.
2. Assess each node at the end of its observed work, or at the clip end if it is still active. criteria_result has exactly one entry per criterion of the node, by criterion_key. The objective and criteria are fixed: do not change, add or reinterpret them to fit the result.
3. result is one of: {_values(m.CriterionResultValue)}.
   - met: the footage shows the required state at the assessment time; evidence names when it is seen.
   - unmet: the footage shows the state was not reached; evidence names what is seen instead.
   - unknown: the evidence cannot establish the check, such as an obscured surface or joint. It is never unmet or evidence of failure.
   reason explains every result.
4. outcome is one of: {_values(m.OutcomeValue)}. Take the first that applies, in this order:
   1. achieved: the objective is known, the node has at least one criterion, and every criterion is met at the assessment time. Every criterion met is always achieved, even when work on the node goes on; continued adjustment of a result already achieved does not make it ongoing.
   2. ongoing: incomplete work on the node continues at the clip end, including after resuming from a disruption. An unmet criterion during ongoing work is not failure.
   3. interrupted: an outside event, such as another person or a disruption, clearly stopped incomplete work and it did not resume.
   4. failed: positive evidence shows the attempt failed for good: the objective became impossible, or the work definitively ended with every criterion unmet. Missing or unknown results do not show this.
   5. partial: the work stopped or moved on with some criteria met and some unmet, without an established failure or interruption. An abandoned attempt with some requirements met can be partial.
   Otherwise the outcome is unknown, with a reason. Unknown criterion results do not block ongoing or interrupted when the state of the work is clear. A brief pause, or a gap between the node's actions, is not an interruption by itself, and the clip end alone never establishes failed or interrupted. Give a reason for every outcome except achieved.
   When the node's objective in CONTEXT is not known, there is no target to judge against: outcome is unknown, with a reason such as "The node's objective is unknown, so its achievement cannot be judged." This holds even when the work visibly stopped or went on; never give failed, partial, interrupted or ongoing for such a node.
5. Assess the task against its own criteria; it is not achieved only because its subtasks are.""",
    "action_rationale": """FIELD action_rationale: how each action could contribute to its subtask's objective.
1. Return exactly one record for each action listed in a subtask's action_refs, with action_ref, criterion_keys and rationale. An action in no subtask gets no record. Do not write key; tooling takes it from the action. The record has no interval of its own: it applies over the action's interval.
2. The objective is that of the subtask whose action_refs include the action.
3. rationale explains how the observed action could advance that objective under the observed conditions, as a qualified explanation of a physical mechanism or benefit, such as "Keeping the open bowl upright while carrying it likely helps retain the liquid." Never claim the wearer's private intent, that the action was the best choice, or that the objective was achieved. Use unknown, with a reason, when no contribution is supported.
4. criterion_keys lists at least one key of that subtask's criteria that the action contributes to. When the subtask's objective is unknown it has no criteria: criterion_keys is [] and rationale is unknown with a reason.
5. Write the rationale from the footage and the CONTEXT records, preferably observations from entity_condition, spatial_relations, object_motion or hand_contact. The record cites no records.""",
    CAPTION_FIELD: """FIELD caption: one readable narrative of the clip.
1. Return a list with exactly one record {text}.
2. Write a chronological account of the whole clip in plain present tense, about 80 to 200 words, referring to the wearer as "the wearer".
3. Draw on the video and the CONTEXT annotations, choosing what makes a coherent narrative; the annotations are not a checklist to repeat.
4. Keep what was seen distinct from what was inferred: state observations plainly and present objectives and rationale as likely, not certain. Keep the uncertainty the annotations record, and describe unfinished work as unfinished.
5. Never describe a reset or repetition as having happened when it was only assessed as possible.
6. Do not mention keys, ids, field names or availability values.""",
}


@dataclass(frozen=True)
class CallPrompt:
    call: str
    outputs: tuple[str, ...]
    system: str
    instructions: str
    context: str
    response_schema: dict[str, JsonValue]

    @property
    def user(self) -> str:
        return f"{self.instructions}\n\nCONTEXT\n{self.context}"


def instructions(
    call: CallSpec, *, clip: Interval, missing: Collection[str] = ()
) -> str:
    if call.outputs == (CAPTION_FIELD,):
        shape = "a JSON object whose caption is a list of one record"
    elif len(call.outputs) == 1:
        shape = f"a JSON object whose {call.outputs[0]} is a list of records"
    else:
        shape = f"a JSON object with {', '.join(call.outputs)}, each a list of records"
    # Rounded inward to the millisecond, so a time copied from here is never
    # outside the clip.
    start = math.ceil(clip.start_s * 1000) / 1000
    end = math.floor(clip.end_s * 1000) / 1000
    header = (
        f"The clip runs from {start:.3f} to {end:.3f} s on the source clock;"
        f" no time is earlier than {start:.3f} or later than {end:.3f}."
        f" Return {shape}."
    )
    if unavailable := [n for n in call_inputs(call) if n in missing]:
        header += (
            f"\nThese earlier fields are unavailable and not in CONTEXT; do not"
            f" reference them: {', '.join(unavailable)}."
        )
    parts = [
        f"CALL {call.name}",
        header,
        *(FIELD_RULES[field] for field in call.outputs),
    ]
    return "\n\n".join(parts)


def _hand_contact_context(
    upstream: m.Annotation,
) -> dict[str, Sequence[m.Record]]:
    """Only the eligible parents, their entities and those entities' motion."""
    parents = [
        r
        for r in upstream.spatial_relations
        if r.relation.availability == Availability.KNOWN
        and r.relation.value == "touching"
        and r.subject_ref in m.HAND_REFS
    ]
    entities = {ref for r in parents for ref in (r.subject_ref, r.object_ref)}
    return {
        "entity_tracks": [
            t for t in upstream.entity_tracks if f"entity_tracks:{t.key}" in entities
        ],
        "spatial_relations": parents,
        "object_motion": [
            r for r in upstream.object_motion if r.entity_ref in entities
        ],
    }


def context_records(
    call: CallSpec, upstream: m.Annotation, missing: Collection[str] = ()
) -> dict[str, Sequence[m.Record]]:
    """The accepted records a call reads, by field.

    A field in ``missing`` was not accepted, so it is left out rather than sent
    as an empty list, which would read as reviewed with nothing found.
    """
    selected: dict[str, Sequence[m.Record]] = {
        name: upstream.records(name) for name in call_inputs(call)
    }
    if "hand_contact" in call.outputs:
        selected |= _hand_contact_context(upstream)
    return {name: records for name, records in selected.items() if name not in missing}


def render_context(records: Mapping[str, Sequence[m.Record]]) -> str:
    if not records:
        return "None: this call reads no earlier fields."
    payload = {
        name: [r.model_dump(mode="json") for r in values]
        for name, values in records.items()
    }
    return json.dumps(payload, separators=(",", ":"))


def _object(node: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(node, dict):
        raise TypeError("expected a JSON schema object")
    return node


def record_schema(field: str) -> tuple[dict[str, JsonValue], dict[str, JsonValue]]:
    """A field's record schema as the model returns it, and its definitions."""
    record_type = m.Caption if field == CAPTION_FIELD else FIELDS[field].record_type
    schema: dict[str, JsonValue] = TypeAdapter(record_type).json_schema(
        ref_template="#/$defs/{model}"
    )
    defs = _object(schema.pop("$defs", {}))
    owned = {"id", *TOOLING_PROPERTIES.get(field, ())}
    properties = _object(schema.get("properties", {}))
    for name in owned:
        properties.pop(name, None)
    required = schema.get("required")
    if isinstance(required, list):
        schema["required"] = [n for n in required if n not in owned]
    return schema, defs


def response_schema(call: CallSpec) -> dict[str, JsonValue]:
    properties: dict[str, JsonValue] = {}
    defs: dict[str, JsonValue] = {}
    for field in call.outputs:
        item, field_defs = record_schema(field)
        defs |= field_defs
        array: dict[str, JsonValue] = {"type": "array", "items": item}
        if field == CAPTION_FIELD:
            array |= {"minItems": 1, "maxItems": 1}
        properties[field] = array
    schema: dict[str, JsonValue] = {
        "type": "object",
        "properties": properties,
        "required": list(call.outputs),
        "additionalProperties": False,
    }
    if defs:
        schema["$defs"] = defs
    return schema


def render_call(
    call: CallSpec,
    upstream: m.Annotation,
    *,
    clip: Interval,
    missing: Collection[str] = (),
) -> CallPrompt:
    return CallPrompt(
        call=call.name,
        outputs=call.outputs,
        system=SYSTEM,
        instructions=instructions(call, clip=clip, missing=missing),
        context=render_context(context_records(call, upstream, missing)),
        response_schema=response_schema(call),
    )

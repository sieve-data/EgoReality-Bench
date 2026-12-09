# Egocentric Taxonomy Specification

Shared conventions

- **Scope:** 17 retained fields below. Raw video and the assigned source-time interval are common inputs. “Required upstream” means an annotation/reference dependency; “Grounding/context” means useful input, not a requirement to annotate every listed field.
- **Examples:** Each JSON block is a field fragment for an illustrative scenario, not a verified annotation of the original clip or one complete cross-linked dataset. Assume referenced records not shown in that block exist. The task\_nodes and outcome examples intentionally match each other.
- **Common shape:** Each annotation field maps directly to a list of records, e.g. `"entity_condition": [...]`. `caption` follows the same list format with exactly one record containing `text`. Do not include field-level `field`, `availability`, `reason`, or a `records` wrapper. Track field completion, skipping, execution errors, runtime hashes, and media provenance in run metadata outside the annotation content.
- **Empty lists:** An empty list means reviewed with no applicable records only when separate annotation-completion metadata confirms review. Without that metadata, an empty list cannot distinguish no findings from unfinished work. Required rationale (for every action in a subtask) and per-node outcome assessments must still be present; uncertainty is represented inside their claims.

### Shared subfields

These definitions apply wherever the subfields occur; they do not add new subfields to records. Field tables below list only field-specific attributes, references, and values. Paths are relative to a record, `[]` denotes array items, and `<name>` denotes an attribute key.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `key` | Identifies a record locally. | Identifier string, assigned once when the record is created and never changed afterwards; renaming a record changes only its `name`. If two records turn out to be the same entity or action, the duplicate is removed and every reference to it points to the kept record, whose key doesn't change. In `entity_tracks`, the wearer and the wearer's hands always use `main_agent`, `hand_left` and `hand_right`. |
| `id` | Provides the namespaced identity used by other records. | Identifier string; no enum. |
| `interval` | Defines a supported annotation interval or locates an evidence observation. | Object with `start_s` and `end_s`. |
| `start_s` | Marks the start of any interval in source-video time. | Number ≥ 0, in seconds. |
| `end_s` | Marks the end of any interval in source-video time. | Number greater than `start_s`, in seconds: the first frame on which the interval's state no longer holds. |
| Claim `availability` | Distinguishes a supported value from uncertainty, inapplicability, or missing annotation. | `known`, `unknown`, `unobservable`, `not_applicable`, `not_annotated`, `out_of_vocabulary`. |
| Claim `value` | Stores the assessed content using the type or enum specified in the field's table. | Non-null when known; null otherwise. |
| Claim `reason` | Explains uncertainty or justifies an interpretation when needed. | Free text; required for non-known claims; optional for known claims, e.g. to justify an interpretation. When there is no reason, omit the key rather than writing an empty string. |
| `evidence` | Collects observations supporting the particular record, detail, or criterion assessment. | Array of `{interval, observation, modality}` objects. |
| `evidence[].observation` | Describes the supporting cue rather than substituting an inferred explanation. | Free text. |
| `evidence[].modality` | Identifies the source of the supporting observation. | `rgb`, `audio`, `sensor`, `supplied_task`; use rgb unless another source was actually supplied. |

Preserve substantive reasons for reset assessments, action rationale, and outcomes, including `criteria_result[].reason`. All evidence intervals remain explicit in JSON. References and unrestricted descriptions are strings rather than additional enums; cardinality and reference validity are separate constraints.

- **Reference conventions:** No generic `support_refs` or `execution_details`. Named references such as entity\_ref, action\_ref, and spatial\_relation\_ref retain their specific meanings. An absent record is not proof that something did not occur.
- **Vocabulary status:** Where unchanged, environment/domain/entity-class vocabularies are carried forward from the current guide seeds. Proposed spatial/contact/grasp enums are reproduced faithfully; unresolved annotation conventions are noted rather than silently finalized.

## 1. entity\_tracks

**Captures / significance:** Stable identities for relevant people, the wearer's two hands and any other body part the wearer uses on something, objects, material portions, and environmental references; other fields use these IDs.

**Upstream — required:** None beyond video and the assigned timebase.

**Upstream — grounding/context:** None required.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `name` | Gives the tracked entity a readable label for recognition. | Free text; no fixed enum. |
| `track_status` | Distinguishes a single entity from a group intentionally tracked as one entity. | `individual`, `collection` |
| `inclusion_reason` | Explains why a relevant group is tracked as a collection, its membership boundary and its source or destination role where applicable; individual member tracks may coexist. | Free text; no fixed enum. |
| `visibility` | Records when and how the tracked entity can be seen. | Array; no additional enum. |
| `visibility[].value.value` | Assesses the entity's visibility during this interval. | `visible`, `partially_occluded`, `fully_occluded`, `out_of_view`. |
| `visibility[].cropped_by_frame.value` | Indicates whether the image boundary cuts off part of the entity. | Boolean: `true`, `false`. |
| `created_at_s` | Marks when an entity starts existing, e.g. a physically separated piece or new mixture; for a newly forming collection, when its first member arrives under the grouping convention below. Moving an existing member does not create it. | Number ≥ 0 in source-video seconds, or `null` if it already exists when the clip starts. |
| `destroyed_at_s` | Marks when an entity stops existing, e.g. physically merged, split up with nothing left or used up; for a collection, when its last member is established to have left. This does not destroy its members. | Number greater than `created_at_s` in source-video seconds, or `null` if it still exists when the clip ends; do not infer destruction from loss of visibility. |

**Annotation rule:** Always track the wearer and the wearer's two hands, each as its own `individual` track. Track another part of the wearer's body only when the wearer uses it on something, e.g. a foot pushing a box; walking doesn't count. Other people are tracked as whole people; their hands and other body parts are not tracked. Include what the wearer touches, uses or works on (even by accident), things the wearer only looks at when the task needs them, containers whose contents change, the people the wearer interacts with, and the surfaces those things rest on or the wearer walks on. Leave out things that are only in view, people in the background, and the room itself, which `environment` covers. When a small piece comes off an entity, the rest keeps its identity and only the piece is a new track; when an entity splits into comparable parts, each part is a new track and the original ends at the split (`destroyed_at_s`). Include environmental surfaces when needed as references. Use `collection` for a relevant group intentionally represented as one entity, following the grouping and lifecycle rules below. Give a member an `individual` track when it is handled separately or needs a distinct annotation. Explain collection scope in `inclusion_reason`; collection and individual member tracks may coexist. Represent uncertainty through the relevant claims rather than through the track-status name. An entity exists from `created_at_s` (or the clip start) to `destroyed_at_s` (or the clip end). Visibility starts when the entity is first identified in the footage and runs to the end of its existence; nothing is recorded before first identification or outside existence. After first identification, any time the entity is not visible, partially occluded or fully occluded is `out_of_view`, recorded with a reason. Fill `created_at_s` and `destroyed_at_s` only for supported entity creation or destruction within the clip, including collection formation and emptying under the convention below. Moving out of view is not destruction; membership changes do not create or destroy individual members.

**Individual versus collection**:

1. **Individual members:** track a member individually when it is handled separately at any point or needs a distinct annotation, for example because it is damaged or has a different destination. Screws inserted one at a time are individual tracks. Otherwise, a relevant group may remain a collection. Preserve supported identity through the clip; first identification and separate handling are not creation events.
2. **Uncertainty:** uncertainty is never a reason to use `collection`. When look-alike identity is lost, use the existing visibility claim with `unknown`, a null value and a reason. Do not invent continuity or substitute a collection for uncertain individual identity.
3. **Distinct items versus an amount:** judge at the level supported by the footage and activity, not microscopic or theoretical countability. Distinct items represented together, such as dough balls, screws, peel strips, scraps or leaves, form a collection. Material handled as an amount, such as a soil heap, puddle or scoop of powder, is an individual material portion. `track_status` and kind are separate: a collection of dough balls still has kind `material_portion`.
4. **Relevant source and destination groups:** track a group when it is an identifiable source or destination of transfers, not merely because items are near each other. The container is a separate entity: a screw tray and the screws in it have different tracks. The collection represents the current members of that particular source or destination group. State its membership boundary in `inclusion_reason` and evidence; membership may change while the group identity continues. Individually tracked members and the group have independently assessed visibility.
5. **Member existence and lineage:** taking an existing member from a group or returning it does not create, destroy or physically merge that member. Do not change its existence timestamps or add physical lineage merely for membership changes. A screw taken from a tray was not created at pickup and was not physically split from the tray. Actual material separation, combination or destruction still follows the existing lifecycle and lineage rules.
6. **Collection lifecycle convention:** a newly accumulating destination collection begins when its first member arrives; set its `created_at_s` to that supported time. A collection present at clip start has `created_at_s: null`. Retain the collection identity and status while members enter or leave, including when only one remains. End the collection with `destroyed_at_s` only when footage establishes that its last member has left; hiding, occlusion or leaving view does not establish emptying. If a group forms again after being emptied, assign a new collection track. Do not merge a one-member collection's identity with its individual member. Collection formation and emptying do not themselves create physical `split_from` or `merged_from` lineage.
7. **Actions:** one transfer is one action under the existing segmentation rules. The transferred member is a `target`; relevant source and destination groups are also represented through existing target participant roles, with their roles clarified in the action description. Do not add source/destination enum values or duplicate the same operation once for the member and once for the group.

**Dependent annotations:** When entity grouping changes, reassess affected actions, spatial relations, hand contact, conditions, lifecycle, lineage, participants, hand roles, tasks, outcomes and evidence references. A group-level assessment such as "pile is wet" must not automatically be copied to every member.

**Visibility rule:** The visibility value and `cropped_by_frame` are claims with availability, value and reason. `visible` means some of the entity is directly in view; `partially_occluded` means another object blocks part of it; `fully_occluded` means it is inside the camera's view but entirely hidden behind something, with its location supported by the footage; `out_of_view` means none of it is in the camera's view. Ignore occlusion shorter than half a second. `cropped_by_frame` is true when some of the entity is visible but the image boundary cuts off part of it, e.g. the fingers are visible but the rest of the hand extends beyond the bottom edge. Cropping is caused by the image boundary and occlusion by another object, so an entity can be both partially occluded and cropped. For `out_of_view`, `cropped_by_frame` is `not_applicable`; for `fully_occluded`, it is `unknown` unless otherwise established. When the annotator loses track of which look-alike is which, the visibility claim is `unknown` with a null value and a reason. The wearer is visible when a body part confidently belonging to the wearer is in view (at least some of the wearer, not the whole body; seeing only a hand does not make the wearer occluded), partially occluded when that body part is partly blocked by an object, and out of view when no wearer body part is in view; operating the camera alone does not make the wearer visible, and a body part that cannot be attributed to the wearer does not count. `cropped_by_frame` is judged on the tracked entity: an arm crossing the boundary makes the wearer cropped, while a separately tracked hand fully inside the image is not. Hands are annotated independently of the wearer. A collection's visibility describes the group as a whole: any identifiable portion in view is `visible`; part of it beyond the boundary is `visible` with `cropped_by_frame` true; it is `out_of_view` only when none of it remains in view. Fewer members visible than before is not by itself evidence of occlusion or cropping; without visible obstruction or frame-boundary evidence, mark uncertainty. Separately tracked members are annotated independently of the collection.

**Sample JSON:**

```json
{
  "entity_tracks": [
    {
      "key": "cloth_001",
      "id": "entity_tracks:cloth_001",
      "name": "Blue cloth",
      "track_status": "individual",
      "inclusion_reason": "",
      "created_at_s": null,
      "destroyed_at_s": null,
      "visibility": [
        {
          "interval": {
            "start_s": 0,
            "end_s": 6
          },
          "value": {
            "availability": "known",
            "value": "visible"
          },
          "cropped_by_frame": {
            "availability": "known",
            "value": false
          }
        },
        {
          "interval": {
            "start_s": 6,
            "end_s": 7
          },
          "value": {
            "availability": "known",
            "value": "out_of_view",
            "reason": "Not marked in view after the entity was first identified, so none of it is in the camera's view."
          },
          "cropped_by_frame": {
            "availability": "not_applicable",
            "value": null,
            "reason": "Out of view: nothing is in the frame to cut off."
          }
        },
        {
          "interval": {
            "start_s": 7,
            "end_s": 15
          },
          "value": {
            "availability": "known",
            "value": "partially_occluded",
            "reason": "The wearer's hands cover part of it while folding it."
          },
          "cropped_by_frame": {
            "availability": "known",
            "value": false
          }
        }
      ],
      "evidence": [
        {
          "interval": {
            "start_s": 0,
            "end_s": 15
          },
          "observation": "A blue cloth is folded and placed on a shelf.",
          "modality": "rgb"
        }
      ]
    },
    {
      "key": "shelf_001",
      "id": "entity_tracks:shelf_001",
      "name": "Shelf",
      "track_status": "individual",
      "inclusion_reason": "",
      "created_at_s": null,
      "destroyed_at_s": null,
      "visibility": [
        {
          "interval": {
            "start_s": 8,
            "end_s": 15
          },
          "value": {
            "availability": "known",
            "value": "visible"
          },
          "cropped_by_frame": {
            "availability": "known",
            "value": true
          }
        }
      ],
      "evidence": [
        {
          "interval": {
            "start_s": 8,
            "end_s": 15
          },
          "observation": "A shelf receives the cloth; part of the shelf is outside the frame.",
          "modality": "rgb"
        }
      ]
    }
  ]
}
```

## 2. entity\_kind

**Captures / significance:** Broad entity type, separating agents, physical objects, material portions, and places, using the class-to-kind convention below.

**Upstream — required:** `entity_tracks`.

**Upstream — grounding/context:** The entity's `class_id` in `entity_description`, plus footage for the food exception and direct assessment when class is unavailable. Logical annotation order: class → kind → applicable attributes. A known class is not structurally required; unavailable class does not prevent an independently supported kind.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `entity_ref` | Identifies the tracked entity being annotated. | Existing record reference/key; no enum. |
| `kind.value` | Classifies the entity's broad physical or agent type. | `agent`, `physical_object`, `material_portion`, `place`. |

**Annotation rule**: determine class first, then kind, then which attributes apply. Derive kind from a known, valid class as follows:

| Kind | Known, valid classes |
| --- | --- |
| `agent` | `person`, `hand`, `body_part` |
| `place` | `floor`, `work_surface`, `shelf_rack`, `sink`, even when the entity is movable |
| `material_portion` | `liquid`, `granular_material` |
| `physical_object` | Every other valid class except `food`, which follows the convention below |

- **Unavailable class:** when class is missing, unknown, out of vocabulary or otherwise unavailable, judge kind directly from the footage. An unidentified tool can still be a `physical_object`. Do not use the default lookup row for unavailable or invalid class values. If kind itself cannot be established, retain the appropriate availability with no value and a reason under the shared rules.
- **Food convention:** an amount of food handled as material is `material_portion`, even when formed into a shape: dough, dough balls, batter, peels, slices, chopped pieces, scraps and food waste. A whole natural item or finished food unit handled whole is `physical_object`: a whole fruit or vegetable, an egg, a bread roll or a biscuit. Forming a material portion into a discrete shape does not alone make it a physical object. Packaging does not decide food kind; classify the tracked contents and packaging according to what each entity represents.
- **Furniture convention:** furniture that clearly serves as the supporting work surface at any point during its tracked interval takes class `work_surface` for the whole track and therefore kind `place`. Otherwise it stays `furniture` and maps to `physical_object`. A bed supporting duvet folding qualifies; assembling or repairing the bed does not by itself qualify. Incidental contact is insufficient. Only furniture receives this use-based override; other entities retain their supported class. Cutting and ironing boards remain `work_surface` under their existing class definition.
- Every record needs at least one evidence observation, with its interval, describing the basis for kind. Keep the observed evidence supporting class, or the footage-based exception, rather than treating the lookup as a substitute for grounding.

**Sample JSON:**

```json
{
  "entity_kind": [
    {
      "key": "cloth_001",
      "id": "entity_kind:cloth_001",
      "entity_ref": "entity_tracks:cloth_001",
      "kind": {
        "availability": "known",
        "value": "physical_object"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 0,
            "end_s": 15
          },
          "observation": "The tracked entity is a distinct cloth with class fabric, which maps to physical_object under the class-to-kind convention.",
          "modality": "rgb"
        }
      ]
    }
  ]
}
```

## 3. environment

**Captures / significance:** Where the activity occurs; scene context distinct from the work domain.

**Upstream — required:** None beyond video and the assigned timebase.

**Upstream — grounding/context:** None required; annotate the environment directly from the video.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `indoor_outdoor.value` | Assesses enclosure for this place interval; mixed follows the partly enclosed or simultaneous threshold-spanning convention below, not uncertainty or sequential travel. | `indoor`, `outdoor`, `mixed`. |
| `setting.value` | Assesses the broad setting from supported scene context, independently of enclosure and room. | `home`, `workplace`, `public`, `vehicle`, `outdoor_natural`. |
| `room_area.value` | Identifies the more specific room or area containing the activity. | `kitchen`, `laundry_area`, `bedroom`, `bathroom`, `living_area`, `dining_area`, `balcony`, `garage`, `workshop`, `office`, `retail_space`, `warehouse`, `factory_floor`, `construction_site`, `garden`, `yard`, `farm`, `street`, `sidewalk`. Use `not_applicable` when there is no specific room, e.g. inside a vehicle. |

**Annotation rule:** Environment is annotated independently of entity tracks; no workstation reference is recorded. Intervals collectively cover the whole clip and split when the place changes, not when the camera turns. Each record describes one place interval and needs at least one evidence observation, with its interval, supporting the environment claims.

**Environment evidence and boundaries**:

1. **Intervals:** moving from an indoor place to an outdoor place produces separate records. Do not use one `mixed` record merely to summarize sequential indoor and outdoor activity. Turning the camera without changing place does not create a new interval.
2. **Indoor/outdoor convention:** `indoor` means an enclosed setting; a garage with its door open remains indoors. `outdoor` means a setting open to the sky. By convention, `mixed` is reserved for a covered, largely open-sided workspace or an activity genuinely occupying both sides of an indoor/outdoor threshold at the same time. Walking through a doorway does not by itself qualify as mixed; split the place intervals. Mixed never means "cannot tell"; use `unknown` for insufficient evidence.
3. **Independent claims:** judge `indoor_outdoor`, `setting` and `room_area` independently. A room can be established while its broad setting remains unknown. No earlier selection automatically proves a later one.
4. **Evidence, not feature lookup:** every known value needs sufficient scene context to distinguish plausible alternatives. A bed, sofa, stove, workbench, crop rows or uniforms is evidence to weigh, not automatic proof of a room or setting. A partly visible room can still be recognized; do not require every customary fixture to appear. Location evidence, not the activity alone, supports the label.
5. **Setting:** assess all five values on evidence: `home`, `workplace`, `public`, `vehicle` and `outdoor_natural`. This is not a binary home-versus-workplace choice. A workstation, a domestic-looking object or an open field alone does not establish a setting.
6. **Room or area:** describe the physical place rather than the operation performed there. An outdoor washing area may be `laundry_area` (which includes utility and wash areas), `balcony` (including terrace) or `yard`, only when spatial evidence supports that place. Do not call it a kitchen merely because dishes are washed there, and do not force balcony or yard without supporting context. Potting or planting alone does not establish a garden, and bare ground alone does not establish a farm.
7. **Availability:** use `unknown` with a null value and a reason when the evidence is insufficient. A clearly established place or setting that the corresponding vocabulary cannot express uses `out_of_vocabulary` with a null value and a reason naming it. Retain `not_applicable` for room where the existing rule applies, such as inside a vehicle. Preserve other shared availability conventions; uncertainty in one claim does not erase supported values in the others.

**Evidence disagreements:** Disagreement alone does not force `unknown`; use it only where evidence remains insufficient, retaining the other availability cases above.

**Room labels:** `balcony` includes terraces; `laundry_area` includes utility and wash areas; `factory_floor` denotes factory space. Assess indoor/outdoor, setting and room independently from the evidence.

**Sample JSON:**

```json
{
  "environment": [
    {
      "key": "room_001",
      "id": "environment:room_001",
      "interval": {
        "start_s": 0,
        "end_s": 15
      },
      "indoor_outdoor": {
        "availability": "known",
        "value": "indoor"
      },
      "setting": {
        "availability": "unknown",
        "value": null,
        "reason": "The visible room layout supports a workshop, but does not establish which broad setting category applies."
      },
      "room_area": {
        "availability": "known",
        "value": "workshop"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 0,
            "end_s": 15
          },
          "observation": "The enclosed room has fitted workbenches, a bench vise, dedicated tool storage and material racks arranged as a workshop. The scene does not establish the broader home, workplace or other setting.",
          "modality": "rgb"
        }
      ]
    }
  ]
}
```

## 4. domain

**Captures / significance:** Broad domains of the supported purposes of work across the assigned clip, rather than location or every intermediate operation. Multiple distinct supported goals may yield multiple domains.

**Upstream — required:** None beyond video.

**Upstream — grounding/context:** `environment` and applicable supplied instructions when available. Purpose must be supported by the observed activity or applicable instructions; location alone does not establish a domain. The goal need not be completed on camera.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `domains.value` | Multi-select list of domains for distinct supported work goals in the clip; never alternative guesses or extra labels for intermediate steps alone. | `cleaning`, `food_preparation`, `laundry_garment`, `home_organization`, `manufacturing`, `construction`, `repair_maintenance`, `craft`, `retail_logistics`, `vehicle_operation`, `agriculture_gardening`, `leisure_games` (array of selections). |

**Annotation rule:** One record per clip, with at least one evidence observation describing the supported work. `domains.value` remains a multi-select enum list. Several selections represent distinct supported goals, which may overlap in time; they never represent alternative guesses. `leisure_games` covers card games, toys and exercise equipment.

**Purpose and domain boundaries**:

1. **Supported purpose:** determine the purpose from observed activity or applicable supplied instructions. Do not invent an eventual goal; completion need not be visible. Intermediate steps, such as disassembly or reassembly, inherit the purpose they serve. Disassembly alone does not establish an unseen cleaning or repair goal.
2. **Multiple domains:** select multiple domains only for distinct supported goals, not merely different operations or two descriptions of the same goal. Food preparation followed by a distinct washing-up task supports `food_preparation` and `cleaning`. Briefly wiping a utensil while preparing food does not automatically add cleaning. Distinct goals can overlap in time; separate episodes are not required.
3. **Repair and maintenance:** `repair_maintenance` covers assembling ready-made parts into a usable household item, installing equipment, or restoring or maintaining its operation. Flat-pack furniture and chair assembly belong here. Disassembly and reassembly alone do not add this domain; apply the cleaning, construction and production conventions below.
4. **Cleaning:** `cleaning` covers cleaning any object or space, including equipment. Taking a fan apart to reach and clean its blades is cleaning; access disassembly and subsequent reassembly do not additionally make it repair or maintenance. This is a deliberate annotation convention. An independently supported repair goal can still justify a separate domain.
5. **Craft:** `craft` covers making an item by hand from materials, including furniture built from raw stock, unless the production-workflow convention applies. It does not replace a more specific supported domain merely because work is manual.
6. **Construction:** `construction` covers structural building work and takes precedence over `repair_maintenance` for the same goal. Installation as part of structural building work remains construction; the word "installing" alone does not decide the domain.
7. **Manufacturing:** use `manufacturing` only when evidence establishes that the activity forms part of a production workflow for products. A workstation, a batch or repeated units alone is insufficient. For the same goal, an established production workflow takes `manufacturing`; otherwise use the supported activity domain, such as `craft` or `food_preparation`. Do not select both merely to describe the same work at different levels. This precedence is a deliberate convention, including for food production and handmade products.
8. **Home organization:** `home_organization` covers arranging, storing and tidying. Assembling a ready-made shelf is not home organization solely because the shelf will later be used for storage.
9. **Availability:** use `unknown` with a null value and a reason when purpose or domain cannot be established. If the kind of work is established but no existing domain covers it, use `out_of_vocabulary` with a null value and the work named in the reason. Preserve other shared availability conventions; multiple enum selections must not substitute for uncertainty.

**Worked examples:**

- Flat-pack shelf or chair assembly from ready-made parts → `repair_maintenance`, where the footage supports that activity.
- Fan disassembly to access visibly cleaned blades → `cleaning` only, absent a distinct repair goal.
- Making a handmade item from stock at a workbench, without established production context → `craft`; a workbench alone does not establish manufacturing.
- Preparing repeated dough portions for a meal → `food_preparation`; the same general operation within an established product-production workflow → `manufacturing` for that goal.
- Cooking and a distinct washing-up task → `["food_preparation", "cleaning"]`.

**Sample JSON:**

```json
{
  "domain": [
    {
      "key": "organization_001",
      "id": "domain:organization_001",
      "domains": {
        "availability": "known",
        "value": [
          "home_organization"
        ]
      },
      "evidence": [
        {
          "interval": {
            "start_s": 0,
            "end_s": 15
          },
          "observation": "The person sorts household items and places them in designated storage positions on a shelf, supporting an organizing and storing goal.",
          "modality": "rgb"
        }
      ]
    }
  ]
}
```

## 5. activity\_tags

**Captures / significance:** Coarse activity coverage over time, including simultaneous activities and intervals outside detailed actions.

**Upstream — required:** None beyond video.

**Upstream — grounding/context:** None required.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `tags.value` | Identifies the main agent's concurrent coarse activities during the interval. | `object_interaction`, `observation_or_inspection`, `communication`, `locomotion`, `waiting`, `camera_setup` (array of selections). |

**Annotation rule:** Cover the whole timeline with supported or uncertain intervals; no interval is left unreviewed. Stillness alone does not establish waiting or inspection. Every record needs at least one evidence observation, with its interval, describing what is seen.

**Sample JSON:**

```json
{
  "activity_tags": [
    {
      "key": "cloth_activity_001",
      "id": "activity_tags:cloth_activity_001",
      "interval": {
        "start_s": 0,
        "end_s": 15
      },
      "tags": {
        "availability": "known",
        "value": [
          "object_interaction"
        ]
      },
      "evidence": [
        {
          "interval": {
            "start_s": 0,
            "end_s": 15
          },
          "observation": "The person folds, lifts, and places the cloth.",
          "modality": "rgb"
        }
      ]
    }
  ]
}
```

## 6. entity\_description

**Captures / significance:** Class labels, names, and visible attributes that distinguish tracked entities.

**Upstream — required:** `entity_tracks`.

**Upstream — grounding/context:** Target entity tracks and video for class assignment; do not supply `environment` as context. Determine `class_id` first without requiring `entity_kind`, derive or assess kind under Field 2, then use that kind to determine applicable attributes. This is a logical order within entity characterization, not a new sub-field or a requirement for separate model calls.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `entity_ref` | Identifies the tracked entity being annotated. | Existing record reference/key; no enum. |
| `class_id.value` | Assigns the entity a supported class from the enabled vocabulary. | `person`, `hand`, `body_part`, `floor`, `work_surface`, `furniture`, `shelf_rack`, `sink`, `faucet`, `door_drawer`, `control`, `box_container`, `open_container`, `bag`, `bottle`, `lid`, `plate`, `bowl`, `cup`, `cookware`, `cutting_tool`, `cleaning_tool`, `kitchen_utensil`, `other_tool`, `machine`, `electronic_device`, `fabric`, `clothing`, `cord`, `food`, `liquid`, `granular_material`, `raw_stock`, `paper`, `plastic_wrap`, `product_part`, `fastener`, `plant`, `animal`, `vehicle`. Labels and examples are in the class list below. |
| `attributes` | Visible characteristics that help tell the entity apart and decide how it can be handled. | Map with fixed keys `color`, `material`, `size`, `markings`; each value is a claim. |
| `attributes.color.value` | The smallest set of up to three surface colors covering roughly 80% of the entity, or `multicolored` alone when three cannot. Include paint, dye and print by area; use representative views across the clip. Transparency follows the separate rule below. | List of `black`, `white`, `grey`, `silver`, `brown`, `beige`, `red`, `orange`, `yellow`, `green`, `blue`, `purple`, `pink`, `transparent`, `multicolored` only. |
| `attributes.material.value` | Supported materials of distinct exposed parts across representative views. Partial lists are allowed; hidden internals and minor fittings of the parent are excluded. Applicability and availability follow the material rules below. | List of `metal`, `plastic`, `wood`, `fabric`, `paper`, `glass`, `ceramic`, `rubber`, `foam`, `leather`, `stone`, `clay`, `silicone`, `plaster`, `asphalt`, `soil`, `plant_fiber` only. |
| `attributes.size.value` | Classifies the largest supported longest overall dimension within the entity's tracked lifetime in the clip. | One enum: `tiny` (under 5 cm), `one_hand` (5 cm to under 25 cm), `two_hands` (25–50 cm inclusive), `larger` (over 50 cm). |
| `attributes.markings.value` | Patterns or printing that tell look-alikes apart (optional). | List of `stripes`, `checks`, `floral`, `printed`, `text`, `logo`, `dots`, `woven`, `perforated`, `embossed`, `studded` only. |

**Annotation rule:** Assign the most specific supported class under the boundary rules below. Workers see each class's label and examples and can search by example ("stairs" finds floor / ground). Class is assessed before kind and applicable attributes. Use `out_of_vocabulary` only when no class fits, naming the unsupported item in `reason`; do not use it when an existing class covers the entity. Retain justified uncertainty under the shared availability rules. Every record needs at least one evidence observation, with its interval, describing what the class and attributes are based on.

**Class boundary rules**:

1. **Specific class before generic part:** use `product_part` only for an identifiable component without a more specific class. A removable lid is `lid`, a cable is `cord`, a drawer is `door_drawer`, and a screw, nut or bolt is `fastener`, even when part of a larger product.
2. **Stock, components and identity:** `raw_stock` is material supplied for further fabrication, including stock sheets, rods, pipes and planks; stock can already be shaped. `product_part` includes batteries, back covers, frame rails and chair seats during assembly when no more specific class applies. A complete item takes its own class, e.g. an assembled chair is `furniture`, subject to the agreed work-surface override. Keep class stable within the same entity track. When fabrication or assembly creates a new entity under the existing tracking and lineage rules, classify that resulting entity separately; class stability does not override entity identity changes.
3. **Tools:** classify tools by designed type, not their current position or incidental use. Preserve explicit assignments to specific classes such as `cleaning_tool` and `kitchen_utensil`; a grater remains `kitchen_utensil` despite having cutting edges. Manual edged cutting tools, including knives, scissors, box cutters, axes, hatchets, saws and peelers, are `cutting_tool`. Handheld power tools, including angle grinders, drills and powered saws, are `other_tool`, even when they cut. Digging and striking tools such as trowels, hoes, shovels and hammers are also `other_tool`. `machine` covers equipment designed as stationary machines and appliances. Resting a handheld tool on a bench does not make it a machine.
4. **Containers:** classify by container identity, not whether it currently has a lid or is open. Bottles remain `bottle` when uncapped; boxes, jars and cartons remain `box_container` when open. Tubs, buckets, trays and baskets remain `open_container` even with a lid. Preserve recognizable `plate`, `cup` and `cookware` identities before applying the bowl-versus-tray convention. For ambiguous dishes, a continuous basin-like interior favors `bowl`, including shallow bowls; a broad flat platform with a shallow retaining rim favors a tray, `open_container`. Curved corners alone do not make a tray a bowl. Retain uncertainty when the evidence cannot establish the distinction.
5. **Surfaces and ground:** `floor` is the floor or ground of the location, including stairs and outdoor ground, whether or not someone walks on it. `work_surface` includes tables, counters, workbenches and purpose-built work surfaces such as cutting boards, ironing boards and work mats, even when placed on the floor. Other objects retain their specific class; a cloth under a project does not become a work surface merely because work happens on it. The furniture override in Field 2 still applies. Loose material handled on the ground, such as a soil pile, is a separate `granular_material` entity rather than the ground surface.
6. **Loose-stone convention:** loose stones, rocks and clods are `granular_material` and therefore `material_portion` under the kind lookup. This is a deliberate dataset convention for loose material, not all entities made of stone. A stone worktop or wall is classified by its own supported identity, not automatically as granular material.
7. **Paper versus fabric:** paper towels and tissues are `paper`; textile cloths are `fabric`, even if discarded after use. Material, not disposability or reuse, decides. Use `unknown` with a reason when the evidence cannot distinguish them.
8. **Waste:** waste takes the class of its identifiable material or entity; food scraps remain `food`. Waste is a state, not a class. If the underlying identity cannot be established, use `unknown` with a reason; if it is established but no class fits, use `out_of_vocabulary` and name the item.

**Ambiguous class examples:** A rod may be stock or a component; loose stone must be distinguished from other entities; waste takes its identifiable underlying class; a confirmed battery is `product_part`. Use evidence rather than the name alone.

**Class list**. The id is what `class_id.value` stores; the label and examples are what workers see.

| Group | id | Label shown to workers | Includes |
| --- | --- | --- | --- |
| People | `person` | person | wearer, coworkers |
|  | `hand` | hand | the wearer's left or right hand |
|  | `body_part` | other body part | another part of the wearer's body used on something, e.g. a foot pushing a box |
| Places and surfaces | `floor` | floor / ground | floor, outdoor ground, stairs, walkways |
|  | `work_surface` | table / counter / workbench | tables, counters, workbenches, cutting and ironing boards, purpose-built work mats; furniture clearly used as a supporting work surface follows the whole-track override in Field 2; height alone does not decide |
|  | `furniture` | furniture | chairs, beds, sofas, cabinets, unless clearly used as a supporting work surface under Field 2; being assembled or repaired does not itself trigger the override |
|  | `shelf_rack` | shelf / rack | shelves, drying racks, dish racks |
| Fixtures | `sink` | sink | sinks, wash basins |
|  | `faucet` | faucet | taps |
|  | `door_drawer` | door / drawer | doors, drawers, cabinet doors |
|  | `control` | button / switch / knob | buttons, switches, knobs, pedals, control panels |
| Containers | `box_container` | box / jar / container | boxes, jars and cartons, whether open or closed; a lid alone does not make a tub or tray a box |
|  | `open_container` | tray / basket / bin | trays, baskets, buckets, tubs, crates and bins, even with a lid; ambiguous bowl-versus-tray dishes follow the boundary rule above |
|  | `bag` | bag / sack | bags, plastic bags, sacks |
|  | `bottle` | bottle | bottles, whether capped or uncapped |
|  | `lid` | lid / cap | lids, caps, covers |
| Dishes and cookware | `plate` | plate | plates |
|  | `bowl` | bowl | bowls, including shallow bowls; for ambiguous bowl-versus-tray dishes, a continuous basin-like interior favors bowl without overriding recognizable plates, cups or cookware |
|  | `cup` | cup / mug / glass | cups, mugs, drinking glasses |
|  | `cookware` | pot / pan | pots, pans, pressure cookers |
| Tools | `cutting_tool` | cutting tool | manual edged cutting tools: knives, scissors, box cutters, axes, hatchets, saws and peelers; preserve explicit assignments to other specific tool classes |
|  | `cleaning_tool` | cleaning tool | sponges, brooms, mops, scrub brushes |
|  | `kitchen_utensil` | kitchen utensil | spoons, forks, spatulas, ladles, graters |
|  | `other_tool` | other tool | handheld power tools including angle grinders, drills and powered saws; trowels, hoes, shovels, hammers, screwdrivers, needles, molds, irons and pens |
| Machines and devices | `machine` | machine / appliance | stationary machines and appliances by designed type: sewing machines, presses, looms, stoves, washing machines; not handheld power tools merely resting in place |
|  | `electronic_device` | electronic device | phones, laptops, scales, power strips |
| Textiles | `fabric` | fabric / cloth | textile cloths, fabric, cut pieces, towels and bedding, whether reusable or discarded after use |
|  | `clothing` | clothing / shoes | anything wearable, including gloves and clothes being folded |
|  | `cord` | thread / rope / cable | thread, yarn, rope, cords, cables |
| Materials | `food` | food | whole food units and food portions, including fruit, vegetables, bread rolls, biscuits, dough and scraps; kind follows the food convention in Field 2 |
|  | `liquid` | liquid | water, oil, soap, paint, glue |
|  | `granular_material` | powder / sand / clay | powder, sand, soil, clay, cement; loose stones, rocks and clods by explicit convention, mapping to material\_portion; not the ground surface or all stone-made objects |
|  | `raw_stock` | sheet / bar / plank | material supplied for further fabrication: stock metal sheets, rods, pipes, wood planks and leather; stock need not be unshaped |
|  | `paper` | paper / card / label | paper, cardboard sheets, labels, stickers, playing cards, paper tissues and paper towels; material rather than disposability decides |
|  | `plastic_wrap` | plastic wrap / tape | wrappers, plastic film, tape |
| Parts | `product_part` | product part | identifiable components without a more specific class: batteries, back covers, frame rails, chair seats during assembly, shoe soles, machine parts and wheels |
|  | `fastener` | screw / nail / button | screws, nuts, nails, bolts, buttons, zippers and fastening pins, even when part of a larger product |
| Other | `plant` | plant / leaves | plants, flowers, leaves, tobacco |
|  | `animal` | animal | animals |
|  | `vehicle` | vehicle / cart | cars, bikes, carts |

**Attribute rule**: physical objects need `color`, `material` and `size`, except that physical objects with class `food`, `plant` or `animal` have material `not_applicable` with a null value under the deliberate policy below. Material portions need `color` and `size` and omit material, including food portions. Places take `color` and `markings` when visible and a material claim when applicable; visibility alone does not establish material. Agents take no attributes, since their clothing is its own entity. `markings` is optional. Attribute `value` fields are enum-only: choose the exact IDs listed above; no typed values or free-text extensions are permitted. Color, material and markings are lists of distinct enum IDs; size has one enum ID. Use `unknown` with a reason when the value cannot be established visually, e.g. glass versus plastic. For markings, if an established attribute cannot be adequately expressed by the allowed enums, use `out_of_vocabulary` with `value: null` and explain it in `reason`. Material uses the partial-list and availability rules below, including genuine vocabulary gaps. Do not force a wrong enum or insert free text into any attribute value. Color maps visible hues to the fixed palette; size uses exhaustive bands. Neither uses `out_of_vocabulary`. Use `unknown` with a reason when the evidence cannot establish the color or size band. Places and agents omit size. Reasons and evidence observations remain explanatory text.

Labels workers see where they differ from the id: `silver` silver / silver-colored metallic, `beige` beige / cream, `transparent` transparent / clear / translucent, `paper` paper / cardboard, `foam` foam / sponge, `stone` stone / concrete, `plaster` plaster / gypsum, `plant_fiber` plant fiber / wicker / straw, `tiny` tiny (under 5 cm), `one_hand` 5 cm to under 25 cm, `two_hands` 25–50 cm inclusive, `larger` over 50 cm, `printed` other printed pattern, `dots` dots / spots, `text` text or numbers.

- **Size:** Use the dimension bands and measurement rules below. Their meaning follows the explicit cutoffs, not the number of hands needed to hold an entity.
- **Material:** Keep existing broad mappings: paper includes cardboard; fabric includes woven/knitted textiles such as wool and velvet; stone includes concrete; ceramic includes fired ceramic tiles and bricks. `plant_fiber` covers visibly identifiable non-textile plant fibers, cane/rattan, wicker and straw; wood covers solid wood and bamboo-like stock. `plaster` includes gypsum; `asphalt` covers bituminous surfacing; `soil` covers earth; `silicone` is separate from rubber when supported by the footage. Apply the exposed-part scope, distinguishing-evidence and partial-list rules below; do not infer a material from an object's usual manufacture. These broad material mappings apply only after the material is supported, not as automatic class-to-material conversions.
- **Markings:** `dots` covers repeated dots/spots; `woven` a visible weave pattern; `perforated` a pattern of holes; `embossed` a raised or recessed design; `studded` a pattern of attached protrusions. Score the visible pattern, not an assumed fabrication method. An isolated functional opening is not a perforated pattern. Select all distinct applicable markings: an embossed logo may be both logo and embossed. Use printed only for a printed pattern not adequately described by stripes, checks, floral, dots, text or logo; do not add it merely because another selected marking was printed.

**Material evidence, scope and availability**:

1. **Distinguishing evidence:** list a material only when visual evidence is sufficient to distinguish it from plausible alternatives. Shine, transparency or thickness alone often do not suffice. A plain white plate is `unknown` when plastic versus ceramic cannot be resolved. Do not infer material from class, object name or usual manufacture.
2. **Exposed-part scope:** list supported materials of distinct exposed parts across representative views of the tracked entity, such as the blade, handle, screen, body, rim or frame. Do not infer hidden internal components. Exclude minor fittings, labels and similar small details from the parent's material list. A screw, button or other component with its own track receives its own applicable material assessment; the parent exclusion does not exclude that separate entity. A visible battery wrapper is assessed from evidence, not automatically labeled plastic.
3. **Partial lists:** the list contains supported materials, not a guarantee that every part has been identified. A knife with a clearly metal blade and an uncertain handle is `known` with `value: ["metal"]`; explain the unresolved handle in existing evidence. Do not discard a supported material because another part is uncertain.
4. **Examples rather than automatic mappings:** an exposed body established as foam is `foam`; a confirmed metal scourer is `metal`; confirmed paper tissue is `paper`; confirmed textile cloth is `fabric`. A composite scrubber may have several supported materials. Merely recognizing a sponge, battery or scrubber is not sufficient for a material assignment.
5. **Availability for applicable entities:**
   - When one or more in-vocabulary materials are supported, use `known` and list those distinct enum values. Several supported materials form a list, not `out_of_vocabulary`.
   - If an additional material is established but the palette cannot express it, retain the supported in-vocabulary list and describe the unrepresented material in existing evidence.
   - If no supported in-vocabulary material exists but an established material is outside the palette, use `out_of_vocabulary` with a null value and a reason naming that material.
   - If no material can be established because the available evidence cannot distinguish alternatives, use `unknown` with a null value and a reason. Preserve `unobservable` where the shared availability rules apply; absence of visibility is not a known material or a vocabulary gap.
6. **Applicability policy:** physical objects require a material claim, except classes `food`, `plant` and `animal`, which use `not_applicable` with a null value. Material portions omit the material attribute, and this takes precedence over the food exception: a dough portion omits material, while a whole fruit classified as a physical object has material `not_applicable`. Agents continue to omit all attributes. Places receive a material claim when applicable; use evidence-based availability rather than assuming a material from visibility alone.

**Evidence disagreements:** Disagreement alone does not force `unknown`. Retain materials meeting the distinguishing-evidence standard, omit unresolved materials from an otherwise supported list and explain the limitation in evidence. Use `unknown` only when no material can be established, subject to the other availability cases above.

**Attribute scope:** `entity_description` has no overall-shape attribute. The `shape` property in `entity_condition` records states such as folded or bent.

**Color selection**:

1. **Coverage:** rank supported palette colors by apparent surface coverage and choose the smallest set, up to three, that together covers roughly 80% of the entity's surface. This is approximate guidance, not a measurement requirement. Use `multicolored` alone when the three largest colors cannot cover roughly 80%. Never combine `multicolored` with another value.
2. **Surface:** count the entity's own finish, including paint, dye and print, by the area it covers. A small floral border on a white plate does not add a color; a blue print covering about half the plate does. Markings can independently describe the pattern. Exclude distinguishable dirt, residue, contents and reflections. If contamination hides the underlying surface and no other view establishes its color, use `unknown` rather than guessing. Opaque paint or another finish belonging to the object still counts as its surface color.
3. **Views and collections:** judge clear, representative views of the tracked entity across the clip, not only whichever face happens to face the camera at one moment. Judge a collection as the whole group.
4. **Shades and palette mappings:** pale and dark tints take their base hue: pale blue is `blue`, dark brown is `brown`. When no chromatic hue is supported, distinguish `black`, `grey` and `white` by apparent lightness, accounting for lighting; absence of a visible hue alone does not mean black. Off-white maps to `white`; cream, ivory, tan and khaki to `beige`; gold and brass to `yellow`; maroon and burgundy to `red`; navy to `blue`; copper and bronze to `brown`. Teal and turquoise map to whichever of `blue` or `green` they look closer to. Map other clearly visible hues to the nearest palette hue by appearance. Do not list two colors merely to hedge; use `unknown` when the evidence cannot support the choice.
5. **Silver:** use `silver` for a silver-colored metallic appearance, as stainless steel or aluminium may show. Judge appearance rather than assuming a material. A shiny red surface is `red`; matte grey is `grey`.
6. **Transparency:** `transparent` includes see-through and translucent material. Clear, untinted material is `transparent` alone. Tinted material adds the tint, e.g. `transparent` plus `green` for green translucent plastic. Transparency is separate from the limit of three surface colors and is not an additional colored area in the coverage calculation. If the surface meets the `multicolored` rule, record `multicolored` alone, omitting transparency under this convention.
7. **Availability and applicability:** use `unknown` with `value: null` and a reason when lighting, blur, occlusion or a hidden surface prevents a supported color judgment. Color does not use `out_of_vocabulary`; visible hues map to the palette above. Places receive color whenever it is visible and supported. Agents have no attributes; their clothing remains a separate entity. Other shared availability rules remain in force.

**Size measurement**:

- **Extent and scale:** Estimate the entity's longest overall dimension supported by the footage, not just the portion currently visible. Use a reliable scale reference, usually the wearer's hand. A hand is approximate, not a calibrated ruler. Another moment in the clip can establish the full extent of a partly visible entity. Full visibility alone does not establish scale. Judge physical dimensions, not weight, lifting ability or the number of hands used.
- **Changing size:** Use the largest supported longest dimension during the clip within that entity's own tracked lifetime. This applies to every entity requiring size, including a collection or material portion as a whole and a physical object that changes shape, such as a cloth being unfolded. For a collection, measure the group's overall extent, not its largest member or one typical member, and use length rather than area. After a split or merge creates a different entity, size each track separately within its own lifetime.
- **Applicability and uncertainty:** Size applies to physical objects and material portions. Places and agents omit size. The four bands cover all sizes, so do not use out\_of\_vocabulary for size. Use unknown with a null value and a reason when scale, extent or the correct band cannot be established, including an estimate straddling a cutoff. Do not force precision from an approximate hand reference. A flowing liquid can receive a size when its extent and scale are supported.
- **Examples:** A screw, cup, pot or closed laptop, and table can illustrate tiny, one\_hand, two\_hands and larger respectively, but the supported dimension decides the label. Examples and object class never override the cutoffs.

The cutoffs are a chosen annotation convention:

| Value | Longest overall dimension |
| --- | --- |
| `tiny` | Less than 5 cm. |
| `one_hand` | At least 5 cm and less than 25 cm. |
| `two_hands` | At least 25 cm and at most 50 cm, including 50 cm. |
| `larger` | Greater than 50 cm. |

**Sample JSON:**

```json
{
  "entity_description": [
    {
      "key": "cloth_001",
      "id": "entity_description:cloth_001",
      "entity_ref": "entity_tracks:cloth_001",
      "class_id": {
        "availability": "known",
        "value": "fabric"
      },
      "attributes": {
        "color": {
          "availability": "known",
          "value": [
            "blue"
          ]
        },
        "material": {
          "availability": "known",
          "value": [
            "fabric"
          ]
        },
        "size": {
          "availability": "known",
          "value": "one_hand"
        }
      },
      "evidence": [
        {
          "interval": {
            "start_s": 0,
            "end_s": 15
          },
          "observation": "The tracked object is a blue cloth. Before folding, its full longest dimension is approximately 20 cm relative to the wearer's hand; this is its largest supported extent during the interval.",
          "modality": "rgb"
        }
      ]
    }
  ]
}
```

## 7. entity\_condition

**Captures / significance:** One supported state of one entity property over one interval, giving independent timelines for changing properties.

**Upstream — required:** `entity_tracks`.

**Upstream — grounding/context:** `entity_kind`, `entity_description` when useful; neither is structurally required.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `entity_ref` | Identifies the tracked entity being annotated. | Existing record reference/key; no enum. |
| `property` | Selects the single entity property whose state is being recorded. | `integrity`, `shape`, `surface_residue`, `moisture`, `contents_presence`, `openness`, `activation` |
| `state.value` | Assesses the selected property during the condition interval. | `integrity`: `intact`, `separated`, `damaged`; `shape`: `folded`, `unfolded`, `bent`, `unbent`; `surface_residue`: `residue_visible`, `no_residue_visible`; `moisture`: `wet_visible`, `dry_verified`; `contents_presence`: `empty`, `nonempty`; `openness`: `open`, `closed`, `partly_open`; `activation`: `on`, `off`. |
| `inspected_region` | Identifies the entity region to which the condition assessment applies, not the camera's observation location. | Required key containing one enum string or `null`. Enum: `whole`, `top`, `bottom`, `side`, `edge`, `handle`, `working_end`, `interior`, `multiple_regions`. Whole-entity properties always use `whole`; local properties follow the scope rules below. No nested availability or new sub-fields. |

**Annotation rule:** No temperature, quantity, or execution details. Identify contents through entities and `inside` relations. Unknown is not empty/dry/off. Every interval must satisfy `end_s > start_s`; zero-duration intervals fail validation. Every record needs at least one evidence observation over the condition's interval.

**Condition-region rules**:

1. **Scope:** `inspected_region` describes where the condition assessment applies, not where the camera happened to look.
2. **Whole-entity properties:** for `shape`, `contents_presence`, `openness` and `activation`, automatically set `inspected_region` to `whole`. This identifies the assessment's scope, not complete visibility, and applies even when the state is unknown. It never changes an uncertain state into a known one.
3. **Local properties:** `integrity`, `surface_residue` and `moisture` use one supported region from the enum above, or `null`. Use `whole` only when evidence supports the entire entity as the scope; seeing the top of a plate does not establish that the whole plate is clean or dry. Use `multiple_regions` for one assessment spanning several regions but not the entire entity. Do not accumulate regions observed at different times into a single scope. Different states on different regions require separate records.
4. **Orientation and part precedence:** reuse the non-hand contact-region orientation and part conventions from Field 8, applied to condition scope rather than contact. Top, bottom and side follow the entity's natural upright; otherwise they follow physical up during the condition interval, not image up. A supported scope confined to one functional region uses `handle`, `working_end` or `interior`; scope spanning distinct parts uses `multiple_regions`. Rim, lip and corner are geometric `edge`. Scope must still be preserved: merely lying within a handle does not justify broadening a claim about its tip to the entire handle.
5. **Unsupported or unestablished region:** use `inspected_region: null` if the region cannot be established or no enum expresses it without broadening the assessment. Explain the reason in the existing evidence text, distinguishing insufficient evidence from an unexpressible scope. Do not introduce region availability values or a separate reason sub-field. Preserve and assess the condition state independently; a null region neither proves nor invalidates that state.
6. **Examples:** a folded-duvet shape record uses `whole`, even when one edge provides the visual evidence. A dry assessment supported only for a plate's top uses `top`, not `whole`. If "only the handle tip is wet" cannot be represented without expanding its scope, use `null` and explain the limitation in evidence.

**Condition-region scoring and reporting:**

- Exclude the fixed region on whole-entity properties from region scoring instead of awarding automatic points. Keep their other applicable record assessments.
- For local-property human-versus-human comparisons, compare regions only when both are non-null and report excluded pairs.
- For local-property model evaluation, a non-null reference region with a null predicted region is a region miss. A null reference region excludes that region comparison; it does not exclude other applicable scoring for the record.
- Never award agreement for `null` versus `null`. Report null rates and the number of scored and excluded region comparisons so exclusions cannot be mistaken for improved agreement.
- Report the effect of whole-entity region exclusion separately from local-region conversion and from footage-based annotation corrections. Keep other evaluator behavior and record matching fixed when isolating those effects. This change addresses region representation; it does not resolve missing or unmatched condition records.

**Sample JSON:**

```json
{
  "entity_condition": [
    {
      "key": "cloth_shape_001",
      "id": "entity_condition:cloth_shape_001",
      "entity_ref": "entity_tracks:cloth_001",
      "property": "shape",
      "interval": {
        "start_s": 7,
        "end_s": 15
      },
      "state": {
        "availability": "known",
        "value": "folded"
      },
      "inspected_region": "whole",
      "evidence": [
        {
          "interval": {
            "start_s": 7,
            "end_s": 15
          },
          "observation": "The cloth remains doubled over with overlapping layers.",
          "modality": "rgb"
        }
      ]
    }
  ]
}
```

## 8. spatial\_relations

**Captures / significance:** Positive pairwise spatial states: containment, support, contact, direction, orientation, and alignment.

**Upstream — required:** `entity_tracks` for the subject and object.

**Upstream — grounding/context:** No other field required. Use a dedicated spatial-relations call, separate from object motion; both can run in parallel after entity tracking.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `relation_type` | Selects the spatial category that constrains the permitted relation. | `topological_functional`, `directional`, `relative_orientation`, `alignment` |
| `subject_ref` | Identifies the entity whose relationship to the object is being described. | Existing record reference/key; no enum. |
| `object_ref` | Identifies the second entity in the pairwise spatial relation. | Existing record reference/key; no enum. |
| `relation.value` | Assesses the specific relationship between the referenced participants. | `topological_functional`: `inside`, `on`, `supported_by`, `attached_to`, `touching`, `next_to`, `part_of`; `directional`: `left_of`, `right_of`, `above`, `below`; `relative_orientation`: `parallel_to`, `perpendicular_to`, `oblique_to`, `faces_toward`, `faces_away_from`; `alignment`: `centered_on`, `collinear_with`, `aligned_with`. |
| `subject_contact_region.value` | Assesses which region of the subject participates in the contact interface. | One enum value, selected by the referenced entity rather than its subject/object slot. Hand: `fingers_only`, `palm_involved`. Non-hand: `top`, `bottom`, `side`, `edge`, `multiple_regions`, `handle`, `working_end`, `interior`. |
| `object_contact_region.value` | Assesses which region of the object participates in the contact interface. | One enum value, selected by the referenced entity rather than its subject/object slot. Hand: `fingers_only`, `palm_involved`. Non-hand: `top`, `bottom`, `side`, `edge`, `multiple_regions`, `handle`, `working_end`, `interior`. |
| `subject_feature` | Identifies the subject geometry needed to interpret an orientation or alignment. | Feature-name string; required for feature-dependent relations, no finalized enum. |
| `object_feature` | Identifies the object geometry needed to interpret an orientation or alignment. | Feature-name string; required for feature-dependent relations, no finalized enum. |

**Annotation rule:** Directional, orientation and alignment relations use the wearer's egocentric camera view, so records omit `reference_frame`. Contact-region top/bottom/side labels use the separate orientation rule below. Directional relations use image left/right/up/down: `left_of` means the subject appears to the left of the object in that view, not the object's intrinsic left. Split or end intervals when the relation changes with the view; a change caused by head/camera movement does not itself establish object motion. Keep subject/object features for orientation and alignment. Contact, containment, and support still require physical evidence; image overlap alone is insufficient. Both contact-region claims appear in every record; use `not_applicable` when the relation does not describe contact, not `no_contact`. No `holds` or `third_reference`. Directional, orientation and alignment relations are recorded only for pairs the wearer brings together or works with relative to each other (e.g. a portion and the plate it's set on, a lid and its jar, a cloth lined up with a table edge), not for every pair in view. Human annotators judge them by eye, without numeric tolerances. Every record needs at least one evidence observation, with its interval, describing what is seen.

**Relation definitions:** `inside` (dough in the bowl), `on` (a plate on the scale), `supported_by` (a broom leaning on a wall), `attached_to` (a label on a jar), `touching` (two dough balls side by side), `next_to` (right beside it, not touching), `part_of` (a drawer's handle). `left_of`, `right_of`, `above`, `below`: where the subject appears relative to the object in the camera view. `parallel_to`, `perpendicular_to`, `oblique_to`: how the named features' directions compare. `faces_toward`, `faces_away_from`: where the subject's named front points. `centered_on`: the subject's center is over the object's center; `collinear_with`: the features lie on one line; `aligned_with`: the features' edges or axes line up. Pick the relation that says the most: a plate on the scale is `on` it, not also `touching` it. Record relations that hold both ways, such as `touching`, `next_to` and `parallel_to`, once, from either side. A contact region that can't be seen is `unobservable`. For the wearer, record only what the wearer is on or in, e.g. sitting on a chair. Ignore insignificant changes shorter than half a second, subject to the hand-contact exception below; never use this smoothing to remove a distinct supported touch or bridge a real release. End the interval when either entity leaves the frame.

**Hand contact through worn coverings and brief-contact intervals**:

- For a hand–entity contact relation, contact by a worn glove or similar hand covering counts as contact by the hand. A gloved hand gripping a grinder can therefore have a hand–grinder parent relation. This exception does not extend to a held cloth, a held tool or a tool attached to the hand: their contact with an underlying surface is not hand contact with that surface. A glove may retain a separate clothing track for relevant observations such as damage.
- Keep each separately observable touch and its required parent contact relation, however short, with the actual supported positive-duration interval. Do not pad an interval to half a second. Reuse an existing valid parent when it contains the contact; otherwise create one.
- The half-second smoothing convention must not erase distinct touches, real releases or meaningful contact/grasp changes. Merge apparent fragments only when footage supports one continuing contact by the same hand with the same entity and unchanged contact type and grasp; do not bridge genuine no-contact gaps.
- Split the parent relation when contact releases, when its relation/region assessment changes, or when the hand-contact type or grasp changes. Each hand-contact record covers its whole parent relation and has no interval of its own.
- Several taps may belong to one action while remaining separate contact records and valid parent relations. There is no combined tapping-episode convention covering the intervening no-contact gaps.

**Spatial-relation value clarifications**:

- **Inside versus on:** Use `inside` when the subject occupies a container's interior space, including a shallow tray or dish; it does not need to be fully below the rim. Use `on` when the subject rests on a supporting surface without occupying a container's interior. The observed configuration decides. Entity class can support the judgment but does not determine it or introduce a required upstream dependency.
- **Attached versus touching:** Use `attached_to` while a physical connection still joins the entities, including a fitting or fastener being loosened. End attached\_to when that connection is released, then record whichever relation the footage supports. Support, containment or incidental contact alone does not establish attachment.
- **Specificity and uncertainty:** Retain the existing rule to choose the most specific supported relation: a fan resting on a chair seat is on, not also touching. If an obscured rim or connection prevents a supported judgment, retain the shared uncertainty convention with a null value and a reason rather than forcing a relation. Contact-region availability is assessed separately under its existing rules.

| Observed configuration | Relation |
| --- | --- |
| Mango occupying the interior of a fruit dish | `inside` |
| Dough occupying the interior of a shallow tray | `inside` |
| Fan resting on a chair seat | `on` |
| Lid simply resting on a pot, without a hinge or fastening connection | `on` |
| Lid joined to the pot by a hinge or fastening connection | `attached_to` |
| Fitting being loosened but still physically connected to a frame | `attached_to` |

**Contact-region rules**:

The existing `subject_contact_region` and `object_contact_region` claims retain their structure; only their known values change from free text to the fixed lists above. No new sub-fields are added. Do not add a part-name attribute or put free text into `value`; explanatory detail can remain in the existing reason and evidence.

- **Choose by participant:** Use the hand vocabulary for a hand on either side of the relation and the non-hand vocabulary for any other entity. Each claim describes that participant's own contact region: a plate on a counter has plate `bottom` and counter `top`.
- **Hands:** The thumb counts as a finger. `fingers_only` means finger contact without palm contact. Any palm contact, with or without finger contact, is `palm_involved`. A flat palm supporting a plate is palm\_involved. Do not assume fingers-only contact if palm involvement cannot be established.
- **Functional regions:** `handle` is the object's handle. `working_end` is the part of a tool that performs its work, such as a blade, axe head, tip or grinding disc. Decide by the tool's function using entity context and evidence, not the phrase alone: a container's tip is not a working end. `interior` means an inside surface is actually touched, such as a basin floor or inner wall; containment alone does not establish contact.
- **Precedence:** Contact spanning distinct parts at the same time, such as handle plus working end, is `multiple_regions`. Contact confined to one functional region is `handle`, `working_end` or `interior`, even when several faces within that region are touched. Rim-, lip- or corner-only contact is the geometric exception `edge`. Otherwise use geometry: multiple\_regions for simultaneous contact across more than one face or wrapping around a curved surface, then top, bottom or side for a single surface. Edge-only contact does not automatically count as contact across multiple faces.
- **Curved surfaces and timing:** A hand wrapped around a round fruit or ball counts as `multiple_regions`; a small patch on a curved surface does not qualify merely because it curves. Regions must be contacted at the same time, not accumulated over an interval. Fingers sliding from top to side need successive region assessments, not multiple\_regions.
- **Orientation and boundaries:** Top, bottom and side follow the object's natural upright when it has one, even if the object turns. Otherwise, top faces physically upward during the interval, bottom faces downward, and side faces laterally; physical up is not image up. Use unknown when the orientation needed to choose the region cannot be established. Split the spatial-relation record when the region assessment changes, including when rotation changes the region label for an object without a natural upright. The brief-change smoothing rule is subject to the hand-contact exception above: preserve distinct touches, real releases and meaningful contact/grasp or region changes needed for valid parent and child records.
- **Availability:** Keep the full shared convention: `known`, `unknown`, `unobservable`, `not_applicable`, `not_annotated` and `out_of_vocabulary`. A known region has one enum value. Non-known claims have `value: null` and a reason. Unknown means an applicable region cannot be determined; unobservable means the contact region cannot be seen; out\_of\_vocabulary means the region is established but cannot be expressed by the list; not\_applicable means the relation does not involve contact. For example, a description of "lid" should be resolved to geometry from context where possible, unknown when context is insufficient, or out\_of\_vocabulary only when an established region genuinely cannot be expressed. Not\_applicable is a substantive applicability assessment, not abstention.

**Contact-region evaluation:**

- In human-versus-human comparisons, score known region values by exact match. If either region is unresolved (unknown, unobservable or out\_of\_vocabulary), exclude the pair symmetrically from region-value agreement and report excluded coverage. Missing annotations are also outside region-value agreement and must be reported as missing coverage.
- In model comparisons with a known reference region, score known predictions by exact match; a non-known prediction does not supply the required region and is incorrect for region-value accuracy. Report prediction availability rates separately, distinguishing unknown and out\_of\_vocabulary from other statuses.
- If the reference region is unknown, unobservable, out\_of\_vocabulary or not\_annotated, exclude it from region-value accuracy and report excluded or missing coverage: there is no supported exact-match target. A reference marked not\_applicable is outside applicable region-value accuracy; assess applicability separately. Availability agreement can be evaluated separately from region-value accuracy. A vocabulary limitation is not automatically a model failure.

**Sample JSON:**

```json
{
  "spatial_relations": [
    {
      "key": "bowl_next_to_bag",
      "relation_type": "topological_functional",
      "subject_ref": "entity_tracks:green_bowl",
      "object_ref": "entity_tracks:pink_bag",
      "interval": {
        "start_s": 0,
        "end_s": 18
      },
      "relation": {
        "availability": "known",
        "value": "next_to"
      },
      "subject_contact_region": {
        "availability": "not_applicable",
        "value": null,
        "reason": "The next_to relation does not describe a contact interface."
      },
      "object_contact_region": {
        "availability": "not_applicable",
        "value": null,
        "reason": "The next_to relation does not describe a contact interface."
      },
      "evidence": [
        {
          "interval": {
            "start_s": 0,
            "end_s": 18
          },
          "observation": "The bowl and bag are positioned beside each other on the ground.",
          "modality": "rgb"
        }
      ],
      "id": "spatial_relations:bowl_next_to_bag"
    },
    {
      "key": "shelf_parallel_floor_001",
      "id": "spatial_relations:shelf_parallel_floor_001",
      "relation_type": "relative_orientation",
      "subject_ref": "entity_tracks:shelf_001",
      "object_ref": "entity_tracks:floor_001",
      "subject_feature": "top_surface",
      "object_feature": "floor_surface",
      "interval": {
        "start_s": 8,
        "end_s": 15
      },
      "relation": {
        "availability": "known",
        "value": "parallel_to"
      },
      "subject_contact_region": {
        "availability": "not_applicable",
        "value": null,
        "reason": "This orientation relation does not describe contact."
      },
      "object_contact_region": {
        "availability": "not_applicable",
        "value": null,
        "reason": "This orientation relation does not describe contact."
      },
      "evidence": [
        {
          "interval": {
            "start_s": 8,
            "end_s": 15
          },
          "observation": "The shelf top and visible floor surface have parallel orientations.",
          "modality": "rgb"
        }
      ]
    },
    {
      "key": "hand_cup_handle_001",
      "id": "spatial_relations:hand_cup_handle_001",
      "relation_type": "topological_functional",
      "subject_ref": "entity_tracks:hand_right",
      "object_ref": "entity_tracks:cup_001",
      "interval": {
        "start_s": 0,
        "end_s": 3
      },
      "relation": {
        "availability": "known",
        "value": "touching"
      },
      "subject_contact_region": {
        "availability": "known",
        "value": "fingers_only"
      },
      "object_contact_region": {
        "availability": "known",
        "value": "handle"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 0,
            "end_s": 3
          },
          "observation": "The right thumb and fingers contact the cup's handle while the palm remains clear.",
          "modality": "rgb"
        }
      ]
    },
    {
      "key": "plate_on_counter_001",
      "id": "spatial_relations:plate_on_counter_001",
      "relation_type": "topological_functional",
      "subject_ref": "entity_tracks:plate_001",
      "object_ref": "entity_tracks:counter_001",
      "interval": {
        "start_s": 0,
        "end_s": 3
      },
      "relation": {
        "availability": "known",
        "value": "on"
      },
      "subject_contact_region": {
        "availability": "known",
        "value": "bottom"
      },
      "object_contact_region": {
        "availability": "known",
        "value": "top"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 0,
            "end_s": 3
          },
          "observation": "An oblique view shows the plate resting with its bottom against the counter's top surface.",
          "modality": "rgb"
        }
      ]
    }
  ]
}
```

## 9. object\_motion

**Captures / significance:** One independently timed motion of one entity, described by one type and one direction assessment in the wearer's egocentric camera view. Simultaneous motions are separate records with their own intervals, which may overlap or be identical.

**Upstream — required:** `entity_tracks` for the entity being annotated.

**Upstream — grounding/context:** No other field required. Use a dedicated object-motion call, separate from spatial relations; both can run in parallel after entity tracking.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `entity_ref` | Identifies the tracked entity undergoing the motion. | Existing `entity_tracks` reference; no enum. |
| `type.value` | Identifies the single motion represented by this record. | `translate`, `rotate`, `deform`, `falling`, `stationary`. |
| `direction.value` | Describes this motion's direction in the wearer's camera view. | `left`, `right`, `up`, `down`, `clockwise`, `counterclockwise`. |

**Record structure:** Each record has one `entity_ref`, one interval, and required record-level `type` and `direction` claims using the shared availability/value/reason convention. Each known claim contains one enum value, never a list. Every record has its own key/id and evidence. Do not emit a `components` array or a `trajectory` field.

**Interval boundaries:** Capture one continuous interval during which this motion's type and direction assessments remain consistent, with the back-and-forth episode exception below. Start at the first supported frame; end when this motion stops, its type/direction assessment changes, the entity leaves the frame, or the clip ends. If it continues with a changed assessment, start a new record at that boundary. Ignore changes shorter than half a second. All intervals must satisfy `end_s > start_s`; zero-duration intervals fail validation.

Compatible simultaneous motions use separate records. If an object changes place and orientation at the same time, record translate and rotate with independently supported intervals. A translation from 10–18 seconds and rotation from 13–15 seconds require two records; the translation is not split when rotation starts or stops. Falling is the exception: do not add translate for the same falling displacement, but record a simultaneous rotation separately. Keep separated episodes as separate records and do not bridge gaps. Do not annotate stationary alongside movement of the same entity. Stationary is recorded only when being held steady is relevant; gaps do not automatically mean stationary.

The frame remains the wearer's egocentric camera view: left/right/up/down follow image axes, including on rotated or upside-down footage, not physical up. Clockwise/counterclockwise follow the observed rotation in that view. Camera movement alone does not establish physical object motion. Evidence uses explicit source timestamps and must support the motion and its attributes over the record's interval; every record needs at least one evidence observation describing what is seen.

**Motion definitions**:

| Type | Definition |
| --- | --- |
| `translate` | The object changes place, including lifting, lowering, pushing, pulling and sliding. |
| `rotate` | The object changes orientation, including turning or tipping around an axis or pivot. Includes the former tilt type. |
| `deform` | The object changes shape. |
| `falling` | The object drops without support. Do not add translate for the same movement; a simultaneous rotation still gets its own record. |
| `stationary` | Held steady while being worked on, only when it matters. |

**Direction rules:**

- **Translation:** Use image left, right, up or down when supported. A clearly established, purely toward-or-away motion is `out_of_vocabulary` because the direction list cannot express it. If the footage does not establish depth motion, use unknown rather than inferring depth from a lack of lateral motion. Do not automatically convert toward/away to down/up.
- **Rotation:** Use clockwise or counterclockwise when the rotation's direction in the image is established. Use `not_applicable` when the observed rotation has no meaningful clockwise/counterclockwise direction in that view, such as a clear out-of-plane flip. Use unknown or unobservable when evidence cannot establish the relevant direction; uncertainty is not inapplicability.
- **Back-and-forth episodes:** A continuous back-and-forth episode is one motion record with direction availability `not_applicable`, a null value and a reason identifying the back-and-forth motion, even if the episode gradually drifts. Choose the type from the observed motion, e.g. translate for back-and-forth displacement or rotate for angular oscillation. Do not split every stroke at a reversal. Add a separate translate record only when footage supports distinct transport of the object, such as being carried somewhere, rather than gradual drift from the strokes.
- **Worked examples:** Scrubbing that gradually progresses across a plate is one back-and-forth record, not a separate drift record. A tool still oscillating while the wearer carries it to another workstation can have an oscillation record and a separate transport record, each with its own supported interval and evidence.
- **Other types and availability:** Stationary uses direction availability not\_applicable. For deform, use an allowed direction only when it meaningfully describes the deformation; otherwise use not\_applicable. Use the shared availability convention throughout: unknown when evidence is insufficient to decide, unobservable when the relevant direction cannot be seen, and out\_of\_vocabulary when a clearly established direction cannot be expressed by the enum. Non-known claims have a null value and a reason. No new availability values are introduced.

**Sample JSON:**

Assume the block and sponge are tracked. The block's translation lasts 10–18 seconds, while clockwise rotation occurs only during 13–15 seconds. The two records overlap; translation remains one continuous record despite rotation starting and stopping. The separate sponge example shows a back-and-forth episode with gradual drift and no trajectory sub-field.

```json
{
  "object_motion": [
    {
      "key": "block_translate_001",
      "id": "object_motion:block_translate_001",
      "entity_ref": "entity_tracks:block_001",
      "interval": {
        "start_s": 10,
        "end_s": 18
      },
      "type": {
        "availability": "known",
        "value": "translate"
      },
      "direction": {
        "availability": "known",
        "value": "right"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 10,
            "end_s": 18
          },
          "observation": "The block moves right along an approximately straight path throughout this interval.",
          "modality": "rgb"
        }
      ]
    },
    {
      "key": "block_rotate_001",
      "id": "object_motion:block_rotate_001",
      "entity_ref": "entity_tracks:block_001",
      "interval": {
        "start_s": 13,
        "end_s": 15
      },
      "type": {
        "availability": "known",
        "value": "rotate"
      },
      "direction": {
        "availability": "known",
        "value": "clockwise"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 13,
            "end_s": 15
          },
          "observation": "The marked face of the moving block turns clockwise in the wearer's view during this interval.",
          "modality": "rgb"
        }
      ]
    },
    {
      "key": "sponge_scrub_001",
      "id": "object_motion:sponge_scrub_001",
      "entity_ref": "entity_tracks:sponge_001",
      "interval": {
        "start_s": 20,
        "end_s": 25
      },
      "type": {
        "availability": "known",
        "value": "translate"
      },
      "direction": {
        "availability": "not_applicable",
        "value": null,
        "reason": "This record covers one continuous back-and-forth scrubbing episode; gradual drift across the plate is not separate transport."
      },
      "evidence": [
        {
          "interval": {
            "start_s": 20,
            "end_s": 25
          },
          "observation": "The sponge repeatedly reverses across the plate while the scrubbing area gradually shifts to the right.",
          "modality": "rgb"
        }
      ]
    }
  ]
}
```

## 10. hand\_contact

**Captures / significance:** Contact type and grasp configuration for each established hand–object contact relation.

**Upstream — required:** `spatial_relations`; `entity_tracks` identities are inherited through the parent relation.

**Upstream — grounding/context:** Relevant hand/object `object_motion` plus the parent relation and entity context.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `spatial_relation_ref` | Identifies the parent contact relation supplying the entities, regions, and enclosing interval. | Existing record reference/key; no enum. |
| `contact_type.value` | Identifies the highest-priority supported way the hand contacts the referenced entity during the parent relation's interval. | One enum when known: `grasping`, `supporting`, `pressing`, `sliding`, `tapping`, `resting_contact`, `other_visible_contact`, in precedence order. Non-known claims use null. |
| `grasp_type.value` | Assesses the hand's grip configuration when grasping is established. | `hook`, `pinch`, `wrap`, `other_visible_grasp`. |

**Annotation rule:** Exactly one record per hand–entity contact relation, referenced by `spatial_relation_ref`. A record has no interval of its own; it applies over its parent relation's interval. When the contact type or grasp changes, split the parent relation (Field 8) instead. Identities and regions come from the parent. Known non-grasp contact uses grasp\_type availability `not_applicable`; uncertain configurations use the shared unknown or unobservable availability as defined below, not “other.” Use the supplied video with the parent spatial-contact record and relevant motion context. The UI can provide visual grasp examples. Every record needs at least one evidence observation, with its interval, describing the contact itself (e.g. the thumb and index-finger pads close on opposite sides of the handle); the parent touching relation's evidence is its contacts' observations. When `other_visible_contact` or `other_visible_grasp` is chosen, the claim's `reason` says what it is. Record every touch, even brief or accidental ones; touching two things at once is two contacts. Keep separately observable short touches and their required parent relations under Field 8's brief-contact exception. Merge only fragments of one supported continuing contact with the same type and grasp; retain real releases and meaningful grip changes, however brief, as separate parent relations. Ignore small finger shifts only when they do not change the contact or grasp. Several taps may share an action but remain separate contact records.

**Contact-type definitions and rules**:

`contact_type.value` is a single enum value. Non-known claims use `value: null` and a reason. The shared availability convention is unchanged.

**Scope:** Describe contact by the hand, including a worn glove or similar hand covering. Contact through a held cloth or tool is not hand contact with the underlying surface; a tool attached to the hand is not a hand covering. A gloved hand gripping a grinder is grasping the grinder. A hand gripping a cloth is grasping the cloth, but the cloth sliding over a table is not hand contact with the table. Apply the same convention to the parent hand–entity spatial relation in Field 8.

| Contact type | Definition |
| --- | --- |
| `grasping` | The fingers close around or onto the entity, including carrying a tray by gripping its rims. |
| `supporting` | Holds the entity up from below without the fingers closing, e.g. a plate on a flat palm. |
| `pressing` | Pushes into the entity. Select this only with observable evidence of pushing; the physical force inherent in any touch does not by itself establish pressing. |
| `sliding` | The hand's contacting surface, including a worn glove or similar hand covering, moves along the entity's surface. A held tool sliding while the hand moves does not establish hand sliding against the underlying surface. |
| `tapping` | A brief touch followed by immediate withdrawal, with no sustained push or movement along the surface. A brief contact with observable pushing is pressing. |
| `resting_contact` | Lies on the entity without pushing or holding it. |
| `other_visible_contact` | A clear contact that fits none of the defined types; a reason describing it is required. Never use this for uncertainty. |

**Precedence:** When several types apply at the same time, record the highest in this order: `grasping` → `supporting` → `pressing` → `sliding` → `tapping` → `resting_contact` → `other_visible_contact`. This is a recording convention, not a claim that lower-priority contact behaviors did not occur. For example, grasping while pressing is recorded as `grasping`.

- **Evidence and intervals:** Classify contact with the referenced entity from the footage, not from an activity name. Bracing, a fist against an upright and sifting through screws can involve different types depending on what is observed. Precedence resolves simultaneous types only; it must not combine sequential contact types over time. Split the parent relation on changes in the selected contact type or grasp configuration, retaining the existing rules for contact intervals and small finger shifts.
- **Uncertainty:** Use `unknown` when the evidence is insufficient to decide and `unobservable` when the relevant contact cannot be seen. Both use a null value and a reason. Other shared availability statuses remain unchanged.
- **Grasp applicability:** Grasp type applies when grasping is established; its contact type is `grasping`. Known non-grasp contact gives grasp\_type availability `not_applicable` with a null value and a reason. Uncertain contact is not automatically non-grasping.

**Contact-type evaluation:**

Use exact-match scoring of the selected enum on matched records, with the established availability convention: unresolved human comparisons are excluded symmetrically with coverage reported; non-known model predictions are incorrect against known references; unresolved or unannotated reference values are excluded from value accuracy with coverage reported. Assess applicability and availability separately.

**Grasp definitions:** Grasp types apply only when grasping: `hook`: fingers hooked around or over the object without thumb opposition; palm contact is allowed. `pinch`: the thumb opposes one or more fingers, with no palm contact with the grasped object. `wrap`: the fingers close around the object with palm contact. `other_visible_grasp`: the configuration is clear and fits none of these categories; a reason describing the configuration is required.

**Grasp classification rules**:

The existing `grasp_type` claim retains its availability/value/reason structure. Its known value is one of the four enums above; no new sub-fields or pinch-subtype attributes are added.

- **Applicability:** A known grasp type requires known `contact_type.value` to be `grasping`. Known non-grasp contact uses grasp\_type availability `not_applicable` with `value: null` and a reason. A flat palm under a plate is supporting contact, not a wrap. Uncertain grasping does not automatically mean not\_applicable.
- **Decision order:** Establish grasping, check hook first, then distinguish pinch from wrap. A hook can touch the palm and still remains hook when the fingers are hooked around or over the object without thumb opposition. Palm contact alone does not establish wrap; the fingers must also close around the object. For thin rims and flat edges, classify the observed hand configuration rather than the object's shape. Use other\_visible\_grasp only for a sufficiently clear configuration that fits none of the three categories.
- **Palm involvement:** This means actual palm contact with the grasped object, matching the contact-region convention, not merely mechanical involvement in supporting the grip.
- **Availability:** Keep the full shared availability convention unchanged. Use `unobservable` when the relevant grip configuration cannot be seen and `unknown` when available evidence is insufficient to classify it, including partial visibility, blur or an ambiguous viewing angle. Non-known claims have `value: null` and a reason. `other_visible_grasp` is a known enum value for a clear configuration that fits none of the defined categories, never a substitute for uncertainty; its reason is required.
- **Contact-region review:** Flag pinch with `palm_involved` and wrap with `fingers_only` for review, not automatic rejection or relabeling. Compare the same hand and object over overlapping intervals using the parent spatial relation and whichever participant is the hand. Hook permits either hand-region value. Review flags are validation output, not new annotation sub-fields.

**Grasp-type evaluation:**

- Use the same evaluation convention as contact regions: retain the current record-matching process and score known values by exact match. In human-versus-human comparisons, exclude pairs symmetrically from grasp-value agreement when either grasp is unresolved and report excluded or missing coverage. In model comparisons with a known reference grasp, non-known predictions are incorrect for grasp-value accuracy; report prediction availability rates separately.
- References with unknown, unobservable, out\_of\_vocabulary or not\_annotated availability are excluded from grasp-value accuracy, with excluded or missing coverage reported. Not\_applicable references are outside applicable grasp-value accuracy; assess applicability separately rather than treating not\_applicable as abstention. Availability agreement can be assessed separately. Exact-match scoring applies to this field on matched records and does not replace evaluation of other fields.

**Sample JSON:**

```json
{
  "hand_contact": [
    {
      "key": "left_hand_bottle_rest_01",
      "spatial_relation_ref": "spatial_relations:left_hand_bottle_neck_contact_01",
      "contact_type": {
        "availability": "known",
        "value": "resting_contact"
      },
      "grasp_type": {
        "availability": "not_applicable",
        "value": null,
        "reason": "The fingertips rest against the bottle neck without grasping it."
      },
      "evidence": [
        {
          "interval": {
            "start_s": 10,
            "end_s": 11
          },
          "observation": "The fingertips remain against the bottle neck while the thumb stays apart.",
          "modality": "rgb"
        }
      ],
      "id": "hand_contact:left_hand_bottle_rest_01"
    },
    {
      "key": "left_hand_bottle_pinch_01",
      "spatial_relation_ref": "spatial_relations:left_hand_bottle_neck_contact_02",
      "contact_type": {
        "availability": "known",
        "value": "grasping"
      },
      "grasp_type": {
        "availability": "known",
        "value": "pinch"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 11,
            "end_s": 13
          },
          "observation": "The thumb and index-finger pads close against opposite sides of the neck and remain opposed, while the palm stays clear of the bottle.",
          "modality": "rgb"
        }
      ],
      "id": "hand_contact:left_hand_bottle_pinch_01"
    },
    {
      "key": "left_hand_bottle_wrap_01",
      "spatial_relation_ref": "spatial_relations:left_hand_bottle_body_contact_01",
      "contact_type": {
        "availability": "known",
        "value": "grasping"
      },
      "grasp_type": {
        "availability": "known",
        "value": "wrap"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 13,
            "end_s": 15
          },
          "observation": "The bottle body sits against the palm while the fingers wrap around one side and the thumb closes around the other.",
          "modality": "rgb"
        }
      ],
      "id": "hand_contact:left_hand_bottle_wrap_01"
    }
  ]
}
```

## 11. actions

**Captures / significance:** Observable operations expressed in free text, with participating entities and a reset assessment using the reversibility labeling policy below.

**Upstream — required:** `entity_tracks`.

**Upstream — grounding/context:** `spatial_relations`, `object_motion` as context only; actions do not reference their records. No `hand_contact` input dependency.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `description.value` | Describes the observed operation or grouped work in readable language. | Free text; no fixed enum. |
| `participants` | Lists entities participating in this action and their local roles. | Array; no additional enum. |
| `participants[].entity_ref` | Identifies a tracked participant in the action. | Existing record reference/key; no enum. |
| `participants[].role` | Identifies what that entity does in this action. | `actor`, `target`, `tool` |
| `reset_assessment` | Classifies relevant observed effects under the reversibility labeling policy and states the restoration scope and assumptions. | Object; see nested subfields. |
| `reset_assessment.reversibility.value` | Classifies configuration-only/no-lasting-change effects versus effects including a material change under the policy below; not a guarantee of physical undoability. | `reversible`, `irreversible`. |
| `reset_assessment.initial_state` | Describes the setup before the action against which restoration is described, rather than narrating the action. | Free text; no fixed enum. |
| `reset_assessment.conditions` | States what would count as restored and the assumptions relied on by the assessment. | Nonempty array of free-text state/assumption statements; at least one defines the restored state. Not reset instructions or a repetition of the action. |

**Annotation rule:** Define each action interval from the observed activity. Review the entire assigned video interval to capture all relevant actions. Apply the reversibility labeling policy below to relevant observed effects, including accidental ones, using the action, scene and physical knowledge. Later footage demonstrating a reset is not required. Conditions state what would count as restored and relevant assumptions; retain unknown when an unresolved premise could change the policy label. No separate reset IDs/targets/basis/evidence wrapper. Every action needs at least one evidence observation, with its interval, describing what is seen rather than restating the description. Participant roles: `actor` is who performs the action; `target` is what is acted on, including where it comes from or goes to (e.g. the bowl dough is scooped from); `tool` is what the actor holds or operates to act on the target. For a member transfer, include the member and relevant source or destination collections through existing target roles, explaining their roles in the description. Record the transfer once, not separately for the member and its collection. The surface or place where the work happens is not a participant. Use the action-segmentation rules below to identify observable operations, keep continuous transfers together, and distinguish independent simultaneous work from supporting hand contributions. In most clips something is happening at every moment, so each action usually starts where the previous one ended; leave a gap only when the wearer really does nothing.

**Action segmentation**:

1. **Unit:** One action is one observable operation on a focal target. Focal target is an annotation concept, not a new sub-field. Other participants, including a source container or destination, can still be listed under the existing participant rules.
2. **Continuous transfers:** A continuous transfer is one action, running from taking the object until releasing it or until a distinct operation starts on that transfer's focal target. Picking up, carrying and placing are phases of the transfer, not separate actions. A transfer can begin with an object already held: after scrubbing a mug, its final transfer starts when movement toward the destination begins. Passive holding during scrubbing does not extend the preceding transfer. An unrelated operation by the other hand can overlap without ending the transfer.
3. **Boundaries and tools:** Start a new action when the operation or focal target changes. Switching tools starts a new action once work resumes with the new tool. Putting the old tool down and retrieving the new tool from elsewhere are their own transfers.
4. **Repetition:** Repeated strokes of the same operation on the same target are one action; brief pauses do not split it. Each completed scoop-and-delivery is a separate transfer, even when successive scoops use the same source, destination or collection track. Do not merge a sequence of completed transfers into one action merely because the operation and entity references repeat.
5. **Adjustments and reaches:** Incidental grip adjustments and preparatory reaches belong to the operation they serve. A reach that retrieves an object from elsewhere belongs to its own retrieval transfer, not a separate reach action followed by another transfer.
6. **Simultaneous work:** Only independent operations at the same time create overlapping actions. A hand steadying a mug while the other scrubs contributes to the same scrubbing action; the steadying hand is a holder in hand\_role. Different hand movements alone do not establish different actions.

| Observed work | Segmentation |
| --- | --- |
| Pick up a mug, scrub it, then put it down | Three actions: initial transfer ending when scrubbing starts; scrub; final transfer starting with the mug already held and ending at release. |
| Take, carry and dump one scoop of soil into a container without an intervening distinct operation | One transfer action. Each subsequent completed scoop-and-delivery is a separate action. |
| Scrub a pot, put the scrubber down, take a sponge, then scrub again | Scrub; transfer scrubber to its resting place; retrieve sponge until scrubbing starts; scrub with sponge. |
| Several wipes of one fan blade | One wiping action, including incidental grip adjustments and brief pauses within that operation. |
| Smooth a duvet with several strokes | One smoothing action. |

**Dependencies:** Action descriptions, participants, reset assessments and evidence must agree with action boundaries. Hand-role intervals must lie within the referenced action. Keep task membership, objectives, criteria, outcomes, rationale, caption and references consistent with the action segmentation.

**Reversibility labeling policy**:

Assess the action's observed, relevant effects, including accidental effects, rather than its inferred purpose or only where objects end up. The existing labels classify the kind of observed change under this annotation policy; they do not guarantee that a configuration can physically be restored or that a material change cannot be undone.

- **Reversible:** Relevant effects are configuration changes, or there is no lasting relevant change. Configuration includes position, orientation, open/closed or fastened/unfastened state, and rearrangement of loose material without a qualifying material change.
- **Irreversible:** Relevant effects include a material change: coating or applying material to an entity, removing residue or constituent material, using material up, cutting, breaking, fusing or permanently reshaping it. This is a deliberate labeling convention rather than a universal claim about physical undoability.
- **Transfers versus material changes:** Moving an intact object into or out of a container, or transferring/rearranging loose material without changing its material state or structure, is a configuration change. A change in a container's contents alone does not establish material alteration. Putting a spoon in a drawer is therefore reversible under this policy. Pouring water from one vessel into an empty vessel, with only relocation established and no qualifying material change, is also reversible. Applying soap as a coating to a sponge or rinsing residue off a plate is a material change when that effect is established. Do not infer a material change merely because an action is called pouring, rinsing, soaping or mixing.
- **Mixed and accidental effects:** A supported relevant material change takes precedence over accompanying configuration changes. Moving a glove while accidentally cutting it is irreversible. Conditions must not exclude an observed relevant material effect merely to obtain a reversible label.
- **Uncertainty:** Keep justified unknown claims when a premise that could change the policy label is unresolved, e.g. whether an action only moved a component or also broke it, or whether a fastener was damaged. Unknown uses a null value and a reason under the shared convention. Do not force a known value during review. Once glue application is established, the addition is a material change under this policy whether or not it has cured; curing uncertainty alone does not make that classification unknown.
- **Restoration scope and assumptions:** `conditions` gives the state that would count as restored and the assumptions the assessment relies on. Describe a state, not a reset instruction or a repetition of the action. `initial_state` describes the setup before the action, not a narration of it. The label remains a classification under this policy, not an assessment of whether available resources permit an actual reset.

| Supported observed effect | Policy label and scope |
| --- | --- |
| Moving or turning an intact object | `reversible`: configuration change only. |
| Zipping or tightening a screw without damage | `reversible`: open/closed or fastening state changes. |
| Loosening soil by rearranging loose material, without crushing or structural breakage | `reversible`: arrangement changes. |
| Crushing clods | `irreversible` when breakage of their structure is established. |
| Rinsing a plate | `irreversible` when residue removal or another qualifying material effect is established; the action name alone is insufficient. |
| Dipping a sponge in soap | `irreversible` when soap application to the sponge is established. |
| Grinding a blade | `irreversible` when material removal is established. |
| A disc catches and cuts a glove | `irreversible`: the observed accidental cut counts. |
| Looking or holding still with no lasting relevant change | `reversible` under the policy. |

**Reset-text example:** `initial_state`: "The zipper is open halfway." `conditions`: "Restoration means the slider is at its original halfway-open position"; "The zipper teeth and slider remain undamaged." Do not substitute an instruction such as "open the zipper again" for the restoration state.

**Reset assessment scope:** Reset assessments contain reversibility, initial\_state and conditions, with their grounding and uncertainty requirements.

**Sample JSON:**

```json
{
  "actions": [
    {
      "key": "open_drawer_001",
      "id": "actions:open_drawer_001",
      "interval": {
        "start_s": 0,
        "end_s": 3
      },
      "description": {
        "availability": "known",
        "value": "The person pulls the drawer open."
      },
      "participants": [
        {
          "entity_ref": "entity_tracks:main_agent",
          "role": "actor"
        },
        {
          "entity_ref": "entity_tracks:drawer_001",
          "role": "target"
        }
      ],
      "reset_assessment": {
        "reversibility": {
          "availability": "known",
          "value": "reversible",
          "reason": "The observed effect is a change in the drawer's position/open state, with no qualifying material change established; this is reversible under the labeling policy."
        },
        "initial_state": "The drawer is closed.",
        "conditions": [
          "Restoration means the drawer is at its original closed position.",
          "The drawer and its mechanism remain undamaged."
        ]
      },
      "evidence": [
        {
          "interval": {
            "start_s": 0,
            "end_s": 3
          },
          "observation": "The person pulls the closed drawer outward until its interior is exposed.",
          "modality": "rgb"
        }
      ]
    }
  ]
}
```

## 12. lineage

**Captures / significance:** Physical origin links between distinct source and resulting entities, including splits and merges.

**Upstream — required:** `entity_tracks` for result and every source.

**Upstream — grounding/context:** `entity_kind`, `actions`; relevant `entity_condition` can clarify the material change without proving causation.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `result_entity_ref` | Identifies the distinct entity produced by the physical derivation. | Existing record reference/key; no enum. |
| `source_entity_refs` | Identifies the source entities from which the result physically originates. | Nonempty array of existing `entity_tracks` references; no enum. |
| `relation.value` | Identifies how the resulting entity physically originates from its sources. | `derived_from`, `split_from`, `merged_from`. |

**Annotation rule:** One resulting entity per record, one or more sources. Retain distinct piece identities when relevant. When a small piece comes off a source, the source keeps existing and only the piece is new; when a source splits into comparable parts, each part is new and the source ends at the split. This describes physical derivation, not two observations of the same identity; an intact resulting piece need not be damaged. An existing member entering or leaving a collection is a membership change, not physical derivation. Collection formation, emptying and refilling under Field 1 do not by themselves create lineage; do not add `split_from` or `merged_from` for those events. The result of `merged_from` may be an entity that already existed before the merge; it keeps its identity (e.g. a piece pressed into an existing ball). Lineage records carry no time of their own: when an event creates the result, the result's `created_at_s` marks it; when a source stops existing, the source's `destroyed_at_s` marks it. Every record needs at least one evidence observation of the derivation, describing what is seen.

**Sample JSON:**

```json
{
  "lineage": [
    {
      "key": "piece_a_origin",
      "id": "lineage:piece_a_origin",
      "result_entity_ref": "entity_tracks:piece_a",
      "source_entity_refs": [
        "entity_tracks:sheet_001"
      ],
      "relation": {
        "availability": "known",
        "value": "split_from"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 3,
            "end_s": 5
          },
          "observation": "The sheet separates into two pieces; piece A is one resulting piece.",
          "modality": "rgb"
        }
      ]
    },
    {
      "key": "piece_b_origin",
      "id": "lineage:piece_b_origin",
      "result_entity_ref": "entity_tracks:piece_b",
      "source_entity_refs": [
        "entity_tracks:sheet_001"
      ],
      "relation": {
        "availability": "known",
        "value": "split_from"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 3,
            "end_s": 5
          },
          "observation": "Piece B separates from the same original sheet.",
          "modality": "rgb"
        }
      ]
    },
    {
      "key": "piece_2b_into_portion_2",
      "id": "lineage:piece_2b_into_portion_2",
      "result_entity_ref": "entity_tracks:dough_2",
      "source_entity_refs": [
        "entity_tracks:piece_2b"
      ],
      "relation": {
        "availability": "known",
        "value": "merged_from"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 11.4,
            "end_s": 11.8
          },
          "observation": "The small piece is pressed onto portion 2 and is no longer separate; portion 2 keeps its earlier created_at_s and piece_2b gets destroyed_at_s 11.8.",
          "modality": "rgb"
        }
      ]
    }
  ]
}
```

## 13. hand\_role

**Captures / significance:** Each hand's functional contribution to a particular action, including changing coordination.

**Upstream — required:** `actions`, `entity_tracks` (hand identity).

**Upstream — grounding/context:** `hand_contact`, `object_motion`, `spatial_relations` can clarify contributions but are not mandatory.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `action_ref` | Identifies the single action to which this annotation applies. | Existing record reference/key; no enum. |
| `hand_ref` | Identifies the tracked hand whose contribution is assessed. | Existing record reference/key; no enum. |
| `role.value` | Assesses the hand's functional contribution to the referenced action. | `manipulator`, `holder`, `receiver`. |
| `coordination.value` | Assesses how the participating hands or agents work together. | `multi_agent`, `handoff`, `bimanual`, `unimanual`. |

**Annotation rule:** Annotate contributing intervals only, within the referenced action; no `inactive` records. A stationary holder that contributes to the action is active. Split on role/coordination changes; missing records do not prove inactivity. If a hand clearly takes part but its role cannot be determined, use an unknown role claim with a reason; if it cannot be seen whether the hand takes part at all, write no record for it. Every record needs at least one evidence observation, with its interval, describing what the hand is seen doing.

**Role definitions**:

- `manipulator`: performs or actively assists the referenced action's operation, directly on the target or through a tool.
- `holder`: supports, steadies or carries a relevant object without performing the referenced action's operation.
- `receiver`: takes control of an object passed from another hand or person.

**Role selection rules:**

- **Follow the operation:** Judge the hand's contribution to the referenced action, not movement alone. For pick-up, placement and transport actions, the hand performing that movement is a manipulator; if both hands perform it together, both are manipulators. A hand steadying a bowl does not become a manipulator for a stirring action merely because the bowl moves while the wearer walks.
- **Tools and supporting work:** A hand holding a tool while using it to perform the operation is a manipulator, even if the target stays still, e.g. scrubbing a plate with a sponge. Holding a tool along for the ride is holder only when that holding contributes to the referenced action. A hand steadying the plate while the other scrubs is a holder. Hands that do not contribute get no record.
- **Transfers:** Receiver takes precedence during the receiving phase of a handoff. Receiving is an interval, not a permanent role: after the transfer ends, assess the hand's subsequent contribution and split the record if its role changes.
- **Uncertainty:** Keep the shared claim convention unchanged. When a hand clearly contributes but its role cannot be determined, use unknown with a null value and a reason. If participation itself cannot be established, create no record. Missing records do not establish inactivity.
- **Coordination:** Judge coordination from observed contributions to the same interaction, not from whether hand-role labels match. Both a hand turning a plate while the other scrubs and two hands jointly lifting a box can be `bimanual`. Apply the coordination definitions and precedence below.

**Hand-role evaluation:**

Use the same value-scoring convention as contact regions and grasp type: retain the existing record-matching process and compare known role values by exact match. For human-versus-human comparisons, exclude unresolved pairs symmetrically and report excluded or missing coverage. For model comparisons with a known reference role, a non-known prediction is incorrect for role-value accuracy; report prediction availability rates separately. Exclude unresolved or unannotated references from role-value accuracy and report their coverage. Not\_applicable references are outside applicable role-value accuracy; assess applicability separately, not as abstention. Availability agreement can be assessed separately.

**Coordination definitions and precedence**:

The existing `coordination` claim keeps its structure. Choose the first applicable value in this order:

| Priority | Value | Definition |
| --- | --- | --- |
| 1 | `multi_agent` | Another person contributes to the same interaction with the wearer, including a transfer between people. Being nearby or doing unrelated work does not count. |
| 2 | `handoff` | An object passes from one of the wearer's hands to the other, with responsibility for holding or controlling it shifting between them. |
| 3 | `bimanual` | Both of the wearer's hands contribute to the same interaction during the same interval. |
| 4 | `unimanual` | Exactly one of the wearer's hands contributes, with sufficient evidence to distinguish one-hand from two-hand participation. |

**Coordination rules:**

- **Contribution:** A hand contributes when it performs or supports the referenced action's operation, including using a tool, steadying a support or carrying a relevant object. Touch alone, including an accidental touch, does not establish contribution. A hand holding an unrelated object gets no hand-role record for this action and does not count.
- **Distinct hands and evidence:** Judge distinct hands contributing during overlapping intervals, using hand-role records as support rather than counting records. Multiple records can describe one hand at different times. Missing records do not prove inactivity; one recorded hand alone does not establish unimanual. Judge the interaction from the footage, not whether the hands have matching role labels.
- **Uncertainty:** Keep the shared availability convention unchanged. When the evidence cannot establish the applicable coordination, including whether a second hand contributes, use `availability: unknown` with `value: null` and a reason, rather than defaulting to unimanual. Unknown is not an additional coordination enum value. Do not create a hand-role record for a hand whose participation itself cannot be established.
- **Intervals:** Coordination can change within one action. Each supported coordination change starts a new interval; split the relevant hand-role records accordingly. Hands participating in the same interaction agree on coordination over overlapping intervals, although their roles may differ.
- **Review flags:** Flag unimanual when two distinct hands contribute during overlapping intervals of the same action. Flag bimanual when only one hand is recorded; this may be a coverage gap rather than an incorrect coordination label. Conflicting coordination claims on overlapping hand records also require review. Flags are validation output, not new annotation sub-fields.

Examples: the wearer passes a cup to another person → `multi_agent`, even though a transfer occurs. The wearer transfers a cup from left hand to right → `handoff`, even though both hands briefly hold it. The left hand steadies a bowl while the right hand stirs → `bimanual`, including when the left hand is stationary. Both hands lift a box together → `bimanual`. Two hands performing unrelated actions do not make either action bimanual.

| Interval | Situation | Coordination |
| --- | --- | --- |
| 0–3 s | Right hand carries the cup; the left does not contribute | `unimanual` |
| 3–4 s | Cup transfers from right to left hand | `handoff` |
| 4–7 s | Left hand carries the cup; the right does not contribute | `unimanual` |

The bimanual value does not describe whether the hands divide the work symmetrically; action descriptions and evidence can retain their actual contributions. Precedence also hides some aspects, e.g. multi\_agent takes priority over a transfer, so the action description retains that detail.

**Coordination evaluation:**

- **Scoring without duplication:** Construct an evaluation timeline for each action and score each coordination interval once per action, not once per hand and not as a single label for the whole action. Preserve real transitions and uncertainty. Matching coordination claims on overlapping hand records represent one assessment; conflicting claims must trigger review and must not be silently resolved by choosing one. Preserve and report unresolved conflicts rather than concealing them through deduplication. The derived timeline and review flags belong to evaluation metadata, not new annotation sub-fields.
- **Availability and matching:** Retain the current record-matching process and the established value-scoring convention: exact-match known values, symmetric exclusion of unresolved human-versus-human comparisons with coverage reported, and non-known model predictions counted as incorrect when the reference is known. Exclude unresolved or unannotated reference values from coordination-value accuracy and report coverage. Assess applicability and availability separately; not\_applicable is not abstention. Interval scoring must retain the action's transitions and must not count duplicate hand records as independent coordination assessments.

**Sample JSON:**

```json
{
  "hand_role": [
    {
      "key": "stir_hand_right_001",
      "id": "hand_role:stir_hand_right_001",
      "action_ref": "actions:stir_mixture_001",
      "hand_ref": "entity_tracks:hand_right",
      "interval": {
        "start_s": 10,
        "end_s": 14
      },
      "role": {
        "availability": "known",
        "value": "manipulator"
      },
      "coordination": {
        "availability": "known",
        "value": "unimanual"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 10,
            "end_s": 14
          },
          "observation": "The right hand moves the spoon through the mixture while the left hand remains away from the bowl.",
          "modality": "rgb"
        }
      ]
    },
    {
      "key": "stir_hand_right_002",
      "id": "hand_role:stir_hand_right_002",
      "action_ref": "actions:stir_mixture_001",
      "hand_ref": "entity_tracks:hand_right",
      "interval": {
        "start_s": 14,
        "end_s": 20
      },
      "role": {
        "availability": "known",
        "value": "manipulator"
      },
      "coordination": {
        "availability": "known",
        "value": "bimanual"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 14,
            "end_s": 20
          },
          "observation": "The right hand moves the spoon through the mixture while the left hand holds the bowl steady.",
          "modality": "rgb"
        }
      ]
    },
    {
      "key": "stir_hand_left_001",
      "id": "hand_role:stir_hand_left_001",
      "action_ref": "actions:stir_mixture_001",
      "hand_ref": "entity_tracks:hand_left",
      "interval": {
        "start_s": 14,
        "end_s": 20
      },
      "role": {
        "availability": "known",
        "value": "holder"
      },
      "coordination": {
        "availability": "known",
        "value": "bimanual"
      },
      "evidence": [
        {
          "interval": {
            "start_s": 14,
            "end_s": 20
          },
          "observation": "The left hand grips the bowl rim and maintains its position as the right hand stirs.",
          "modality": "rgb"
        }
      ]
    }
  ]
}
```

## 14. task\_nodes

**Captures / significance:** One task and its subtasks, each with one objective and observable completion criteria; organizes actions and defines what outcomes assess.

**Upstream — required:** `actions`; every subtask belongs to the clip's single task in this same field.

**Upstream — grounding/context:** `entity_tracks`, `entity_kind`, `entity_description`, `entity_condition`, `spatial_relations`, `object_motion`, `environment`, `domain`, `activity_tags`, `lineage`, `hand_contact`, `hand_role` when relevant. None substitutes for a supported objective. No outcome prerequisite.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `level` | Distinguishes the clip's top-level task from its subtasks. | `task`, `subtask` |
| `description.value` | Describes the observed operation or grouped work in readable language. | Free text; no fixed enum. |
| `objective.value` | States the single desired result against which this node will be assessed. | Free text; no fixed enum. |
| `criteria` | Defines the observable completion checks for the node's objective. | Array of completion criteria. |
| `criteria[].key` | Identifies a criterion uniquely within its task or subtask. | Identifier string; no enum. |
| `criteria[].description` | Defines the observable requirement to be checked. | Free text; no fixed enum. |
| `criteria[].source` | Identifies what establishes the requirement: the supplied instruction it comes from, quoted, or, when inferred, what in the clip shows it is part of the objective. | Free text; required; no fixed enum. |
| `action_refs` | Links a subtask to the actions that perform its work. | Array of existing references/keys; subtask only, nonempty. |

**Annotation rule:** Exactly one task per clip, with at least one subtask; every subtask belongs to that task, so the task does not list its subtasks. Every subtask has nonempty `action_refs`. Each action belongs to at most one subtask; a subtask's `action_refs` decide which actions get an `action_rationale` record (an action in no subtask gets none). Omit `parent_ref`; the task omits action\_refs. Exactly one objective per node; multiple criteria allowed, keyed uniquely within that node. Define criteria before outcomes; unsupported objectives remain unknown. A node's active time is not annotated; it comes from its actions: a subtask is active over the union of its actions' intervals and the task over the union of its subtasks', with breaks shorter than 0.5 s between actions joined (they are not interruptions). Supplied instructions, when present, come only from the clip's task metadata and are never reconstructed from the video; a node whose objective comes from one cites it verbatim as an evidence entry with `modality: supplied_task`. An unknown objective has no criteria. Every node needs at least one evidence observation, with its interval, describing what is seen.

**Task breakdown, objectives and criteria**:

1. **Subtasks:** Use one subtask per object or batch worked on, whether finished or unfinished. Use separate subtasks for stages when they have distinct intermediate objectives, e.g. stages of assembling a shelf. An action at a boundary belongs to the subtask whose objective it advances, retaining the existing constraint that an action belongs to at most one subtask.
2. **Define requirements before outcomes:** Use supplied instructions first; otherwise infer objectives from supported activity and context. Treatment of other finished items can support an inference, but is not proof. An inferred objective needs evidence that the wearer is working toward the result, not that the result was achieved. Do not change the objective or omit a requirement merely to fit how the current item ended up.
3. **End-state objectives:** Write the objective as a desired end state rather than an activity, e.g. "The soil between the rows is broken up," not "Work the soil." A supplied requirement remains even when the footage cannot establish its result; assess that criterion as unknown rather than removing it. Unsupported inferred objectives remain unknown and have no criteria.
4. **Complete criteria:** Write one criterion per required end-state property, using the pattern object + state + location or required condition where relevant. Every requirement in the objective must be covered. Conditions such as "after release" or "without hand support" are part of the check when required. Do not add nice-to-have checks. Preserve the existing requirement for each criterion's source to establish why it is a requirement.
5. **Operation versus result:** Evidence that an operation occurred is not necessarily evidence of its desired result. Seeing scrubbing does not by itself establish a clean surface, nor does it alone justify making cleanliness the objective.

**Worked objective example:** Only when supported by the activity and context, use: "The mug's inside surface is free of visible residue, and the mug rests on the left counter without hand support." Its criteria are:

- "The mug's inside surface is free of visible residue."
- "The mug rests on the left counter without hand support."

Cleanliness enters this inferred objective only when supported, not merely because scrubbing occurred. If the relevant surface cannot be assessed, its criterion result is unknown. For shelf assembly, distinguish stages by their supported intermediate objectives; a stage still being worked on at clip end can be ongoing under the outcome rules below.

**Sample JSON:**

```json
{
  "task_nodes": [
    {
      "key": "store_cloth_001",
      "id": "task_nodes:store_cloth_001",
      "level": "task",
      "description": {
        "availability": "known",
        "value": "Fold the cloth and place it on the shelf."
      },
      "evidence": [
        {
          "interval": {
            "start_s": 0,
            "end_s": 15
          },
          "observation": "The person folds the cloth on the table, lifts it, and moves it onto the shelf.",
          "modality": "rgb"
        }
      ],
      "objective": {
        "availability": "known",
        "value": "The cloth remains folded and rests on the shelf without hand support at the end of the task."
      },
      "criteria": [
        {
          "key": "final_folded_configuration",
          "description": "After placement and release, the cloth retains overlapping folded layers.",
          "source": "The person folds the cloth before moving it and keeps it folded while carrying it to the shelf."
        },
        {
          "key": "supported_after_release",
          "description": "The shelf supports the cloth after both hands release it.",
          "source": "The person sets the cloth on the shelf and withdraws both hands."
        }
      ]
    },
    {
      "key": "fold_cloth_001",
      "id": "task_nodes:fold_cloth_001",
      "level": "subtask",
      "description": {
        "availability": "known",
        "value": "Fold the cloth on the table."
      },
      "evidence": [
        {
          "interval": {
            "start_s": 0,
            "end_s": 8
          },
          "observation": "The person brings one half of the cloth over the other and presses the overlapping layers together.",
          "modality": "rgb"
        }
      ],
      "action_refs": [
        "actions:fold_cloth_001"
      ],
      "objective": {
        "availability": "known",
        "value": "The cloth holds a folded configuration."
      },
      "criteria": [
        {
          "key": "overlapping_layers",
          "description": "The cloth has overlapping folded layers.",
          "source": "The person brings one half of the cloth over the other."
        },
        {
          "key": "fold_retained",
          "description": "The layers remain folded after the folding manipulation ends.",
          "source": "The person presses the overlapping layers together before lifting the cloth."
        }
      ]
    },
    {
      "key": "place_cloth_on_shelf_001",
      "id": "task_nodes:place_cloth_on_shelf_001",
      "level": "subtask",
      "description": {
        "availability": "known",
        "value": "Transfer the folded cloth from the table to the shelf."
      },
      "evidence": [
        {
          "interval": {
            "start_s": 8,
            "end_s": 15
          },
          "observation": "The person lifts the folded cloth from the table, moves it to the shelf, and withdraws both hands.",
          "modality": "rgb"
        }
      ],
      "action_refs": [
        "actions:place_cloth_on_shelf_001"
      ],
      "objective": {
        "availability": "known",
        "value": "The cloth rests on the shelf without hand support."
      },
      "criteria": [
        {
          "key": "supported_after_release",
          "description": "The shelf supports the cloth after both hands release it.",
          "source": "The person sets the cloth on the shelf and withdraws both hands."
        }
      ]
    }
  ]
}
```

## 15. outcome

**Captures / significance:** Assessment of every task/subtask objective against its defined criteria.

**Upstream — required:** `task_nodes`; each `target_ref` and `criterion_key` must resolve.

**Upstream — grounding/context:** `actions`, `entity_condition`, `spatial_relations`, `object_motion`, `entity_tracks`, `entity_kind`, `entity_description`, `lineage`, `hand_contact`, `hand_role`, `environment` as relevant to the checks, plus video. Source requirements are criterion-dependent; not all fields are mandatory.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `target_ref` | Identifies the task or subtask whose objective is being evaluated. | Existing record reference/key; no enum. |
| `criteria_result` | Contains one assessment for every criterion on the referenced node. | Array; no additional enum. |
| `criteria_result[].criterion_key` | Identifies the existing criterion being assessed. | Existing record reference/key; no enum. |
| `criteria_result[].result` | States whether the criterion is satisfied, unsatisfied, or unresolved. | `met`, `unmet`, `unknown` |
| `criteria_result[].reason` | Explains why the criterion received its assessment. | Free text; retained for assessment justification. |
| `outcome.value` | Assesses the referenced node's objective as a whole. | `achieved`, `failed`, `interrupted`, `ongoing`, `partial`. |

**Annotation rule:** One record per task and subtask; assess each criterion exactly once. Evidence sits inside each criterion result: its observation describes what is seen, while `reason` explains why that gives the result. Every criterion result has a reason; met and unmet results need at least one evidence observation, unknown may have none. Achieved requires a known objective, a nonempty criteria list and all criteria met at assessment time. A known outcome other than `achieved` includes a reason; `achieved` may omit it. Unknown is not unmet/partial; an unmet criterion during ongoing work is not automatic failure. Evaluate the parent objective independently. Merges the former task\_outcome into outcome.

**Criterion assessment and outcome decision order**:

Assess each node at the end of its observed work, or at clip end if it remains active. Assess met or unmet from supporting evidence; use criterion result unknown when the evidence cannot establish the check, including an obscured surface or joint. Unknown is never treated as unmet or as evidence of failure. Use the fixed objective and criteria rather than rewriting them during assessment.

Apply the first supported outcome in this order:

| Priority | Outcome value | Rule |
| --- | --- | --- |
| 1 | `achieved` | The objective is known, the criteria list is nonempty, and every criterion is met at assessment time. Continued adjustment of an already achieved result does not automatically make it ongoing. |
| 2 | `ongoing` | Incomplete work on the node continues at clip end, including after resuming from a disruption. |
| 3 | `interrupted` | An outside event, such as another person or a disruption, clearly stopped incomplete work and it has not resumed. If work resumes, assess the subsequent status. |
| 4 | `failed` | Positive evidence establishes terminal failure for the attempt: the defined objective became impossible for that attempt, or work definitively ended with a nonempty criteria list whose results are all unmet. Missing or unknown results do not establish this. |
| 5 | `partial` | Work stopped or moved on with some criteria met and some unmet, without an established terminal failure or external interruption taking precedence. An abandoned attempt with some requirements met can be partial; abandonment alone does not establish impossibility. |
| 6 | No enum value: unknown availability | The evidence cannot establish the overall outcome. Use `availability: unknown`, `value: null` and a reason, not an additional outcome enum. |

**Safeguards:** An unknown objective has no criteria, and an empty criteria list never yields achieved or failure through an all-unmet test. Zero confirmed successes is not the same as all criteria unmet. Unknown criterion results do not by themselves block ongoing or interrupted when the work status is established. A brief pause alone establishes none of the stopped-work outcomes; a gap between a node's actions does not automatically imply an interrupted outcome. Clip end alone never establishes failed or interrupted. Continue assessing the parent objective independently of its subtasks.

**Dependencies:** Task membership, action references and dependent assessments must remain consistent with action segmentation. Reassess criterion results, outcomes and rationale references when requirements change, preserving justified uncertainty.

**Sample JSON:**

```json
{
  "outcome": [
    {
      "key": "store_cloth_001_outcome",
      "id": "outcome:store_cloth_001_outcome",
      "target_ref": "task_nodes:store_cloth_001",
      "criteria_result": [
        {
          "criterion_key": "final_folded_configuration",
          "result": "met",
          "reason": "The cloth retains overlapping layers after placement.",
          "evidence": [
            {
              "interval": {
                "start_s": 14,
                "end_s": 15
              },
              "observation": "The cloth remains folded on the shelf after the hands withdraw.",
              "modality": "rgb"
            }
          ]
        },
        {
          "criterion_key": "supported_after_release",
          "result": "met",
          "reason": "The shelf supports the cloth after release.",
          "evidence": [
            {
              "interval": {
                "start_s": 14,
                "end_s": 15
              },
              "observation": "Both hands are away from the cloth, which rests on the shelf.",
              "modality": "rgb"
            }
          ]
        }
      ],
      "outcome": {
        "availability": "known",
        "value": "achieved",
        "reason": "All criteria for this node's objective are met."
      }
    },
    {
      "key": "fold_cloth_001_outcome",
      "id": "outcome:fold_cloth_001_outcome",
      "target_ref": "task_nodes:fold_cloth_001",
      "criteria_result": [
        {
          "criterion_key": "overlapping_layers",
          "result": "met",
          "reason": "One half of the cloth lies over the other.",
          "evidence": [
            {
              "interval": {
                "start_s": 6,
                "end_s": 8
              },
              "observation": "The cloth has visibly overlapping folded layers.",
              "modality": "rgb"
            }
          ]
        },
        {
          "criterion_key": "fold_retained",
          "result": "met",
          "reason": "The layers remain folded when folding manipulation stops.",
          "evidence": [
            {
              "interval": {
                "start_s": 7,
                "end_s": 8
              },
              "observation": "The person stops adjusting the fold and the overlapping layers remain in place.",
              "modality": "rgb"
            }
          ]
        }
      ],
      "outcome": {
        "availability": "known",
        "value": "achieved",
        "reason": "All criteria for this node's objective are met."
      }
    },
    {
      "key": "place_cloth_on_shelf_001_outcome",
      "id": "outcome:place_cloth_on_shelf_001_outcome",
      "target_ref": "task_nodes:place_cloth_on_shelf_001",
      "criteria_result": [
        {
          "criterion_key": "supported_after_release",
          "result": "met",
          "reason": "The shelf supports the cloth without hand support.",
          "evidence": [
            {
              "interval": {
                "start_s": 14,
                "end_s": 15
              },
              "observation": "The person withdraws both hands and the cloth remains resting on the shelf.",
              "modality": "rgb"
            }
          ]
        }
      ],
      "outcome": {
        "availability": "known",
        "value": "achieved",
        "reason": "All criteria for this node's objective are met."
      }
    }
  ]
}
```

## 16. action\_rationale

**Captures / significance:** Qualified inference explaining how one action could contribute to the objective of the subtask that lists it, under observed conditions.

**Upstream — required:** `actions`, `task_nodes`. An action listed in a subtask's `action_refs` has exactly one rationale record; an action in no subtask supports no objective and has none.

**Upstream — grounding/context:** `entity_tracks`, `entity_kind`, `entity_description`, `entity_condition`, `spatial_relations`, `object_motion`, `hand_contact`, `hand_role`, `environment`, `lineage` as relevant to the explanation. They are context for writing the rationale; the record does not cite them.

**Field-specific subfields**

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `action_ref` | Identifies the single action to which this annotation applies. | Existing record reference/key; no enum. |
| `criterion_keys` | Identifies the criteria the action contributes to, from the subtask whose `action_refs` include the action. | Array of existing references/keys; at least one, unless that subtask's objective is unknown and it has no criteria; no enum. |
| `rationale.value` | Explains how the observed action could contribute to its subtask's objective. | Free text; no fixed enum. |

**Annotation rule:** Exactly one `action_ref` per record and at most one record per action. A rationale has no interval of its own; it applies over its action's interval. The objective is that of the subtask whose `action_refs` include the action, and `criterion_keys` lists at least one of that subtask's criteria. When that subtask's objective is unknown (no criteria), `criterion_keys` is empty and `rationale` is unknown with a reason. Explain a plausible mechanism/benefit without claiming private intent, optimality, or achieved outcome. Retain unknown/null with a reason when unsupported. No `basis`, evidence array or grounding references.

**Sample JSON:**

```json
{
  "action_rationale": [
    {
      "key": "carry_bowl_upright_001",
      "id": "action_rationale:carry_bowl_upright_001",
      "action_ref": "actions:carry_bowl_001",
      "criterion_keys": [
        "liquid_retained"
      ],
      "rationale": {
        "availability": "known",
        "value": "Keeping the open bowl upright while carrying it likely helps retain the liquid by limiting flow over the rim.",
        "reason": "The annotated observations establish the exposed liquid, upright orientation, and transport motion."
      }
    }
  ]
}
```

## 17. caption

**Captures / significance:** One readable narrative of the assigned clip, preserving uncertainty, chronology, and unfinished activity.

**Upstream — required:** Generate after all other taxonomy fields have been collected; caption has no mandatory output record references.

**Upstream — grounding/context:** Video and all 16 other collected fields: `entity_tracks`, `entity_kind`, `entity_description`, `environment`, `domain`, `activity_tags`, `entity_condition`, `spatial_relations`, `object_motion`, `hand_contact`, `actions`, `lineage`, `hand_role`, `task_nodes`, `outcome`, and `action_rationale`. Include nested action content such as `reset_assessment`, and preserve unknown or unavailable claims rather than requiring every field to contain known records.

**Field-specific subfields**

`caption` is a list containing exactly one record with a `text` string.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| `text` | Summarizes the assigned clip in readable prose while preserving uncertainty. | Free-text string; no fixed enum. |

**Annotation rule:** Provide one caption record containing only `text`; use a one-record list for consistency with the other fields. Inherit the assigned clip interval and dataset language; keep generation provenance outside the caption. All collected fields are input context, not a checklist of facts to repeat. Select the information useful to a coherent narrative, preserve uncertainty, and distinguish inferred objectives/rationale from observed behavior; hypothetical reset behavior must not be described as having occurred.

**Sample JSON:**

```json
{
  "caption": [
    {
      "text": "From an egocentric viewpoint, the wearer handles paper-like pieces and red string beside a green bowl among rows of leafy vines. They fold a pale pink piece and work with string at a vine, leaving the folded piece attached. They then carry the bowl and a pink bag farther along the row and sit down again. The wearer handles stems and leaves, retrieves more materials, and works with string around another vine. Some hand movements are unclear. The clip ends while they are still handling the bowl's contents."
    }
  ]
}
```

## Scope

Video usability, audio-event annotation and QA generation are outside this RGB annotation taxonomy.

# Taxonomy field contract

Field tables, dependencies and examples extracted from the source specification.
Annotation rules are documented in `docs/taxonomy-spec.md` and the field prompts.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>key</code> | Identifies a record locally. | Identifier string, assigned once when the record is created and never changed afterwards; renaming a record changes only its <code>name</code>. If two records turn out to be the same entity or action, the duplicate is removed and every reference to it points to the kept record, whose key doesn't change. In <code>entity_tracks</code>, the wearer and the wearer's hands always use <code>main_agent</code>, <code>hand_left</code> and <code>hand_right</code>. |
| <code>id</code> | Provides the namespaced identity used by other records. | Identifier string; no enum. |
| <code>interval</code> | Defines a supported annotation interval or locates an evidence observation. | Object with <code>start_s</code> and <code>end_s</code>. |
| <code>start_s</code> | Marks the start of any interval in source-video time. | Number ≥ 0, in seconds. |
| <code>end_s</code> | Marks the end of any interval in source-video time. | Number greater than <code>start_s</code>, in seconds: the first frame on which the interval's state no longer holds. |
| Claim <code>availability</code> | Distinguishes a supported value from uncertainty, inapplicability, or missing annotation. | <code>known</code>, <code>unknown</code>, <code>unobservable</code>, <code>not_applicable</code>, <code>not_annotated</code>, <code>out_of_vocabulary</code>. |
| Claim <code>value</code> | Stores the assessed content using the type or enum specified in the field's table. | Non-null when known; null otherwise. |
| Claim <code>reason</code> | Explains uncertainty or justifies an interpretation when needed. | Free text; required for non-known claims; optional for known claims, e.g. to justify an interpretation. When there is no reason, omit the key rather than writing an empty string. |
| <code>evidence</code> | Collects observations supporting the particular record, detail, or criterion assessment. | Array of <code>{interval, observation, modality}</code> objects. |
| <code>evidence[].observation</code> | Describes the supporting cue rather than substituting an inferred explanation. | Free text. |
| <code>evidence[].modality</code> | Identifies the source of the supporting observation. | <code>rgb</code>, <code>audio</code>, <code>sensor</code>, <code>supplied_task</code>; use rgb unless another source was actually supplied. |


## 1. entity\_tracks

<b>Upstream — required:</b> None beyond video and the assigned timebase.

<b>Upstream — grounding/context:</b> None required.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>name</code> | Gives the tracked entity a readable label for recognition. | Free text; no fixed enum. |
| <code>track_status</code> | Distinguishes a single entity from a group intentionally tracked as one entity. | <code>individual</code>, <code>collection</code> |
| <code>inclusion_reason</code> | Explains why a relevant group is tracked as a collection, its membership boundary and its source or destination role where applicable; individual member tracks may coexist. | Free text; no fixed enum. |
| <code>visibility</code> | Records when and how the tracked entity can be seen. | Array; no additional enum. |
| <code>visibility[].value.value</code> | Assesses the entity's visibility during this interval. | <code>visible</code>, <code>partially_occluded</code>, <code>fully_occluded</code>, <code>out_of_view</code>. |
| <code>visibility[].cropped_by_frame.value</code> | Indicates whether the image boundary cuts off part of the entity. | Boolean: <code>true</code>, <code>false</code>. |
| <code>created_at_s</code> | Marks when an entity starts existing, e.g. a physically separated piece or new mixture; for a newly forming collection, when its first member arrives under the grouping convention below. Moving an existing member does not create it. | Number ≥ 0 in source-video seconds, or <code>null</code> if it already exists when the clip starts. |
| <code>destroyed_at_s</code> | Marks when an entity stops existing, e.g. physically merged, split up with nothing left or used up; for a collection, when its last member is established to have left. This does not destroy its members. | Number greater than <code>created_at_s</code> in source-video seconds, or <code>null</code> if it still exists when the clip ends; do not infer destruction from loss of visibility. |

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

<b>Upstream — required:</b> <code>entity_tracks</code>.

<b>Upstream — grounding/context:</b> The entity's <code>class_id</code> in <code>entity_description</code>, plus footage for the food exception and direct assessment when class is unavailable. Logical annotation order: class → kind → applicable attributes. A known class is not structurally required; unavailable class does not prevent an independently supported kind.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>entity_ref</code> | Identifies the tracked entity being annotated. | Existing record reference/key; no enum. |
| <code>kind.value</code> | Classifies the entity's broad physical or agent type. | <code>agent</code>, <code>physical_object</code>, <code>material_portion</code>, <code>place</code>. |

| Kind | Known, valid classes |
| --- | --- |
| <code>agent</code> | <code>person</code>, <code>hand</code>, <code>body_part</code> |
| <code>place</code> | <code>floor</code>, <code>work_surface</code>, <code>shelf_rack</code>, <code>sink</code>, even when the entity is movable |
| <code>material_portion</code> | <code>liquid</code>, <code>granular_material</code> |
| <code>physical_object</code> | Every other valid class except <code>food</code>, which follows the convention below |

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

<b>Upstream — required:</b> None beyond video and the assigned timebase.

<b>Upstream — grounding/context:</b> None required; annotate the environment directly from the video.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>indoor_outdoor.value</code> | Assesses enclosure for this place interval; mixed follows the partly enclosed or simultaneous threshold-spanning convention below, not uncertainty or sequential travel. | <code>indoor</code>, <code>outdoor</code>, <code>mixed</code>. |
| <code>setting.value</code> | Assesses the broad setting from supported scene context, independently of enclosure and room. | <code>home</code>, <code>workplace</code>, <code>public</code>, <code>vehicle</code>, <code>outdoor_natural</code>. |
| <code>room_area.value</code> | Identifies the more specific room or area containing the activity. | <code>kitchen</code>, <code>laundry_area</code>, <code>bedroom</code>, <code>bathroom</code>, <code>living_area</code>, <code>dining_area</code>, <code>balcony</code>, <code>garage</code>, <code>workshop</code>, <code>office</code>, <code>retail_space</code>, <code>warehouse</code>, <code>factory_floor</code>, <code>construction_site</code>, <code>garden</code>, <code>yard</code>, <code>farm</code>, <code>street</code>, <code>sidewalk</code>. Use <code>not_applicable</code> when there is no specific room, e.g. inside a vehicle. |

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

<b>Upstream — required:</b> None beyond video.

<b>Upstream — grounding/context:</b> <code>environment</code> and applicable supplied instructions when available. Purpose must be supported by the observed activity or applicable instructions; location alone does not establish a domain. The goal need not be completed on camera.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>domains.value</code> | Multi-select list of domains for distinct supported work goals in the clip; never alternative guesses or extra labels for intermediate steps alone. | <code>cleaning</code>, <code>food_preparation</code>, <code>laundry_garment</code>, <code>home_organization</code>, <code>manufacturing</code>, <code>construction</code>, <code>repair_maintenance</code>, <code>craft</code>, <code>retail_logistics</code>, <code>vehicle_operation</code>, <code>agriculture_gardening</code>, <code>leisure_games</code> (array of selections). |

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

<b>Upstream — required:</b> None beyond video.

<b>Upstream — grounding/context:</b> None required.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>tags.value</code> | Identifies the main agent's concurrent coarse activities during the interval. | <code>object_interaction</code>, <code>observation_or_inspection</code>, <code>communication</code>, <code>locomotion</code>, <code>waiting</code>, <code>camera_setup</code> (array of selections). |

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

<b>Upstream — required:</b> <code>entity_tracks</code>.

<b>Upstream — grounding/context:</b> Target entity tracks and video for class assignment; do not supply <code>environment</code> as context. Determine <code>class_id</code> first without requiring <code>entity_kind</code>, derive or assess kind under Field 2, then use that kind to determine applicable attributes. This is a logical order within entity characterization, not a new sub-field or a requirement for separate model calls.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>entity_ref</code> | Identifies the tracked entity being annotated. | Existing record reference/key; no enum. |
| <code>class_id.value</code> | Assigns the entity a supported class from the enabled vocabulary. | <code>person</code>, <code>hand</code>, <code>body_part</code>, <code>floor</code>, <code>work_surface</code>, <code>furniture</code>, <code>shelf_rack</code>, <code>sink</code>, <code>faucet</code>, <code>door_drawer</code>, <code>control</code>, <code>box_container</code>, <code>open_container</code>, <code>bag</code>, <code>bottle</code>, <code>lid</code>, <code>plate</code>, <code>bowl</code>, <code>cup</code>, <code>cookware</code>, <code>cutting_tool</code>, <code>cleaning_tool</code>, <code>kitchen_utensil</code>, <code>other_tool</code>, <code>machine</code>, <code>electronic_device</code>, <code>fabric</code>, <code>clothing</code>, <code>cord</code>, <code>food</code>, <code>liquid</code>, <code>granular_material</code>, <code>raw_stock</code>, <code>paper</code>, <code>plastic_wrap</code>, <code>product_part</code>, <code>fastener</code>, <code>plant</code>, <code>animal</code>, <code>vehicle</code>. Labels and examples are in the class list below. |
| <code>attributes</code> | Visible characteristics that help tell the entity apart and decide how it can be handled. | Map with fixed keys <code>color</code>, <code>material</code>, <code>size</code>, <code>markings</code>; each value is a claim. |
| <code>attributes.color.value</code> | The smallest set of up to three surface colors covering roughly 80% of the entity, or <code>multicolored</code> alone when three cannot. Include paint, dye and print by area; use representative views across the clip. Transparency follows the separate rule below. | List of <code>black</code>, <code>white</code>, <code>grey</code>, <code>silver</code>, <code>brown</code>, <code>beige</code>, <code>red</code>, <code>orange</code>, <code>yellow</code>, <code>green</code>, <code>blue</code>, <code>purple</code>, <code>pink</code>, <code>transparent</code>, <code>multicolored</code> only. |
| <code>attributes.material.value</code> | Supported materials of distinct exposed parts across representative views. Partial lists are allowed; hidden internals and minor fittings of the parent are excluded. Applicability and availability follow the material rules below. | List of <code>metal</code>, <code>plastic</code>, <code>wood</code>, <code>fabric</code>, <code>paper</code>, <code>glass</code>, <code>ceramic</code>, <code>rubber</code>, <code>foam</code>, <code>leather</code>, <code>stone</code>, <code>clay</code>, <code>silicone</code>, <code>plaster</code>, <code>asphalt</code>, <code>soil</code>, <code>plant_fiber</code> only. |
| <code>attributes.size.value</code> | Classifies the largest supported longest overall dimension within the entity's tracked lifetime in the clip. | One enum: <code>tiny</code> (under 5 cm), <code>one_hand</code> (5 cm to under 25 cm), <code>two_hands</code> (25–50 cm inclusive), <code>larger</code> (over 50 cm). |
| <code>attributes.markings.value</code> | Patterns or printing that tell look-alikes apart (optional). | List of <code>stripes</code>, <code>checks</code>, <code>floral</code>, <code>printed</code>, <code>text</code>, <code>logo</code>, <code>dots</code>, <code>woven</code>, <code>perforated</code>, <code>embossed</code>, <code>studded</code> only. |


<b>Class list</b>

| Group | id | Label shown to workers | Includes |
| --- | --- | --- | --- |
| People | <code>person</code> | person | wearer, coworkers |
|  | <code>hand</code> | hand | the wearer's left or right hand |
|  | <code>body_part</code> | other body part | another part of the wearer's body used on something, e.g. a foot pushing a box |
| Places and surfaces | <code>floor</code> | floor / ground | floor, outdoor ground, stairs, walkways |
|  | <code>work_surface</code> | table / counter / workbench | tables, counters, workbenches, cutting and ironing boards, purpose-built work mats; furniture clearly used as a supporting work surface follows the whole-track override in Field 2; height alone does not decide |
|  | <code>furniture</code> | furniture | chairs, beds, sofas, cabinets, unless clearly used as a supporting work surface under Field 2; being assembled or repaired does not itself trigger the override |
|  | <code>shelf_rack</code> | shelf / rack | shelves, drying racks, dish racks |
| Fixtures | <code>sink</code> | sink | sinks, wash basins |
|  | <code>faucet</code> | faucet | taps |
|  | <code>door_drawer</code> | door / drawer | doors, drawers, cabinet doors |
|  | <code>control</code> | button / switch / knob | buttons, switches, knobs, pedals, control panels |
| Containers | <code>box_container</code> | box / jar / container | boxes, jars and cartons, whether open or closed; a lid alone does not make a tub or tray a box |
|  | <code>open_container</code> | tray / basket / bin | trays, baskets, buckets, tubs, crates and bins, even with a lid; ambiguous bowl-versus-tray dishes follow the boundary rule above |
|  | <code>bag</code> | bag / sack | bags, plastic bags, sacks |
|  | <code>bottle</code> | bottle | bottles, whether capped or uncapped |
|  | <code>lid</code> | lid / cap | lids, caps, covers |
| Dishes and cookware | <code>plate</code> | plate | plates |
|  | <code>bowl</code> | bowl | bowls, including shallow bowls; for ambiguous bowl-versus-tray dishes, a continuous basin-like interior favors bowl without overriding recognizable plates, cups or cookware |
|  | <code>cup</code> | cup / mug / glass | cups, mugs, drinking glasses |
|  | <code>cookware</code> | pot / pan | pots, pans, pressure cookers |
| Tools | <code>cutting_tool</code> | cutting tool | manual edged cutting tools: knives, scissors, box cutters, axes, hatchets, saws and peelers; preserve explicit assignments to other specific tool classes |
|  | <code>cleaning_tool</code> | cleaning tool | sponges, brooms, mops, scrub brushes |
|  | <code>kitchen_utensil</code> | kitchen utensil | spoons, forks, spatulas, ladles, graters |
|  | <code>other_tool</code> | other tool | handheld power tools including angle grinders, drills and powered saws; trowels, hoes, shovels, hammers, screwdrivers, needles, molds, irons and pens |
| Machines and devices | <code>machine</code> | machine / appliance | stationary machines and appliances by designed type: sewing machines, presses, looms, stoves, washing machines; not handheld power tools merely resting in place |
|  | <code>electronic_device</code> | electronic device | phones, laptops, scales, power strips |
| Textiles | <code>fabric</code> | fabric / cloth | textile cloths, fabric, cut pieces, towels and bedding, whether reusable or discarded after use |
|  | <code>clothing</code> | clothing / shoes | anything wearable, including gloves and clothes being folded |
|  | <code>cord</code> | thread / rope / cable | thread, yarn, rope, cords, cables |
| Materials | <code>food</code> | food | whole food units and food portions, including fruit, vegetables, bread rolls, biscuits, dough and scraps; kind follows the food convention in Field 2 |
|  | <code>liquid</code> | liquid | water, oil, soap, paint, glue |
|  | <code>granular_material</code> | powder / sand / clay | powder, sand, soil, clay, cement; loose stones, rocks and clods by explicit convention, mapping to material\_portion; not the ground surface or all stone-made objects |
|  | <code>raw_stock</code> | sheet / bar / plank | material supplied for further fabrication: stock metal sheets, rods, pipes, wood planks and leather; stock need not be unshaped |
|  | <code>paper</code> | paper / card / label | paper, cardboard sheets, labels, stickers, playing cards, paper tissues and paper towels; material rather than disposability decides |
|  | <code>plastic_wrap</code> | plastic wrap / tape | wrappers, plastic film, tape |
| Parts | <code>product_part</code> | product part | identifiable components without a more specific class: batteries, back covers, frame rails, chair seats during assembly, shoe soles, machine parts and wheels |
|  | <code>fastener</code> | screw / nail / button | screws, nuts, nails, bolts, buttons, zippers and fastening pins, even when part of a larger product |
| Other | <code>plant</code> | plant / leaves | plants, flowers, leaves, tobacco |
|  | <code>animal</code> | animal | animals |
|  | <code>vehicle</code> | vehicle / cart | cars, bikes, carts |


<b>Class list end</b>

| Value | Longest overall dimension |
| --- | --- |
| <code>tiny</code> | Less than 5 cm. |
| <code>one_hand</code> | At least 5 cm and less than 25 cm. |
| <code>two_hands</code> | At least 25 cm and at most 50 cm, including 50 cm. |
| <code>larger</code> | Greater than 50 cm. |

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

<b>Upstream — required:</b> <code>entity_tracks</code>.

<b>Upstream — grounding/context:</b> <code>entity_kind</code>, <code>entity_description</code> when useful; neither is structurally required.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>entity_ref</code> | Identifies the tracked entity being annotated. | Existing record reference/key; no enum. |
| <code>property</code> | Selects the single entity property whose state is being recorded. | <code>integrity</code>, <code>shape</code>, <code>surface_residue</code>, <code>moisture</code>, <code>contents_presence</code>, <code>openness</code>, <code>activation</code> |
| <code>state.value</code> | Assesses the selected property during the condition interval. | <code>integrity</code>: <code>intact</code>, <code>separated</code>, <code>damaged</code>; <code>shape</code>: <code>folded</code>, <code>unfolded</code>, <code>bent</code>, <code>unbent</code>; <code>surface_residue</code>: <code>residue_visible</code>, <code>no_residue_visible</code>; <code>moisture</code>: <code>wet_visible</code>, <code>dry_verified</code>; <code>contents_presence</code>: <code>empty</code>, <code>nonempty</code>; <code>openness</code>: <code>open</code>, <code>closed</code>, <code>partly_open</code>; <code>activation</code>: <code>on</code>, <code>off</code>. |
| <code>inspected_region</code> | Identifies the entity region to which the condition assessment applies, not the camera's observation location. | Required key containing one enum string or <code>null</code>. Enum: <code>whole</code>, <code>top</code>, <code>bottom</code>, <code>side</code>, <code>edge</code>, <code>handle</code>, <code>working_end</code>, <code>interior</code>, <code>multiple_regions</code>. Whole-entity properties always use <code>whole</code>; local properties follow the scope rules below. No nested availability or new sub-fields. |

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

<b>Upstream — required:</b> <code>entity_tracks</code> for the subject and object.

<b>Upstream — grounding/context:</b> No other field required. Use a dedicated spatial-relations call, separate from object motion; both can run in parallel after entity tracking.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>relation_type</code> | Selects the spatial category that constrains the permitted relation. | <code>topological_functional</code>, <code>directional</code>, <code>relative_orientation</code>, <code>alignment</code> |
| <code>subject_ref</code> | Identifies the entity whose relationship to the object is being described. | Existing record reference/key; no enum. |
| <code>object_ref</code> | Identifies the second entity in the pairwise spatial relation. | Existing record reference/key; no enum. |
| <code>relation.value</code> | Assesses the specific relationship between the referenced participants. | <code>topological_functional</code>: <code>inside</code>, <code>on</code>, <code>supported_by</code>, <code>attached_to</code>, <code>touching</code>, <code>next_to</code>, <code>part_of</code>; <code>directional</code>: <code>left_of</code>, <code>right_of</code>, <code>above</code>, <code>below</code>; <code>relative_orientation</code>: <code>parallel_to</code>, <code>perpendicular_to</code>, <code>oblique_to</code>, <code>faces_toward</code>, <code>faces_away_from</code>; <code>alignment</code>: <code>centered_on</code>, <code>collinear_with</code>, <code>aligned_with</code>. |
| <code>subject_contact_region.value</code> | Assesses which region of the subject participates in the contact interface. | One enum value, selected by the referenced entity rather than its subject/object slot. Hand: <code>fingers_only</code>, <code>palm_involved</code>. Non-hand: <code>top</code>, <code>bottom</code>, <code>side</code>, <code>edge</code>, <code>multiple_regions</code>, <code>handle</code>, <code>working_end</code>, <code>interior</code>. |
| <code>object_contact_region.value</code> | Assesses which region of the object participates in the contact interface. | One enum value, selected by the referenced entity rather than its subject/object slot. Hand: <code>fingers_only</code>, <code>palm_involved</code>. Non-hand: <code>top</code>, <code>bottom</code>, <code>side</code>, <code>edge</code>, <code>multiple_regions</code>, <code>handle</code>, <code>working_end</code>, <code>interior</code>. |
| <code>subject_feature</code> | Identifies the subject geometry needed to interpret an orientation or alignment. | Feature-name string; required for feature-dependent relations, no finalized enum. |
| <code>object_feature</code> | Identifies the object geometry needed to interpret an orientation or alignment. | Feature-name string; required for feature-dependent relations, no finalized enum. |

| Observed configuration | Relation |
| --- | --- |
| Mango occupying the interior of a fruit dish | <code>inside</code> |
| Dough occupying the interior of a shallow tray | <code>inside</code> |
| Fan resting on a chair seat | <code>on</code> |
| Lid simply resting on a pot, without a hinge or fastening connection | <code>on</code> |
| Lid joined to the pot by a hinge or fastening connection | <code>attached_to</code> |
| Fitting being loosened but still physically connected to a frame | <code>attached_to</code> |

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

<b>Upstream — required:</b> <code>entity_tracks</code> for the entity being annotated.

<b>Upstream — grounding/context:</b> No other field required. Use a dedicated object-motion call, separate from spatial relations; both can run in parallel after entity tracking.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>entity_ref</code> | Identifies the tracked entity undergoing the motion. | Existing <code>entity_tracks</code> reference; no enum. |
| <code>type.value</code> | Identifies the single motion represented by this record. | <code>translate</code>, <code>rotate</code>, <code>deform</code>, <code>falling</code>, <code>stationary</code>. |
| <code>direction.value</code> | Describes this motion's direction in the wearer's camera view. | <code>left</code>, <code>right</code>, <code>up</code>, <code>down</code>, <code>clockwise</code>, <code>counterclockwise</code>. |

| Type | Definition |
| --- | --- |
| <code>translate</code> | The object changes place. |
| <code>rotate</code> | The object changes orientation, including turning or tipping around an axis or pivot. |
| <code>deform</code> | The object changes shape. |
| <code>falling</code> | The object drops without support. Do not add translate for the same movement; a simultaneous rotation still gets its own record. |
| <code>stationary</code> | Held steady while being worked on, only when it matters. |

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

<b>Upstream — required:</b> <code>spatial_relations</code>; <code>entity_tracks</code> identities are inherited through the parent relation.

<b>Upstream — grounding/context:</b> Relevant hand/object <code>object_motion</code> plus the parent relation and entity context.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>spatial_relation_ref</code> | Identifies the parent contact relation supplying the entities, regions, and enclosing interval. | Existing record reference/key; no enum. |
| <code>contact_type.value</code> | Identifies the highest-priority supported way the hand contacts the referenced entity during the parent relation's interval. | One enum when known: <code>grasping</code>, <code>supporting</code>, <code>pressing</code>, <code>sliding</code>, <code>tapping</code>, <code>resting_contact</code>, <code>other_visible_contact</code>, in precedence order. Non-known claims use null. |
| <code>grasp_type.value</code> | Assesses the hand's grip configuration when grasping is established. | <code>hook</code>, <code>pinch</code>, <code>wrap</code>, <code>other_visible_grasp</code>. |

| Contact type | Definition |
| --- | --- |
| <code>grasping</code> | The fingers close around or onto the entity, including carrying a tray by gripping its rims. |
| <code>supporting</code> | Holds the entity up from below without the fingers closing, e.g. a plate on a flat palm. |
| <code>pressing</code> | Pushes into the entity. Select this only with observable evidence of pushing; the physical force inherent in any touch does not by itself establish pressing. |
| <code>sliding</code> | The hand's contacting surface, including a worn glove or similar hand covering, moves along the entity's surface. A held tool sliding while the hand moves does not establish hand sliding against the underlying surface. |
| <code>tapping</code> | A brief touch followed by immediate withdrawal, with no sustained push or movement along the surface. A brief contact with observable pushing is pressing. |
| <code>resting_contact</code> | Lies on the entity without pushing or holding it. |
| <code>other_visible_contact</code> | A clear contact that fits none of the defined types; a reason describing it is required. Never use this for uncertainty. |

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

<b>Upstream — required:</b> <code>entity_tracks</code>.

<b>Upstream — grounding/context:</b> <code>spatial_relations</code>, <code>object_motion</code> as context only; actions do not reference their records. No <code>hand_contact</code> input dependency.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>description.value</code> | Describes the observed operation or grouped work in readable language. | Free text; no fixed enum. |
| <code>participants</code> | Lists entities participating in this action and their local roles. | Array; no additional enum. |
| <code>participants[].entity_ref</code> | Identifies a tracked participant in the action. | Existing record reference/key; no enum. |
| <code>participants[].role</code> | Identifies what that entity does in this action. | <code>actor</code>, <code>target</code>, <code>tool</code> |
| <code>reset_assessment</code> | Classifies relevant observed effects under the reversibility labeling policy and states the restoration scope and assumptions. | Object; see nested subfields. |
| <code>reset_assessment.reversibility.value</code> | Classifies configuration-only/no-lasting-change effects versus effects including a material change under the policy below; not a guarantee of physical undoability. | <code>reversible</code>, <code>irreversible</code>. |
| <code>reset_assessment.initial_state</code> | Describes the setup before the action against which restoration is described, rather than narrating the action. | Free text; no fixed enum. |
| <code>reset_assessment.conditions</code> | States what would count as restored and the assumptions relied on by the assessment. | Nonempty array of free-text state/assumption statements; at least one defines the restored state. Not reset instructions or a repetition of the action. |

| Observed work | Segmentation |
| --- | --- |
| Pick up a mug, scrub it, then put it down | Three actions: initial transfer ending when scrubbing starts; scrub; final transfer starting with the mug already held and ending at release. |
| Take, carry and dump one scoop of soil into a container without an intervening distinct operation | One transfer action. Each subsequent completed scoop-and-delivery is a separate action. |
| Scrub a pot, put the scrubber down, take a sponge, then scrub again | Scrub; transfer scrubber to its resting place; retrieve sponge until scrubbing starts; scrub with sponge. |
| Several wipes of one fan blade | One wiping action, including incidental grip adjustments and brief pauses within that operation. |
| Smooth a duvet with several strokes | One smoothing action. |

| Supported observed effect | Policy label and scope |
| --- | --- |
| Moving or turning an intact object | <code>reversible</code>: configuration change only. |
| Zipping or tightening a screw without damage | <code>reversible</code>: open/closed or fastening state changes. |
| Loosening soil by rearranging loose material, without crushing or structural breakage | <code>reversible</code>: arrangement changes. |
| Crushing clods | <code>irreversible</code> when breakage of their structure is established. |
| Rinsing a plate | <code>irreversible</code> when residue removal or another qualifying material effect is established; the action name alone is insufficient. |
| Dipping a sponge in soap | <code>irreversible</code> when soap application to the sponge is established. |
| Grinding a blade | <code>irreversible</code> when material removal is established. |
| A disc catches and cuts a glove | <code>irreversible</code>: the observed accidental cut counts. |
| Looking or holding still with no lasting relevant change | <code>reversible</code> under the policy. |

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

<b>Upstream — required:</b> <code>entity_tracks</code> for result and every source.

<b>Upstream — grounding/context:</b> <code>entity_kind</code>, <code>actions</code>; relevant <code>entity_condition</code> can clarify the material change without proving causation.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>result_entity_ref</code> | Identifies the distinct entity produced by the physical derivation. | Existing record reference/key; no enum. |
| <code>source_entity_refs</code> | Identifies the source entities from which the result physically originates. | Nonempty array of existing <code>entity_tracks</code> references; no enum. |
| <code>relation.value</code> | Identifies how the resulting entity physically originates from its sources. | <code>derived_from</code>, <code>split_from</code>, <code>merged_from</code>. |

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

<b>Upstream — required:</b> <code>actions</code>, <code>entity_tracks</code> (hand identity).

<b>Upstream — grounding/context:</b> <code>hand_contact</code>, <code>object_motion</code>, <code>spatial_relations</code> can clarify contributions but are not mandatory.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>action_ref</code> | Identifies the single action to which this annotation applies. | Existing record reference/key; no enum. |
| <code>hand_ref</code> | Identifies the tracked hand whose contribution is assessed. | Existing record reference/key; no enum. |
| <code>role.value</code> | Assesses the hand's functional contribution to the referenced action. | <code>manipulator</code>, <code>holder</code>, <code>receiver</code>. |
| <code>coordination.value</code> | Assesses how the participating hands or agents work together. | <code>multi_agent</code>, <code>handoff</code>, <code>bimanual</code>, <code>unimanual</code>. |

| Priority | Value | Definition |
| --- | --- | --- |
| 1 | <code>multi_agent</code> | Another person contributes to the same interaction with the wearer, including a transfer between people. Being nearby or doing unrelated work does not count. |
| 2 | <code>handoff</code> | An object passes from one of the wearer's hands to the other, with responsibility for holding or controlling it shifting between them. |
| 3 | <code>bimanual</code> | Both of the wearer's hands contribute to the same interaction during the same interval. |
| 4 | <code>unimanual</code> | Exactly one of the wearer's hands contributes, with sufficient evidence to distinguish one-hand from two-hand participation. |

| Interval | Situation | Coordination |
| --- | --- | --- |
| 0–3 s | Right hand carries the cup; the left does not contribute | <code>unimanual</code> |
| 3–4 s | Cup transfers from right to left hand | <code>handoff</code> |
| 4–7 s | Left hand carries the cup; the right does not contribute | <code>unimanual</code> |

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

<b>Upstream — required:</b> <code>actions</code>; every subtask belongs to the clip's single task in this same field.

<b>Upstream — grounding/context:</b> <code>entity_tracks</code>, <code>entity_kind</code>, <code>entity_description</code>, <code>entity_condition</code>, <code>spatial_relations</code>, <code>object_motion</code>, <code>environment</code>, <code>domain</code>, <code>activity_tags</code>, <code>lineage</code>, <code>hand_contact</code>, <code>hand_role</code> when relevant. None substitutes for a supported objective. No outcome prerequisite.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>level</code> | Distinguishes the clip's top-level task from its subtasks. | <code>task</code>, <code>subtask</code> |
| <code>description.value</code> | Describes the observed operation or grouped work in readable language. | Free text; no fixed enum. |
| <code>objective.value</code> | States the single desired result against which this node will be assessed. | Free text; no fixed enum. |
| <code>criteria</code> | Defines the observable completion checks for the node's objective. | Array of completion criteria. |
| <code>criteria[].key</code> | Identifies a criterion uniquely within its task or subtask. | Identifier string; no enum. |
| <code>criteria[].description</code> | Defines the observable requirement to be checked. | Free text; no fixed enum. |
| <code>criteria[].source</code> | Identifies what establishes the requirement: the supplied instruction it comes from, quoted, or, when inferred, what in the clip shows it is part of the objective. | Free text; required; no fixed enum. |
| <code>action_refs</code> | Links a subtask to the actions that perform its work. | Array of existing references/keys; subtask only, nonempty. |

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

<b>Upstream — required:</b> <code>task_nodes</code>; each <code>target_ref</code> and <code>criterion_key</code> must resolve.

<b>Upstream — grounding/context:</b> <code>actions</code>, <code>entity_condition</code>, <code>spatial_relations</code>, <code>object_motion</code>, <code>entity_tracks</code>, <code>entity_kind</code>, <code>entity_description</code>, <code>lineage</code>, <code>hand_contact</code>, <code>hand_role</code>, <code>environment</code> as relevant to the checks, plus video. Source requirements are criterion-dependent; not all fields are mandatory.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>target_ref</code> | Identifies the task or subtask whose objective is being evaluated. | Existing record reference/key; no enum. |
| <code>criteria_result</code> | Contains one assessment for every criterion on the referenced node. | Array; no additional enum. |
| <code>criteria_result[].criterion_key</code> | Identifies the existing criterion being assessed. | Existing record reference/key; no enum. |
| <code>criteria_result[].result</code> | States whether the criterion is satisfied, unsatisfied, or unresolved. | <code>met</code>, <code>unmet</code>, <code>unknown</code> |
| <code>criteria_result[].reason</code> | Explains why the criterion received its assessment. | Free text; retained for assessment justification. |
| <code>outcome.value</code> | Assesses the referenced node's objective as a whole. | <code>achieved</code>, <code>failed</code>, <code>interrupted</code>, <code>ongoing</code>, <code>partial</code>. |

| Priority | Outcome value | Rule |
| --- | --- | --- |
| 1 | <code>achieved</code> | The objective is known, the criteria list is nonempty, and every criterion is met at assessment time. Continued adjustment of an already achieved result does not automatically make it ongoing. |
| 2 | <code>ongoing</code> | Incomplete work on the node continues at clip end, including after resuming from a disruption. |
| 3 | <code>interrupted</code> | An outside event, such as another person or a disruption, clearly stopped incomplete work and it has not resumed. If work resumes, assess the subsequent status. |
| 4 | <code>failed</code> | Positive evidence establishes terminal failure for the attempt: the defined objective became impossible for that attempt, or work definitively ended with a nonempty criteria list whose results are all unmet. Missing or unknown results do not establish this. |
| 5 | <code>partial</code> | Work stopped or moved on with some criteria met and some unmet, without an established terminal failure or external interruption taking precedence. An abandoned attempt with some requirements met can be partial; abandonment alone does not establish impossibility. |
| 6 | No enum value: unknown availability | The evidence cannot establish the overall outcome. Use <code>availability: unknown</code>, <code>value: null</code> and a reason, not an additional outcome enum. |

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

<b>Upstream — required:</b> <code>actions</code>, <code>task_nodes</code>. An action listed in a subtask's <code>action_refs</code> has exactly one rationale record; an action in no subtask supports no objective and has none.

<b>Upstream — grounding/context:</b> <code>entity_tracks</code>, <code>entity_kind</code>, <code>entity_description</code>, <code>entity_condition</code>, <code>spatial_relations</code>, <code>object_motion</code>, <code>hand_contact</code>, <code>hand_role</code>, <code>environment</code>, <code>lineage</code> as relevant to the explanation. They are context for writing the rationale; the record does not cite them.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>action_ref</code> | Identifies the single action to which this annotation applies. | Existing record reference/key; no enum. |
| <code>criterion_keys</code> | Identifies the criteria the action contributes to, from the subtask whose <code>action_refs</code> include the action. | Array of existing references/keys; at least one, unless that subtask's objective is unknown and it has no criteria; no enum. |
| <code>rationale.value</code> | Explains how the observed action could contribute to its subtask's objective. | Free text; no fixed enum. |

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

<b>Upstream — required:</b> Generate after all other taxonomy fields have been collected; caption has no mandatory output record references.

<b>Upstream — grounding/context:</b> Video and all 16 other collected fields: <code>entity_tracks</code>, <code>entity_kind</code>, <code>entity_description</code>, <code>environment</code>, <code>domain</code>, <code>activity_tags</code>, <code>entity_condition</code>, <code>spatial_relations</code>, <code>object_motion</code>, <code>hand_contact</code>, <code>actions</code>, <code>lineage</code>, <code>hand_role</code>, <code>task_nodes</code>, <code>outcome</code>, and <code>action_rationale</code>. Include nested action content such as <code>reset_assessment</code>, and preserve unknown or unavailable claims rather than requiring every field to contain known records.

| Subfield | Purpose | Allowed values / type |
| --- | --- | --- |
| <code>text</code> | Summarizes the assigned clip in readable prose while preserving uncertainty. | Free-text string; no fixed enum. |

```json
{
  "caption": [
    {
      "text": "From an egocentric viewpoint, the wearer handles paper-like pieces and red string beside a green bowl among rows of leafy vines. They fold a pale pink piece and work with string at a vine, leaving the folded piece attached. They then carry the bowl and a pink bag farther along the row and sit down again. The wearer handles stems and leaves, retrieves more materials, and works with string around another vine. Some hand movements are unclear. The clip ends while they are still handling the bowl's contents."
    }
  ]
}
```

| Call | Outputs | Video and input scope | Grouping rationale |
| --- | --- | --- | --- |
| 1. Entity discovery | <code>entity_tracks</code> | Entire assigned interval. | Focus on entity coverage, identity continuity, and visibility before downstream references are created. |
| 2. Entity characterization | <code>entity_description</code>, <code>entity_kind</code> | Established tracks and representative views of each entity; no environment context. | Logical order: assign class, derive or assess kind under Field 2, then assess applicable attributes. These can be produced together without adding sub-fields or requiring separate model calls. |
| 3. Scene and broad activity | <code>environment</code>, <code>domain</code>, <code>activity_tags</code> | Entire assigned interval; no entity-track prerequisite. | Collect scene context and broad activity together without detailed object interactions. |
| 4. Entity conditions | <code>entity_condition</code> | Entity tracks and available kind/description context, with coverage of their states over time. | Keep condition coverage and state boundaries focused. |
| 5. Spatial relations | <code>spatial_relations</code> | Entity tracks and video covering the assigned interval. | Give complex pairwise relations their own prompt and output budget. |
| 6. Object motion | <code>object_motion</code> | Entity tracks and video covering the assigned interval. | Give independently timed motion records their own focused prompt and output budget. |
| 7. Actions | <code>actions</code>, including <code>reset_assessment</code> | Full assigned video, entity tracks, spatial relations, and object motion; no hand-contact input. | Describe operations and classify their relevant observed effects under the reversibility labeling policy, with restoration scope and assumptions. |
| 8. Contact refinement | <code>hand_contact</code> | Supplied video, parent spatial-contact records, their entities, and relevant motion. | Classify the contact type and grasp of each established hand–entity contact relation. |
| 9. Physical derivation | <code>lineage</code> | Source/result entities, entity kinds, actions, conditions, and transformation footage. | Check physical continuity across splits, merges, or other derivations. |
| 10. Hand contribution | <code>hand_role</code> | Actions and hand identities, with available contact, spatial, and motion context. | Assess each hand's function within an established action separately from its grasp configuration. |
| 11. Task organization | <code>task_nodes</code> | Full clip, established actions, and contextual annotations listed in the task\_nodes section. | Group actions and define objectives and criteria before evaluating success. |
| 12. Outcome assessment | <code>outcome</code> | Fixed task/subtask objectives and criteria, their actions, and observations/video needed to assess each criterion. | Evaluate requirements without rewriting them to fit the observed result. |
| 13. Action rationale | <code>action_rationale</code> only | Actions, task/subtask objectives, and the upstream context fields listed above. | Produce qualified explanations after the action and objective are established. |
| 14. Caption | <code>caption</code> | Full assigned interval and all 16 other collected fields, including nested reset assessments. | Synthesize the completed annotations while preserving uncertainty and distinctions between observation and inference. |

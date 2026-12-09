# EgoReality evaluator

This package scores taxonomy annotations against reference
annotations of the same clips. Both inputs must pass the taxonomy validation
gate before scoring. Scoring works as follows:

- Only the **parent** fields are matched: entities, actions, task nodes, and
  the criteria inside task nodes.
- **Child** fields are never matched. Each child record is put in the scope its
  parent matched to, and the two sides are compared inside that scope.
- Every field reports the same **five metrics**.

Input reading, validation, the Gemini judge, caching, and batching live in
this package alongside matching and scoring.

## Running it

See the [standalone quickstart](../../../README.md). Use `egoreality evaluate`.
The recommended benchmark settings are `--support-rubric lenient --units full
--settle-passes 3`; the evaluator's general defaults remain unchanged.

The judge cache and reference-unit store should be retained with every result.
Use `--replay-only` for an offline run that fails on a missing judge decision.

## The five metrics

| Metric | Measures |
| --- | --- |
| Label recall | Reference labels (or units) the prediction got right ÷ reference labels, in matched scopes |
| Label precision | Predicted labels (or units) that are right ÷ predicted labels, in matched scopes |
| Temporal recall | Reference seconds covered by the prediction in the same scope ÷ reference seconds in matched scopes |
| Temporal precision | Predicted seconds covered by the reference in the same scope ÷ predicted seconds in matched scopes |
| Prediction match rate | Predicted records whose parent (or own group) matched ÷ all predicted records |

Recall and precision share a base: both count only records whose parent (or
own group) matched. A reference record whose parent did not match is left out of
both recalls and lowers coverage; a predicted record whose parent did not match
is left out of both precisions and lowers the prediction match rate.
The two recalls answer different questions: did the
prediction say what happened, and did it mark when. Inside a matched scope,
timing is left to the temporal metrics: labels are judged only on seconds both
sides marked. Label precision is the share right there. Label recall works per
reference record: the record's accuracy where predicted records overlap it,
applied to all of the record's label-seconds, so marking too little or too much time costs only temporal
recall or precision. A reference record in a matched scope that no predicted record overlaps counts its
labels as missed: a cup "full" 0-5 s then "empty" 5-10 s against a prediction of
"full" 0-5 s only is 5 of 10 label-seconds, since "empty" was never said. A predicted record whose parent did not match lowers only the
prediction match rate.

Seconds are counted per record: a second marked by two overlapping records
counts twice. Two overlapping reference actions ("hold the bowl" 0-6 s, "stir"
4-10 s) are 12 reference seconds whether the prediction's matching puts them in
one group or in two.

Each field also reports **coverage**: reference records whose parent matched ÷
all reference records. Coverage × recall roughly gives the share of the whole
reference recovered, so read recall with coverage beside it.

Temporal metrics and the match rate are per field. Label metrics are per label
subfield. task_nodes' temporal metrics time the subtasks only: the task spans
the clip on both sides, so its seconds would be right by construction, about
half of the field's seconds, and would raise every run's score and halve the
differences between runs. For the same reason task_nodes' coverage and
prediction match rate count subtasks only: the task pairs directly, without a
judgment. The task's labels are still scored, so for task_nodes labels the
coverage × recall rule above is looser. environment, domain and activity_tags have no parent; the timelines of
environment and activity_tags always cover the clip, so only their labels are
reported.

### How labels are compared

- A **single enum** counts only on an exact match. In timed fields it is
  judged second by second on seconds both sides marked; recall applies each
  reference record's accuracy there to all of its seconds (see above).
- A **multi-value enum** (colors, domains, activity tags) is
  compared as a set: recall is the reference values found, precision the
  predicted values the reference has.
- An **enum with a reference** (action participants) is right only when the
  enum matches and the reference points to the matched entity.
- A **spatial relation** is read in a fixed order of its two entities.
  `left_of`/`right_of` and `above`/`below` swap when the order is reversed,
  symmetric values (`touching`, `next_to`, `parallel_to`, `perpendicular_to`,
  `oblique_to`, `collinear_with`, `aligned_with`) stay, and any other value
  written the other way round is a different label. Contact regions follow
  their entities.
- **Free text** is split by the judge into units. With `--units full` a unit is
  each smallest fact the text states. With `--units key` only the facts that
  carry the point are kept (the operation, its object, the result, the
  purpose); details that only identify or decorate an object (a colour, which
  hand, an exact count) are left out unless the text is about them, and a
  restated fact is one unit. The judge then checks, one yes or no per unit, which reference units the
  prediction supports (recall) and which predicted units the reference
  supports (precision). The rules for "supports" are set by `--support-rubric`:
  - `standard`: the other side states the unit or clearly implies it, by
    meaning. A more specific statement supports a more general unit ("cuts the
    onion with a knife" supports "cuts the onion"), not the other way round.
  - `strict`: the other side states the same fact, in any wording; a more
    specific statement counts, and words that only identify an object (its
    colour) need not be repeated. Nothing is inferred: a fact the other side
    only makes likely ("the display is lit" for "the phone is switched on"),
    states more vaguely ("cleans the knife" for "rinses the knife under the
    tap") or only in part is not found.
  - `lenient`: the other side carries the unit's gist: a paraphrase, a more
    general statement of the same operation or result ("wash the dishes" for
    "scrubs the utensils"), part of it, or a clear implication; small details
    such as a count, a colour or which hand need not be repeated. A unit is
    not found only when the other side does not mention it or contradicts it.

A known claim's label is its value. `not_applicable` and `out_of_vocabulary` are
labels of their own. `unknown`, `unobservable` and `not_annotated` are no label:
a reference without a label is not scored, and a prediction without one lowers
recall but not precision.

A label that another value forces is scored only where the reference value
lets it apply, so one mistake is not counted twice:

- a grasp type only where the reference contact is `grasping`;
- a motion direction only where the reference motion is not `stationary`;
- contact regions only on a reference contact relation (`touching`, `on`,
  `inside` and the like, not `next_to` or `left_of`);
- `cropped_by_frame` only on seconds the reference entity is visible or
  partly occluded;
- the inspected region only for the local condition properties (integrity,
  surface residue, moisture);
- class and track status not at all for the wearer and the hands, whose values
  are fixed.

A hand role's coordination describes the whole action, which both hands'
records repeat, so it is asked once per stretch of the action group, not once
per hand.

There is no partial credit for close values: `next_to` against `touching` is
wrong.

Inside an action or task-node group of several records, an enum label is
compared record by record: each reference record against the predicted records
it was linked to (recall), each predicted record against the reference records
it was linked to (precision). Ten reference actions covered by one long
predicted action are ten questions in recall and one in precision, however the
two sides cut the activity, and a label found elsewhere in the group earns
nothing. This applies to reversibility, participants, a rationale's criteria
(through its action's links), and an outcome (against the outcomes of the task
nodes its own node was linked to). A rationale's criteria are those of the
subtask that lists its action.

A criterion result goes through the criterion pairs. A result of `unknown` is
no label, as elsewhere: an `unknown` reference result is not scored, and an
`unknown` predicted result lowers recall but not precision. Precision counts a
predicted result only when its criterion is paired with a reference criterion
that has a known result; an unpaired criterion already lowers task_nodes
criteria precision and is not counted again. Recall counts every known
reference result, including those under unmatched outcomes or unpaired
criteria.

Free text is compared record by record in the same way. Each reference
record's units (an action's description, its reset initial state and
conditions, a rationale, a task node's description and objective, an outcome's
reason and its criterion reasons) are checked against the texts
of the predicted records it was linked to (recall), and each predicted record's
units against its linked reference records' texts (precision), never against
the rest of the group. A predicted record whose linked reference records have
no text is not checked for precision. One long predicted action linked to many
reference actions is still checked against all of them, since they are all its
partners.

Task-node members go one step further: each action a subtask lists is its own
question, right when a node linked to this
one contains one of that member's link partners. A subtask listing three
actions asks three questions whether the other side matched them as three
actions or as one long one, so every run is asked the same number.

Every judgment is sent with its full instructions, its role and its rules,
and those instructions are part of the judgment's cache key, so a changed
rule is asked again rather than replayed. The units store follows the same
rule for `key` units. `full` units keep the key earlier stores were written
with, so changing the `full` split rule needs a new units version.

## Matching the parents

### entity_tracks: three passes

1. **Own record.** The wearer and the hands pair by key. For every other
   reference entity, the judge sees its record and every predicted entity whose
   existence overlaps it. A pair is locked when the judge calls exactly one
   candidate `same` and nothing else looks like either side. Every other
   reference entity stays open with the question this pass left: unsure, part
   or collection, contested, or a look-alike.
2. **All clues.** Each open entity is judged again against the open candidates,
   with clue cards for both sides: which hand touches it and when, when it
   moves, which entities it relates to and when (a locked partner shows with the
   same `M<n>` label on both sides), and the actions it takes part in. Graded
   labels never appear on a card. The judge answers `same`, `different` or
   `still_open` and names the clue that decided.
3. **Upgraded partners.** Only open entities whose cards changed, because a
   relation partner was matched in pass 2, are judged once more, with pass 2's
   reasons as the open question.

Locked pairs are never reopened. `same` answers are accepted one to one. Each
pair records its pass and deciding clue, and pairs decided by the actions clue
are flagged in `clips.jsonl`.

### actions and subtasks: links joined into groups

Every reference/prediction pair whose time overlaps by more than zero is a
candidate; there is no IoU threshold. The judge answers one question per
candidate: do they describe the same activity, a piece of it, or share a
piece? Linked records are joined into groups, which can be one to one, one to
many, many to one or many to many. There is one pass and no group-level check.

The judge sees an evidence card for each record. For actions: description,
time, evidence notes, participating entities (matched ones with a shared
`E<n>` label), hands involved, and its neighbouring actions. For subtasks:
description, active times (the union of its actions' times), evidence notes, contained actions (with their shared
action group), the entities those actions involve, and neighbouring subtasks.

### task, criteria

Every clip has exactly one task per side, so the task pairs directly. Inside
each task-node group the judge pairs criteria by meaning, one to one. Criterion
results in outcome and criterion references in action_rationale are checked
through these pairs.

## Where each child is scored

| Field | Scope | Labels |
| --- | --- | --- |
| entity_tracks | matched entity | track_status; visibility and cropped_by_frame per second |
| entity_kind | matched entity | kind |
| entity_description | matched entity | class_id, color, material, size, markings |
| entity_condition | matched entity and property | state, inspected_region |
| object_motion | matched entity | type, direction |
| spatial_relations | matched entity pair and relation type | relation, contact regions, named features (units) |
| hand_contact | matched hand and entity pair, over the parent relation's time | contact_type, grasp_type |
| lineage | matched result entity | relation; sources (mapped to matched entities) |
| actions | action group | description, initial_state and conditions (units), reversibility, participants |
| hand_role | action group and hand | role, coordination |
| task_nodes | task-node group | description and objective (units), members, criteria |
| outcome | task-node group of its target | outcome, criteria_result (through criterion pairs), outcome_reason and criterion_reasons (units) |
| action_rationale | action group (untimed) | rationale (units), criteria |

Not scored: the caption, evidence notes and a collection's inclusion reason.

## Python comparison utilities

These optional utilities support human comparison and judge repeatability;
they are Python APIs rather than separate CLI commands.

`human_agreement.prepare(clips, ReadJson(), output_dir)` writes reference and
prediction folders for two independent annotation passes. `clips` is a list of
`DoubleReviewed(clip_id, primary_uri, second_uri, media_uri, sha256)` records.
Evaluate `refs-primary` against `pred-second`, and `refs-second` against
`pred-primary`, using `--prediction-layout run`. Then use `egoreality compare`
on the evaluation summaries to compare the common clip set.

`agreement.compare_caches(first, second)` accepts two loaded judge-cache JSON
objects and reports per-task agreement, ignoring explanatory reason text.
Use it to compare repeated judge runs with the same inputs and cache keys.

"""The evaluator: five metrics on matched records, on the 15-second fixture."""

import asyncio
import copy
import hashlib
import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from egoreality.evaluator.judge import (
    Attempt,
    JudgeRequest,
    ScriptedJudge,
)
from egoreality.evaluator.stats import Json
from egoreality.evaluator.batching import StageLog
from egoreality.evaluator.context import join_links
from egoreality.evaluator.metrics import (
    Board,
    FieldScores,
    Marked,
    compare_timelines,
)
from egoreality.evaluator.metrics import LabelScores
from egoreality.evaluator.parents import (
    ACTION_LINK,
    CRITERIA_RUBRIC,
    SUBTASK_LINK,
)
from egoreality.evaluator.run import (
    ClipPair,
    ClipResult,
    Stages,
    evaluate_clip,
    score_clips,
)

from egoreality.evaluator.scoring import (
    Scorer,
    criterion_results,
    per_member,
    per_record,
    per_target,
)
from egoreality.evaluator.units import (
    SUPPORT_SYSTEM,
    UNITS_VERSION,
    SupportMode,
    Units,
    UnitsMode,
    extract_instructions,
    instructions,
    support_rubrics,
    text_key,
)

from ego_taxonomy_eval_support import Raw, raw_clip, side


def _judge(
    *,
    skip_first_links: bool = False,
    extra_links: frozenset[tuple[str, str]] = frozenset(),
) -> ScriptedJudge:
    """Entities match by name, links and criteria by equal descriptions, each
    text is one unit, and a unit is found when the other side has the same text.

    With ``skip_first_links`` the action link questions get no answer until a
    cleanup pass asks them again with why the last answer was rejected."""

    def answer(request: JudgeRequest[BaseModel]) -> Json:
        payload = json.loads(request.prompt)
        if request.task in ("grouped/entities/own_record", "grouped/entities/clues"):
            anchor = payload["anchor"]["name"]
            return {
                "verdicts": [
                    {
                        "candidate_id": c["id"],
                        "verdict": "same" if c["name"] == anchor else "different",
                        "deciding_clue": "own_record",
                        "reason": "names",
                    }
                    for c in payload["candidates"]
                ]
            }
        items: list[Json] = []
        cards = {r["id"]: r for r in (payload.get("context") or {}).get("records", [])}
        for item in payload["items"]:
            if (
                skip_first_links
                and request.task == "grouped/actions/link"
                and "previous_answer_problem" not in item
            ):
                continue
            out: dict[str, Json] = {"item_id": item["item_id"]}
            for part in item["judge"]:
                out[f"{part}_reason"] = "scripted"
                if part == "linked":
                    ref = cards[item["reference_id"]]["description"]
                    cand = cards[item["candidate_id"]]["description"]
                    out[part] = ref == cand or (ref, cand) in extra_links
                elif part == "pairs":
                    out[part] = [
                        {"reference_id": r["id"], "candidate_id": c["id"]}
                        for r in item["reference_criteria"]
                        for c in item["candidate_criteria"]
                        if r["description"] == c["description"]
                    ]
                elif part == "units":
                    out[part] = [item["text"]]
                elif part == "support":
                    out[part] = [
                        {"unit_id": u["id"], "found": u["text"] in item["other_side"]}
                        for u in item["units"]
                    ]
            items.append(out)
        return {"items": items}

    return ScriptedJudge(answer=answer)


def _evaluate(
    reference: Raw,
    prediction: Raw,
    extra_links: frozenset[tuple[str, str]] = frozenset(),
) -> ClipResult:
    judge = _judge(extra_links=extra_links)
    return asyncio.run(
        evaluate_clip("clip", side(reference), side(prediction), judge, {}, Stages())
    )


def _value(
    result: ClipResult, field: str, metric: str, label: str | None = None
) -> float | None:
    fields = result.to_json()["fields"]
    assert isinstance(fields, dict)
    scores = fields[field]
    assert isinstance(scores, dict)
    if label is not None:
        labels = scores["labels"]
        assert isinstance(labels, dict)
        scores = labels[label]
        assert isinstance(scores, dict)
    entry = scores[metric]
    assert isinstance(entry, dict)
    value = entry["value"]
    assert value is None or isinstance(value, float)
    return value


def test_identical_annotations_score_full_marks() -> None:
    result = _evaluate(raw_clip(), raw_clip())
    fields = result.to_json()["fields"]
    assert isinstance(fields, dict)
    for name, scores in fields.items():
        assert isinstance(scores, dict)
        for metric in (
            "temporal_recall",
            "temporal_precision",
            "prediction_match_rate",
        ):
            entry = scores[metric]
            if isinstance(entry, dict) and entry["value"] is not None:
                assert entry["value"] == pytest.approx(1.0), (name, metric)
        labels = scores["labels"]
        assert isinstance(labels, dict)
        for label, values in labels.items():
            assert isinstance(values, dict)
            for metric in ("recall", "precision"):
                entry = values[metric]
                assert isinstance(entry, dict)
                if entry["value"] is not None:
                    assert entry["value"] == pytest.approx(1.0), (name, label, metric)


def test_each_side_is_checked_against_its_own_clip_interval() -> None:
    # A pipeline result keeps the video's exact length (15.012 s); the reference
    # export rounds it (15 s). Both are valid for their own interval.
    def stretch(value: object) -> object:
        if isinstance(value, dict):
            return {
                k: 15.012 if k == "end_s" and v == 15 else stretch(v)
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [stretch(v) for v in value]
        return value

    prediction = stretch(raw_clip())
    assert isinstance(prediction, dict)
    result = asyncio.run(
        evaluate_clip(
            "clip",
            side(raw_clip()),
            side(prediction, clip=(0, 15.012)),  # pyright: ignore[reportArgumentType]
            _judge(),
            {},
            Stages(),
        )
    )
    assert result.board is not None, result.issues
    assert _value(result, "actions", "temporal_recall") == pytest.approx(1.0)


def test_cleanup_pass_settles_unresolved_links() -> None:
    clips = [ClipPair("clip", side(raw_clip()), side(raw_clip()))]

    def actions_coverage(settle_passes: int) -> tuple[float | None, Json]:
        judge = _judge(skip_first_links=True)
        cohort = asyncio.run(score_clips(clips, judge, {}, settle_passes=settle_passes))
        (result,) = cohort.results
        return _value(result, "actions", "coverage"), judge.settlement()

    # Unanswered links are unresolved, and an unresolved link is not a link.
    coverage, settlement = actions_coverage(0)
    assert coverage == pytest.approx(0.0)
    assert isinstance(settlement, dict)
    assert settlement["remaining_by_task"] == {"grouped/actions/link": 2}
    # The cleanup pass asks them again and scores the clip from the start.
    coverage, settlement = actions_coverage(3)
    assert coverage == pytest.approx(1.0)
    assert isinstance(settlement, dict)
    assert settlement["remaining_unresolved_judgments"] == 0
    passes = settlement["passes"]
    assert isinstance(passes, list)
    assert [p["mode"] for p in passes if isinstance(p, dict)] == ["batched", "cleanup"]


def test_reversed_relation_without_mirror_is_a_wrong_label() -> None:
    prediction = raw_clip()
    on_shelf = next(
        r for r in prediction["spatial_relations"] if r["key"] == "cloth_on_shelf"
    )
    on_shelf["subject_ref"], on_shelf["object_ref"] = (
        on_shelf["object_ref"],
        on_shelf["subject_ref"],
    )
    on_shelf["subject_contact_region"], on_shelf["object_contact_region"] = (
        on_shelf["object_contact_region"],
        on_shelf["subject_contact_region"],
    )
    result = _evaluate(raw_clip(), prediction)
    # 12 s of "touching" agree; 3 s of "on" are written the other way round, and
    # "on" has no mirror. The contact regions follow their entities.
    assert _value(result, "spatial_relations", "recall", "relation") == pytest.approx(
        0.8
    )
    assert _value(
        result, "spatial_relations", "recall", "contact_regions"
    ) == pytest.approx(1.0)
    assert _value(result, "spatial_relations", "temporal_recall") == pytest.approx(1.0)


def test_unlinked_action_is_left_out_of_recall() -> None:
    prediction = copy.deepcopy(raw_clip())
    fold = next(a for a in prediction["actions"] if a["key"] == "fold_cloth_001")
    fold["description"] = {"availability": "known", "value": "The person waves."}
    result = _evaluate(raw_clip(), prediction)
    # Only "place" (8-14 s) links; "fold" (0-8 s) is in no group on either side.
    assert _value(result, "actions", "coverage") == pytest.approx(0.5)
    assert _value(result, "actions", "prediction_match_rate") == pytest.approx(0.5)
    # The unmatched reference action lowers only coverage: recall is measured
    # on the 6 s of the matched one, which the prediction covers.
    assert _value(result, "actions", "temporal_recall") == pytest.approx(1.0)
    # The unmatched prediction lowers only the match rate.
    assert _value(result, "actions", "temporal_precision") == pytest.approx(1.0)


def test_timeline_labels_count_only_seconds_both_sides_marked() -> None:
    scores = FieldScores(timed=True)
    compare_timelines(
        scores,
        [Marked((0, 10), {"state": frozenset({"open"})})],
        [Marked((5, 15), {"state": frozenset({"closed"})})],
        ("state",),
    )
    assert scores.temporal_recall.hit / scores.temporal_recall.total == pytest.approx(
        0.5
    )
    assert (
        scores.temporal_precision.hit / scores.temporal_precision.total
        == pytest.approx(0.5)
    )
    label = scores.label("state")
    # 5-10 s both marked, with different labels: accuracy 0 there, applied to
    # all 10 reference seconds. 0-5 s and 10-15 s are timing mistakes, counted
    # in the temporal metrics; precision is judged on the shared 5 s.
    assert (label.recall.hit, label.recall.total) == (0, 10)
    assert (label.precision.hit, label.precision.total) == (0, 5)


@pytest.mark.parametrize("span", [(0, 5), (0, 120)])
def test_too_short_and_too_long_cost_only_time(span: tuple[float, float]) -> None:
    # The right label marked for too little or too much time: the label metrics
    # are perfect either way, and the timing mistake shows only in time.
    scores = FieldScores(timed=True)
    compare_timelines(
        scores,
        [Marked((0, 10), {"state": frozenset({"open"})})],
        [Marked(span, {"state": frozenset({"open"})})],
        ("state",),
    )
    label = scores.label("state")
    assert label.recall.hit == label.recall.total > 0
    assert label.precision.hit == label.precision.total > 0
    recall = scores.temporal_recall.hit / scores.temporal_recall.total
    precision = scores.temporal_precision.hit / scores.temporal_precision.total
    if span == (0, 5):
        assert (recall, precision) == pytest.approx((0.5, 1.0))
    else:
        assert (recall, precision) == pytest.approx((1.0, 10 / 120))


def test_marked_time_does_not_change_label_recall() -> None:
    # A 100 s hand-role scope. Marking all or only 20 s of it, with the right
    # label, gives the same label recall; the shorter marking costs only
    # temporal recall.
    role = {"role": frozenset({"manipulating"})}
    recalls = []
    temporal = []
    for end in (100, 20):
        scores = FieldScores(timed=True)
        compare_timelines(
            scores, [Marked((0, 100), role)], [Marked((0, end), role)], ("role",)
        )
        label = scores.label("role")
        assert label.recall.total == 100
        recalls.append(label.recall.hit / label.recall.total)
        temporal.append(scores.temporal_recall.hit / scores.temporal_recall.total)
    assert recalls == [1.0, 1.0]
    assert temporal == pytest.approx([1.0, 0.2])


def test_label_never_said_gets_no_credit() -> None:
    # The cup is full 0-5 s, then empty 5-10 s; the prediction says only "full"
    # 0-5 s. "full" earns its 5 s; "empty" overlaps no predicted record, so its
    # 5 s are missed, not credited from the scope's accuracy.
    scores = FieldScores(timed=True)
    compare_timelines(
        scores,
        [
            Marked((0, 5), {"state": frozenset({"full"})}),
            Marked((5, 10), {"state": frozenset({"empty"})}),
        ],
        [Marked((0, 5), {"state": frozenset({"full"})})],
        ("state",),
    )
    label = scores.label("state")
    assert (label.recall.hit, label.recall.total) == (5, 10)
    assert (scores.temporal_recall.hit, scores.temporal_recall.total) == (5, 10)


def test_scope_with_no_shared_seconds_counts_labels_as_missed() -> None:
    # The right hand marked 0-10 s by the reference and 20-30 s by the
    # prediction: nothing to compare, so the 10 reference seconds are missed.
    role = {"role": frozenset({"manipulating"})}
    scores = FieldScores(timed=True)
    compare_timelines(
        scores, [Marked((0, 10), role)], [Marked((20, 30), role)], ("role",)
    )
    label = scores.label("role")
    assert (label.recall.hit, label.recall.total) == (0, 10)
    assert label.precision.total == 0


def test_reference_seconds_do_not_depend_on_grouping() -> None:
    # "hold the bowl" 0-6 s and "stir" 4-10 s: 12 reference seconds whether they
    # share one group or sit in two.
    hold, stir = Marked((0, 6), {}), Marked((4, 10), {})
    one = FieldScores(timed=True)
    compare_timelines(one, [hold, stir], [Marked((0, 10), {})], ())
    two = FieldScores(timed=True)
    compare_timelines(two, [hold], [Marked((0, 6), {})], ())
    compare_timelines(two, [stir], [Marked((4, 10), {})], ())
    for scores in (one, two):
        assert scores.temporal_recall.total == 12
    assert one.temporal_recall.hit == two.temporal_recall.hit == 12


def test_task_level_node_is_not_timed() -> None:
    # The task spans the clip on both sides, so its seconds would be right by
    # construction. Only the subtasks' 14 s are timed: a node's time comes from
    # its actions, and the prediction's fold action marks 0-4 s of 0-8 s.
    prediction = copy.deepcopy(raw_clip())
    short = {"start_s": 0.0, "end_s": 4.0}
    for action in prediction["actions"]:
        if action["key"] == "fold_cloth_001":
            action["interval"] = short
    for role in prediction["hand_role"]:
        if role["action_ref"] == "actions:fold_cloth_001":
            role["interval"] = short
    result = _evaluate(raw_clip(), prediction)
    assert result.board is not None, result.issues
    fields = result.to_json()["fields"]
    assert isinstance(fields, dict)
    nodes = fields["task_nodes"]
    assert isinstance(nodes, dict)
    assert nodes["temporal_recall"] == {"value": 10 / 14, "hit": 10.0, "total": 14.0}
    assert nodes["temporal_precision"] == {"value": 1.0, "hit": 10.0, "total": 10.0}


def test_grasp_type_is_scored_only_where_the_reference_grasps() -> None:
    # The reference hand presses, so its grasp type is forced to
    # not_applicable and is not a label; the prediction's pinch is not checked.
    reference = raw_clip()
    (contact,) = reference["hand_contact"]
    contact["contact_type"] = {"availability": "known", "value": "pressing"}
    contact["grasp_type"] = {
        "availability": "not_applicable",
        "value": None,
        "reason": "No grasp.",
    }
    result = _evaluate(reference, raw_clip())
    assert result.board is not None, result.issues
    fields = result.to_json()["fields"]
    assert isinstance(fields, dict)
    contacts = fields["hand_contact"]
    assert isinstance(contacts, dict)
    labels = contacts["labels"]
    assert isinstance(labels, dict)
    grasp = labels.get("grasp_type")
    assert grasp is None or grasp["recall"]["total"] == grasp["precision"]["total"] == 0  # pyright: ignore[reportIndexIssue, reportOptionalSubscript, reportCallIssue, reportArgumentType]
    assert _value(result, "hand_contact", "recall", "contact_type") == 0.0


def test_task_level_node_is_not_counted_as_a_match() -> None:
    # The task pairs without a judgment; coverage and the match rate count the
    # two subtasks only. The prediction's place subtask links to nothing.
    prediction = copy.deepcopy(raw_clip())
    for node in prediction["task_nodes"]:
        if node["key"] == "place_001":
            node["description"] = {"availability": "known", "value": "Wave."}
    result = _evaluate(raw_clip(), prediction)
    assert result.board is not None, result.issues
    fields = result.to_json()["fields"]
    assert isinstance(fields, dict)
    nodes = fields["task_nodes"]
    assert isinstance(nodes, dict)
    assert nodes["coverage"] == {"value": 0.5, "hit": 1.0, "total": 2.0}
    assert nodes["prediction_match_rate"] == {"value": 0.5, "hit": 1.0, "total": 2.0}


def test_links_join_into_many_to_many_groups() -> None:
    grouping = join_links(
        "A",
        [("r1", "p1"), ("r2", "p1"), ("r2", "p2"), ("r3", "p3")],
        {"r1": 0, "r2": 1, "r3": 5, "p1": 0, "p2": 2, "p3": 5},
    )
    assert [(g.references, g.predictions, g.shape) for g in grouping.groups] == [
        (("r1", "r2"), ("p1", "p2"), "n:m"),
        (("r3",), ("p3",), "1:1"),
    ]


def test_rationale_criteria_come_from_the_subtask_listing_the_action() -> None:
    # The prediction's subtasks swap their actions: its place subtask lists
    # folding and its fold subtask lists placing, so each rationale cites the
    # criterion of the subtask that now lists its action. The subtasks still
    # link by description, so both criteria land on the wrong reference node.
    prediction = copy.deepcopy(raw_clip())
    swap = {
        "fold_001": "actions:place_cloth_001",
        "place_001": "actions:fold_cloth_001",
    }
    for node in prediction["task_nodes"]:
        if node["key"] in swap:
            node["action_refs"] = [swap[str(node["key"])]]
    for rationale in prediction["action_rationale"]:
        rationale["criterion_keys"] = (
            ["supported_after_release"]
            if rationale["key"] == "fold_cloth_001"
            else ["overlapping_layers"]
        )
    result = _evaluate(raw_clip(), prediction)
    assert result.board is not None, result.issues
    assert _value(result, "action_rationale", "recall", "criteria") == 0.0
    assert _value(result, "action_rationale", "precision", "criteria") == 0.0


def test_unmatched_rationales_are_left_out_of_recall() -> None:
    prediction = copy.deepcopy(raw_clip())
    for action in prediction["actions"]:
        action["description"] = {"availability": "known", "value": "The person waves."}
    result = _evaluate(raw_clip(), prediction)
    assert result.board is not None, result.issues
    fields = result.to_json()["fields"]
    assert isinstance(fields, dict)
    rationale = fields["action_rationale"]
    assert isinstance(rationale, dict)
    labels = rationale["labels"]
    assert isinstance(labels, dict)
    # No action links, so neither rationale has a matched scope: both are left
    # out of recall (and show in coverage) rather than counted as wrong.
    entry = labels.get("criteria")
    assert entry is None or (
        isinstance(entry, dict)
        and isinstance(entry["recall"], dict)
        and entry["recall"]["total"] == 0
    )
    assert rationale["coverage"] == {"value": 0.0, "hit": 0.0, "total": 2.0}


def _per_record(
    links: list[tuple[str, str]],
    reference: dict[str, str],
    prediction: dict[str, str],
) -> LabelScores:
    order = {x: 0.0 for x in [*reference, *prediction]}
    grouping = join_links("A", links, order)
    label = LabelScores()
    for group in grouping.groups:
        per_record(
            label,
            grouping,
            group,
            lambda x: frozenset({reference[x]}),
            lambda x: frozenset({prediction[x]}),
        )
    return label


def test_group_labels_count_one_question_per_record() -> None:
    # One long predicted action covers ten reference actions: ten questions in
    # recall, one in precision.
    refs = {f"r{i}": "reversible" for i in range(10)}
    label = _per_record([(r, "p1") for r in refs], refs, {"p1": "irreversible"})
    assert (label.recall.hit, label.recall.total) == (0, 10)
    assert (label.precision.hit, label.precision.total) == (0, 1)
    # One reference action split into three predicted ones, one of them wrong.
    label = _per_record(
        [("r1", "p1"), ("r1", "p2"), ("r1", "p3")],
        {"r1": "reversible"},
        {"p1": "reversible", "p2": "reversible", "p3": "irreversible"},
    )
    assert (label.recall.hit, label.recall.total) == (1, 1)
    assert (label.precision.hit, label.precision.total) == (2, 3)


def _per_member(
    action_links: list[tuple[str, str]],
    reference: list[str],
    prediction: list[str],
) -> LabelScores:
    """One reference subtask R linked to one predicted subtask P, with the
    actions each lists and the action links."""
    actions = join_links(
        "A", action_links, {x: 0.0 for pair in action_links for x in pair}
    )
    nodes = join_links("S", [("R", "P")], {"R": 0.0, "P": 0.0})
    label = LabelScores()
    for group in nodes.groups:
        per_member(
            label,
            nodes,
            group,
            lambda _x: reference,
            lambda _x: prediction,
            actions,
        )
    return label


def test_membership_counts_one_question_per_listed_member() -> None:
    sandwich = ["bread", "butter", "cheese"]
    # One long predicted action linked to all three: three questions, all right.
    label = _per_member([(a, "make") for a in sandwich], sandwich, ["make"])
    assert (label.recall.hit, label.recall.total) == (3, 3)
    assert (label.precision.hit, label.precision.total) == (1, 1)
    # Two lumped into it, one missed: two of three, not one of two.
    label = _per_member([("bread", "make"), ("butter", "make")], sandwich, ["make"])
    assert (label.recall.hit, label.recall.total) == (2, 3)
    # One reference action split into five pieces, plus one piece linked to
    # nothing: precision asks once per predicted member.
    pieces = [f"p{i}" for i in range(5)]
    label = _per_member([("cut", x) for x in pieces], ["cut"], [*pieces, "other"])
    assert (label.recall.hit, label.recall.total) == (1, 1)
    assert (label.precision.hit, label.precision.total) == (5, 6)


def test_outcome_is_checked_against_linked_nodes_only() -> None:
    # One group: "cut onion" (S1 <-> P1) and "chop carrot" (S2 <-> P2), joined by
    # a link S2 <-> P1. The prediction swaps the two outcomes.
    nodes = join_links(
        "S",
        [("S1", "P1"), ("S2", "P2"), ("S2", "P1")],
        {"S1": 0.0, "S2": 1.0, "P1": 0.0, "P2": 1.0},
    )
    success, failure = frozenset({"success"}), frozenset({"failure"})
    label = LabelScores()
    per_target(
        label,
        nodes,
        [("S1", success), ("S2", failure)],
        [("P1", failure), ("P2", success)],
    )
    # S1's only partner P1 says failure: wrong. S2's partners say failure and
    # success: right. A pool of every outcome in the group would give 2 of 2.
    assert (label.recall.hit, label.recall.total) == (1, 2)
    # P1 (partners S1, S2: success, failure) is right; P2 (partner S2) is wrong.
    assert (label.precision.hit, label.precision.total) == (1, 2)


def _criterion_results(
    reference: str | None, prediction: str | None, *, paired: bool = True
) -> LabelScores:
    """One reference criterion R and one predicted criterion P, each with the
    given result (None: no result), paired or not."""
    r, p = ("N", "R"), ("M", "P")
    label = LabelScores()
    criterion_results(
        label,
        [(r, p)] if paired else [],
        {r: reference} if reference is not None else {},
        {p: prediction} if prediction is not None else {},
    )
    return label


@pytest.mark.parametrize(
    ("reference", "prediction", "recall", "precision"),
    [
        ("met", "met", (1, 1), (1, 1)),
        ("met", "unmet", (0, 1), (0, 1)),
        # The model abstains: a miss in recall, nothing in precision.
        ("met", "unknown", (0, 1), (0, 0)),
        # The reference has no label: nothing to check either way.
        ("unknown", "met", (0, 0), (0, 0)),
        ("unknown", "unknown", (0, 0), (0, 0)),
        # The reference's paired criterion has no result.
        (None, "met", (0, 0), (0, 0)),
    ],
)
def test_criterion_results_skip_unknown(
    reference: str | None,
    prediction: str | None,
    recall: tuple[int, int],
    precision: tuple[int, int],
) -> None:
    label = _criterion_results(reference, prediction)
    assert (label.recall.hit, label.recall.total) == recall
    assert (label.precision.hit, label.precision.total) == precision


def test_unpaired_criterion_result_counts_only_in_recall() -> None:
    # An unpaired criterion lowers task_nodes criteria precision; its result is
    # not counted again. The reference's unpaired result is still a miss.
    label = _criterion_results("met", "met", paired=False)
    assert (label.recall.hit, label.recall.total) == (0, 1)
    assert label.precision.total == 0


def test_unmatched_outcomes_are_left_out_of_recall() -> None:
    reference = copy.deepcopy(raw_clip())
    for outcome in reference["outcome"]:
        if outcome["target_ref"] == "task_nodes:place_001":
            outcome["criteria_result"][0]["result"] = "unknown"  # type: ignore[index]
            outcome["outcome"] = {
                "availability": "known",
                "value": "ongoing",
                "reason": "Still placing at the cutoff.",
            }
    prediction = copy.deepcopy(raw_clip())
    for node in prediction["task_nodes"]:
        if node["level"] == "subtask":
            node["description"] = {"availability": "known", "value": "Something else."}
    result = _evaluate(reference, prediction)
    assert result.board is not None, result.issues
    fields = result.to_json()["fields"]
    assert isinstance(fields, dict)
    outcome = fields["outcome"]
    assert isinstance(outcome, dict)
    labels = outcome["labels"]
    assert isinstance(labels, dict)
    entry = labels["criteria_result"]
    assert isinstance(entry, dict)
    # The task's result is paired and right. The fold and place subtasks match
    # nothing, so their outcomes are left out of recall rather than counted as
    # missed (place's "unknown" would be no label either way).
    assert entry["recall"] == {"value": 1.0, "hit": 1.0, "total": 1.0}


def test_free_text_is_checked_against_linked_records_only() -> None:
    # One group: A1 "pick up the knife" <-> P1; A2 "cut the onion" <-> P1, P2.
    # P2 mentions the knife on the board, but P2 was not linked to A1.
    actions = join_links(
        "A",
        [("A1", "P1"), ("A2", "P1"), ("A2", "P2")],
        {"A1": 0.0, "A2": 1.0, "P1": 0.0, "P2": 1.0},
    )
    texts = {
        "A1": ["the knife is on the board"],
        "A2": ["the person cuts the onion"],
        "P1": ["the person cuts the onion"],
        "P2": ["the knife is on the board", "the person cuts the onion"],
    }
    units = Units({})
    scorer = SimpleNamespace(units=units)
    for group in actions.groups:
        Scorer.linked_units(
            scorer,  # type: ignore[arg-type]
            "actions",
            "details",
            actions,
            group,
            lambda x: texts[x],
            lambda x: texts[x],
        )
    board = Board()
    asyncio.run(units.run(_judge(), board, {"actions": True}, StageLog()))
    label = board.field("actions", timed=True).label("details")
    # A1's unit is not in P1's text: not found, though P2 has it. A2's is.
    assert (label.recall.hit, label.recall.total) == (1, 2)
    # P1's unit is in A1 or A2's texts; P2's knife unit is not in A2's text.
    assert (label.precision.hit, label.precision.total) == (2, 3)


def test_group_labels_compare_only_linked_records() -> None:
    # One group of four, but each record is right only against its own link:
    # a label found elsewhere in the group earns nothing.
    label = _per_record(
        [("r1", "p1"), ("r2", "p2"), ("r2", "p1")],
        {"r1": "reversible", "r2": "irreversible"},
        {"p1": "irreversible", "p2": "reversible"},
    )
    # r1 is linked only to p1 (wrong); r2 to p1 and p2 (p1 is right).
    assert (label.recall.hit, label.recall.total) == (1, 2)
    # p1 is linked to r1 and r2 (r2 agrees); p2 only to r2 (wrong).
    assert (label.precision.hit, label.precision.total) == (1, 2)


@pytest.mark.parametrize("split", ["full", "key"])
@pytest.mark.parametrize("support", ["standard", "strict", "lenient"])
def test_judge_is_sent_each_rubric(support: SupportMode, split: UnitsMode) -> None:
    # Each judgment's rules reach the judge, not only its cache key; the
    # support check uses the chosen rubric, per direction.
    scripted = _judge()
    told: dict[str, set[str]] = {}

    def answer(request: JudgeRequest[BaseModel]) -> Json:
        told.setdefault(request.task, set()).add(request.system)
        output = scripted.answer(request)
        assert not isinstance(output, Attempt)
        return output

    asyncio.run(
        evaluate_clip(
            "clip",
            side(raw_clip()),
            side(raw_clip()),
            ScriptedJudge(answer=answer),
            {},
            Stages(),
            support,
            split,
        )
    )
    assert told["grouped/units/extract"] == {extract_instructions(split)}
    for task, rubric in (
        ("grouped/actions/link", ACTION_LINK.rubric),
        ("grouped/subtasks/link", SUBTASK_LINK.rubric),
        ("grouped/criteria/pair", CRITERIA_RUBRIC),
    ):
        assert told.get(task) and all(rubric in s for s in told[task]), task
    assert told["grouped/units/support"] == {
        instructions(SUPPORT_SYSTEM, r) for r in support_rubrics(support).values()
    }


def test_each_split_keeps_its_own_reference_units() -> None:
    # One store serves both splits: key units never replay as full units or
    # the other way round, and full units keep the key earlier stores used.
    store: dict[str, Json] = {}
    text = "the person cuts the onion"
    for split in ("full", "key"):
        units = Units(store, split=split)
        units.add("actions", "details", [text], [text])
        asyncio.run(units.run(_judge(), Board(), {"actions": True}, StageLog()))
    full, key = text_key(text, "full"), text_key(text, "key")
    assert full != key and set(store) == {full, key}
    assert full == hashlib.sha256(f"{UNITS_VERSION}\n{text}".encode()).hexdigest()
    assert store[key] == {"text": text, "split": "key", "units": [text]}


def test_full_split_rule_needs_a_new_units_version() -> None:
    # Full units are keyed by text alone, so a changed full split rule would
    # replay old units: change UNITS_VERSION together with this digest.
    rules = extract_instructions("full")
    assert UNITS_VERSION == "units-v2"
    assert hashlib.sha256(rules.encode()).hexdigest() == (
        "3f094fc44073a022fb95629f4529ce0a8a62dc51a105a939f2f01d4e0c4cd9dc"
    )

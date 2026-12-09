"""Input validation, interval arithmetic, and judge caching/retry behavior."""

import copy

import pytest
from ego_taxonomy_eval_support import Raw, raw_clip, side
from pydantic import BaseModel

from egoreality.errors import ErrorCode, RetryableError
from egoreality.evaluator.inputs import (
    InvalidInput,
    reference_side,
    strict_json,
    validate_side,
)
from egoreality.evaluator.judge import GeminiJudge, JudgeRequest, ScriptedJudge
from egoreality.evaluator.temporal import iou
from egoreality.taxonomy.records import Interval

CLIP = Interval(start_s=0, end_s=15)


def test_iou_preserves_inactive_gaps():
    # task_nodes example: [0-5, 10-15] against [0-15] is 10/15.
    assert iou([(0, 5), (10, 15)], [(0, 15)]) == pytest.approx(2 / 3)


def test_strict_json_rejects_duplicates_and_nonfinite():
    with pytest.raises(InvalidInput):
        strict_json('{"a": 1, "a": 2}')
    with pytest.raises(InvalidInput):
        strict_json('{"a": NaN}')


def test_the_fixture_passes_the_gate_with_derived_ids():
    gate = validate_side(side(raw_clip()), CLIP)
    assert gate.valid, gate.issues


@pytest.mark.parametrize("wrapped", [False, True])
def test_unsupported_record_fields_are_rejected_without_rewriting(wrapped):
    raw = raw_clip()
    raw["task_nodes"][0]["active_intervals"] = [{"start_s": 0, "end_s": 15}]
    document = {"annotation": raw, "clip_interval_s": [0, 15]} if wrapped else raw
    before = copy.deepcopy(document)
    gate = validate_side(reference_side(document, "fixture"), CLIP)
    assert not gate.valid
    assert any("active_intervals" in issue for issue in gate.issues)
    assert document == before


def test_a_missing_field_makes_the_annotation_non_evaluable():
    raw = raw_clip()
    del raw["lineage"]
    gate = validate_side(side(raw), CLIP)
    assert not gate.valid
    assert "lineage: field missing" in gate.issues


def test_an_id_that_disagrees_with_its_key_fails():
    raw = raw_clip()
    raw["environment"][0]["id"] = "environment:elsewhere"
    assert not validate_side(side(raw), CLIP).valid


def _supplied(raw: Raw) -> Raw:
    raw = copy.deepcopy(raw)
    task = next(r for r in raw["task_nodes"] if r["level"] == "task")
    task["evidence"] = [
        *task["evidence"],  # pyright: ignore[reportGeneralTypeIssues]
        {
            "interval": {"start_s": 0, "end_s": 15},
            "observation": "Instruction: fold the cloth.",
            "modality": "supplied_task",
        },
    ]
    return raw


def test_supplied_task_metadata_is_allowed_only_when_declared():
    raw = _supplied(raw_clip())
    assert not validate_side(side(raw), CLIP).valid
    assert validate_side(side(raw, supplied=True), CLIP).valid


class Answer(BaseModel):
    value: int


async def test_judge_retries_once_then_reports_unresolved():
    replies: list[object] = [{"value": "x"}, {"value": 2}]

    def answer(_request: JudgeRequest[BaseModel]) -> object:
        return replies.pop(0)

    judge = ScriptedJudge(answer=answer)  # pyright: ignore[reportArgumentType]
    outcome = await judge.decide(JudgeRequest("t", "s", "p", Answer))
    assert outcome.value == Answer(value=2)
    assert judge.calls == ["t", "t"]

    bad = ScriptedJudge(answer=lambda _r: {"value": "x"})
    failed = await bad.decide(JudgeRequest("t", "s", "p", Answer))
    assert failed.value is None and failed.status == "invalid"
    assert bad.calls == ["t", "t"]


async def test_judge_replays_saved_decisions():
    first = ScriptedJudge(answer=lambda _r: {"value": 1})
    await first.decide(JudgeRequest("t", "s", "p", Answer))
    replay = ScriptedJudge(answer=lambda _r: {"value": 9})
    replay.cache = dict(first.cache)
    replay.model = first.model
    outcome = await replay.decide(JudgeRequest("t", "s", "p", Answer))
    assert outcome.value == Answer(value=1)
    assert replay.calls == []


async def test_ask_bypasses_the_decision_cache_and_items_cache_by_inputs():
    judge = ScriptedJudge(answer=lambda _r: {"value": 1})
    request = JudgeRequest("t", "s", "p", Answer)
    await judge.ask(request)
    await judge.ask(request)
    assert judge.calls == ["t", "t"] and judge.cache == {}
    assert [entry["task"] for entry in judge.log] == ["t", "t"]

    key = judge.item_key("t/part", {"text": "a"})
    assert judge.recall(key) is None
    judge.remember(key, "t/part", {"value": 2})
    assert judge.recall(judge.item_key("t/part", {"text": "a"})) == {"value": 2}
    assert judge.recall(judge.item_key("t/part", {"text": "b"})) is None


class _CutOffClient:
    """A Gemini client double whose answer is cut off at the output limit."""

    def __init__(self) -> None:
        self.calls = 0

    async def pin(self) -> None:
        return None

    def bound(self, *_args: object, **_kwargs: object) -> "_CutOffClient":
        return self

    async def generate(self, **kwargs: object) -> None:
        self.calls += 1
        on_raw = kwargs["on_raw_response"]
        assert callable(on_raw)
        on_raw('{"items": [{"value": 1}, {"val')
        raise RetryableError(
            "Gemini did not finish the structured response",
            code=ErrorCode.VLM_RESPONSE_VALIDATION_FAILED,
            extra={"finish_reason": "MAX_TOKENS"},
        )


async def test_ask_reports_a_cut_off_answer_with_its_text_and_no_retry():
    client = _CutOffClient()
    judge = GeminiJudge(client=client)  # pyright: ignore[reportArgumentType]
    attempt = await judge.ask(JudgeRequest("t", "s", "p", Answer))
    assert (attempt.status, client.calls) == ("truncated", 1)
    assert attempt.raw_text == '{"items": [{"value": 1}, {"val'


async def test_semantic_checks_count_as_invalid_output():
    judge = ScriptedJudge(answer=lambda _r: {"value": 3})
    outcome = await judge.decide(
        JudgeRequest(
            "t", "s", "p", Answer, check=lambda v: None if v.value < 3 else "too big"
        )
    )
    assert outcome.value is None and outcome.detail == "too big"

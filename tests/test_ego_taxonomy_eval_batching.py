"""Batched judge items: keep valid items, re-ask only the rest, fit the limits."""

import asyncio
import json
from dataclasses import dataclass, replace
from typing import Literal

from pydantic import BaseModel

from egoreality.evaluator import batching
from egoreality.evaluator.batching import (
    Batch,
    Item,
    Part,
    StageLog,
)
from egoreality.evaluator.judge import (
    Attempt,
    JudgeRequest,
    ScriptedJudge,
)
from egoreality.evaluator.stats import Json


class ScoreAnswer(BaseModel):
    item_id: str
    score: Literal[0, 1, 2] | None = None
    score_reason: str | None = None


SCORE = Part("score", "test/score", "rubric", lambda v: v == 2)
BATCH = Batch(
    task="test/batch",
    system="system",
    parts={"score": SCORE},
    answer=ScoreAnswer,
    size=10,
    context=lambda _items: None,
)


def _items(n: int) -> list[Item]:
    return [
        Item(f"i{k}", {"text": f"t{k}"}, {"score": {"text": f"t{k}"}}) for k in range(n)
    ]


def _ids(request: JudgeRequest[BaseModel]) -> list[str]:
    return [item["item_id"] for item in json.loads(request.prompt)["items"]]


async def test_only_the_invalid_item_is_asked_again():
    calls: list[list[str]] = []

    def answer(request: JudgeRequest[BaseModel]) -> Json:
        ids = _ids(request)
        calls.append(ids)
        first = len(calls) == 1
        return {
            "items": [
                {"item_id": i, "score": 5 if first and i == "i1" else 2} for i in ids
            ]
        }

    log = StageLog()
    results = await batching.run(ScriptedJudge(answer=answer), BATCH, _items(3), log)
    assert calls == [["i0", "i1", "i2"], ["i1"]]
    assert all(results[i]["score"].value == 2 for i in ("i0", "i1", "i2"))
    assert log.retried_items == 1


async def test_a_cut_off_answer_keeps_complete_items_and_halves_the_rest():
    calls: list[list[str]] = []

    def answer(request: JudgeRequest[BaseModel]) -> Json | Attempt:
        ids = _ids(request)
        calls.append(ids)
        if ids == ["i3"]:
            # Cut off before any item is complete.
            return Attempt(None, "truncated", "MAX_TOKENS", raw_text='{"items": [{"it')
        if len(ids) > 1:
            first = json.dumps({"item_id": ids[0], "score": 2})
            text = f'{{"items": [{first}, {{"item_id": "{ids[1]}", "sco'
            return Attempt(None, "truncated", "MAX_TOKENS", raw_text=text)
        return {"items": [{"item_id": ids[0], "score": 2}]}

    log = StageLog()
    results = await batching.run(ScriptedJudge(answer=answer), BATCH, _items(4), log)
    # Every call carries only items without a valid answer.
    assert calls == [["i0", "i1", "i2", "i3"], ["i1", "i2"], ["i3"], ["i2"]]
    assert all(results[i]["score"].value == 2 for i in ("i0", "i1", "i2"))
    unresolved = results["i3"]["score"]
    assert not unresolved.resolved and unresolved.reason.startswith("too large")
    assert (log.salvaged_items, log.size_splits) == (2, 2)


@dataclass
class _SmallOutputJudge(ScriptedJudge):
    def limits(self) -> tuple[int | None, int]:
        # Room for two answers within the output share.
        return 1_000_000, int(
            batching.OUTPUT_TOKENS_PER_PART * 2 / batching.OUTPUT_SHARE
        )


async def test_batches_close_on_the_output_token_budget():
    calls: list[list[str]] = []

    def answer(request: JudgeRequest[BaseModel]) -> Json:
        ids = _ids(request)
        calls.append(ids)
        return {"items": [{"item_id": i, "score": 2} for i in ids]}

    await batching.run(_SmallOutputJudge(answer=answer), BATCH, _items(5), StageLog())
    assert calls == [["i0", "i1"], ["i2", "i3"], ["i4"]]


class TwoPartAnswer(BaseModel):
    item_id: str
    score: Literal[0, 1, 2] | None = None
    score_reason: str | None = None
    label: str | None = None
    label_reason: str | None = None


LABEL = Part(
    "label",
    "test/label",
    "rubric",
    lambda _v: True,
    validate=lambda _item, v: None if v in ("a", "b") else "unknown label",
)
TWO_PARTS = Batch(
    task="test/two",
    system="system",
    parts={"score": SCORE, "label": LABEL},
    answer=TwoPartAnswer,
    size=10,
    context=lambda _items: None,
)


async def test_a_valid_part_is_kept_when_its_sibling_part_is_invalid():
    asked: list[list[str]] = []

    def answer(request: JudgeRequest[BaseModel]) -> Json:
        items = json.loads(request.prompt)["items"]
        asked.append([p for it in items for p in it["judge"]])
        first = len(asked) == 1
        return {
            "items": [
                {"item_id": it["item_id"], "score": 2, "label": "z" if first else "a"}
                for it in items
            ]
        }

    item = Item("i0", {}, {"score": {"t": 0}, "label": {"t": 0}})
    results = await batching.run(
        ScriptedJudge(answer=answer), TWO_PARTS, [item], StageLog()
    )
    assert asked == [["score", "label"], ["label"]]
    assert (results["i0"]["score"].value, results["i0"]["label"].value) == (2, "a")


@dataclass
class _CountingJudge(ScriptedJudge):
    in_flight: int = 0
    peak: int = 0

    async def _call[T: BaseModel](self, request: JudgeRequest[T]) -> Attempt:
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        await asyncio.sleep(0)
        self.in_flight -= 1
        return await super()._call(request)


async def test_calls_in_flight_are_bounded():
    def answer(request: JudgeRequest[BaseModel]) -> Json:
        return {"items": [{"item_id": i, "score": 2} for i in _ids(request)]}

    judge = _CountingJudge(answer=answer)
    one_per_call = replace(BATCH, size=1)
    await batching.run(judge, one_per_call, _items(10), StageLog())
    assert len(judge.calls) == 10
    assert 1 < judge.peak <= batching.MAX_CONCURRENT_CALLS


async def test_each_call_requires_exactly_its_requested_parts():
    schemas: list[dict[str, object]] = []

    def answer(request: JudgeRequest[BaseModel]) -> Json:
        schemas.append(request.schema.model_json_schema())
        items = json.loads(request.prompt)["items"]
        return {
            "items": [
                {"item_id": i["item_id"], **dict.fromkeys(i["judge"], 2)}
                | ({"label": "a"} if "label" in i["judge"] else {})
                for i in items
            ]
        }

    items = [
        Item("both", {}, {"score": {"t": 1}, "label": {"t": 1}}),
        Item("score_only", {}, {"score": {"t": 2}}),
    ]
    await batching.run(ScriptedJudge(answer=answer), TWO_PARTS, items, StageLog())
    # Items asking for different parts go in separate calls.
    required = sorted(
        sorted(s["$defs"]["TwoPartAnswerItem"]["required"])  # pyright: ignore[reportIndexIssue, reportArgumentType, reportCallIssue]
        for s in schemas
    )
    assert required == [["item_id", "label", "score"], ["item_id", "score"]]


async def test_a_cleanup_pass_asks_each_open_item_alone_with_its_last_problem():
    prompts: list[list[dict[str, Json]]] = []
    judge = ScriptedJudge()

    def answer(request: JudgeRequest[BaseModel]) -> Json:
        items = json.loads(request.prompt)["items"]
        prompts.append(items)
        # i1 stays invalid for the whole first pass.
        return {
            "items": [
                {"item_id": i["item_id"], "score": 5 if i["item_id"] == "i1" else 2}
                for i in items
            ]
            if not judge.settle
            else [{"item_id": i["item_id"], "score": 2} for i in items]
        }

    judge.answer = answer
    judge.start_pass(settle=False)
    first = await batching.run(judge, BATCH, _items(3), StageLog())
    assert not first["i1"]["score"].resolved
    assert sum(judge.unresolved.values()) == 1
    assert judge.end_pass()["unresolved_judgments"] == 1

    prompts.clear()
    judge.start_pass(settle=True)
    log = StageLog()
    second = await batching.run(judge, BATCH, _items(3), log)
    # i0 and i2 replay; i1 alone, told why its last answer was rejected.
    assert log.cache_hits == 2
    assert [[i["item_id"] for i in p] for p in prompts] == [["i1"]]
    assert "score" in str(prompts[0][0]["previous_answer_problem"])
    assert second["i1"]["score"].value == 2
    summary = judge.end_pass()
    assert (summary["mode"], summary["unresolved_judgments"]) == ("cleanup", 0)
    assert summary["new_answers"] == 1


async def test_a_cleanup_pass_asks_an_item_one_more_time():
    asked: list[str] = []
    judge = ScriptedJudge()

    def answer(request: JudgeRequest[BaseModel]) -> Json:
        ids = _ids(request)
        asked.extend(ids)
        return {"items": [{"item_id": i, "score": 5} for i in ids]}

    judge.answer = answer
    judge.start_pass(settle=True)
    results = await batching.run(judge, BATCH, _items(1), StageLog())
    assert asked == ["i0"] * batching.SETTLE_ROUNDS
    assert not results["i0"]["score"].resolved


async def test_a_saved_answer_that_now_fails_the_check_is_asked_again():
    # The check reads a decision made elsewhere; when it changes, the saved
    # answer it now rejects is not replayed.
    rejected: set[str] = set()
    batch = replace(
        BATCH,
        check=lambda item, values: (
            "inconsistent"
            if item.item_id in rejected and values.get("score") == 2
            else None
        ),
    )
    asked: list[str] = []

    def answer(request: JudgeRequest[BaseModel]) -> Json:
        ids = _ids(request)
        asked.extend(ids)
        return {"items": [{"item_id": i, "score": 2} for i in ids]}

    judge = ScriptedJudge(answer=answer)
    await batching.run(judge, batch, _items(2), StageLog())
    assert asked == ["i0", "i1"]
    asked.clear()
    rejected.add("i1")
    log = StageLog()
    results = await batching.run(judge, batch, _items(2), log)
    assert log.cache_hits == 1
    assert asked == ["i1", "i1"]  # asked again, still inconsistent: unresolved
    assert not results["i1"]["score"].resolved

import asyncio
import copy
import json
from collections.abc import AsyncIterable, AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from typing import cast
from pathlib import Path

import pytest
from egoreality.providers.base import FrameSequence, TimestampedJpeg, VlmUsage
from egoreality.errors import ErrorCode, NonRetryableError, RetryableError
from pydantic import BaseModel, JsonValue, TypeAdapter
from egoreality.taxonomy.fields import FIELD_NAMES
from egoreality.taxonomy.records import Interval
from egoreality.taxonomy.results import ClipResult, Source

from egoreality.generation.config import (
    DirectConfig,
    Pricing,
    load_config,
)
from egoreality.generation.generate import (
    Attempt,
    DirectGenerator,
    Generation,
)
from egoreality.generation.prompting import SCHEMA_INSTRUCTION
from egoreality.generation.results import (
    build_result,
    run_summary,
)
from egoreality.generation.salvage import complete_fields
from egoreality.generation.storage import (
    ObjectConflict,
    Store,
)

from ego_taxonomy_eval_support import raw_clip

CLIP = Interval(start_s=0, end_s=15)
FRAMES = FrameSequence([TimestampedJpeg(b"\xff\xd8frame", 0.0)])
USAGE = VlmUsage(
    input_tokens=1000, output_tokens=500, thinking_tokens=100, cost_usd=None
)
CONFIGS = Path(__file__).resolve().parents[1] / "configs" / "generation"


@dataclass
class Answer:
    text: str = ""
    usage: VlmUsage = USAGE
    error: Exception | None = None  # raised before any text arrives
    incomplete: bool = False  # the text arrives, then the client reports a cut
    delay_s: float = 0.0  # before any text
    pieces: int = 1  # the text streams in this many pieces
    hang_s: float = 0.0  # after the text has streamed, before the answer ends


class ScriptedModel:
    def __init__(self, answers: list[Answer]) -> None:
        self.answers = answers
        self.requests: list[dict[str, object]] = []

    async def generate(
        self,
        *,
        media: FrameSequence | None,
        prompt: str,
        system_instruction: str | None,
        response_schema: type[BaseModel] | None,
        temperature: float,
        max_output_tokens: int | None = None,
        prompt_last: bool | None = None,
        on_response_completed: Callable[[str, VlmUsage], None] | None = None,
        on_raw_response: Callable[[str], None] | None = None,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> object:
        self.requests.append(
            {"prompt": prompt, "system": system_instruction, "schema": response_schema}
        )
        answer = self.answers.pop(0)
        if answer.delay_s:
            await asyncio.sleep(answer.delay_s)
        if answer.error is not None:
            raise answer.error
        step = max(1, -(-len(answer.text) // answer.pieces))
        for start in range(0, len(answer.text), step):
            if on_text_delta is not None:
                on_text_delta(answer.text[start : start + step])
            await asyncio.sleep(0)
        if answer.hang_s:
            await asyncio.sleep(answer.hang_s)
        if on_response_completed is not None:
            on_response_completed("model", answer.usage)
        if on_raw_response is not None:
            on_raw_response(answer.text)
        if answer.incomplete:
            raise RetryableError(
                "cut off",
                code=ErrorCode.VLM_RESPONSE_VALIDATION_FAILED,
                extra={"incomplete_reason": "cut off", "finish_reason": "length"},
            )
        return object()


def config(**overrides: object) -> DirectConfig:
    values: dict[str, object] = {
        "name": "test",
        "route": "openrouter",
        "model": "provider/model",
        "max_output_tokens": 100_000,
        "pricing": Pricing(
            input_per_million=2.0,
            output_per_million=10.0,
            source="test",
            checked="2026-11-19",
        ),
    }
    return DirectConfig.model_validate(values | overrides)


async def generate(
    cfg: DirectConfig, answers: list[Answer]
) -> tuple[Generation, ScriptedModel]:
    model = ScriptedModel(answers)

    async def no_wait(_: float) -> None:
        return None

    reported: list[int] = []

    async def record(attempts: Sequence[Attempt]) -> None:
        reported.extend(a.index for a in attempts)

    generation = await DirectGenerator(
        cfg, model, FRAMES, CLIP, sleep=no_wait, on_attempts=record
    ).run()
    # Every request is reported once, in order, while the clip runs.
    assert reported == [a.index for a in generation.attempts]
    return generation, model


def whole(
    raw: dict[str, list[dict[str, object]]], names: tuple[str, ...] = FIELD_NAMES
) -> str:
    return json.dumps({n: raw[n] for n in names})


def test_complete_fields_keeps_every_whole_field_before_a_cut() -> None:
    raw = raw_clip()
    text = "```json\n" + whole(raw)
    assert list(complete_fields(text, FIELD_NAMES)) == list(FIELD_NAMES)
    cut = text[: text.index('"hand_role"') + 40]
    assert list(complete_fields(cut, FIELD_NAMES)) == list(
        FIELD_NAMES[: FIELD_NAMES.index("hand_role")]
    )


async def test_a_valid_first_answer_is_one_complete_call_and_a_pipeline_result() -> (
    None
):
    cfg = config()
    generation, model = await generate(cfg, [Answer(whole(raw_clip()))])

    assert generation.complete
    assert len(model.requests) == 1
    result = build_result(
        experiment_id="ego-taxonomy-direct-test",
        run_id="run-001",
        config=cfg,
        source=Source(
            clip_id="asset:0.000000:15.000000",
            uri="gs://bucket/clip.mp4",
            assigned_interval=CLIP,
            asset_id="asset",
        ),
        duration_s=15.0,
        evidence_id="frames-sha",
        generation=generation,
    )
    # The same shape the pipeline writes, read back through its own model.
    again = ClipResult.model_validate(result.model_dump(mode="json"))
    assert again.status == "complete"
    assert all(
        o.execution_status == "complete" and o.prompt_hash
        for o in again.fields.values()
    )
    assert again.fields["entity_kind"].consumed_revisions == {
        "entity_tracks": again.fields["entity_tracks"].revision
    }
    # OpenRouter output_tokens already include reasoning.
    assert again.usage.cost_usd == pytest.approx((1000 * 2.0 + 500 * 10.0) / 1e6)


async def test_a_cut_answer_keeps_its_whole_fields_and_asks_only_for_the_rest() -> None:
    raw = raw_clip()
    text = whole(raw)
    cut = text[: text.index('"hand_role"') + 40]
    rest = ("hand_role", "task_nodes", "outcome", "action_rationale")
    generation, model = await generate(
        config(),
        [
            Answer(cut, incomplete=True),
            Answer(whole(raw, rest)),
            Answer(whole(raw, ("caption",))),
        ],
    )

    assert generation.complete
    assert [a.fields for a in generation.attempts[1:]] == [rest, ("caption",)]
    assert "CALL repair_1" in str(model.requests[1]["prompt"])
    assert any(note.startswith("salvage:") for note in generation.notes)


async def test_an_invalid_field_is_repaired_alone_and_its_dependents_rechecked() -> (
    None
):
    raw = raw_clip()
    broken = copy.deepcopy(raw)
    broken["hand_role"].append(copy.deepcopy(broken["hand_role"][0]))  # duplicate key
    generation, model = await generate(
        config(), [Answer(whole(broken)), Answer(whole(raw, ("hand_role",)))]
    )

    assert generation.complete
    assert generation.attempts[1].fields == ("hand_role",)
    assert "VIOLATIONS" in str(model.requests[1]["prompt"])
    # Fields held back by hand_role were accepted as first written, not re-asked.
    assert len(model.requests) == 2


SOURCE = Source(
    clip_id="asset:0.000000:15.000000",
    uri="gs://bucket/clip.mp4",
    assigned_interval=CLIP,
    asset_id="asset",
)


def result_of(cfg: DirectConfig, generation: Generation) -> ClipResult:
    return build_result(
        experiment_id="ego-taxonomy-direct-test",
        run_id="run-001",
        config=cfg,
        source=SOURCE,
        duration_s=15.0,
        evidence_id="frames-sha",
        generation=generation,
    )


async def test_a_field_waits_for_the_fields_it_requires() -> None:
    # The answer is cut off inside task_nodes, after action_rationale was
    # written. Normalizing the rationales with no task tree would drop every
    # one (each action would be in no subtask) and accept an empty field.
    raw = raw_clip()
    cfg = config()
    without_tree = tuple(n for n in FIELD_NAMES if n != "task_nodes")
    generation, model = await generate(
        cfg,
        [
            Answer(whole(raw, without_tree), incomplete=True),
            Answer(whole(raw, ("task_nodes",))),
        ],
    )

    assert generation.complete
    assert len(model.requests) == 2
    assert generation.attempts[1].fields == ("task_nodes",)
    assert (
        "action_rationale: held back because task_nodes is not accepted yet"
        in generation.attempts[0].issues
    )
    # The rationales were judged once the tree existed, as written.
    assert len(generation.accepted["action_rationale"]) == len(raw["action_rationale"])
    assert not any("dropped the rationale" in note for note in generation.notes)
    result = result_of(cfg, generation)
    assert result.status == "complete" and result.issues == []


def judged(raw: dict[str, list[dict[str, object]]]) -> DirectGenerator:
    """A generator that has judged ``raw`` as one complete answer."""
    generator = DirectGenerator(config(), ScriptedModel([]), FRAMES, CLIP)
    generator.written = {
        n: TypeAdapter(list[JsonValue]).validate_python(raw[n]) for n in FIELD_NAMES
    }
    generator.written_by = dict.fromkeys(FIELD_NAMES, "prompt")
    generator._recheck()
    return generator


async def test_accepted_fields_that_no_longer_pass_together_are_taken_back() -> None:
    raw = raw_clip()
    generator = judged(raw)
    assert set(generator.accepted) == set(FIELD_NAMES)
    # A task tree that moves each action into the other subtask, accepted
    # after the rationales were, leaves them pointing at the wrong subtask.
    swapped = copy.deepcopy(raw)
    fold, place = (n for n in swapped["task_nodes"] if n["level"] == "subtask")
    fold["action_refs"], place["action_refs"] = (
        place["action_refs"],
        fold["action_refs"],
    )
    generator.accepted["task_nodes"] = judged(swapped).accepted["task_nodes"]

    taken = generator._reconcile()

    assert "action_rationale" in taken
    assert "action_rationale" not in generator.accepted
    own = generator.field_issues["action_rationale"]
    assert own and not any(" held back because " in i for i in own)
    assert "action_rationale" in generator._targets()


async def test_fields_that_require_a_taken_back_field_are_held_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generator = judged(raw_clip())
    monkeypatch.setattr(
        "egoreality.generation.generate.validate_annotation",
        lambda *a, **k: ["task_nodes:store_cloth_001/objective: wrong"],
    )

    taken = generator._reconcile()

    assert taken == ["task_nodes", "outcome", "action_rationale"]
    assert generator._targets() == ["task_nodes"]
    assert generator.field_issues["outcome"] == [
        "outcome: held back because task_nodes is not accepted yet"
    ]


async def test_a_result_whose_fields_conflict_is_partial() -> None:
    cfg = config()
    generation, _ = await generate(cfg, [Answer(whole(raw_clip()))])
    generation.accepted["action_rationale"] = []

    result = result_of(cfg, generation)

    assert result.status == "partial"
    assert any("each action in a subtask has one rationale" in i for i in result.issues)


def converging(raw: dict[str, list[dict[str, object]]]) -> list[Answer]:
    """Answers that each get a few fields through, as cut-off answers do."""
    cuts = (0, 6, 10, 13, 16)
    return [
        Answer(whole(raw, FIELD_NAMES[a:b]), incomplete=True)
        for a, b in zip(cuts, cuts[1:], strict=False)
    ]


async def test_rounds_past_the_repair_limit_run_while_each_makes_progress() -> None:
    raw = raw_clip()
    answers = [*converging(raw), Answer(whole(raw, ("caption",)))]

    # Three rounds get every other field accepted and end before the caption
    # is asked; the caption is then asked once more, from the full annotation.
    stopped, _ = await generate(config(), copy.deepcopy(answers))
    assert stopped.complete
    assert len(stopped.attempts) == 5
    assert stopped.attempts[-1].purpose == "repair"
    assert stopped.attempts[-1].fields == ("caption",)
    assert any("the caption was asked once more" in n for n in stopped.notes)

    # Every round got fields accepted, so a fourth round asks for the caption.
    finished, model = await generate(
        config(max_rounds_with_progress=5), copy.deepcopy(answers)
    )
    assert finished.complete
    assert len(model.requests) == 5
    assert finished.attempts[-1].fields == ("caption",)


async def test_a_round_with_no_progress_ends_the_extra_rounds() -> None:
    raw = raw_clip()
    answers = [
        *converging(raw)[:2],
        Answer(whole(raw, FIELD_NAMES[10:16])),
        Answer("{}"),
    ]
    generation, model = await generate(config(max_rounds_with_progress=5), answers)

    assert not generation.complete
    # Round 3 got every field but the caption accepted, so after the stop the
    # caption is asked once more (and gets no answer here).
    assert len(model.requests) == 5
    assert generation.attempts[-1].fields == ("caption",)
    assert "repair: stopped before round 4; round 3 got no field accepted" in (
        generation.notes
    )


async def test_an_unreadable_repair_answer_is_named_in_the_next_round() -> None:
    raw = raw_clip()
    broken = copy.deepcopy(raw)
    broken["hand_role"].append(copy.deepcopy(broken["hand_role"][0]))  # duplicate key
    # The repair closes a list where its last record should close.
    unreadable = whole(raw, ("hand_role",))[:-3] + "]]} Mounted}"
    answers = [
        Answer(whole(broken)),
        Answer(unreadable),
        Answer(whole(raw, ("hand_role",))),
    ]

    # Without feedback the next round re-sends the same request; only the
    # round's label changes.
    _, quiet = await generate(config(), copy.deepcopy(answers))
    assert (
        str(quiet.requests[2]["prompt"]).replace("repair_2", "repair_1")
        == (quiet.requests[1]["prompt"])
    )

    generation, told = await generate(
        config(unreadable_answer_feedback=True), copy.deepcopy(answers)
    )
    assert generation.complete
    prompt = str(told.requests[2]["prompt"])
    assert "could not be read as JSON" in prompt
    assert "Mounted}" in prompt
    assert config().config_hash() == (
        config(unreadable_answer_feedback=False).config_hash()
    )
    assert config().config_hash() != (
        config(unreadable_answer_feedback=True).config_hash()
    )


def test_configs_without_progress_rounds_keep_their_identity() -> None:
    off = config()
    assert off.config_hash() == config(max_rounds_with_progress=0).config_hash()
    assert off.config_hash() != config(max_rounds_with_progress=5).config_hash()
    with pytest.raises(ValueError, match="at least max_repair_rounds"):
        config(max_repair_rounds=4, max_rounds_with_progress=3)


async def test_a_timed_out_request_is_retried_once_and_counted() -> None:
    raw = raw_clip()
    cfg = config(request_timeout_s=0.05, max_repair_rounds=0)
    generation, _ = await generate(cfg, [Answer(delay_s=1), Answer(whole(raw))])
    assert generation.complete
    assert [a.outcome for a in generation.attempts] == ["timeout", "answered"]
    assert generation.attempts[1].retry_of == 1

    generation, _ = await generate(cfg, [Answer(delay_s=1), Answer(delay_s=1)])
    assert not generation.accepted
    assert [a.outcome for a in generation.attempts] == ["timeout", "timeout"]


async def test_a_stalled_request_keeps_its_complete_fields_and_is_not_retried() -> None:
    raw = raw_clip()
    text = whole(raw)
    cut = text[: text.index('"hand_role"') + 40]
    rest = ("hand_role", "task_nodes", "outcome", "action_rationale")
    generation, _ = await generate(
        config(stall_timeout_s=0.05, request_timeout_s=30),
        [
            Answer(cut, pieces=20, hang_s=5),
            Answer(whole(raw, rest)),
            Answer(whole(raw, ("caption",))),
        ],
    )

    assert generation.complete
    assert generation.attempts[0].outcome == "stalled"
    assert generation.attempts[0].complete_fields == list(
        FIELD_NAMES[: FIELD_NAMES.index("hand_role")]
    )
    assert generation.attempts[1].retry_of is None  # not retried: repaired instead
    assert generation.attempts[1].fields == rest


async def test_a_looping_answer_is_stopped_and_its_complete_fields_kept() -> None:
    raw = raw_clip()
    text = whole(raw)
    head = text[: text.index('"entity_description"')]
    loop = head + '"entity_description": "' + "ab" * 6000
    generation, _ = await generate(
        config(request_timeout_s=30),
        [
            Answer(loop, pieces=60, hang_s=5),
            Answer(whole(raw, FIELD_NAMES[5:-1])),
            Answer(whole(raw, ("caption",))),
        ],
    )

    assert generation.attempts[0].outcome == "looping"
    assert generation.attempts[0].complete_fields == list(FIELD_NAMES[:5])
    assert generation.complete


async def test_an_answer_that_keeps_adding_records_is_stopped_as_a_runaway() -> None:
    # Muse's runaways invented entity after entity in entity_description; each
    # record differs, so the periodic-loop check never fires.
    raw = raw_clip()
    text = whole(raw)
    head = text[: text.index('"entity_description"')]
    records = ",".join(
        f'{{"entity_ref": "entity_tracks:part_{i}", "evidence": [{{"observation": "part {i}"}}]}}'
        for i in range(1200)
    )
    runaway = head + '"entity_description": [' + records
    generation, _ = await generate(
        config(request_timeout_s=30),
        [
            Answer(runaway, pieces=120, hang_s=5),
            Answer(whole(raw, FIELD_NAMES[5:-1])),
            Answer(whole(raw, ("caption",))),
        ],
    )

    assert generation.attempts[0].outcome == "runaway"
    assert generation.attempts[0].complete_fields == list(FIELD_NAMES[:5])
    assert generation.complete


async def test_one_field_growing_without_end_is_stopped_as_a_runaway() -> None:
    # A runaway answer: entity after entity in one field, each long and with a
    # single evidence entry, so the record count stays low.
    raw = raw_clip()
    text = whole(raw)
    head = text[: text.index('"entity_description"')]
    filler = "background surface on the bed " * 20
    records = ",".join(
        f'{{"entity_ref": "entity_tracks:item_{i}", "note": "{filler}"}}'
        for i in range(300)
    )
    runaway = head + '"entity_description": [' + records
    assert runaway.count('"evidence"') < 1000 and len(records) > 150_000
    generation, _ = await generate(
        config(request_timeout_s=30),
        [
            Answer(runaway, pieces=120, hang_s=5),
            Answer(whole(raw, FIELD_NAMES[5:-1])),
            Answer(whole(raw, ("caption",))),
        ],
    )

    assert generation.attempts[0].outcome == "runaway"
    assert generation.attempts[0].complete_fields == list(FIELD_NAMES[:5])
    assert generation.complete


async def test_a_config_can_start_with_the_schema_in_the_prompt() -> None:
    cfg = config(schema_mode="prompt")
    generation, model = await generate(cfg, [Answer(whole(raw_clip()))])

    assert generation.complete and generation.attempts[0].schema_mode == "prompt"
    assert model.requests[0]["schema"] is None
    assert SCHEMA_INSTRUCTION in str(model.requests[0]["prompt"])
    # Strict, the default, is left out of the identity, so older configs keep theirs.
    assert config().config_hash() == config(schema_mode="strict").config_hash()
    assert config().config_hash() != cfg.config_hash()


STREAMED_REJECTION = RetryableError(
    "Gemini provider rejected a retryable request",
    code=ErrorCode.INTERNAL,
    extra={
        "status_code": "400",
        "provider_reason": '{"error": {"code": 400, "message": "Request contains'
        ' an invalid argument.", "status": "INVALID_ARGUMENT"}}',
    },
)


@pytest.mark.parametrize(
    "rejection",
    [
        NonRetryableError(
            "vlm provider rejected request",
            code=ErrorCode.INVALID_ARGUMENT,
            extra={
                "status_code": 400,
                "provider_reason": "Request contains an invalid argument.",
            },
        ),
        STREAMED_REJECTION,  # a streamed request's error wraps the message in JSON
    ],
)
async def test_a_vertex_schema_rejection_moves_the_schema_into_the_prompt(
    rejection: Exception,
) -> None:
    generation, model = await generate(
        config(route="vertex", model="gemini"),
        [Answer(error=rejection), Answer(whole(raw_clip()))],
    )

    assert generation.complete and generation.schema_mode == "prompt"
    assert model.requests[0]["schema"] is not None
    assert model.requests[1]["schema"] is None
    # The schema follows the frames; the cacheable system prompt is unchanged.
    assert SCHEMA_INSTRUCTION in str(model.requests[1]["prompt"])
    assert model.requests[1]["system"] == model.requests[0]["system"]
    # Gemini reports thinking apart from output tokens; both bill as output.
    assert generation.attempts[1].cost_usd == pytest.approx(
        (1000 * 2.0 + 600 * 10.0) / 1e6
    )


async def test_an_unanswered_request_is_retried() -> None:
    unavailable = RetryableError("provider unavailable", code=ErrorCode.INTERNAL)
    generation, _ = await generate(
        config(), [Answer(error=unavailable), Answer(whole(raw_clip()))]
    )
    assert generation.complete
    assert [a.outcome for a in generation.attempts] == ["transport_error", "answered"]


async def test_store_writes_are_create_only(tmp_path: Path) -> None:
    store = Store(str(tmp_path))
    await store.write("a/b.json", b"one", "application/json")
    await store.write("a/b.json", b"one", "application/json")
    with pytest.raises(ObjectConflict):
        await store.write("a/b.json", b"two", "application/json")


async def test_cost_prices_cache_reads_and_writes_and_keeps_openrouter_charges() -> (
    None
):
    pricing = Pricing(
        input_per_million=8.0,
        output_per_million=40.0,
        cached_input_per_million=0.2,
        cache_write_per_million=16.0,
        source="test",
        checked="2026-11-19",
    )
    # 100K input: 60K read from cache, 30K written, 10K uncached; 1K output.
    assert pricing.cost_usd(
        100_000, 1_000, cached_tokens=60_000, cache_write_tokens=30_000
    ) == pytest.approx((10_000 * 8 + 60_000 * 0.2 + 30_000 * 16 + 1_000 * 40) / 1e6)

    charged = VlmUsage(
        input_tokens=1000, output_tokens=500, thinking_tokens=0, cost_usd=0.0042
    )
    generation, _ = await generate(config(), [Answer(whole(raw_clip()), usage=charged)])
    assert generation.attempts[0].cost_usd == 0.0042


def test_cache_frames_is_refused_where_providers_cache_on_their_own() -> None:
    with pytest.raises(ValueError):
        config(route="vertex", model="gemini", cache_frames=True)


def test_checked_in_configs_load() -> None:
    configs = {
        load_config(path).name: load_config(path) for path in CONFIGS.glob("*.json")
    }
    assert len(configs) == 8
    # Every configuration name matches its file.
    assert {p.stem for p in CONFIGS.glob("*.json")} == set(configs)
    assert {c.route for c in configs.values()} <= {
        "openai",
        "openrouter",
        "vertex",
        "alicloud",
    }


async def test_an_experiment_config_with_the_same_identity_is_accepted(
    tmp_path: Path,
) -> None:
    from egoreality.generation.run import (
        write_experiment_config,
    )

    store = Store(str(tmp_path))
    first = {"config_hash": "abc", "config": {"name": "m"}}
    await write_experiment_config(store, "e/config.json", first)
    # A setting added later at its default changes the text, not the identity.
    later = {"config_hash": "abc", "config": {"name": "m", "schema_mode": "strict"}}
    await write_experiment_config(store, "e/config.json", later)
    assert await store.read_json("e/config.json") == first
    with pytest.raises(ObjectConflict):
        await write_experiment_config(store, "e/config.json", {"config_hash": "xyz"})


def test_top_p_and_top_k_are_refused_where_they_would_be_ignored() -> None:
    for route, extra in (("vertex", {}), ("openai", {"reasoning_effort": "high"})):
        with pytest.raises(ValueError, match="top_p and top_k"):
            config(route=route, model="m", top_p=0.95, **extra)
    assert config(route="alicloud", model="qwen", top_p=0.95, top_k=20).top_k == 20


def test_unset_sampling_keeps_a_configuration_identity() -> None:
    plain = config()
    assert plain.config_hash() == config(top_p=None, top_k=None).config_hash()
    assert plain.config_hash() != config(top_p=0.95).config_hash()
    assert (
        config(top_p=0.95).config_hash() != config(top_p=0.95, top_k=20).config_hash()
    )


def test_sampling_adds_top_p_and_merges_top_k_into_the_extra_body() -> None:
    from egoreality.generation.clients import Sampling

    request: dict[str, object] = {
        "model": "m",
        "temperature": 1.0,
        "extra_body": {"usage": {"include": True}},
    }
    sent = Sampling(top_p=0.95, top_k=20).apply(request)
    assert sent["top_p"] == 0.95
    assert sent["extra_body"] == {"usage": {"include": True}, "top_k": 20}
    assert request["extra_body"] == {"usage": {"include": True}}  # not mutated
    assert Sampling(top_p=None, top_k=20).apply({"model": "m"}) == {
        "model": "m",
        "extra_body": {"top_k": 20},
    }
    assert not Sampling(top_p=None, top_k=None).active


async def test_sampled_client_sends_the_sampling_on_both_apis() -> None:
    from egoreality.generation.clients import (
        SampledOpenAI,
        Sampling,
    )

    sent: list[tuple[str, dict[str, object]]] = []

    class Resource:
        def __init__(self, api: str) -> None:
            self.api = api

        async def create(self, **request: object) -> object:
            sent.append((self.api, request))
            return "ok"

    class Chat:
        completions = Resource("chat")

    class Inner:
        chat = Chat()
        responses = Resource("responses")
        closed = False

        async def close(self) -> None:
            Inner.closed = True

    client = SampledOpenAI(Inner(), Sampling(top_p=0.9, top_k=5))
    assert await client.chat.completions.create(model="m", stream=True) == "ok"
    assert await client.responses.create(model="m") == "ok"
    await client.close()
    assert sent == [
        (
            "chat",
            {"model": "m", "stream": True, "top_p": 0.9, "extra_body": {"top_k": 5}},
        ),
        ("responses", {"model": "m", "top_p": 0.9, "extra_body": {"top_k": 5}}),
    ]
    assert Inner.closed


def test_vendor_sampling_configs_differ_only_in_name_and_sampling() -> None:
    sampling = ("temperature", "top_p", "top_k")
    vendor = sorted((CONFIGS / "vendor_sampling").glob("*.json"))
    assert len(vendor) == 5
    for path in vendor:
        tuned = load_config(path)
        base = load_config(CONFIGS / f"{tuned.name.removesuffix('-vendor')}.json")
        assert tuned.name == f"{base.name}-vendor"
        assert tuned.model_dump(exclude={"name", *sampling}) == base.model_dump(
            exclude={"name", *sampling}
        ), path.name
        assert base.temperature == 0.0 and tuned.temperature > 0


def test_a_repair_round_asks_again_for_the_held_back_fields_its_targets_cite() -> None:
    from egoreality.generation.generate import (
        with_requirements,
    )

    held = {"actions", "task_nodes", "hand_role", "outcome", "action_rationale"}
    accepted = {n for n in FIELD_NAMES if n not in held}
    # Rationales cite actions and task nodes; neither is accepted, so both are
    # asked again with them instead of being called unavailable.
    assert with_requirements(["action_rationale"], accepted) == [
        "actions",
        "task_nodes",
        "action_rationale",
    ]
    assert with_requirements(["action_rationale"], set(FIELD_NAMES)) == [
        "action_rationale"
    ]
    assert with_requirements(["caption"], accepted) == ["caption"]


async def test_a_stopped_request_is_priced_from_an_estimate() -> None:
    raw = raw_clip()
    text = whole(raw)
    cut = text[: text.index('"hand_role"') + 40]
    rest = ("hand_role", "task_nodes", "outcome", "action_rationale")
    generation, _ = await generate(
        config(stall_timeout_s=0.05, request_timeout_s=30),
        [
            Answer(cut, pieces=20, hang_s=5),
            Answer(whole(raw, rest)),
            Answer(whole(raw, ("caption",))),
        ],
    )
    stopped = generation.attempts[0]
    assert (stopped.outcome, stopped.cost_basis) == ("stalled", "estimate")
    # No earlier request reported its input, so only the streamed text counts.
    assert stopped.input_tokens == 0
    assert stopped.output_tokens == -(-len(cut) // 4)
    assert stopped.cost_usd == pytest.approx(stopped.output_tokens * 10.0 / 1e6)
    assert generation.attempts[1].cost_basis == "reported"
    assert any(
        n.startswith("cost: stopped request 1 (stalled)") for n in generation.notes
    )


def test_a_stopped_estimate_takes_the_input_of_the_latest_reported_request() -> None:
    generator = DirectGenerator(config(), ScriptedModel([]), FRAMES, CLIP)
    earlier = Attempt(1, "direct", (), "strict", "h", "t", input_tokens=91_000)
    earlier.usage_reported = True
    generator.attempts.append(earlier)
    estimate = generator._stopped_estimate("x" * 4000)  # pyright: ignore[reportPrivateUsage]
    assert (estimate.input_tokens, estimate.output_tokens) == (91_000, 1000)


async def test_a_stopped_request_takes_the_providers_record_when_there_is_one() -> None:
    raw = raw_clip()
    text = whole(raw)
    cut = text[: text.index('"hand_role"') + 40]
    rest = ("hand_role", "task_nodes", "outcome", "action_rationale")
    record = VlmUsage(
        input_tokens=120_000, output_tokens=9_000, thinking_tokens=0, cost_usd=0.75
    )

    async def lookup() -> VlmUsage | None:
        return record

    model = ScriptedModel(
        [
            Answer(cut, pieces=20, hang_s=5),
            Answer(whole(raw, rest)),
            Answer(whole(raw, ("caption",))),
        ]
    )
    generation = await DirectGenerator(
        config(stall_timeout_s=0.05, request_timeout_s=30),
        model,
        FRAMES,
        CLIP,
        stopped_usage=lookup,
    ).run()
    stopped = generation.attempts[0]
    # OpenRouter reports what it charged; that is the cost.
    assert (stopped.cost_basis, stopped.cost_usd) == ("provider_lookup", 0.75)
    assert (stopped.input_tokens, stopped.output_tokens) == (120_000, 9_000)


async def test_the_generation_tap_reads_a_stopped_generations_charge() -> None:
    import httpx

    from egoreality.generation.clients import GenerationTap

    class Chunk:
        def __init__(self, id: str) -> None:
            self.id = id

    async def chunks() -> AsyncIterator[object]:
        yield Chunk("gen-1")
        yield Chunk("gen-1")

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.params["id"])
        if len(seen) == 1:
            return httpx.Response(404)  # the record is not there yet
        return httpx.Response(
            200,
            json={
                "data": {
                    "id": "gen-1",
                    "total_cost": 0.42,
                    "native_tokens_prompt": 100_000,
                    "native_tokens_completion": 20_000,
                }
            },
        )

    async def no_wait(_s: float) -> None:
        return None

    tap = GenerationTap("key", sleep=no_wait, transport=httpx.MockTransport(handler))
    tap.start()
    stream = tap.wrap(chunks())
    assert isinstance(stream, AsyncIterable)
    async for _ in cast(AsyncIterable[object], stream):
        break  # stopped after the first chunk
    usage = await tap.stopped_usage()
    assert usage is not None
    assert (usage.input_tokens, usage.output_tokens, usage.cost_usd) == (
        100_000,
        20_000,
        0.42,
    )
    assert seen == ["gen-1", "gen-1"]
    # The id is used once; a request that never streamed has none to look up.
    assert await tap.stopped_usage() is None
    tap.start()
    assert tap.generation_id is None


async def test_one_bad_field_holds_back_only_the_fields_that_require_it() -> None:
    raw = raw_clip()
    broken = copy.deepcopy(raw)
    broken["object_motion"].append(copy.deepcopy(broken["object_motion"][0]))
    generation, _ = await generate(
        config(),
        [Answer(whole(broken)), Answer(whole(raw, ("object_motion",)))],
    )
    first = generation.attempts[0]
    # No field cites object_motion records; hand_contact and actions only read
    # them as context. So they are judged and accepted; only object_motion is
    # asked again, and only the caption, which reads every field, waits for it.
    assert {"hand_contact", "actions"} <= set(first.accepted_fields)
    assert {i.split(":", 1)[0] for i in first.issues if " held back " not in i} == {
        "object_motion"
    }
    held = {i.split(":", 1)[0] for i in first.issues if " held back " in i}
    assert held == {"caption"}
    assert generation.complete


async def _scripted_attempts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    statuses: list[str],
    fresh_starts: int,
) -> tuple[ClipResult, Store, list[int]]:
    """Run run._clip with each attempt scripted to end with the next status."""
    from egoreality.generation import run
    from egoreality.generation.clients import Credentials
    from egoreality.generation.evidence import (
        Evidence,
        ReferenceClip,
    )

    raw = raw_clip()
    cfg = config(fresh_starts=fresh_starts)
    complete_generation, _ = await generate(cfg, [Answer(whole(raw))])
    complete = result_of(cfg, complete_generation)
    store = Store(str(tmp_path))
    calls_made: list[int] = []

    async def attempt(
        *_args: object, **_kwargs: object
    ) -> tuple[ClipResult, list[str]]:
        n = len(calls_made) + 1
        calls_made.append(n)
        path = f"experiments/e/runs/run-001/clips/c:0:15/calls/s{n}-001.json"
        await store.write_json(path, {"attempt": n})
        status = statuses[n - 1]
        result = complete.model_copy(update={"status": status})
        return result, [path]

    monkeypatch.setattr(run, "_attempt", attempt)

    class Clip:
        key = "c:0:15"

    result = await run._clip(  # pyright: ignore[reportPrivateUsage]
        cfg,
        cast(Credentials, None),
        cast(Evidence, None),
        cast(ReferenceClip, Clip()),
        store,
        experiment="e",
        run_id="run-001",
    )
    return result, store, calls_made


async def test_a_partial_clip_is_discarded_and_generated_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from egoreality.generation.run import discarded_attempts

    result, store, calls = await _scripted_attempts(
        tmp_path, monkeypatch, ["partial", "partial", "complete"], fresh_starts=2
    )
    assert calls == [1, 2, 3] and result.status == "complete"
    assert any(
        "this is attempt 3 of 3; 2 partial attempt(s)" in n for n in result.notes
    )
    kept = await discarded_attempts(store, "e", "run-001", "c:0:15")
    assert [r.status for r in kept] == ["partial", "partial"]
    # Each discarded attempt keeps its calls; the run's calls are the last attempt's.
    base = "experiments/e"
    assert await store.read_json(
        f"{base}/discarded/run-001/clips/c:0:15/attempt-1/calls/s1-001.json"
    ) == {"attempt": 1}
    assert (
        await store.read_json(f"{base}/runs/run-001/clips/c:0:15/calls/s1-001.json")
        is None
    )
    assert await store.read_json(
        f"{base}/runs/run-001/clips/c:0:15/calls/s3-001.json"
    ) == {"attempt": 3}
    written = await store.read_json(f"{base}/runs/run-001/clips/c:0:15/result.json")
    assert isinstance(written, dict) and written["status"] == "complete"


async def test_fresh_starts_stop_at_the_limit_and_keep_the_last_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, _, calls = await _scripted_attempts(
        tmp_path,
        monkeypatch,
        ["partial", "partial", "partial", "complete"],
        fresh_starts=2,
    )
    assert calls == [1, 2, 3] and result.status == "partial"


async def test_a_complete_first_attempt_has_no_fresh_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, _, calls = await _scripted_attempts(
        tmp_path, monkeypatch, ["complete"], fresh_starts=2
    )
    assert calls == [1] and not any(n.startswith("fresh start:") for n in result.notes)


def test_the_run_summary_reports_attempts_and_discarded_cost() -> None:
    raw = raw_clip()
    cfg = config(fresh_starts=2)
    generation = asyncio.run(generate(cfg, [Answer(whole(raw))]))[0]
    done = result_of(cfg, generation)
    partial = done.model_copy(update={"status": "partial"})
    summary = run_summary(
        {"a": done, "b": done, "c": partial},
        cfg,
        {"b": [partial], "c": [partial, partial]},
    )
    assert summary["attempts"] == {"1": 1, "2": 1, "3": 1}
    assert summary["complete_first_try"] == 1
    assert summary["partial_after_all_attempts"] == 1
    assert summary["discarded_attempts"] == 3


def test_alicloud_chat_is_its_own_configuration_and_only_for_alicloud() -> None:
    chat = load_config(CONFIGS / "alicloud_chat" / "qwen4-max-vendor-chat.json")
    base = load_config(CONFIGS / "vendor_sampling" / "qwen4-max-vendor.json")
    assert chat.alicloud_chat and not base.alicloud_chat
    assert chat.model_dump(exclude={"name", "alicloud_chat"}) == base.model_dump(
        exclude={"name", "alicloud_chat"}
    )
    assert chat.config_hash() != base.config_hash()
    assert config().config_hash() == config(alicloud_chat=False).config_hash()
    with pytest.raises(ValueError, match="alicloud_chat"):
        config(alicloud_chat=True)

"""Judge identity, cache agreement, and fresh input reads."""

from egoreality.evaluator.agreement import compare_caches, without_reasons
from egoreality.evaluator.judge import GeminiJudge, ScriptedJudge


class _Client:
    async def pin(self) -> object:
        return object()

    def bound(self, _handle: object, **_settings: object) -> object:
        return object()

    async def close(self) -> None:
        return None


def test_the_judge_reports_the_temperature_it_never_sends() -> None:
    judge = GeminiJudge(client=_Client())  # pyright: ignore[reportArgumentType]
    # Cache keys keep the setting, so every saved answer still replays.
    assert judge.identity()["temperature"] == 0
    reported = judge.reported_identity()
    assert reported["temperature"] == "not sent (provider default)"
    assert {k: v for k, v in reported.items() if k != "temperature"} == {
        k: v for k, v in judge.identity().items() if k != "temperature"
    }


def test_judge_caches_agree_on_answers_not_reasons() -> None:
    first = {
        "k1": {"task": "t", "status": "ok", "output": {"value": 2, "reason": "x"}},
        "k2": {"task": "t", "status": "ok", "output": {"value": 1, "reason": "y"}},
        "k3": {
            "task": "u",
            "status": "ok",
            "output": {"verdicts": [{"v": "same", "reason": "r"}]},
        },
        "k4": {"task": "u", "status": "invalid", "output": None},
    }
    second = {
        "k1": {
            "task": "t",
            "status": "ok",
            "output": {"value": 2, "reason": "other words"},
        },
        "k2": {"task": "t", "status": "ok", "output": {"value": 0, "reason": "y"}},
        "k3": {
            "task": "u",
            "status": "ok",
            "output": {"verdicts": [{"v": "same", "reason": "s"}]},
        },
        "k5": {"task": "u", "status": "ok", "output": {"value": 1}},
    }
    report = compare_caches(first, second)
    assert (report["compared"], report["agree"]) == (3, 2)
    assert report["by_task"] == {
        "t": {
            "compared": 2,
            "agree": 1,
            "agreement": 0.5,
            "only_first": 0,
            "only_second": 0,
        },
        "u": {
            "compared": 1,
            "agree": 1,
            "agreement": 1.0,
            "only_first": 0,
            "only_second": 1,
        },
    }
    assert without_reasons({"a_reason": 1, "b": [{"reason": 2, "c": 3}]}) == {
        "b": [{"c": 3}]
    }


def test_annotation_files_are_read_from_storage_every_time(monkeypatch) -> None:  # pyright: ignore[reportMissingParameterType, reportUnknownParameterType]
    import egoreality.io
    from egoreality.evaluator import lifecycle

    versions = iter([b'{"status": "partial"}', b'{"status": "complete"}'])
    reads: list[str] = []

    def read_bytes(uri: str) -> bytes:
        reads.append(uri)
        return next(versions)

    monkeypatch.setattr(egoreality.io, "read_bytes", read_bytes)  # pyright: ignore[reportUnknownMemberType]
    uri = "gs://bucket/run/clips/c/result.json"
    first, first_sha = lifecycle._read_json(uri)  # pyright: ignore[reportPrivateUsage]
    second, second_sha = lifecycle._read_json(uri)  # pyright: ignore[reportPrivateUsage]
    # A clip rewritten in place is scored, and digested, as it now is.
    assert (first, second) == ({"status": "partial"}, {"status": "complete"})
    assert first_sha != second_sha and reads == [uri, uri]


def active_protocol():
    """Prompts, answer schemas, and matching settings used by this evaluator."""
    import dataclasses
    import importlib

    from pydantic import BaseModel

    from egoreality.evaluator.batching import Batch, Part
    from egoreality.evaluator.links import LinkTask

    parts = {}
    for name in ("entities", "links", "parents", "units", "metrics", "temporal", "run"):
        module = importlib.import_module(f"egoreality.evaluator.{name}")
        for key, value in vars(module).items():
            item = None
            if (
                isinstance(value, type)
                and issubclass(value, BaseModel)
                and value.__module__ == module.__name__
            ):
                item = value.model_json_schema()
            elif isinstance(value, LinkTask):
                item = dataclasses.asdict(value)
            elif isinstance(value, Part):
                item = {"task": value.task, "rubric": value.rubric}
            elif isinstance(value, Batch):
                item = {
                    "task": value.task,
                    "system": value.system,
                    "answer": value.answer.model_json_schema(),
                    "parts": {
                        k: {"task": p.task, "rubric": p.rubric}
                        for k, p in value.parts.items()
                    },
                }
            elif key.isupper() and isinstance(
                value, (str, int, float, tuple, frozenset)
            ):
                item = sorted(value) if isinstance(value, frozenset) else value
            if item is not None:
                parts[f"{name}.{key}"] = item
    return parts


def test_active_judge_protocol_is_pinned():
    import hashlib
    import json

    encoded = json.dumps(active_protocol(), sort_keys=True, separators=(",", ":"))
    assert (
        hashlib.sha256(encoded.encode()).hexdigest()
        == "8fd53543ab55af2030cf1969f199aca8f64d7b1a232f66999f0288f4f95978c6"
    )


async def test_fixture_scores_and_cache_keys_are_pinned():
    import hashlib
    import json

    from test_evaluator import _judge, raw_clip, side

    from egoreality.evaluator.run import Stages, evaluate_clip

    judge = _judge()
    raw = raw_clip()
    result = await evaluate_clip("clip", side(raw), side(raw), judge, {}, Stages())
    encoded = json.dumps(
        {"result": result.to_json(), "cache": judge.cache}, sort_keys=True
    )
    assert (
        hashlib.sha256(encoded.encode()).hexdigest()
        == "347d23fb075963e5b468bb3b3851895b5573147ae72088472780e438d7682e94"
    )


def test_a_changed_answer_format_asks_again():
    import dataclasses

    from pydantic import BaseModel

    from egoreality.evaluator import batching
    from egoreality.evaluator.units import EXTRACT, EXTRACT_SYSTEM, ExtractAnswer

    judge = ScriptedJudge()
    batch = batching.Batch(
        task="extract",
        system=EXTRACT_SYSTEM,
        parts={"units": EXTRACT},
        answer=ExtractAnswer,
        size=25,
        context=lambda _: None,
    )

    class Wider(BaseModel):
        item_id: str
        units: dict[str, str] | None = None
        units_reason: str | None = None

    wider = dataclasses.replace(batch, answer=Wider)
    inputs = {"text": "fold the towel"}
    assert batching._key(judge, wider, "units", inputs) != batching._key(
        judge, batch, "units", inputs
    )

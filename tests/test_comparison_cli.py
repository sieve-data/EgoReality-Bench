"""Offline checks for shared reference preparation and comparison commands."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from egoreality.cli import main
from egoreality.comparison import compare, run_scores
from egoreality.evaluator import references
from egoreality.evaluator.units import text_key


def write_run(path, clips):
    path.mkdir(parents=True)
    rows = []
    for clip_id, recall, precision, total in clips:
        fields = {
            name: {
                "coverage": {"hit": recall * total, "total": total},
                "labels": {
                    "label": {
                        "recall": {"hit": recall * total, "total": total},
                        "precision": {"hit": precision * total, "total": total},
                    }
                },
            }
            for name in ("actions", "hand_role", "task_nodes")
        }
        rows.append({"clip_id": clip_id, "fields": fields})
    (path / "clips.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_compare_pools_counts_then_averages_run_f1(tmp_path):
    write_run(tmp_path / "one", [("a", 0, 1, 9), ("b", 1, 1, 1)])
    write_run(tmp_path / "two", [("a", 1, 0.1, 9), ("b", 1, 0.1, 1)])
    (row,) = compare([f"model={tmp_path}/*"])
    assert row["recall"] == pytest.approx(0.55)
    assert row["precision"] == pytest.approx(0.55)
    assert row["f1"] == pytest.approx(2 * 0.1 / 1.1)
    assert row["f1_stddev"] == 0
    assert row["runs"] == 2
    assert row["clips"] == ["a", "b"]
    (subset,) = compare([f"model={tmp_path}/*"], {"b"})
    assert subset["f1"] == pytest.approx((1 + 2 * 0.1 / 1.1) / 2)


def test_compare_zero_scores_and_cli_json(tmp_path, capsys):
    write_run(tmp_path / "run", [("a", 0, 0, 10)])
    output = tmp_path / "comparison.json"
    main(["compare", "--run", f"model={tmp_path}/run", "--output-json", str(output)])
    (row,) = json.loads(output.read_text())
    assert row["f1"] == row["f1_stddev"] == 0
    assert "model" in capsys.readouterr().out


def test_compare_rejects_mismatched_missing_and_duplicate_clips(tmp_path):
    write_run(tmp_path / "one", [("a", 1, 1, 1)])
    write_run(tmp_path / "two", [("b", 1, 1, 1)])
    with pytest.raises(ValueError, match="different evaluable clip sets"):
        compare([f"model={tmp_path}/*"])
    with pytest.raises(ValueError, match="missing selected clips"):
        compare([f"model={tmp_path}/one"], {"b"})
    with pytest.raises(ValueError, match="no runs match"):
        compare([f"model={tmp_path}/absent"])
    write_run(tmp_path / "duplicate", [("a", 1, 1, 1), ("a", 1, 1, 1)])
    with pytest.raises(ValueError, match="duplicate clip"):
        run_scores(tmp_path / "duplicate")


def test_prepare_count_only_on_bundled_examples(tmp_path, monkeypatch, capsys):
    def no_provider(*args, **kwargs):
        pytest.fail("count-only must not create a judge")

    monkeypatch.setattr(references, "GeminiJudge", no_provider)
    examples = Path(__file__).resolve().parents[1] / "data/examples/annotations"
    main(
        [
            "prepare-references",
            "--references",
            str(examples),
            "--output",
            str(tmp_path / "store.json"),
            "--count-only",
        ]
    )
    assert "Reference texts:" in capsys.readouterr().out
    assert not (tmp_path / "store.json").exists()


async def test_prepare_extends_store_and_resumes_without_calls(tmp_path, monkeypatch):
    old = {"text": "existing", "split": "full", "units": ["kept"]}
    store = tmp_path / "store.json"
    store.write_text(json.dumps({text_key("existing"): old}))
    monkeypatch.setattr(
        references, "reference_texts", lambda *args: {"existing", "new"}
    )
    closed = []

    class Judge:
        def __init__(self, *args, **kwargs):
            pass

        async def close(self):
            closed.append(True)

    async def extract(self, judge, texts, log):
        assert texts == ["new"]
        return {"new": ["new fact"]}

    monkeypatch.setattr(references, "GeminiJudge", Judge)
    monkeypatch.setattr(references.U.Units, "_extract", extract)
    args = SimpleNamespace(
        references=tmp_path,
        clips=[],
        units="full",
        output=store,
        count_only=False,
        model="test",
        thinking_level="HIGH",
        vertex_project=None,
        concurrency=2,
    )
    await references.prepare(args)
    saved = json.loads(store.read_text())
    assert saved[text_key("existing")] == old
    assert saved[text_key("new")]["units"] == ["new fact"]
    assert closed == [True]
    monkeypatch.setattr(
        references, "GeminiJudge", lambda *a, **k: pytest.fail("already complete")
    )
    await references.prepare(args)
    assert json.loads(store.read_text()) == saved


async def test_prepare_reports_incomplete_extraction(tmp_path, monkeypatch):
    monkeypatch.setattr(references, "reference_texts", lambda *args: {"one", "two"})

    class Judge:
        def __init__(self, *args, **kwargs):
            pass

        async def close(self):
            pass

    async def extract(self, judge, texts, log):
        return {"one": ["fact"]}

    monkeypatch.setattr(references, "GeminiJudge", Judge)
    monkeypatch.setattr(references.U.Units, "_extract", extract)
    args = SimpleNamespace(
        references=tmp_path,
        clips=[],
        units="full",
        output=tmp_path / "store.json",
        count_only=False,
        model="test",
        thinking_level="HIGH",
        vertex_project=None,
        concurrency=1,
    )
    with pytest.raises(ValueError, match="incomplete"):
        await references.prepare(args)
    assert text_key("one") in json.loads(args.output.read_text())
    assert text_key("two") not in json.loads(args.output.read_text())


def test_evaluate_merges_caches_and_preserves_shared_sources(tmp_path, monkeypatch):
    from egoreality.evaluator import __main__ as evaluator

    first, second, shared = (
        tmp_path / f"{n}.json" for n in ("first", "second", "shared")
    )
    first.write_text(json.dumps({"a": 1, "b": 1}))
    second.write_text(json.dumps({"a": 2, "c": 2}))
    shared.write_text(json.dumps({"fact": {"units": ["shared"]}}))
    original = {p: p.read_bytes() for p in (first, second, shared)}
    out = tmp_path / "out"
    out.mkdir()
    (out / "judge_cache.json").write_text(json.dumps({"a": 3}))
    examples = Path(__file__).resolve().parents[1] / "data/examples/annotations"

    async def stop(clips, judge, units, **kwargs):
        assert len(clips) == 8
        assert judge.cache == {"a": 3, "b": 1, "c": 2}
        assert units == {"fact": {"units": ["shared"]}}
        units["added"] = {"units": ["local"]}
        raise RuntimeError("stop after checking inputs")

    monkeypatch.setattr(evaluator, "score_clips", stop)
    args = [
        "evaluate",
        "--references",
        str(examples),
        "--predictions",
        str(examples),
        "--output-dir",
        str(out),
        "--cache-seed",
        str(first),
        "--cache-seed",
        str(second),
        "--reference-units",
        str(shared),
        "--replay-only",
    ]
    with pytest.raises(RuntimeError, match="stop after checking inputs"):
        main(args)
    assert all(p.read_bytes() == data for p, data in original.items())
    assert json.loads((out / "reference_units.json").read_text())["added"] == {
        "units": ["local"]
    }
    (out / "reference_units.json").write_text(
        json.dumps({"fact": {"units": ["conflicting"]}})
    )
    with pytest.raises(ValueError, match="conflict"):
        main(args)


async def test_invalid_store_is_not_silently_discarded(tmp_path):
    from egoreality.evaluator.__main__ import _load_store

    path = tmp_path / "store.json"
    with pytest.raises(FileNotFoundError):
        await _load_store(path, required=True)
    path.write_text("[]")
    with pytest.raises(ValueError, match="JSON object"):
        await _load_store(path)

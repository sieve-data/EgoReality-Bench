"""Run the EgoReality evaluator locally.

    egoreality evaluate --references refs/ --predictions preds/ --output-dir out/

Both folders hold one ``<clip_id>.json`` per clip. A file is a bare annotation,
a reference wrapper, a one-clip ground-truth export or a pipeline
``result.json``. Clips are paired by file name.
"""

import argparse
import asyncio
import json
from pathlib import Path

import aiofiles
import structlog

from egoreality.evaluator.inputs import (
    InvalidInput,
    Side,
    prediction_side,
    reference_side,
    strict_json,
)
from egoreality.evaluator.judge import (
    DEFAULT_MODEL,
    DEFAULT_THINKING_LEVEL,
    GeminiJudge,
)
from egoreality.evaluator.stats import Json
from egoreality.evaluator.run import (
    DEFAULT_SETTLE_PASSES,
    ClipPair,
    ClipResult,
    pooled,
    score_clips,
    table,
)
from egoreality.evaluator.units import (
    SUPPORT_MODES,
    UNITS_MODES,
)

logger = structlog.get_logger(__name__)


async def _read_json(path: Path) -> object:
    async with aiofiles.open(path) as f:
        return strict_json(await f.read())


async def _write(path: Path, text: str) -> None:
    async with aiofiles.open(path, "w") as f:
        await f.write(text)


def _side(document: object, source: str, *, reference: bool) -> Side:
    if not reference:
        try:
            return prediction_side(document, source)
        except InvalidInput:
            pass
    return reference_side(document, source)


async def _load_store(path: Path | None, *, required: bool = False) -> dict[str, Json]:
    if path is None or (not required and not path.exists()):
        return {}
    document = await _read_json(path)
    if not isinstance(document, dict):
        raise ValueError(f"expected a JSON object in {path}")
    return dict(document)  # pyright: ignore[reportUnknownArgumentType]


async def main(args: argparse.Namespace) -> None:
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    cache_path = (
        Path(args.judge_cache) if args.judge_cache else out / "judge_cache.json"
    )
    units_path = (
        Path(args.units_store) if args.units_store else out / "reference_units.json"
    )
    cache: dict[str, Json] = {}
    for seed in args.cache_seed:
        if Path(seed).resolve() == cache_path.resolve():
            raise ValueError(
                "cache seeds must be separate from the writable judge cache"
            )
        cache.update(await _load_store(Path(seed), required=True))
    cache.update(await _load_store(cache_path))
    units_store = await _load_store(units_path)
    if args.reference_units:
        reference_units = Path(args.reference_units)
        if reference_units.resolve() == units_path.resolve():
            raise ValueError(
                "--reference-units must be separate from the writable --units-store"
            )
        shared = await _load_store(reference_units, required=True)
        conflicts = [
            key
            for key in shared
            if key in units_store and shared[key] != units_store[key]
        ]
        if conflicts:
            raise ValueError(
                "run-local reference units conflict with --reference-units; use a fresh output directory"
            )
        units_store.update(shared)
    seeded_units = len(units_store)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    units_path.parent.mkdir(parents=True, exist_ok=True)
    wanted = [c for c in (args.clips or "").split(",") if c]
    if args.prediction_layout == "run":
        from egoreality.evaluator.lifecycle import load_cohort

        loaded = load_cohort(args.references, args.predictions, wanted or None)
        problems = [
            c.clip_id
            for c in loaded
            if c.problems or c.reference is None or c.prediction is None
        ]
        if not loaded or problems:
            raise ValueError(f"empty cohort or missing/invalid annotations: {problems}")
        clips = [ClipPair(c.clip_id, c.reference, c.prediction) for c in loaded]
    else:
        references = {p.stem: p for p in sorted(Path(args.references).glob("*.json"))}
        predictions = {p.stem: p for p in sorted(Path(args.predictions).glob("*.json"))}
        clip_ids = wanted or sorted(references)
        if not clip_ids:
            raise ValueError("no reference annotations found")
        missing = set(clip_ids) - (set(references) & set(predictions))
        if missing:
            raise ValueError(
                f"missing annotations for selected clips: {sorted(missing)}"
            )
        clips = [
            ClipPair(
                c,
                _side(
                    await _read_json(references[c]), str(references[c]), reference=True
                ),
                _side(
                    await _read_json(predictions[c]),
                    str(predictions[c]),
                    reference=False,
                ),
            )
            for c in clip_ids
        ]
    if args.replay_only:
        from egoreality.evaluator.replay import ReplayJudge

        judge = ReplayJudge(args.model, cache=cache, thinking_level=args.thinking_level)
    else:
        judge = GeminiJudge(
            args.model,
            cache=cache,
            thinking_level=args.thinking_level,
            project=args.vertex_project,
        )

    async def saved(result: ClipResult) -> None:
        logger.info(
            "clip_scored", clip_id=result.clip_id, evaluable=result.board is not None
        )
        # Keep every answer so far, so an interrupted run resumes cheaply.
        await _write(cache_path, json.dumps(judge.cache))
        await _write(units_path, json.dumps(units_store))

    try:
        cohort = await score_clips(
            clips,
            judge,
            units_store,
            settle_passes=args.settle_passes,
            support=args.support_rubric,
            split=args.units,
            concurrency=args.concurrency,
            on_clip=saved,
        )
    finally:
        await _write(cache_path, json.dumps(judge.cache))
        await _write(units_path, json.dumps(units_store))
        if isinstance(judge, GeminiJudge):
            await judge.close()
    results, stages = cohort.results, cohort.stages
    board = pooled(results)
    summary: dict[str, Json] = {
        "evaluator": "EgoReality",
        "support_rubric": args.support_rubric,
        "units": args.units,
        "cache_seeds": args.cache_seed,
        "reference_units": args.reference_units,
        "reference_units_seeded": seeded_units,
        "reference_units_added": len(units_store) - seeded_units,
        "judge": judge.reported_identity(),
        "references": str(args.references),
        "predictions": str(args.predictions),
        "clips": [r.clip_id for r in results],
        "non_evaluable": [r.clip_id for r in results if r.board is None],
        "fields": board.to_json(),
        "judge_usage": judge.usage.to_json(),
        "judge_stages": stages.to_json(),
        "judge_settlement": judge.settlement(),
    }
    await _write(out / "summary.json", json.dumps(summary, indent=1))
    await _write(
        out / "clips.jsonl", "".join(json.dumps(r.to_json()) + "\n" for r in results)
    )
    await _write(
        out / "judge_log.jsonl", "".join(json.dumps(e) + "\n" for e in judge.log)
    )
    text = table(board)
    await _write(out / "summary.txt", text + "\n")
    print(text)  # noqa: T201 - the CLI's result for the person running it


def cli(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="EgoReality evaluator")
    parser.add_argument("--references", required=True)
    parser.add_argument("--predictions", required=True)
    parser.add_argument("--prediction-layout", choices=("flat", "run"), default="flat")
    parser.add_argument(
        "--replay-only",
        action="store_true",
        help="Use cached judge decisions only; fail on any cache miss",
    )
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--judge-cache")
    parser.add_argument(
        "--cache-seed",
        action="append",
        default=[],
        help="read-only judge cache to seed a run; repeat to merge caches, local cache wins",
    )
    parser.add_argument(
        "--reference-units",
        help="read-only shared reference facts from prepare-references",
    )
    parser.add_argument("--units-store", help="writable run-local reference-unit store")
    parser.add_argument("--clips", help="comma-separated clip ids")
    parser.add_argument(
        "--settle-passes",
        type=int,
        default=DEFAULT_SETTLE_PASSES,
        help="cleanup passes for unresolved judgments, at most",
    )
    parser.add_argument(
        "--support-rubric",
        choices=SUPPORT_MODES,
        default="standard",
        help="rubric free-text units are checked with",
    )
    parser.add_argument(
        "--units",
        choices=UNITS_MODES,
        default="full",
        help="how free texts are split into units: every fact, or key facts only",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=1,
        help="clips scored at the same time",
    )
    parser.add_argument(
        "--vertex-project", help="Vertex project (or GOOGLE_CLOUD_PROJECT)"
    )
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=DEFAULT_THINKING_LEVEL)
    args = parser.parse_args(argv)
    if args.concurrency < 1 or args.settle_passes < 0:
        parser.error("concurrency must be positive and settle-passes nonnegative")
    asyncio.run(main(args))


if __name__ == "__main__":
    cli()

"""Prepare reusable reference facts for model comparisons."""

import argparse
import asyncio
import json
from pathlib import Path

from egoreality.evaluator.batching import StageLog
from egoreality.evaluator.inputs import strict_json, validate_side
from egoreality.evaluator.judge import (
    DEFAULT_MODEL,
    DEFAULT_THINKING_LEVEL,
    GeminiJudge,
)
from egoreality.evaluator import units as U
from egoreality.evaluator.__main__ import _side, _load_store
from egoreality.evaluator.context import Clip, EntityPair, Group, Grouping
from egoreality.evaluator.run import clip_interval
from egoreality.evaluator.scoring import Scorer


def identity(prefix: str, ids: list[str]) -> Grouping:
    g = Grouping()
    for n, i in enumerate(ids, 1):
        g.add(Group(f"{prefix}{n}", (i,), (i,)))
        g.link(i, i)
    return g


def self_clip(c: str, span, a) -> Clip:
    clip = Clip(c, span, a, a, None)  # type: ignore[arg-type]
    refs = [f"entity_tracks:{t.key}" for t in a.entity_tracks]
    clip.entities = {r: EntityPair(r, r, 1, "same", "", "") for r in refs}
    clip.actions = identity("A", [x.id or x.key for x in a.actions])
    nodes = identity("N", [n.id or n.key for n in a.task_nodes])
    clip.task_nodes = nodes
    by_id = {n.id or n.key: n for n in a.task_nodes}
    clip.criteria = {
        g.gid: [
            ((g.references[0], c.key), (g.references[0], c.key))
            for c in by_id[g.references[0]].criteria
        ]
        for g in nodes.groups
    }
    return clip


def reference_texts(references: Path, clips: list[str], split: str) -> set[str]:
    paths = {
        p.stem: p for p in references.glob("*.json") if not p.name.startswith("._")
    }
    selected = clips or sorted(paths)
    if not selected:
        raise ValueError("no reference annotations found")
    missing = set(selected) - paths.keys()
    if missing:
        raise ValueError(f"missing reference annotations: {sorted(missing)}")
    texts: set[str] = set()
    for clip_id in selected:
        ref = _side(strict_json(paths[clip_id].read_text()), clip_id, reference=True)
        interval = clip_interval(ref, ref)
        gate = validate_side(ref, ref.clip or interval)
        if not gate.valid or gate.annotation is None:
            raise ValueError(f"invalid reference {clip_id}: {gate.issues}")
        units = U.Units({}, "lenient", split)
        Scorer(
            self_clip(clip_id, (interval.start_s, interval.end_s), gate.annotation),
            units,
        ).run()
        texts.update(
            t
            for job in units.jobs
            if job.direction != "precision"
            for t in job.references
        )
    return texts


async def prepare(args: argparse.Namespace) -> None:
    texts = reference_texts(args.references, args.clips, args.units)
    store = await _load_store(args.output)
    missing = sorted(t for t in texts if U.text_key(t, args.units) not in store)
    print(
        f"Reference texts: {len(texts)}; stored: {len(texts) - len(missing)}; missing: {len(missing)}"
    )
    if args.count_only:
        return
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if not missing:
        args.output.write_text(json.dumps(store))
        return
    judge = GeminiJudge(
        args.model,
        cache={},
        thinking_level=args.thinking_level,
        project=args.vertex_project,
    )
    units = U.Units(store, "lenient", args.units)
    semaphore = asyncio.Semaphore(args.concurrency)

    async def extract(chunk: list[str]) -> None:
        async with semaphore:
            extracted = await units._extract(judge, chunk, StageLog())
            for text, facts in extracted.items():
                store[U.text_key(text, args.units)] = {
                    "text": text,
                    "split": args.units,
                    "units": facts,
                }
            # Checkpoint completed batches so a restart does not repeat their calls.
            args.output.write_text(json.dumps(store))

    try:
        results = await asyncio.gather(
            *(extract(missing[i : i + 25]) for i in range(0, len(missing), 25)),
            return_exceptions=True,
        )
    finally:
        args.output.write_text(json.dumps(store))
        await judge.close()
    for result in results:
        if isinstance(result, BaseException):
            raise result
    left = [t for t in texts if U.text_key(t, args.units) not in store]
    if left:
        raise ValueError(
            f"reference preparation incomplete: {len(left)} texts remain; rerun to resume"
        )
    print(f"Prepared {len(texts)} reference texts in {args.output}")


def cli(argv: list[str] | None = None) -> None:
    from egoreality.cli import positive

    parser = argparse.ArgumentParser(
        prog="egoreality prepare-references", description=__doc__
    )
    parser.add_argument(
        "--references",
        type=Path,
        required=True,
        help="directory of one JSON annotation per clip",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="reference-unit store to create or extend",
    )
    parser.add_argument(
        "--clips", help="comma-separated clip IDs; defaults to every reference"
    )
    parser.add_argument(
        "--count-only",
        action="store_true",
        help="report missing texts without judge calls or writes",
    )
    parser.add_argument("--units", choices=U.UNITS_MODES, default="full")
    parser.add_argument(
        "--concurrency",
        type=positive,
        default=10,
        help="reference extraction batches in flight",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=DEFAULT_THINKING_LEVEL)
    parser.add_argument(
        "--vertex-project", help="Vertex project (or GOOGLE_CLOUD_PROJECT)"
    )
    args = parser.parse_args(argv)
    args.clips = [c.strip() for c in (args.clips or "").split(",") if c.strip()]
    try:
        asyncio.run(prepare(args))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

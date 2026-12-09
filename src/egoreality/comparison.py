"""Aggregate saved evaluator results across clips and repeated model runs."""

import argparse
import glob
import json
import statistics
from collections import defaultdict
from pathlib import Path

from egoreality.evaluator.inputs import strict_json

GROUPS = {
    "what": [
        "environment",
        "domain",
        "activity_tags",
        "entity_tracks",
        "entity_kind",
        "entity_description",
        "entity_condition",
        "spatial_relations",
        "lineage",
        "actions",
    ],
    "how": ["object_motion", "hand_contact", "hand_role"],
    "why": ["task_nodes", "outcome", "action_rationale"],
}


def f1(recall: float, precision: float) -> float:
    return 2 * recall * precision / (recall + precision) if recall + precision else 0.0


def run_scores(run: Path, keep: set[str] | None = None) -> dict:
    counts = defaultdict(lambda: [0.0, 0.0])
    seen: set[str] = set()
    evaluated: set[str] = set()
    with (run / "clips.jsonl").open() as stream:
        for line in stream:
            if not line.strip():
                continue
            clip = strict_json(line)
            clip_id = clip["clip_id"]
            if keep is not None and clip_id not in keep:
                continue
            if clip_id in seen:
                raise ValueError(f"{run}: duplicate clip {clip_id}")
            seen.add(clip_id)
            if not clip.get("fields"):
                continue
            evaluated.add(clip_id)
            for field, scores in clip["fields"].items():
                coverage = scores.get("coverage")
                if coverage and coverage.get("total"):
                    counts[field, "coverage"][0] += coverage["hit"]
                    counts[field, "coverage"][1] += coverage["total"]
                for label, values in (scores.get("labels") or {}).items():
                    for direction in ("recall", "precision"):
                        metric = values.get(direction)
                        if metric and metric.get("total"):
                            counts[field, label, direction][0] += metric["hit"]
                            counts[field, label, direction][1] += metric["total"]
    if keep is not None and keep - seen:
        raise ValueError(f"{run}: missing selected clips: {sorted(keep - seen)}")
    if not evaluated:
        raise ValueError(f"{run}: no evaluable clips selected")
    values = {key: hit / total for key, (hit, total) in counts.items() if total}
    result = {"clips": sorted(evaluated), "path": str(run)}
    for group, fields in list(GROUPS.items()) + [("all", sum(GROUPS.values(), []))]:
        recall = [
            v
            for k, v in values.items()
            if len(k) == 3 and k[0] in fields and k[2] == "recall"
        ]
        precision = [
            v
            for k, v in values.items()
            if len(k) == 3 and k[0] in fields and k[2] == "precision"
        ]
        result[group] = (
            {
                "recall": statistics.mean(recall),
                "precision": statistics.mean(precision),
                "f1": f1(statistics.mean(recall), statistics.mean(precision)),
            }
            if recall and precision
            else None
        )
    if result["all"] is None:
        raise ValueError(f"{run}: no label recall/precision scores")
    coverage = [v for k, v in values.items() if len(k) == 2]
    result["coverage"] = statistics.mean(coverage) if coverage else None
    return result


def compare(specifications: list[str], keep: set[str] | None = None) -> list[dict]:
    grouped: dict[str, set[Path]] = {}
    for specification in specifications:
        label, separator, pattern = specification.partition("=")
        if not separator or not label.strip() or not pattern:
            raise ValueError("each --run must be LABEL=GLOB")
        paths = sorted(Path(p).resolve() for p in glob.glob(pattern))
        if not paths:
            raise ValueError(f"no runs match {pattern!r}")
        grouped.setdefault(label, set()).update(paths)
    cohort = None
    table = []
    for label, paths in grouped.items():
        runs = [run_scores(path, keep) for path in sorted(paths)]
        for run in runs:
            if cohort is None:
                cohort = run["clips"]
            elif run["clips"] != cohort:
                raise ValueError(
                    "runs have different evaluable clip sets; select a common set with --clips"
                )
        row = {
            "label": label,
            "recall": statistics.mean(r["all"]["recall"] for r in runs),
            "precision": statistics.mean(r["all"]["precision"] for r in runs),
            "f1": statistics.mean(r["all"]["f1"] for r in runs),
            "f1_stddev": statistics.pstdev(r["all"]["f1"] for r in runs),
            "coverage": (
                statistics.mean(r["coverage"] for r in runs)
                if all(r["coverage"] is not None for r in runs)
                else None
            ),
            "groups": {
                group: (
                    statistics.mean(r[group]["f1"] for r in runs)
                    if all(r[group] is not None for r in runs)
                    else None
                )
                for group in GROUPS
            },
            "runs": len(runs),
            "clips": cohort,
            "run_paths": [r["path"] for r in runs],
        }
        table.append(row)
    return sorted(table, key=lambda row: (-row["f1"], row["label"]))


def render(rows: list[dict]) -> str:
    def percent(value: float | None) -> str:
        return f"{100 * value:.1f}" if value is not None else "—"

    lines = [
        f"{'model':30s} {'L-rec':>6} {'L-prec':>6} {'F1':>6} {'±F1':>6} {'cover':>6} | {'what F1':>7} {'how F1':>6} {'why F1':>6}"
    ]
    for row in rows:
        metrics = " ".join(
            f"{percent(row[k]):>6}"
            for k in ("recall", "precision", "f1", "f1_stddev", "coverage")
        )
        groups = " ".join(f"{percent(row['groups'][k]):>7}" for k in GROUPS)
        lines.append(
            f"{row['label']:30s} {metrics} | {groups}  (runs {row['runs']}, clips {len(row['clips'])})"
        )
    return "\n".join(lines)


def cli(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="egoreality compare", description=__doc__)
    parser.add_argument(
        "--run",
        action="append",
        required=True,
        metavar="LABEL=GLOB",
        help="repeat for each model; quote globs matching run directories",
    )
    parser.add_argument(
        "--clips",
        help="comma-separated clip IDs; all runs must cover the same evaluable clips",
    )
    parser.add_argument(
        "--output-json", type=Path, help="also save comparison metrics as JSON"
    )
    args = parser.parse_args(argv)
    keep = (
        {c.strip() for c in args.clips.split(",") if c.strip()} if args.clips else None
    )
    try:
        rows = compare(args.run, keep)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(render(rows))
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(rows, indent=2) + "\n")

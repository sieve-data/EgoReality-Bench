"""Aggregate saved evaluator results across clips and repeated model runs.

Two label scores are reported. End-to-end label F1 is the headline score in the
EgoReality-Bench report: per field, matched-content F1 (from the mean of its
subfields' pooled recall and precision) times record-matching F1 (from pooled
coverage and prediction match rate); fields are averaged within each category
and the overall score is the mean of the what/how/why categories. Matched-content
label F1 averages every subfield's recall and precision across all fields and
ignores unmatched records."""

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
FIELDS = [field for names in GROUPS.values() for field in names]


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
                for name in ("coverage", "prediction_match_rate"):
                    metric = scores.get(name)
                    if metric and metric.get("total"):
                        counts[field, name][0] += metric["hit"]
                        counts[field, name][1] += metric["total"]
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
    for group, fields in list(GROUPS.items()) + [("all", FIELDS)]:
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
    coverage = [v for k, v in values.items() if len(k) == 2 and k[1] == "coverage"]
    result["coverage"] = statistics.mean(coverage) if coverage else None
    result["end_to_end"] = end_to_end(counts)
    return result


def field_end_to_end(counts: dict, field: str) -> float | None:
    """Matched-content F1 times record-matching F1 for one field, from pooled
    counts; None when the selected clips give the field nothing to score.

    Fields without record matching (environment, domain, activity_tags) score
    content only. When only one side has records, the missing side scores zero.
    When no label was scored (records matched, but every eligible label was
    unknown), matched content is undefined: the field scores zero if its
    record-matching F1 is zero, since the product is zero either way, and is
    otherwise left out rather than credited with perfect content."""

    def ratios(direction: str) -> list[float]:
        return [
            hit / total
            for key, (hit, total) in counts.items()
            if len(key) == 3 and key[0] == field and key[2] == direction and total
        ]

    def ratio(name: str) -> float | None:
        hit, total = counts.get((field, name), (0.0, 0.0))
        return hit / total if total else None

    recall, precision = ratios("recall"), ratios("precision")
    coverage, match = ratio("coverage"), ratio("prediction_match_rate")
    content = (
        f1(
            statistics.mean(recall) if recall else 0.0,
            statistics.mean(precision) if precision else 0.0,
        )
        if recall or precision
        else None
    )
    if coverage is None and match is None:
        return content
    matching = f1(coverage or 0.0, match or 0.0)
    if content is None:
        return 0.0 if matching == 0 else None
    return content * matching


def end_to_end(counts: dict) -> dict:
    fields = {
        field: score
        for field in FIELDS
        if (score := field_end_to_end(counts, field)) is not None
    }
    groups = {
        group: statistics.mean(fields[f] for f in names if f in fields)
        if any(f in fields for f in names)
        else None
        for group, names in GROUPS.items()
    }
    present = [v for v in groups.values() if v is not None]
    if not present:
        raise ValueError("no end-to-end label scores")
    return {
        "f1": statistics.mean(present),
        "groups": groups,
        "fields": fields,
    }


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
        e2e = [r["end_to_end"] for r in runs]
        row = {
            "label": label,
            "end_to_end": {
                "f1": statistics.mean(r["f1"] for r in e2e),
                "f1_stddev": statistics.pstdev(r["f1"] for r in e2e),
                "groups": {
                    group: (
                        statistics.mean(r["groups"][group] for r in e2e)
                        if all(r["groups"][group] is not None for r in e2e)
                        else None
                    )
                    for group in GROUPS
                },
                "fields": {
                    field: statistics.mean(r["fields"][field] for r in e2e)
                    for field in FIELDS
                    if all(field in r["fields"] for r in e2e)
                },
            },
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
    return sorted(table, key=lambda row: (-row["end_to_end"]["f1"], row["label"]))


def render(rows: list[dict]) -> str:
    def percent(value: float | None) -> str:
        return f"{100 * value:.1f}" if value is not None else "—"

    lines = [
        f"{'':30s} {'end-to-end label F1':^41s} | {'matched-content label scores':^34s}",
        (
            f"{'model':30s} {'F1':>6} {'±F1':>6} {'what':>6} {'how':>6} {'why':>6}       | "
            f"{'L-rec':>6} {'L-prec':>6} {'F1':>6} {'±F1':>6} {'cover':>6}"
        ),
    ]
    for row in rows:
        e2e = row["end_to_end"]
        headline = " ".join(
            [f"{percent(e2e[k]):>6}" for k in ("f1", "f1_stddev")]
            + [f"{percent(e2e['groups'][k]):>6}" for k in GROUPS]
        )
        content = " ".join(
            f"{percent(row[k]):>6}"
            for k in ("recall", "precision", "f1", "f1_stddev", "coverage")
        )
        lines.append(
            f"{row['label']:30s} {headline}       | {content}"
            f"  (runs {row['runs']}, clips {len(row['clips'])})"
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

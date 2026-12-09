"""Standalone benchmark commands."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path


def positive(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "evaluate":
        from egoreality.evaluator.__main__ import cli

        cli(argv[1:])
        return
    if argv and argv[0] == "prepare-references":
        from egoreality.evaluator.references import cli

        cli(argv[1:])
        return
    if argv and argv[0] == "compare":
        from egoreality.comparison import cli

        cli(argv[1:])
        return
    parser = argparse.ArgumentParser(prog="egoreality")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("evaluate", help="Score annotations with evaluator")
    sub.add_parser(
        "prepare-references",
        help="Prepare shared ground-truth facts for model comparisons",
    )
    sub.add_parser("compare", help="Compare saved evaluation runs")
    generation = sub.add_parser(
        "generate", help="Generate frontier model or oracle predictions"
    )
    generation.add_argument("--config", action="append", required=True)
    generation.add_argument("--reference-run", required=True)
    generation.add_argument("--destination", required=True)
    generation.add_argument("--experiment-suffix", required=True)
    generation.add_argument("--run-ids", default="run-001")
    generation.add_argument("--clips")
    generation.add_argument("--cohort-manifest")
    generation.add_argument("--concurrency", type=positive, default=10)
    generation.add_argument("--oracle-condition", action="append", default=[])
    generation.add_argument("--oracle-references")
    generation.add_argument(
        "--vertex-project", default=os.environ.get("GOOGLE_CLOUD_PROJECT")
    )
    schema = sub.add_parser("schema", help="Export taxonomy JSON Schema")
    schema.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.command == "schema":
        from egoreality.taxonomy.models import Annotation

        text = json.dumps(Annotation.model_json_schema(), indent=2) + "\n"
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text)
        else:
            print(text, end="")
        return
    from egoreality.generation.config import load_config, with_oracle
    from egoreality.generation.oracle import CONDITIONS
    from egoreality.generation.run import RunPlan, run_cli

    configs = tuple(load_config(Path(c)) for c in args.config)
    conditions = (
        list(CONDITIONS) if "all" in args.oracle_condition else args.oracle_condition
    )
    if conditions:
        if not args.oracle_references:
            parser.error("--oracle-condition requires --oracle-references")
        configs = tuple(
            with_oracle(c, condition) for c in configs for condition in conditions
        )
    refs = (
        tuple(
            line.strip()
            for line in Path(args.oracle_references).read_text().splitlines()
            if line.strip()
        )
        if args.oracle_references
        else ()
    )
    runs = tuple(part.strip() for part in args.run_ids.split(",") if part.strip())
    if not runs or len(set(runs)) != len(runs):
        parser.error("--run-ids must contain distinct nonempty run names")
    plan = RunPlan(
        configs=configs,
        reference_run=args.reference_run,
        destination=args.destination,
        experiment_suffix=args.experiment_suffix,
        run_ids=runs,
        clips=tuple(c.strip() for c in (args.clips or "").split(",") if c.strip()),
        concurrency=args.concurrency,
        cohort_manifest=args.cohort_manifest,
        oracle_references=refs,
    )
    raise SystemExit(asyncio.run(run_cli(plan, vertex_project=args.vertex_project)))


if __name__ == "__main__":
    main()

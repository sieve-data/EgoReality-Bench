# Compare frontier models

Use the same reference annotations, reference facts, evaluator settings and
clip set for every model. Generation uses `egoreality generate`; the commands
below prepare references, evaluate predictions, and compare saved results.

## Prepare shared reference facts

Extract ground-truth facts once so each model run starts with the same reference
interpretations. The input directory contains one `<clip_id>.json` per clip.

```sh
uv run egoreality prepare-references \
  --references data/examples/annotations \
  --output outputs/shared-reference-units.json
```

All reference clips are included by default. `--clips id1,id2` selects a subset.
`--count-only` reports the number of missing reference texts without judge calls
or file writes. An existing output store is read and extended; completed batches
are saved so an interrupted run can resume. Incomplete extraction reports an
error and retains completed work for the next attempt.

`--units full` is the default; use the same unit mode when evaluating predictions.
`--concurrency` limits extraction batches in flight and defaults to 10.
`--model`, `--thinking-level`, and `--vertex-project` configure the judge.
Use a separate store when intentionally changing the reference interpretation
or extraction settings. Preparation and evaluation use Google application-default
credentials and can make paid judge calls.

## Evaluate each model run

Every reference filename must have a corresponding prediction filename. Use a
separate output directory for each model and repeated run.

```sh
uv run egoreality evaluate \
  --references data/examples/annotations \
  --predictions /path/to/model-a-predictions \
  --reference-units outputs/shared-reference-units.json \
  --output-dir outputs/model-a-run-001 \
  --support-rubric lenient --units full --settle-passes 3 \
  --concurrency 10
```

`--reference-units` is a read-only seed. Each run saves its own reference facts,
including any additional facts it needs, in `reference_units.json`. Conflicting
facts between an existing run-local store and the shared seed cause an error;
use a fresh output directory rather than mixing reference interpretations.

Optional `--cache-seed /path/to/judge_cache.json` can be repeated to reuse judge
answers from other runs. Later seeds take precedence, then the run-local cache
takes precedence over all seeds. Seed files must exist and are not modified.
`--judge-cache` and `--units-store` select the writable run-local files when
resuming; keep those paths separate from shared seeds. The summary records seed
paths and counts of seeded and newly added reference-unit entries.

Outputs include `summary.json`, `summary.txt`, `clips.jsonl`, `judge_log.jsonl`,
`judge_cache.json`, and `reference_units.json`. Evaluation with `--replay-only`
requires a complete judge cache and makes no provider calls. For generated-run
layouts and clip selection, see the [main guide](../README.md#evaluate-annotations).

## Compare saved results

Comparison reads local `clips.jsonl` files without judge calls. Repeat `--run`
for each model, pairing its label with a glob matching its evaluation output
directories. Quote globs so the CLI expands them. Repeating a label combines its
run paths, counting each path once.

```sh
uv run egoreality compare \
  --run 'model-a=outputs/model-a-run-*' \
  --run 'model-b=outputs/model-b-run-*' \
  --output-json outputs/comparison.json
```

`--clips id1,id2` selects a subset. All runs must cover the same evaluable clip
set; mismatched sets, missing selected clips, duplicate clip records, unmatched
globs, and empty results cause an error. The output reports run and clip counts.

Within each run, the command pools hit and total counts across clips before
averaging subfield recall and precision. It computes F1 for each run and then
averages those F1 scores across repeated runs. The table reports label recall,
precision, F1, F1 population standard deviation, coverage, and what/how/why F1.
Coverage is the mean over fields. Missing group metrics appear as a dash (null
in JSON); zero recall and precision produce zero F1. `--output-json` optionally
saves the metrics and compared clip IDs alongside the printed table.

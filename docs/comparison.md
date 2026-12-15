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
computing any score, then averages each score across repeated runs and reports
its population standard deviation. Rows are ranked by end-to-end label F1.

**End-to-end label F1** is the label score in the EgoReality-Bench report. For
each field:

1. Average its subfields' recall and precision, giving each subfield equal
   weight, and take their F1: matched-content F1.
2. Take the F1 of the field's coverage (reference records matched) and
   prediction match rate (predicted records matched): record-matching F1.
3. Multiply the two.

Fields without record matching (`environment`, `domain`, `activity_tags`)
score content only. When only one side has records, the missing rate counts as
zero. A field can have matched records but no scored labels, for example when
every eligible reference label is unknown; its matched-content F1 is then
undefined, so it scores zero if its record-matching F1 is zero and is otherwise
left out. A field with nothing to score in the selected clips is also left out.
These cases arise only in small clip selections. Each category (what, how, why)
is the mean of its fields, and the overall score is the mean of the three
categories.

**Matched-content label scores** average recall and precision over every
subfield of every field, then take F1. They score only records inside matched
scopes, so unmatched records do not lower them; coverage, the mean over fields
of the share of reference records matched, is reported beside them.

Missing group metrics appear as a dash (null in JSON); zero recall and
precision produce zero F1. `--output-json` optionally saves the metrics and the
compared clip IDs alongside the printed table. In each row, `end_to_end` holds
the end-to-end label F1 (`f1`, `f1_stddev`), its per-category scores (`groups`)
and per-field scores (`fields`); the top-level `recall`, `precision`, `f1`,
`f1_stddev`, `coverage` and `groups` are the matched-content label scores.

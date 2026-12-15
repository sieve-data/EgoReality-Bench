# EgoReality-Bench

Standalone evaluation and frontier model comparison for egocentric video
annotations. Requires Python 3.13 or newer.

The package includes:

- **Evaluator**, including lenient support, full/key unit splits,
  matched-record recall, judge caching, and settlement passes.
- **The annotation taxonomy**, its prompts, validation, and normalization.
- **Direct generation**, with provider routing, frozen frames, streaming,
  same-model repair, repeated trials, and cost accounting.
- **Oracle conditions**, human comparison utilities, model configurations,
  and model comparison utilities.
- **[Eight video examples](data/examples/README.md)** with complete ground-truth
  annotations, full two-minute videos, and a manifest linking each pair.

## Install

```sh
uv sync --locked
uv run egoreality --help
uv run egoreality schema --output outputs/taxonomy.schema.json
```

`uv.lock` fixes the standalone environment. Core SDK, schema, and media library
versions are pinned for reproducibility. Prices in model configs are
recorded with their check dates; verify current rates before budgeting a run.

## Credentials

Set only the keys required by your selected generation routes:

```sh
export OPENAI_API_KEY=...
export OPENROUTER_API_KEY=...
export ALICLOUD_API_KEY=...
export GOOGLE_CLOUD_PROJECT=your-project
```

Gemini judging and Vertex generation use Google application-default credentials.
GCS input/output uses the same credentials. Configure them with
`gcloud auth application-default login`, or point
`GOOGLE_APPLICATION_CREDENTIALS` at your credential file. Vertex uses one
explicit project, with `GOOGLE_CLOUD_LOCATION=global` by default. Credentials
are never included in configs.

## Evaluate annotations

For directories of one JSON annotation per clip, filenames pair the two sides:

```sh
uv run egoreality evaluate \
  --references /path/to/references \
  --predictions /path/to/predictions \
  --output-dir outputs/evaluation \
  --support-rubric lenient --units full --settle-passes 3 \
  --concurrency 4
```

These are the recommended benchmark rubric and unit settings. The default
judge is `gemini-3.7-flash` with HIGH thinking. `--model` and `--thinking-level`
select a different judge and change cache identity. Evaluations call the judge
and incur provider charges unless `--replay-only` is supplied.

To evaluate a generated run directly, use `--prediction-layout run` and point
`--predictions` at its `experiments/<experiment>/runs/<run-id>` directory or GCS
prefix. References can also be a GCS prefix in this mode. Predictions pair by
asset and interval. Missing selected annotations fail before any judge calls.
Use `--clips` to select an explicit comma-separated subset.

Outputs include `summary.json`, `summary.txt`, `clips.jsonl`, `judge_log.jsonl`,
`judge_cache.json`, and `reference_units.json`. Keep the cache and unit store
with the result. Pass `--judge-cache` and `--units-store` to resume with existing
files; those files are updated, so copy them first to preserve an immutable run.
A complete cache can be checked with `--replay-only`, which needs no credentials
and fails on a missing judgment. A historical cache may be incomplete for the
current inputs and must not be treated as proof of identical scores.

The [evaluator guide](src/egoreality/evaluator/README.md) explains the metrics.
The [taxonomy specification](docs/taxonomy-spec.md) describes the annotation fields.

## Generate frontier predictions

```sh
uv run egoreality generate \
  --config configs/generation/gpt-6-2-astra.json \
  --reference-run /path/to/reference-experiment/runs/run-001 \
  --destination outputs/comparison \
  --experiment-suffix my-comparison \
  --run-ids run-001,run-002,run-003 \
  --concurrency 2
```

Repeat `--config` to compare models. These commands make paid model requests.
The reference experiment supplies `config.json`, `manifest.json`, and each
clip's `runs/<id>/clips/<key>/prepared.json`. Its sources can be local files or
`gs://` objects. `--cohort-manifest` selects a separate annotated cohort, probing
and preparing any additional clips. Private GCS objects require credentials with read access.

Frozen frames live under `<destination>/evidence/<preparation-id>/`. Reusing the
same evidence root gives every model identical bytes, verified by SHA-256.
New preparation retains the source frame-selection and rendering algorithms,
checks reference identity and timestamps, and isolates decoding in a process
with a deadline. Codec/platform differences can change freshly encoded JPEGs;
use the original frozen evidence for exact frame inputs. Direct comparison
uses frames; native-video generation is not a supported route here.

For Qwen4-Max over Chat Completions, select:

```text
configs/generation/alicloud_chat/qwen4-max-vendor-chat.json
```

This explicitly sets `alicloud_chat: true` to use Chat Completions.
The routing choice is included in the configuration hash.

Oracle runs add `--oracle-condition what`, `how`, `what-how`, a supported field,
or `all`, plus `--oracle-references /path/to/reference-uris.txt`. Each line names
one reviewed annotation. Oracle outputs have separate configuration identities;
report them separately from unconditioned frontier results.

See the [generation guide](src/egoreality/generation/README.md) for repairs and outputs.

## Comparison tools and validation

The [model comparison guide](docs/comparison.md) covers `prepare-references`,
`evaluate`, and `compare`: one CLI for shared reference facts, scoring, and
comparison tables across repeated runs. `compare` ranks models by end-to-end
label F1, the score in the benchmark report; see the guide for how it differs
from the matched-content label scores shown beside it.
Eight full videos and their annotations are included under `data/examples`.
The full benchmark dataset, credentials, and result caches are not bundled.

```sh
uv run pytest -q
uv run ruff check src tests --select F821,F822,F823
```

Tests exercise schema validation, evaluator matching and scoring, model repair,
oracle conditions, provider request wrappers, standalone media/storage, and
bundled video/annotation integrity.
They use local fixtures and scripted responses, without paid model calls.

## License

Copyright 2026 Sieve.

- **Code, documentation, configurations and tests outside `data/`:**
  [Apache License 2.0](LICENSE).
- **Materials under `data/`, including the eight videos, annotations and
  accompanying metadata:** [CC BY-NC 4.0](data/LICENSE), allowing sharing and
  adaptation for noncommercial purposes with attribution under its terms.

For data attribution, credit **Sieve, EgoReality-Bench**, link to
[this repository](https://github.com/sieve-data/EgoReality-Bench-release) and
[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/), and indicate
changes. Third-party dependencies retain their respective licenses.

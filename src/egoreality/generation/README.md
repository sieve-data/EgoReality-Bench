# Frontier-model annotation generation

This package powers `egoreality generate`. It asks one model to write a clip's
whole taxonomy annotation, then repairs missing or invalid fields with the same
model. The evaluator scores the resulting annotations against ground truth.
Oracle experiments use the same generator with reviewed records for selected
fields supplied in the prompt.

## How a clip is generated

1. **Frames.** Each clip's frames are rebuilt with the benchmark frame
   preparation functions (`prepare_interval` and `render` in `egoreality.taxonomy.media`) and
   the settings of a reference run. The source identity and frame
   timestamps are checked against that run's `prepared.json`. The frames are
   then frozen under `evidence/<preparation id>/`, and every later run reads
   them from there, so every model and trial sees the same bytes.
2. **One request for everything.** The request carries the taxonomy system
   prompt, the rules of all 17 fields, and the taxonomy's strict response
   schema. A short note says CONTEXT is empty, because every field is written in
   the same answer.
3. **Keep what is whole.** Every field that is complete in the answer is kept,
   even when the answer was cut off by the output limit.
4. **Validate against the taxonomy.** `egoreality.taxonomy.runner.accept()` normalizes,
   fills keys and ids, parses and validates each field in dependency order. A
   field is validated only once every field it requires is
   accepted: until then it is held back. A field that only reads a rejected
   field as context can still be validated. (Normalizing a field before its prerequisites
   exist can drop its records: with no task tree, every rationale would be
   dropped as belonging to no subtask.)
5. **Repair.** Each round asks the same model for only the fields that are
   missing or have violations of their own. The request includes those fields: the accepted fields are its CONTEXT, and a
   repair note lists the violations. Held-back fields are not asked
   again unless a repair target requires them; once their prerequisites pass,
   they are checked again as written.
   The caption is asked last, on its own. There are `max_repair_rounds` rounds
   (5 in the checked-in configs); after them, further rounds up to
   `max_rounds_with_progress` in all (8 in those configs) run only while the round before got at least one
   field accepted, so a clip that is still converging (for example one whose
   answers keep getting cut off) can finish and one that is not stops. With
   `max_rounds_with_progress` at 0 it is left out of the configuration's hash.
6. **Check the fields together.** After every answer and once more at the end,
   the accepted fields are checked together with `egoreality.taxonomy.validation.validate_annotation`. A field that no longer passes with the others is
   taken back and repaired with those issues, and fields that require it are
   held back until it passes again.

Answers stream in, and each request is watched while it runs. It is stopped
when:

- it runs past its overall limit (`request_timeout_s`, set per model: the time
  to write the model's full output budget at its measured speed, plus 25%,
  between 30 and 60 minutes);
- no answer text arrives within `first_token_timeout_s` (20 minutes; hidden
  reasoning sends no text);
- answer text stops arriving for `stall_timeout_s` (5 minutes);
- the answer starts repeating itself (the last 6,000 characters are one short
  piece repeated).

A stopped request keeps everything that streamed in: its complete fields are
judged like any other answer, and repair asks only for the rest. A stopped
request with no complete field is retried once. A request the provider never
answered (429, 5xx, network) is retried twice. Every retry is recorded. A
stopped request may have no reported usage; its cost is recovered from the
provider when available or estimated, as described below. If a provider rejects the
strict schema, later requests for that clip carry the schema in the prompt and
use plain JSON mode instead. The `egoreality.providers.openrouter` client does the same thing
on its own when Anthropic rejects the schema.

## Frame caching

Every request for a clip sends the same frames: the first request, each
repair and each trial. The system prompt and the frames always come first and
never change within a clip, and everything that varies (the field rules,
CONTEXT, violations, a schema written into the prompt) comes after them, so
providers can serve the frames from their prompt cache at a fraction of the
input price.

- OpenAI and Anthropic cache only a prefix the request marks. `cache_frames`
  marks the end of the frames (the OpenAI provider client's explicit breakpoint;
  for OpenRouter, a `cache_control` marker). Anthropic's default cache lives
  5 minutes, shorter than a long answer, so its configuration uses
  `frame_cache_ttl: "1h"`, written at twice the input price.
- Gemini, Qwen, xAI and Meta cache repeated prefixes on their own.
- A clip's trials run back to back (`--run-ids run-001,run-002`), so later
  trials read the frames the first one cached.

Costs use each configuration's cached-read and cache-write prices with the
reported cache tokens. For OpenRouter, the charge OpenRouter reports is used
when present, since it already includes cache discounts.

## Running it

See the [standalone quickstart](../../../README.md) for installation, credentials,
commands, and the difference between ordinary and oracle runs. Configurations
are in `configs/generation/`. Qwen4-Max Chat Completions has an explicit
configuration in `alicloud_chat/`.

## Fresh starts

A clip still partial after its repair rounds is generated again from scratch,
up to `fresh_starts` more times (2 in every configuration). The partial
attempt's call records and result move to
`experiments/<id>/discarded/<run>/clips/<clip>/attempt-<n>/`; the clip's
result is its last attempt, complete or not, with a `fresh start:` note.
`summary.json` reports on which attempt clips finished (`attempts`),
`complete_first_try`, `partial_after_all_attempts`, and the discarded attempts'
count and cost (`discarded_cost_usd`; `cost_usd` counts kept attempts only).
Use `egoreality evaluate` to score generated runs and `egoreality compare`
to compare their summaries. See the [comparison guide](../../../docs/comparison.md)
for input validation and matching clip sets.

Every configuration also allows 5 repair rounds, up to 8 while each round gets
a field accepted, and tells the model when an answer could not be read
(`unreadable_answer_feedback`). Fields are judged one at a time, so a field
waits only for the fields it requires, and the caption, asked last, is asked
once more when the rounds end with every other field accepted.

## Configurations

`configs/generation/` has one file per model. A
configuration holds everything that can change an answer: the model and its
route, the output budget (each model's full maximum), reasoning effort, media
resolution, frame caching, the request limits, the retry and repair limits, and the model's prices
(including cached-read and cache-write prices) with their source. The experiment's `config_hash` covers answer-affecting settings, prompt
content, and the generator identity.

Sampling settings are recorded in each configuration. `top_p` and `top_k`
are sent only when set, and only on the OpenRouter and Alibaba routes;
`clients.SampledOpenAI` adds them to the `egoreality.providers` requests
(`top_k` in the extra body). The OpenAI reasoning route omits `temperature`.
`vendor_sampling/` contains alternative sampling configurations; its README
lists the configured values. Provider support determines which settings apply.

The cost in each result comes from the configuration's prices and the recorded
tokens, or the provider-reported charge when available. Gemini reports thinking tokens apart from output tokens; the other
clients include reasoning in their output tokens. Both bill at the output rate.

A request the generator stops (timeout, stall, loop, runaway) is cancelled
before the provider reports its usage, but it is still billed. On OpenRouter
its tokens and charge come from OpenRouter's record of the generation
(`clients.GenerationTap`: the id arrives with the first streamed chunk). Elsewhere the cost is an estimate: the
input of the clip's latest request that reported usage, and the streamed
answer at 4 characters a token, a lower bound when the model reasons before
it writes. Each call record says which (`cost_basis`), the clip's notes list
every stopped request with its cost, and `summary.json` counts them
(`stopped_requests`).

## Output

Each configuration writes an experiment directory:

```text
experiments/ego-taxonomy-direct-<config>-<suffix>/
  config.json        configuration, its hash, prompt hash, reference run
  manifest.json      clip sources and intervals
  runs/<run_id>/
    summary.json     clip counts, calls, cost and time
    clips/<asset_id>:<start>:<end>/
      result.json    the benchmark ClipResult
      calls/<session>-NNN.json  every request, saved as soon as it is judged:
                     prompt hash, outcome, finish reason, tokens, cost, the
                     full raw answer, and what was accepted
evidence/<preparation id>/
  manifest.json      source, settings, timestamps and hashes of the frames
  frames/NNNN.jpg
```

`result.json` uses `egoreality.taxonomy.results.ClipResult`. A field that passed
has its records; a field that never passed is `failed` with no records, and the
clip is `partial`. Complete fields are checked together, and any issue is
listed and keeps the clip `partial`. The evaluator reads this result format.

Writes are create-only. A clip that already has a `result.json` is skipped, so
a stopped run picks up where it left off; writing different content to an
existing path is refused.

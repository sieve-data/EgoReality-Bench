"""Serialize generated annotations as the benchmark's ``ClipResult``.

Every configuration writes the same ``result.json`` format for the evaluator.
Accepted fields carry their records; a field that never passed is marked
``failed`` with no records, and the clip is ``partial``. Complete fields are
checked together with ``validate_annotation``; any issue is listed and keeps
the clip ``partial``.
"""

from collections.abc import Mapping, Sequence

from pydantic import JsonValue, TypeAdapter
from egoreality.taxonomy.fields import (
    ANNOTATION_FIELDS,
    CAPTION_FIELD,
    FIELD_NAMES,
    FIELDS,
)
from egoreality.taxonomy import models as m
from egoreality.taxonomy.records import Availability, digest
from egoreality.taxonomy.results import (
    ClipResult,
    FieldOutput,
    Source,
    Usage,
    sum_known,
)
from egoreality.taxonomy.validation import validate_annotation

from egoreality.generation.config import DirectConfig
from egoreality.generation.generate import (
    STOPPED_COST_NOTE,
    Generation,
)

# A clip issue names why a field failed; the field output keeps the full list.
MAX_ISSUE_CHARS = 500


def _reads(name: str) -> tuple[str, ...]:
    if name == CAPTION_FIELD:
        return ANNOTATION_FIELDS
    spec = FIELDS[name]
    return (*spec.requires, *spec.context)


def build_result(
    *,
    experiment_id: str,
    run_id: str,
    config: DirectConfig,
    source: Source,
    duration_s: float | None,
    evidence_id: str,
    generation: Generation,
) -> ClipResult:
    revisions: dict[str, str] = {}
    outputs: dict[str, FieldOutput] = {}
    for name in FIELD_NAMES:
        records = generation.accepted.get(name)
        if records is None:
            issues = generation.field_issues.get(name, [])
            reason = "; ".join(issues)
            outputs[name] = FieldOutput(
                field=name,
                availability=Availability.NOT_ANNOTATED,
                reason=reason[:MAX_ISSUE_CHARS],
                records=[],
                revision=digest({"field": name, "reason": reason, "status": "failed"}),
                consumed_revisions={},
                evidence_id=evidence_id,
                prompt_hash="",
                execution_status="failed",
                error=reason or None,
            )
            continue
        dumped = TypeAdapter(list[JsonValue]).validate_python(
            [r.model_dump(mode="json") for r in records]
        )
        revisions[name] = digest({"field": name, "records": dumped})
        outputs[name] = FieldOutput(
            field=name,
            availability=Availability.KNOWN,
            reason="",
            records=[r for r in dumped if isinstance(r, dict)],
            revision=revisions[name],
            consumed_revisions={
                read: revisions[read] for read in _reads(name) if read in revisions
            },
            evidence_id=evidence_id,
            prompt_hash=generation.prompt_hash_of.get(name, ""),
            execution_status="complete",
        )
    failed = [n for n in FIELD_NAMES if n not in generation.accepted]
    complete = [n for n in FIELD_NAMES if n in generation.accepted]
    issues = [
        f"{name}: {(generation.field_issues.get(name) or ['not accepted'])[0]}"[
            :MAX_ISSUE_CHARS
        ]
        for name in failed
    ]
    if complete:
        annotation = m.Annotation().model_copy(update=dict(generation.accepted))
        issues += validate_annotation(
            annotation, clip=source.assigned_interval, fields=complete
        )
    status = (
        "complete"
        if not issues
        else ("failed" if len(failed) == len(FIELD_NAMES) else "partial")
    )
    return ClipResult(
        experiment_id=experiment_id,
        source=source,
        run_id=run_id,
        config_hash=config.config_hash(),
        status=status,
        duration_s=duration_s,
        fields=outputs,
        issues=issues,
        notes=list(dict.fromkeys(generation.notes)),
        usage=usage(generation),
    )


def usage(generation: Generation) -> Usage:
    attempts = [a for a in generation.attempts if a.outcome != "schema_rejected"]
    reported = [a for a in attempts if a.input_tokens or a.output_tokens]
    return Usage(
        calls=len(generation.attempts),
        input_tokens=sum(a.input_tokens for a in reported),
        cached_tokens=sum_known([a.cached_tokens for a in reported]),
        output_tokens=sum(a.output_tokens for a in reported),
        reasoning_tokens=sum(a.thinking_tokens for a in reported),
        cost_usd=round(sum(a.cost_usd for a in reported), 6),
        elapsed_s=round(sum(a.latency_s for a in generation.attempts), 3),
    )


# The note a clip's result carries when earlier attempts were discarded.
FRESH_START_NOTE = "fresh start:"


def run_summary(
    results: Mapping[str, ClipResult],
    config: DirectConfig,
    discarded: Mapping[str, Sequence[ClipResult]] | None = None,
) -> dict[str, object]:
    """Counts over one run's clips, for ``summary.json``. ``discarded`` holds
    each clip's discarded (partial) attempts; their cost is reported apart, as
    cost_usd counts only the attempts kept."""
    discarded = discarded or {}
    statuses = [r.status for r in results.values()]
    tries = {k: len(discarded.get(k, ())) + 1 for k in results}
    return {
        "config": config.name,
        "config_hash": config.config_hash(),
        "clips": len(results),
        "complete": statuses.count("complete"),
        "partial": statuses.count("partial"),
        "failed": statuses.count("failed"),
        "cost_usd": round(sum(r.usage.cost_usd or 0 for r in results.values()), 6),
        # Requests the generator stopped; their cost (in cost_usd) comes from
        # the provider's record or an estimate, as each clip's notes say.
        "stopped_requests": sum(
            n.startswith(STOPPED_COST_NOTE) for r in results.values() for n in r.notes
        ),
        "calls": sum(r.usage.calls for r in results.values()),
        "elapsed_s": round(sum(r.usage.elapsed_s for r in results.values()), 3),
        # Fresh starts: on which attempt each clip finished, and what the
        # discarded attempts cost.
        "attempts": {
            str(n): sum(1 for k in results if tries[k] == n)
            for n in sorted(set(tries.values()))
        },
        "complete_first_try": sum(
            1 for k, r in results.items() if r.status == "complete" and tries[k] == 1
        ),
        "partial_after_all_attempts": sum(
            1 for r in results.values() if r.status != "complete"
        ),
        "discarded_attempts": sum(len(v) for v in discarded.values()),
        "discarded_cost_usd": round(
            sum(r.usage.cost_usd or 0 for v in discarded.values() for r in v), 6
        ),
    }

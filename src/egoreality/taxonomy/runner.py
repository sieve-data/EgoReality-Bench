from dataclasses import dataclass, field
from pydantic import BaseModel, JsonValue
from egoreality.taxonomy import models as m
from egoreality.taxonomy.contract import decode_response
from egoreality.taxonomy.fields import CAPTION_FIELD, FIELDS, CallSpec
from egoreality.taxonomy.identity import RawRecord, assign_identity
from egoreality.taxonomy.normalize import normalize
from egoreality.taxonomy.validation import parse_field, review_notes, validate_field
from egoreality.taxonomy.records import Interval


@dataclass
class Accepted:
    records: dict[str, list[BaseModel]]
    notes: list[str] = field(default_factory=list)


class CallRejected(ValueError):
    """An answer with violations. ``partial`` holds the fields of a grouped
    call that passed on their own; ``failed`` the fields to repair; ``raw``
    the decoded answer, so passed fields can be kept as written."""

    def __init__(
        self,
        issues: list[str],
        *,
        partial: Accepted | None = None,
        failed: tuple[str, ...] = (),
        raw: dict[str, list[JsonValue]] | None = None,
    ):
        self.issues = issues
        self.partial = partial
        self.failed = failed
        self.raw = raw
        super().__init__("; ".join(issues)[:3000])


def accept(
    call: CallSpec, payload: str, upstream: m.Annotation, clip: Interval | None = None
) -> Accepted:
    """A call's answer as accepted records, or CallRejected with every issue.

    Each field of a grouped call is judged on its own. A field that reads a
    rejected sibling of the same answer (as a required or context input) is
    held back with it, so a kept field never rests on a rejected one.
    """
    try:
        raw = decode_response(call, payload)
    except ValueError as exc:
        raise CallRejected([f"response: {exc}"]) from exc
    local = upstream
    issues: list[str] = []
    failed: list[str] = []
    result = Accepted({})
    produced: dict[str, set[str]] = {}
    for name in call.outputs:
        reads = (
            set(FIELDS[name].requires) | set(FIELDS[name].context)
            if name in FIELDS
            else set(call.outputs)
        )
        if waiting := [n for n in failed if n in reads]:
            issues.append(
                f"{name}: held back because {', '.join(waiting)} in the same"
                " answer was rejected"
            )
            failed.append(name)
            continue
        fixed = normalize(name, raw[name], local, produced, clip=clip)
        records: list[RawRecord] = [{k: v for k, v in r.items()} for r in fixed.records]
        if name != CAPTION_FIELD:
            records = assign_identity(name, records, local)
        parsed, parse_issues = parse_field(name, records)
        problems = fixed.issues + parse_issues
        # Cross-record checks on a partly parsed field would report records
        # that only failed to parse as missing.
        field_issues = problems or validate_field(name, parsed, local, clip=clip)
        if field_issues:
            issues += field_issues
            failed.append(name)
            continue
        result.notes += fixed.notes + review_notes(name, parsed, local)
        result.records[name] = parsed
        local = local.model_copy(update={name: parsed})
        produced[name] = {f"{name}:{r.key}" for r in parsed if isinstance(r, m.Record)}
    if issues:
        raise CallRejected(issues, partial=result, failed=tuple(failed), raw=raw)
    return result


import json
from collections.abc import Sequence
from egoreality.taxonomy.fields import call_inputs

MAX_LISTED_VIOLATIONS = 300


def repair_note(
    call: CallSpec,
    upstream: m.Annotation,
    issues: list[str],
    payload: str | None,
    earlier: Sequence[str] = (),
) -> str:
    """Violations, the ids the answer may cite, and the rejected answer.

    ``earlier`` holds violations of previous attempts. Those no longer listed
    are shown as fixed, so a repair cannot trade one rule for another.
    """
    ids = {
        name: [r.id or f"{name}:{r.key}" for r in upstream.records(name)]
        for name in call_inputs(call)
    }
    parts = [
        "\n\nREPAIR\nThe previous answer was rejected. Return the complete"
        " corrected answer for every requested field. Fix each violation and keep"
        " every valid observation unchanged. Do not invent records, evidence or"
        " ids to satisfy validation.",
    ]
    if any("needs a reason" in issue or "with a reason" in issue for issue in issues):
        parts.append(
            "MISSING REASONS\nEach claim listed below as needing a reason keeps its"
            " availability and gets a reason that states the actual uncertainty"
            " seen in the footage, such as what hides the entity or why the value"
            " cannot be told. A generic reason is not a fix."
        )
    parts += [
        "VIOLATIONS\n"
        + "\n".join(f"- {issue}" for issue in issues[:MAX_LISTED_VIOLATIONS])
        + (
            f"\n- ... and {len(issues) - MAX_LISTED_VIOLATIONS} more of the same kinds"
            if len(issues) > MAX_LISTED_VIOLATIONS
            else ""
        ),
        "VALID IDS\n" + json.dumps(ids, separators=(",", ":")),
    ]
    fixed = [issue for issue in dict.fromkeys(earlier) if issue not in issues]
    if fixed:
        parts.insert(
            -1,
            "FIXED EARLIER, DO NOT REINTRODUCE\n"
            + "\n".join(f"- {issue}" for issue in fixed[:MAX_LISTED_VIOLATIONS]),
        )
    if payload is not None:
        parts.append("REJECTED ANSWER\n" + payload)
    return "\n\n".join(parts)

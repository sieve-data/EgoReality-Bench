"""Prompts: the pipeline's own text, asked as one request, then as repairs.

The first request carries the pipeline's system prompt and every field's rules
in one call, plus one note saying CONTEXT is empty. Repair requests are pipeline
calls for the fields still missing or invalid, with the accepted fields as
CONTEXT and the pipeline's repair note listing the violations.

An oracle condition (oracle.py) adds a REFERENCE RECORDS block to every request:
reviewed records for some fields, which the model writes as given and treats as
true for the rest.
"""

import json
import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from egoreality.taxonomy import models as m
from egoreality.taxonomy.fields import FIELD_NAMES, CallSpec
from egoreality.taxonomy.prompts import (
    FIELD_RULES,
    render_call,
    render_context,
)
from egoreality.taxonomy.provider import system_for
from egoreality.taxonomy.records import Interval, digest
from egoreality.taxonomy.runner import repair_note

DIRECT_CALL = CallSpec("direct", tuple(FIELD_NAMES))

# Stated once so every rule that says CONTEXT reads correctly in one request.
DIRECT_NOTE = (
    "DIRECT REQUEST: this request asks for every taxonomy field at once, so no"
    " earlier fields are supplied and CONTEXT is empty. Wherever a field's rules"
    " refer to records in CONTEXT, they mean the records you write for that"
    " field in this same response; reference them by id as the rules describe."
    " Write the fields in the order the schema lists them."
)

# The fallback when a provider rejects the strict schema: the same text the
# shared OpenRouter client uses for its lenient retry.
SCHEMA_INSTRUCTION = (
    "Respond with a single JSON object that validates against this JSON Schema:\n"
)


# Oracle conditions: introduces the reviewed records every request carries.
# "{fields}" is the comma-separated list of given fields.
ORACLE_NOTE = (
    "REFERENCE RECORDS: the records below are reviewed, correct annotations of"
    " this clip for these fields: {fields}. Still write every field this request"
    " asks for. For a field given here, write its records as given, keeping their"
    " keys; an empty list means the correct answer has no records. For every"
    " other field, treat these records as true. A record here can refer by key to"
    " a record of a field not given here; when you write that field, use that key"
    " for the record it refers to."
)


def prompt_text_digest() -> str:
    """Identity of the text this package adds to the pipeline's prompts."""
    return digest({"direct_note": DIRECT_NOTE, "schema": SCHEMA_INSTRUCTION})


def oracle_text_digest() -> str:
    """Identity of the text oracle conditions add."""
    return digest({"oracle_note": ORACLE_NOTE})


type Given = Mapping[str, Sequence[m.Record]]


def reference_block(given: Given | None) -> str:
    """The REFERENCE RECORDS block, empty without given records. Records are
    rendered as CONTEXT renders them."""
    if not given:
        return ""
    note = ORACLE_NOTE.format(fields=", ".join(given))
    return f"\n\n{note}\n{render_context(given)}"


@dataclass(frozen=True)
class PromptRequest:
    purpose: str  # direct | repair
    call: CallSpec
    system: str
    user: str

    def prompt_hash(self) -> str:
        return digest({"system": self.system, "user": self.user})


def _direct_instructions(clip: Interval) -> str:
    """The pipeline's ``instructions()`` for one call holding every field.

    ``instructions()`` expects the caption in a call of its own, so the same
    header and per-field rules are assembled here.
    """
    start = math.ceil(clip.start_s * 1000) / 1000
    end = math.floor(clip.end_s * 1000) / 1000
    header = (
        f"The clip runs from {start:.3f} to {end:.3f} s on the source clock;"
        f" no time is earlier than {start:.3f} or later than {end:.3f}."
        f" Return a JSON object with {', '.join(DIRECT_CALL.outputs)}, each a"
        " list of records."
    )
    parts = [
        f"CALL {DIRECT_CALL.name}",
        header,
        *(FIELD_RULES[name] for name in DIRECT_CALL.outputs),
    ]
    return "\n\n".join(parts)


def direct_request(clip: Interval, given: Given | None = None) -> PromptRequest:
    user = (
        f"{DIRECT_NOTE}\n\n{_direct_instructions(clip)}"
        "\n\nCONTEXT\nNone: every field is written in this response."
        f"{reference_block(given)}"
    )
    return PromptRequest("direct", DIRECT_CALL, system_for(), user)


def repair_request(
    call: CallSpec,
    upstream: m.Annotation,
    clip: Interval,
    *,
    issues: list[str],
    payload: str | None,
    earlier: Sequence[str],
    unavailable: Collection[str] = (),
    given: Given | None = None,
) -> PromptRequest:
    """A pipeline call for ``call``'s fields with the accepted fields as CONTEXT.

    ``unavailable`` names fields that are neither accepted nor requested; the
    pipeline's instructions tell the model not to reference them. ``given``
    adds the oracle condition's REFERENCE RECORDS after CONTEXT.
    """
    rendered = render_call(call, upstream, clip=clip, missing=unavailable)
    note = repair_note(call, upstream, issues, payload, earlier) if issues else ""
    return PromptRequest(
        "repair",
        call,
        rendered.system,
        rendered.user + reference_block(given) + note,
    )


def with_schema_in_prompt(prompt: str, schema: dict[str, object]) -> str:
    """The prompt with the schema appended; it follows the frames, so the
    cacheable system prompt and frames are unchanged."""
    return f"{prompt}\n\n{SCHEMA_INSTRUCTION}{json.dumps(schema)}"

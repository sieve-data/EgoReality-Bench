"""Tooling-owned identity: keys and links the model never has to invent.

Only the call that owns a field creates its keys. Where a field is one-to-one
with upstream records, the key is derived from that record, so the model returns
records without them. Every record then gets ``id = <field>:<key>``.
"""

from egoreality.taxonomy import models as m

RawRecord = dict[str, object]

# Record properties tooling fills, so the model never returns them. Every
# record's ``id`` is also tooling's.
TOOLING_PROPERTIES: dict[str, tuple[str, ...]] = {
    "entity_kind": ("key",),
    "entity_description": ("key",),
    "outcome": ("key",),
    "action_rationale": ("key",),
}

# Fields keyed by the upstream record they describe, one record each.
_KEYED_BY_REF = {
    "entity_kind": "entity_ref",
    "entity_description": "entity_ref",
    "action_rationale": "action_ref",
}
# The reference each field's tooling properties are filled from. When it does
# not resolve they stay unset, and that reference is the issue to report.
SOURCE_REFS = {**_KEYED_BY_REF, "outcome": "target_ref"}


def ref_key(ref: object) -> str | None:
    """The local key of ``<field>:<key>``, or None when ``ref`` is not one."""
    if not isinstance(ref, str) or ref.count(":") != 1:
        return None
    return ref.split(":", 1)[1] or None


def subtask_of_action(annotation: m.Annotation) -> dict[str, str]:
    """Map each action id to the subtask id that lists it."""
    owner: dict[str, str] = {}
    for node in annotation.task_nodes:
        for ref in node.action_refs or ():
            owner.setdefault(ref, f"task_nodes:{node.key}")
    return owner


def assign_identity(
    field: str, records: list[RawRecord], upstream: m.Annotation
) -> list[RawRecord]:
    """Fill derived keys and ids on raw model output.

    Records whose source reference does not resolve keep what the model sent;
    parsing then reports that reference.
    """
    result: list[RawRecord] = []
    for raw in records:
        record = dict(raw)
        if (source := _KEYED_BY_REF.get(field)) and (
            key := ref_key(record.get(source))
        ):
            record["key"] = key
        if field == "outcome" and (key := ref_key(record.get("target_ref"))):
            record["key"] = f"{key}_outcome"
        key = record.get("key")
        if isinstance(key, str):
            record["id"] = f"{field}:{key}"
        result.append(record)
    return result

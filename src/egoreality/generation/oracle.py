"""Oracle conditions: a normal direct request plus reviewed records for some fields.

Each condition gives the model one clip's ground-truth records for some "what"
or "how" fields, on top of everything a normal direct request carries. The
model still writes the whole annotation, given fields included, and the result
is scored like any other run, so a condition's effect on each field is its score
against the same clips' normal runs.

Conditions: one per "what" or "how" field, then "what" (all ten), "how" (all
three) and "what-how" (all thirteen). The "why" fields (task nodes, outcome,
action rationale) and the caption are never given.

Given records are the reference's, keys and links as written: a field given
alone can name records of fields it does not include (an action's participants,
say), and the prompt asks the model to reuse those keys.
"""

import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from egoreality.taxonomy import models as m
from egoreality.taxonomy.fields import FIELD_NAMES
from egoreality.taxonomy.records import Interval
from egoreality.taxonomy.validation import validate_annotation

from egoreality.generation.storage import Store
from egoreality.evaluator.inputs import (
    Side,
    reference_side,
    validate_side,
)

# The result note naming the condition and the reference it was given.
ORACLE_RESULT_NOTE = "oracle:"

WHAT_FIELDS = (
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
)
HOW_FIELDS = ("object_motion", "hand_contact", "hand_role")
GIVABLE_FIELDS = (*WHAT_FIELDS, *HOW_FIELDS)


def _in_field_order(fields: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(n for n in FIELD_NAMES if n in fields)


CONDITIONS: dict[str, tuple[str, ...]] = {
    **{name: (name,) for name in GIVABLE_FIELDS},
    "what": _in_field_order(WHAT_FIELDS),
    "how": _in_field_order(HOW_FIELDS),
    "what-how": _in_field_order(GIVABLE_FIELDS),
}


def condition_slug(condition: str) -> str:
    """The condition as it appears in a configuration name."""
    return condition.replace("_", "-")


# The reference states its clip rounded to the millisecond.
RETIME_TOLERANCE_S = 1e-3
# A time at the reference clip's start or end, as opposed to one near it.
AT_BOUNDARY_S = 1e-6


def retime(reference: m.Annotation, source: Interval, target: Interval) -> m.Annotation:
    """The reference's records on the generation clip's clock.

    The reference states its clip rounded to the millisecond; the runner's clip
    ends at the video's exact length. Timelines must end exactly at the clip end
    (the wearer's visibility, for one), so a time at the reference clip's end
    moves to the generation clip's end, a start at its start to the generation
    clip's start, and no other time passes the generation clip's end. Times
    only near the boundary stay put, so back-to-back segments never overlap."""
    if (
        abs(source.start_s - target.start_s) > RETIME_TOLERANCE_S
        or abs(source.end_s - target.end_s) > RETIME_TOLERANCE_S
    ):
        raise ValueError(f"reference clip {source} and clip {target} disagree")

    def moved(key: str, value: float) -> float:
        # A start moves only onto the clip start, so a short last segment
        # (120.012 to 120.013 on a clip ending at 120.0129) keeps its length.
        if key == "start_s":
            if abs(value - source.start_s) <= AT_BOUNDARY_S:
                return target.start_s
            return value
        if abs(value - source.end_s) <= AT_BOUNDARY_S:
            return target.end_s
        return min(value, target.end_s)

    def fix(node: object) -> object:
        if isinstance(node, dict):
            out: dict[str, object] = {}
            for k, v in node.items():  # pyright: ignore[reportUnknownVariableType]
                key = str(k)  # pyright: ignore[reportUnknownArgumentType]
                if (
                    key.endswith("_s")
                    and isinstance(v, int | float)
                    and not isinstance(v, bool)
                ):
                    out[key] = moved(key, float(v))
                else:
                    out[key] = fix(v)
            return out
        if isinstance(node, list):
            return [fix(v) for v in node]  # pyright: ignore[reportUnknownVariableType]
        return node

    return m.Annotation.model_validate(fix(json.loads(reference.model_dump_json())))


def given_records(
    reference: m.Annotation, fields: tuple[str, ...]
) -> dict[str, list[m.Record]]:
    """The reference's records for ``fields``, in field order. A field the
    reference leaves empty is given as an empty list: that is its answer."""
    unknown = [n for n in fields if n not in GIVABLE_FIELDS]
    if unknown:
        raise ValueError(f"not givable fields: {unknown}")
    return {
        name: list(getattr(reference, name)) for name in FIELD_NAMES if name in fields
    }


@dataclass(frozen=True)
class Reference:
    """One clip's reviewed annotation on the generation clock, and its file."""

    annotation: m.Annotation
    source: str


async def _read_side(uri: str) -> Side:
    root, _, name = uri.rpartition("/")
    document = await Store(root).read_json(name)
    if document is None:
        raise ValueError(f"no reference at {uri}")
    return reference_side(document, uri)


async def load_references(
    uris: Sequence[str], clips: Mapping[str, tuple[str, Interval]]
) -> dict[str, Reference]:
    """Each clip's reference on its generation clock, keyed like ``clips``.

    ``clips`` maps a clip's key to its asset and generation interval. A
    reference file states its asset and clip (a ground-truth export does), is
    matched to the clip by asset, must pass the evaluator's gate on its own
    clip, and must still pass the pipeline's validation once retimed. Every
    clip needs exactly one reference; anything else is an error before any
    request is sent."""
    sides = await asyncio.gather(*(_read_side(u) for u in uris))
    by_asset: dict[str, Side] = {}
    for side in sides:
        if side.asset_id is None or side.clip is None:
            raise ValueError(
                f"{side.source}: a reference must state its asset and clip"
            )
        if side.asset_id in by_asset:
            raise ValueError(f"two references for asset {side.asset_id}")
        by_asset[side.asset_id] = side
    out: dict[str, Reference] = {}
    problems: list[str] = []
    for key, (asset_id, interval) in clips.items():
        side = by_asset.get(asset_id)
        if side is None:
            problems.append(f"{key}: no reference")
            continue
        assert side.clip is not None
        gate = validate_side(side, side.clip)
        if not gate.valid or gate.annotation is None:
            problems.append(f"{side.source}: {gate.issues[:3]}")
            continue
        try:
            retimed = retime(gate.annotation, side.clip, interval)
        except ValueError as error:
            problems.append(f"{side.source}: {error}")
            continue
        issues = validate_annotation(retimed, clip=interval)
        if issues:
            problems.append(f"{side.source}: retimed, {issues[:3]}")
            continue
        out[key] = Reference(retimed, side.source)
    if problems:
        raise ValueError("oracle references unusable: " + "; ".join(problems))
    return out


def result_note(condition: str, fields: Sequence[str], source: str) -> str:
    return (
        f"{ORACLE_RESULT_NOTE} condition {condition} gave the reference's"
        f" {', '.join(fields)} from {source}"
    )

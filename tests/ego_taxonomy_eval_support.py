"""Shared synthetic annotation fixture for evaluator and generation tests."""

import copy
import json
from pathlib import Path

from egoreality.evaluator.inputs import Side, reference_side, validate_side
from egoreality.taxonomy import models as m

FIXTURE = Path(__file__).parent / "fixtures" / "ego_taxonomy_eval" / "clip_15s.json"


type Raw = dict[str, list[dict[str, object]]]


def raw_clip() -> Raw:
    document = json.loads(FIXTURE.read_text())
    return copy.deepcopy(document["annotation"])


def side(
    raw: Raw, *, clip: tuple[float, float] = (0, 15), supplied: bool = False
) -> Side:
    return reference_side(
        {
            "clip_interval_s": list(clip),
            "supplied_task_metadata": supplied,
            "annotation": raw,
        },
        "test",
    )


def annotation(raw: Raw, *, clip: tuple[float, float] = (0, 15)) -> m.Annotation:
    """Validated annotation; fails the test with the gate's issues otherwise."""
    from egoreality.taxonomy.records import Interval

    gate = validate_side(side(raw, clip=clip), Interval(start_s=clip[0], end_s=clip[1]))
    if not gate.valid or gate.annotation is None:
        raise AssertionError(gate.issues)
    return gate.annotation


def unchecked(raw: Raw) -> m.Annotation:
    """Parse records without the cross-record gate, for focused scorer tests."""
    ids = {
        name: [
            {**r, "id": f"{name}:{r['key']}"}
            if isinstance(r, dict) and "key" in r
            else r
            for r in records
        ]
        for name, records in raw.items()
    }
    return m.Annotation.model_validate(ids)


def evidence(start: float, end: float, text: str = "seen") -> list[dict[str, object]]:
    return [{"interval": {"start_s": start, "end_s": end}, "observation": text}]


def claim(value: object) -> dict[str, object]:
    return {"availability": "known", "value": value}


def unknown(reason: str = "not visible") -> dict[str, object]:
    return {"availability": "unknown", "value": None, "reason": reason}

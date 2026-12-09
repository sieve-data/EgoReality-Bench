import json
from collections.abc import Mapping
from pathlib import Path

import pytest
from egoreality.taxonomy import models as m
from egoreality.taxonomy.fields import FIELD_NAMES
from egoreality.taxonomy.records import Interval

from egoreality.generation.config import (
    OracleSpec,
    with_oracle,
)
from egoreality.generation.generate import DirectGenerator
from egoreality.generation.oracle import (
    CONDITIONS,
    GIVABLE_FIELDS,
    HOW_FIELDS,
    WHAT_FIELDS,
    given_records,
    load_references,
    retime,
)
from egoreality.generation.prompting import (
    direct_request,
    reference_block,
)
from egoreality.evaluator.inputs import validate_side

from ego_taxonomy_eval_support import raw_clip, side
from test_ego_taxonomy_direct import (
    CLIP,
    FRAMES,
    Answer,
    ScriptedModel,
    config,
    generate,
    whole,
)

WHY_FIELDS = ("task_nodes", "outcome", "action_rationale")


def reference() -> m.Annotation:
    gate = validate_side(side(raw_clip()), CLIP)
    assert gate.valid and gate.annotation is not None
    return gate.annotation


def test_conditions_give_each_what_and_how_field_then_the_groups() -> None:
    assert len(CONDITIONS) == 16
    assert len(WHAT_FIELDS) == 10 and len(HOW_FIELDS) == 3
    for name in GIVABLE_FIELDS:
        assert CONDITIONS[name] == (name,)
    assert set(CONDITIONS["what"]) == set(WHAT_FIELDS)
    assert set(CONDITIONS["how"]) == set(HOW_FIELDS)
    assert set(CONDITIONS["what-how"]) == set(GIVABLE_FIELDS)
    given = {f for fields in CONDITIONS.values() for f in fields}
    assert not given & {*WHY_FIELDS, "caption"}
    assert given <= set(FIELD_NAMES)


def test_an_oracle_condition_is_its_own_experiment_and_others_keep_identity() -> None:
    base = config()
    assert base.config_hash() == config(oracle=None).config_hash()
    oracle = with_oracle(base, "entity_tracks")
    assert oracle.name == "test-oracle-entity-tracks"
    assert oracle.oracle == OracleSpec.of("entity_tracks")
    other = with_oracle(base, "what")
    assert len({base.config_hash(), oracle.config_hash(), other.config_hash()}) == 3
    # Only the name and condition differ.
    assert oracle.model_dump(exclude={"name", "oracle"}) == base.model_dump(
        exclude={"name", "oracle"}
    )
    with pytest.raises(ValueError, match="already has"):
        with_oracle(oracle, "how")


def test_an_oracle_spec_must_match_its_condition() -> None:
    with pytest.raises(ValueError, match="gives"):
        OracleSpec(condition="how", fields=("object_motion",))
    with pytest.raises(ValueError, match="unknown"):
        OracleSpec.of("task_nodes")


def test_given_records_are_the_references_own_and_empty_fields_stay_given() -> None:
    annotation = reference()
    given = given_records(annotation, CONDITIONS["how"])
    assert list(given) == [n for n in FIELD_NAMES if n in HOW_FIELDS]
    assert given["hand_role"] == list(annotation.hand_role)
    empty = annotation.model_copy(update={"lineage": []})
    assert given_records(empty, ("lineage",)) == {"lineage": []}
    with pytest.raises(ValueError, match="not givable"):
        given_records(annotation, ("outcome",))


def test_the_reference_block_follows_context_and_renders_records_as_context() -> None:
    annotation = reference()
    given = given_records(annotation, ("actions",))
    user = direct_request(CLIP, given).user
    assert user.startswith(direct_request(CLIP).user)
    block = reference_block(given)
    assert "REFERENCE RECORDS" in block and "fields: actions." in block
    payload = json.loads(block.rsplit("\n", 1)[1])
    assert payload == {
        "actions": [r.model_dump(mode="json") for r in annotation.actions]
    }
    assert reference_block(None) == "" and reference_block({}) == ""
    assert "[]" in reference_block({"lineage": []})


async def test_every_request_of_an_oracle_clip_carries_the_given_records() -> None:
    raw = raw_clip()
    text = whole(raw)
    cut = text[: text.index('"hand_role"') + 40]
    rest = ("hand_role", *WHY_FIELDS)
    given = given_records(reference(), CONDITIONS["what"])

    def answers() -> list[Answer]:
        return [
            Answer(cut, incomplete=True),
            Answer(whole(raw, rest)),
            Answer(whole(raw, ("caption",))),
        ]

    model = ScriptedModel(answers())

    async def no_wait(_: float) -> None:
        return None

    generation = await DirectGenerator(
        config(), model, FRAMES, CLIP, sleep=no_wait, given=given
    ).run()
    assert generation.complete
    assert len(model.requests) == 3
    block = reference_block(given)
    assert all(str(r["prompt"]).count(block) == 1 for r in model.requests)
    # Without given records the prompts are a normal run's.
    _, plain = await generate(config(), answers())
    assert all("REFERENCE RECORDS" not in str(r["prompt"]) for r in plain.requests)


def test_retime_moves_boundary_times_onto_the_generation_clip() -> None:
    annotation = reference()
    source = Interval(start_s=0, end_s=15)
    target = Interval(start_s=0, end_s=15.0004)
    moved = retime(annotation, source, target)
    ends = [
        v
        for v in json.dumps(moved.model_dump(mode="json")).split('"end_s": ')[1:]
        if v.startswith("15")
    ]
    assert ends and all(v.startswith("15.0004") for v in ends)
    with pytest.raises(ValueError, match="disagree"):
        retime(annotation, source, Interval(start_s=0, end_s=16))


def _export(raw: Mapping[str, object], asset: str, end_s: float) -> dict[str, object]:
    return {
        "taxonomy": "ego",
        "source": "test",
        "clips": [
            {
                "clip_id": f"{asset}:0:{end_s}",
                "metadata": {
                    "asset_id": asset,
                    "source_interval": {"start_s": 0, "end_s": end_s},
                },
                "annotations": raw,
            }
        ],
    }


async def test_references_are_matched_by_asset_validated_and_retimed(
    tmp_path: Path,
) -> None:
    good = tmp_path / "a.json"
    good.write_text(json.dumps(_export(raw_clip(), "asset-a", 15.0)))
    target = Interval(start_s=0, end_s=15.0002)
    loaded = await load_references([str(good)], {"asset-a:0:15": ("asset-a", target)})
    assert loaded["asset-a:0:15"].source == str(good)
    assert loaded["asset-a:0:15"].annotation.entity_tracks

    with pytest.raises(ValueError, match="no reference"):
        await load_references(
            [str(good)],
            {"asset-a:0:15": ("asset-a", target), "asset-b:0:15": ("asset-b", target)},
        )

    broken = raw_clip()
    del broken["actions"]
    bad = tmp_path / "b.json"
    bad.write_text(json.dumps(_export(broken, "asset-b", 15.0)))
    with pytest.raises(ValueError, match="unusable"):
        await load_references([str(bad)], {"asset-b:0:15": ("asset-b", target)})

    with pytest.raises(ValueError, match="two references"):
        await load_references([str(good), str(good)], {})

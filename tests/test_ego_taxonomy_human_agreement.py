"""Human annotation preparation and pairing for the current evaluator."""

import json
from pathlib import Path

import pytest
from ego_taxonomy_eval_support import raw_clip
from test_evaluator import _judge

from egoreality.evaluator.human_agreement import (
    BLANK_REASON,
    DoubleReviewed,
    as_prediction,
    clip_key,
    double_reviewed,
    interval_of,
    prepare,
    rekeyed,
    unanswered_blanks,
)
from egoreality.evaluator.inputs import prediction_side, reference_side, validate_side
from egoreality.evaluator.lifecycle import load_cohort
from egoreality.evaluator.run import Stages, evaluate_clip


def export(asset: str, *, end: float = 15) -> dict[str, object]:
    return {
        "taxonomy": {"title": "t"},
        "source": {"platform": "test"},
        "clips": [
            {
                "clip_id": f"inner-{asset}",
                "metadata": {
                    "asset_id": asset,
                    "source_interval": {"start_s": 0, "end_s": end},
                },
                "annotations": raw_clip(),
            }
        ],
    }


def test_the_manifest_names_the_doubly_annotated_clips() -> None:
    manifest = {
        "clips": [
            {
                "clip_id": "once",
                "gcs_media_uri": "gs://b/once.mp4",
                "normalized_content_sha256": "0" * 64,
                "passes": [{"role": "primary", "annotation_uri": "gs://b/once.json"}],
            },
            {
                "clip_id": "twice",
                "gcs_media_uri": "gs://b/twice.mp4",
                "normalized_content_sha256": "1" * 64,
                "passes": [
                    {"role": "primary", "annotation_uri": "gs://b/p.json"},
                    {"role": "independent", "annotation_uri": "gs://b/i.json"},
                ],
            },
        ]
    }
    assert double_reviewed(manifest) == [
        DoubleReviewed(
            "twice", "gs://b/p.json", "gs://b/i.json", "gs://b/twice.mp4", "1" * 64
        )
    ]


def test_a_wrapped_pass_is_a_valid_prediction_on_its_own_interval() -> None:
    document = export("asset-b")
    result = as_prediction(
        document,
        asset_id="asset-a",
        media_uri="gs://b/c.mp4",
        sha256="0" * 64,
        run_id="r",
    )
    side = prediction_side(json.loads(result.model_dump_json()), "test")
    assert side.asset_id == "asset-a"
    assert side.clip == interval_of(document)
    assert validate_side(side, interval_of(document)).valid
    assert result.source.clip_id == clip_key("asset-a", interval_of(document))


def test_a_rekeyed_reference_keeps_its_annotation() -> None:
    document = export("asset-b")
    moved = rekeyed(document, "asset-a")
    side = reference_side(moved, "x.json")
    assert side.asset_id == "asset-a"
    assert side.raw == reference_side(document, "x.json").raw
    assert reference_side(document, "x.json").asset_id == "asset-b"  # untouched


async def test_prepared_passes_pair_and_score_against_each_other(
    tmp_path: Path,
) -> None:
    documents = {
        "gs://p.json": export("asset-a", end=15),
        "gs://i.json": export("asset-b", end=15),
    }
    clip = DoubleReviewed("clip", "gs://p.json", "gs://i.json", "gs://c.mp4", "0" * 64)
    prepare([clip], lambda uri: documents[uri], tmp_path)  # pyright: ignore[reportArgumentType]
    for refs, preds in (
        ("refs-primary", "pred-second"),
        ("refs-second", "pred-primary"),
    ):
        (cohort,) = load_cohort(tmp_path / refs, str(tmp_path / preds))
        assert cohort.reference is not None and cohort.prediction is not None
        evaluation = await evaluate_clip(
            "clip", cohort.reference, cohort.prediction, _judge(), {}, Stages()
        )
        assert evaluation.board is not None, evaluation.issues


def test_a_blank_the_converter_wrote_is_unanswered_not_unknown() -> None:
    blank = {"availability": "unknown", "value": None, "reason": BLANK_REASON}
    judged = {"availability": "unknown", "value": None, "reason": "too dark"}
    assert unanswered_blanks({"records": [{"size": blank, "shape": judged}]}) == {
        "records": [
            {"size": {**blank, "availability": "not_annotated"}, "shape": judged}
        ]
    }


def test_passes_on_different_intervals_are_refused(tmp_path: Path) -> None:
    documents = {"gs://p.json": export("a", end=15), "gs://i.json": export("b", end=16)}
    clip = DoubleReviewed("clip", "gs://p.json", "gs://i.json", "gs://c.mp4", "0" * 64)
    with pytest.raises(ValueError, match="different intervals"):
        prepare([clip], lambda uri: documents[uri], tmp_path)  # pyright: ignore[reportArgumentType]

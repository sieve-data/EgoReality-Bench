"""Frame-only settings used to reconstruct reference evidence."""

import pytest

from egoreality.generation.evidence import _frame_settings
from egoreality.taxonomy.config import CallConfig, RunConfig
from egoreality.taxonomy.fields import FIELD_NAMES


@pytest.mark.parametrize("layout", ["grouped", "per_field"])
def test_reference_layouts_select_their_frame_settings(layout):
    config = RunConfig(run_id="run-001", layout=layout)
    assert len(config.call_names()) == (14 if layout == "grouped" else 17)
    assert all(config.for_call(n).fps == 2 for n in config.call_names())


def test_overrides_name_calls_of_the_layout():
    config = RunConfig(run_id="run-001", overrides={"actions": {"fps": 4}})
    assert config.for_call("actions").fps == 4
    with pytest.raises(ValueError, match="calls of the selected layout"):
        RunConfig(run_id="run-001", overrides={"entity_kind": {"fps": 4}})
    per_field = RunConfig(
        run_id="run-001", layout="per_field", overrides={"entity_kind": {"fps": 4}}
    )
    assert per_field.for_call("entity_kind").fps == 4
    assert set(per_field.call_names()) == set(FIELD_NAMES)


def test_saved_model_metadata_does_not_control_frame_preparation():
    saved = {
        "defaults": {"provider": "openai", "model": "example-model", "fps": 3},
        "repair": {"call": {"provider": "vertex", "fps": 4}, "max_attempts": 2},
        "overrides": {"actions": {"fps": 5, "max_output_tokens": 100}},
        "destination_prefix": "/local/output",
    }
    config = RunConfig.model_validate({**_frame_settings(saved), "run_id": "test"})
    assert config.defaults.fps == 3
    assert config.repair.call.fps == 4
    assert config.for_call("actions").fps == 5
    assert "provider" not in config.defaults.model_dump()
    assert saved["defaults"]["provider"] == "openai"


@pytest.mark.parametrize(
    "settings",
    [
        {"representation": "video"},
        {"representation": "crops"},
        {"fps": 0},
        {
            "representation": "crops",
            "crop": {"x": 0.8, "y": 0, "width": 0.5, "height": 1},
        },
    ],
)
def test_unsupported_or_invalid_frame_settings_fail(settings):
    with pytest.raises(ValueError):
        RunConfig.model_validate(
            {**_frame_settings({"defaults": settings}), "run_id": "test"}
        )


def test_the_frame_cap_covers_adaptive_refinement():
    uniform = CallConfig(fps=2, refinement_fps=4, max_frames=128)
    adaptive = uniform.model_copy(update={"sampling": "adaptive"})
    assert uniform.frame_cap(60) <= uniform.max_frames
    assert adaptive.frame_cap(60) > adaptive.max_frames

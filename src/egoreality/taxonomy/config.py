"""Frame-preparation settings read from a reference experiment.

Model routing, sampling parameters and budgets for generation belong to
``egoreality.generation.config``. These settings only select and render frames.
"""

from typing import Literal, Self

from pydantic import Field, model_validator

from egoreality.taxonomy.fields import Layout, calls
from egoreality.taxonomy.records import StrictModel


class Crop(StrictModel):
    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def bounds(self) -> Self:
        if self.x + self.width > 1 or self.y + self.height > 1:
            raise ValueError("crop must lie inside frame")
        return self


class CallConfig(StrictModel):
    """Frame selection and rendering for one reference call."""

    sampling: Literal["uniform", "adaptive"] = "uniform"
    fps: float = Field(default=2, gt=0, le=60)
    refinement_fps: float = Field(default=4, gt=0, le=60)
    max_frames: int = Field(default=256, gt=0)
    representation: Literal["frames", "storyboard", "crops"] = "frames"
    max_dimension: int = Field(default=720, ge=64, le=4096)
    crop: Crop | None = None

    @model_validator(mode="after")
    def supported(self) -> Self:
        if (self.representation == "crops") != (self.crop is not None):
            raise ValueError("crops representation requires one explicit crop")
        return self

    def frame_cap(self, duration_s: float) -> int:
        """Maximum frames selected over a clip, including adaptive refinement."""
        fps = (
            max(self.fps, self.refinement_fps)
            if self.sampling == "adaptive"
            else self.fps
        )
        return int(duration_s * fps) + 1


class RepairConfig(StrictModel):
    """Additional frame settings that contributed to reference preparation."""

    call: CallConfig


class RunConfig(StrictModel):
    run_id: str = Field(pattern=r"^[a-zA-Z0-9_-]+$")
    layout: Layout = "grouped"
    defaults: CallConfig = Field(default_factory=CallConfig)
    repair: RepairConfig | None = None
    overrides: dict[str, dict[str, object]] = Field(default_factory=dict)

    def for_call(self, name: str) -> CallConfig:
        return CallConfig.model_validate(
            self.defaults.model_dump() | self.overrides.get(name, {})
        )

    def call_names(self) -> tuple[str, ...]:
        return tuple(call.name for call in calls(self.layout))

    @model_validator(mode="after")
    def validate_calls(self) -> Self:
        names = self.call_names()
        if set(self.overrides) - set(names):
            raise ValueError("overrides name calls of the selected layout")
        for name in names:
            call = self.for_call(name)
            if name in self.overrides:
                resolved = call.model_dump(mode="json")
                self.overrides[name] = {k: resolved[k] for k in self.overrides[name]}
        return self

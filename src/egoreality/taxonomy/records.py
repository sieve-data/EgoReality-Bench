"""Building blocks shared by every taxonomy record: claims, intervals, evidence.

The spec's shared subfields live here; field records are in ``models``.
"""

import hashlib
import json
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Availability(StrEnum):
    KNOWN = "known"
    UNKNOWN = "unknown"
    UNOBSERVABLE = "unobservable"
    NOT_APPLICABLE = "not_applicable"
    NOT_ANNOTATED = "not_annotated"
    OUT_OF_VOCABULARY = "out_of_vocabulary"


class Claim[T](StrictModel):
    availability: Availability
    value: T | None
    # Optional for known claims. With no reason the key is omitted from output,
    # never written as an empty string.
    reason: str | None = Field(
        default=None, exclude_if=lambda reason: reason is None or not reason.strip()
    )

    @model_validator(mode="after")
    def check_value(self) -> Self:
        if (self.availability == Availability.KNOWN) != (self.value is not None):
            raise ValueError(
                "known claims require a value; unavailable claims require null"
            )
        if self.availability != Availability.KNOWN and not (self.reason or "").strip():
            # Name the fix: the availability is right, only the reason is missing.
            raise ValueError(
                f"a {self.availability.value} claim needs a reason;"
                f" keep {self.availability.value} and add one"
            )
        if isinstance(self.value, str) and not self.value.strip():
            raise ValueError("known text claims require a nonempty value")
        return self


class Interval(StrictModel):
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.end_s <= self.start_s:
            raise ValueError("intervals are nonempty and half-open")
        return self


class Evidence(StrictModel):
    interval: Interval
    observation: NonEmptyText
    modality: Literal["rgb", "audio", "sensor", "supplied_task"] = "rgb"


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()

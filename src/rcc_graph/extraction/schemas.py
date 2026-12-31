"""The JSON shapes a local model may return. Anything else is rejected, never repaired."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Mention(StrictModel):
    label: Literal[
        "Capability", "Control", "Issue", "Responsibility", "Topic", "Product", "Employee", "Tool", "Audience"
    ]
    name: str = Field(min_length=2, max_length=150)


class TextLink(StrictModel):
    source: Mention
    predicate: Literal["USES", "PROMOTES", "ASSIGNED", "TARGETS", "AFFECTS", "MENTIONS"]
    target: Mention
    quote: str = Field(min_length=4, max_length=350)


class Passage(StrictModel):
    entities: list[Mention] = Field(max_length=8)
    relationships: list[TextLink] = Field(max_length=6)


class TextFeature(StrictModel):
    feature: str = Field(
        max_length=160,
        description="Exact contiguous span describing the change, issue or action. Empty if unknown.",
    )
    system: str = Field(max_length=100, description="Exact affected system, or empty.")

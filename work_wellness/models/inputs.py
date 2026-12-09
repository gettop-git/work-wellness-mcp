"""Pydantic models for tool inputs.

The same limits appear in two places on purpose:
- in main.py as Annotated[..., Field(...)] so they show up in the inputSchema
  the model reads (it knows the valid range before calling);
- here, where services validate again, so the business layer is safe even
  when it is called from the tracker or from tests, not only through MCP.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field, field_validator

BreakKind = Literal["stretch", "walk", "meal", "eyes", "water", "rest", "other"]


class PeriodIn(BaseModel):
    hours: int = Field(8, ge=1, le=72, description="Look-back window in hours.")
    top_n: int = Field(10, ge=1, le=25, description="Maximum apps / categories to return.")


class FocusIn(BaseModel):
    hours: int = Field(3, ge=1, le=24)


class BreakIn(BaseModel):
    kind: BreakKind = "other"
    minutes: int = Field(5, ge=1, le=180)


class MoodIn(BaseModel):
    score: int = Field(..., ge=1, le=5, description="1 = exhausted, 5 = excellent.")
    note: str = Field("", max_length=200)


class DayIn(BaseModel):
    date: dt.date | None = Field(None, description="YYYY-MM-DD; empty means today.")

    @field_validator("date", mode="before")
    @classmethod
    def _empty_is_today(cls, v):
        return None if v in ("", None) else v

    @field_validator("date")
    @classmethod
    def _not_future(cls, v: dt.date | None):
        if v is not None and v > dt.date.today():
            raise ValueError("date cannot be in the future")
        if v is not None and (dt.date.today() - v).days > 365:
            raise ValueError("date must be within the last year")
        return v

    def resolved(self, today: dt.date | None = None) -> dt.date:
        """The requested date, or `today` (the current work day) when empty."""
        return self.date or today or dt.date.today()

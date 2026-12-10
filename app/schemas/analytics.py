"""Typed analytics plan produced by the planner model (spec §9.1)."""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

TABLE_PLACEHOLDER = "`PROJECT_ID.serving.request_analytics`"


class DateRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: dt.date
    end: dt.date = Field(description="Inclusive last day")

    @model_validator(mode="after")
    def _ordered(self):
        if self.end < self.start:
            raise ValueError("end before start")
        return self


class SqlPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql: str = Field(max_length=4000)
    assumptions: list[Annotated[str, Field(max_length=200)]] = Field(
        default_factory=list, max_length=5
    )
    requested_date_range: DateRange

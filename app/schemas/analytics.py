"""Typed analytics plan produced by the planner model (spec §9.1)."""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal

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


Cell = str | int | float | bool | None


class AnalyticsResult(BaseModel):
    """Result the remote analytics agent returns over A2A (Phase 11).

    `ok` carries the validated query result; `stopped` carries only the
    user-facing explanation (out of coverage, over budget, rejected SQL).
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "stopped"]
    summary: str = Field(max_length=2000)
    columns: list[Annotated[str, Field(max_length=128)]] = Field(
        default_factory=list, max_length=50
    )
    rows: list[dict[str, Cell]] = Field(default_factory=list, max_length=100)
    sql: str = Field(default="", max_length=8000)
    snapshot_id: str = Field(default="", max_length=100)
    coverage: str = Field(default="", max_length=100)
    bytes_processed: int | None = None
    assumptions: list[Annotated[str, Field(max_length=200)]] = Field(
        default_factory=list, max_length=5
    )
    steps: list[Annotated[str, Field(max_length=64)]] = Field(
        default_factory=list, max_length=12
    )

    @model_validator(mode="after")
    def _complete(self):
        if self.status == "ok" and not (self.sql and self.snapshot_id):
            raise ValueError("ok result without sql or snapshot_id")
        if any(set(row) != set(self.columns) for row in self.rows):
            raise ValueError("row keys differ from columns")
        # Protobuf Structs do not keep key order; columns carry it.
        self.rows = [{c: row[c] for c in self.columns} for row in self.rows]
        return self

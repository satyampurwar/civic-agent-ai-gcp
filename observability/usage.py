"""Per-turn model and BigQuery usage, collected across nodes and threads.

`start_turn()` binds a mutable record to a context variable; asyncio tasks
and `asyncio.to_thread` copy the context, so nested calls add to the same
record. Outside a turn, recording is a no-op.
"""

from __future__ import annotations

import contextvars
from dataclasses import dataclass, field


@dataclass
class TurnUsage:
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    models: set[str] = field(default_factory=set)
    bq_jobs: list[str] = field(default_factory=list)
    bq_bytes_billed: int = 0

    def model_id(self) -> str | None:
        return ",".join(sorted(self.models)) or None


_current: contextvars.ContextVar[TurnUsage | None] = contextvars.ContextVar(
    "civic_turn_usage", default=None
)


def start_turn() -> TurnUsage:
    usage = TurnUsage()
    _current.set(usage)
    return usage


def record_model_usage(model: str | None, usage_metadata) -> None:
    usage = _current.get()
    if usage is None or usage_metadata is None:
        return
    usage.model_calls += 1
    usage.input_tokens += usage_metadata.prompt_token_count or 0
    usage.output_tokens += (usage_metadata.candidates_token_count or 0) + (
        usage_metadata.thoughts_token_count or 0
    )
    usage.cached_tokens += usage_metadata.cached_content_token_count or 0
    if model:
        usage.models.add(model)


def record_bigquery(job_id: str | None, bytes_billed: int | None) -> None:
    usage = _current.get()
    if usage is None:
        return
    if job_id:
        usage.bq_jobs.append(job_id)
    usage.bq_bytes_billed += bytes_billed or 0

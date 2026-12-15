"""JSON log lines for Cloud Logging with an allowlist of fields.

Cloud Run ships stdout to Cloud Logging and parses one JSON object per line:
`severity` and `message` become the entry's severity and summary, and
`logging.googleapis.com/trace` links the entry to its Cloud Trace trace.
Only allowlisted fields are written, so prompts, tokens, emails and other
personal data never reach the logs through `log_event`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys

from opentelemetry import trace

FIELDS = frozenset(
    {
        "event",
        "trace_id",
        "request_id",
        "session_hash",
        "agent_name",
        "tool_name",
        "tool_calls",
        "model_id",
        "duration_ms",
        "input_tokens",
        "output_tokens",
        "cached_tokens",
        "model_calls",
        "status",
        "error_code",
        "route",
        "citations",
        "rows",
        "query_hash",
        "bq_job_id",
        "bq_bytes_processed",
        "bq_bytes_billed",
        "snapshot_id",
        "approval_state",
        "proposal_id",
        "actor_kind",
        "run_key",
        "attempt",
        "http_method",
        "path",
        "http_status",
        "screen_stage",
        "screen_outcome",
        "screen_filters",
        "a2a_task_id",
        "a2a_state",
    }
)
MAX_MESSAGE_CHARS = 500
MAX_VALUE_CHARS = 200
_EXTRA = "civic_fields"


def session_hash(session_id: str | None) -> str | None:
    if not session_id:
        return None
    return hashlib.sha256(session_id.encode()).hexdigest()[:16]


def _clean(value):
    if isinstance(value, bool | int | float) or value is None:
        return value
    if isinstance(value, list | tuple):
        return [_clean(v) for v in value[:20]]
    return str(value)[:MAX_VALUE_CHARS]


def log_event(
    logger: logging.Logger, event: str, level: int = logging.INFO, **fields
) -> None:
    """Log one structured event; fields outside FIELDS are dropped."""
    kept = {k: _clean(v) for k, v in fields.items() if k in FIELDS and v is not None}
    logger.log(level, event, extra={_EXTRA: {"event": event, **kept}})


class JsonFormatter(logging.Formatter):
    def __init__(self, project: str | None):
        super().__init__()
        self.project = project
        self.revision = os.environ.get("K_REVISION")

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "severity": record.levelname,
            "message": record.getMessage()[:MAX_MESSAGE_CHARS],
            "logger": record.name,
        }
        entry.update(getattr(record, _EXTRA, {}))
        if self.revision:
            entry["revision"] = self.revision
        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            trace_id = format(context.trace_id, "032x")
            entry.setdefault("trace_id", trace_id)
            if self.project:
                entry["logging.googleapis.com/trace"] = (
                    f"projects/{self.project}/traces/{trace_id}"
                )
                entry["logging.googleapis.com/spanId"] = format(context.span_id, "016x")
                entry["logging.googleapis.com/trace_sampled"] = bool(
                    context.trace_flags.sampled
                )
        if record.exc_info:
            entry["error_type"] = record.exc_info[0].__name__
            entry["stack_trace"] = self.formatException(record.exc_info)[-2000:]
        return json.dumps(entry, default=str)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = f"{record.levelname} {record.name}: {record.getMessage()}"
        fields = getattr(record, _EXTRA, {})
        if fields:
            line += " " + " ".join(
                f"{k}={v}" for k, v in fields.items() if k != "event"
            )
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


def setup_logging() -> None:
    """JSON on Cloud Run (or LOG_FORMAT=json), readable text locally."""
    use_json = os.environ.get(
        "LOG_FORMAT", "json" if os.environ.get("K_SERVICE") else "text"
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        JsonFormatter(os.environ.get("GOOGLE_CLOUD_PROJECT"))
        if use_json == "json"
        else TextFormatter()
    )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
    logging.getLogger("uvicorn.access").disabled = True

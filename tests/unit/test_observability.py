"""Structured logs, trace correlation and per-turn usage."""

import json
import logging

from opentelemetry import propagate, trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

from observability import log_event, server_span, session_hash, setup_tracing
from observability.logs import JsonFormatter
from observability.usage import record_bigquery, record_model_usage, start_turn

TRACE_ID = 0x4BF92F3577B34DA6A3CE929D0E0E4736
SPAN_ID = 0x00F067AA0BA902B7
TRACEPARENT = f"00-{TRACE_ID:032x}-{SPAN_ID:016x}-01"


def formatted(project="demo-project", **fields) -> dict:
    logger = logging.getLogger("civic.test")
    logger.setLevel(logging.INFO)
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    logger.addHandler(handler)
    try:
        log_event(logger, "chat_turn", **fields)
    finally:
        logger.removeHandler(handler)
    return json.loads(JsonFormatter(project).format(records[0]))


def test_only_allowlisted_fields_are_written():
    entry = formatted(
        route="knowledge",
        input_tokens=120,
        email="person@example.com",
        prompt="my secret question",
        authorization="Bearer abc",
    )
    assert entry["event"] == "chat_turn" and entry["severity"] == "INFO"
    assert entry["route"] == "knowledge" and entry["input_tokens"] == 120
    text = json.dumps(entry)
    assert "person@example.com" not in text and "secret" not in text
    assert "Bearer" not in text


def test_long_values_are_truncated():
    entry = formatted(error_code="x" * 1000, tool_calls=["a"] * 50)
    assert len(entry["error_code"]) == 200 and len(entry["tool_calls"]) == 20


def test_log_lines_carry_the_cloud_trace_fields():
    context = SpanContext(TRACE_ID, SPAN_ID, is_remote=False, trace_flags=TraceFlags(1))
    with trace.use_span(NonRecordingSpan(context)):
        entry = formatted()
    assert entry["trace_id"] == f"{TRACE_ID:032x}"
    assert entry["logging.googleapis.com/trace"] == (
        f"projects/demo-project/traces/{TRACE_ID:032x}"
    )
    assert entry["logging.googleapis.com/spanId"] == f"{SPAN_ID:016x}"
    assert entry["logging.googleapis.com/trace_sampled"] is True


def test_no_trace_fields_outside_a_span():
    entry = formatted()
    assert "logging.googleapis.com/trace" not in entry and "trace_id" not in entry


def test_server_span_continues_an_incoming_traceparent():
    with server_span({"traceparent": TRACEPARENT}, "POST /chat") as trace_id:
        assert trace_id == f"{TRACE_ID:032x}"
        current = trace.get_current_span().get_span_context()
        assert current.trace_id == TRACE_ID


def test_server_span_without_header_still_has_a_trace_id():
    with server_span({}, "POST /chat") as trace_id:
        assert len(trace_id) == 32 and int(trace_id, 16)


def test_outgoing_calls_carry_the_same_trace():
    tracer = TracerProvider().get_tracer("test")
    parent = propagate.extract({"traceparent": TRACEPARENT})
    with tracer.start_as_current_span("POST /chat", context=parent):
        headers: dict[str, str] = {}
        propagate.inject(headers)
    assert headers["traceparent"].split("-")[1] == f"{TRACE_ID:032x}"


def test_tracing_is_off_by_default_and_never_captures_content(monkeypatch):
    monkeypatch.delenv("TRACE_EXPORT", raising=False)
    monkeypatch.delenv("ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS", raising=False)
    monkeypatch.delenv(
        "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT", raising=False
    )
    assert setup_tracing("civic-test") is False
    import os

    assert os.environ["ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"] == "false"
    assert os.environ["OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"] == "false"


def test_usage_adds_up_within_a_turn_only():
    class Usage:
        prompt_token_count = 100
        candidates_token_count = 20
        thoughts_token_count = 5
        cached_content_token_count = 40

    record_model_usage("m", Usage())
    usage = start_turn()
    record_model_usage("gemini-a", Usage())
    record_model_usage("gemini-b", Usage())
    record_bigquery("job-1", 10_485_760)
    assert (usage.model_calls, usage.input_tokens, usage.output_tokens) == (2, 200, 50)
    assert usage.cached_tokens == 80 and usage.model_id() == "gemini-a,gemini-b"
    assert usage.bq_jobs == ["job-1"] and usage.bq_bytes_billed == 10_485_760


def test_session_hash_is_stable_and_not_the_id():
    assert session_hash("abc") == session_hash("abc") != "abc"
    assert len(session_hash("abc")) == 16 and session_hash(None) is None

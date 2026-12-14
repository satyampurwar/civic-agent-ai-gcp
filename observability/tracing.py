"""OpenTelemetry tracing to Cloud Trace with W3C `traceparent` propagation.

TRACE_EXPORT=cloud installs an SDK tracer provider that exports to Cloud
Trace; anything else leaves the no-op API provider, so local runs and tests
send nothing. httpx is instrumented once, which injects `traceparent` into
calls to civic-mcp and civic-action; ADK adds its own agent, model and tool
spans. Prompt and response content is kept out of spans.

Cloud Run throttles CPU outside requests, so a background exporter may not
run until the next request; sampled requests flush before returning.
"""

from __future__ import annotations

import contextlib
import logging
import os
import uuid
from collections.abc import Iterator, Mapping

from opentelemetry import propagate, trace

logger = logging.getLogger("civic.trace")
FLUSH_TIMEOUT_MS = 2000
_provider = None


def setup_tracing(service: str) -> bool:
    """Configure tracing once per process; returns True when exporting."""
    global _provider
    os.environ.setdefault("ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS", "false")
    os.environ.setdefault("OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT", "false")
    if _provider is not None or os.environ.get("TRACE_EXPORT") != "cloud":
        return _provider is not None

    from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

    ratio = TraceIdRatioBased(float(os.environ.get("TRACE_SAMPLE_RATIO", "0.1")))
    provider = TracerProvider(
        resource=Resource.create(
            {
                "service.name": service,
                "service.version": os.environ.get("K_REVISION", "local"),
            }
        ),
        sampler=ParentBased(root=ratio, remote_parent_not_sampled=ratio),
    )
    provider.add_span_processor(
        BatchSpanProcessor(
            CloudTraceSpanExporter(project_id=os.environ.get("GOOGLE_CLOUD_PROJECT")),
            max_export_batch_size=200,
        )
    )
    trace.set_tracer_provider(provider)
    HTTPXClientInstrumentor().instrument()
    _provider = provider
    logger.info("tracing to Cloud Trace, sample ratio %s", ratio.rate)
    return True


@contextlib.contextmanager
def server_span(headers: Mapping[str, str], name: str) -> Iterator[str]:
    """Span for one incoming request, continuing any `traceparent`; yields
    the 32-hex trace ID used in logs and responses."""
    parent = propagate.extract(headers)
    tracer = trace.get_tracer("civic")
    with tracer.start_as_current_span(
        name, context=parent, kind=trace.SpanKind.SERVER
    ) as span:
        context = span.get_span_context()
        if not context.is_valid:
            context = trace.get_current_span(parent).get_span_context()
        trace_id = (
            format(context.trace_id, "032x") if context.is_valid else uuid.uuid4().hex
        )
        yield trace_id
    if _provider is not None and span.get_span_context().trace_flags.sampled:
        _provider.force_flush(FLUSH_TIMEOUT_MS)


def set_span_attributes(**attributes) -> None:
    span = trace.get_current_span()
    for key, value in attributes.items():
        if value is not None:
            span.set_attribute(key, value)

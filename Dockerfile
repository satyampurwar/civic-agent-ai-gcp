# One image, three Cloud Run services; each service overrides the command:
#   civic-agent   python -m app.main            (default)
#   civic-mcp     python -m mcp_server.server
#   civic-action  python -m approvals.main
#   civic-analytics-a2a  python -m analytics_a2a.server  (Phase 11 experiment)
# Configuration comes only from Cloud Run environment variables and the
# attached service account; .dockerignore keeps .env and credentials out.

FROM python:3.12-slim AS build

COPY --from=ghcr.io/astral-sh/uv:0.8.13 /uv /bin/

WORKDIR /code
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

FROM python:3.12-slim

RUN useradd --create-home --uid 10001 appuser
WORKDIR /code

COPY --from=build /code/.venv /code/.venv
COPY app ./app
COPY analytics_a2a ./analytics_a2a
COPY approvals ./approvals
COPY mcp_server ./mcp_server
COPY ingestion ./ingestion
COPY observability ./observability

ENV PATH="/code/.venv/bin:$PATH" \
    PYTHONPATH=/code \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8080

USER appuser
EXPOSE 8080

CMD ["python", "-m", "app.main"]

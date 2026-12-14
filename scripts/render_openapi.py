"""Render api/openapi.yaml with a validated project ID and civic-agent URL.

Writes the gitignored api/openapi.rendered.yaml for upload as an API Gateway
config in the Console:

    uv run python scripts/render_openapi.py \
        --agent-url https://civic-agent-<PROJECT_NUMBER>.us-central1.run.app
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "api" / "openapi.yaml"
OUTPUT = ROOT / "api" / "openapi.rendered.yaml"
PROJECT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
AGENT_URL_RE = re.compile(r"^https://civic-agent-[a-z0-9-]+\.[a-z0-9-]+\.run\.app$")


def render(template: str, project_id: str, agent_url: str) -> str:
    if not PROJECT_ID_RE.match(project_id):
        raise ValueError(f"Invalid project ID: {project_id!r}")
    if not AGENT_URL_RE.match(agent_url):
        raise ValueError(f"Invalid civic-agent URL: {agent_url!r}")
    rendered = template.replace("${PROJECT_ID}", project_id).replace(
        "${AGENT_URL}", agent_url
    )
    if "${" in rendered:
        raise ValueError("Unrendered placeholder left in template")
    return rendered


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--project-id")
    parser.add_argument("--agent-url", required=True)
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env")
    project_id = args.project_id or os.environ.get("GOOGLE_CLOUD_PROJECT", "")
    try:
        OUTPUT.write_text(render(TEMPLATE.read_text(), project_id, args.agent_url))
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {OUTPUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Phase 11: deploy the read-only supervisor to Agent Runtime (ADR 0012).

Deploys `agent_runtime.agent:adk_app` from source files (no staging bucket),
runs as `civic-runtime`, and scales to zero. Creates the agent the first time
and updates it in place afterwards (found by display name). Model, snapshot,
retrieval and MCP settings are copied from the live civic-agent Cloud Run
service so both deployments answer from the same configuration. The deploy
workflow runs it with --update-only; creating the agent stays manual.

    uv run --system-certs python scripts/agent_runtime_deploy.py --dry-run
    uv run --system-certs python scripts/agent_runtime_deploy.py
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGION = "us-central1"
DISPLAY_NAME = "civic-agent-runtime"
SERVICE_ACCOUNT = "civic-runtime"
PACKAGES = ("agent_runtime", "app", "approvals", "ingestion", "observability")
REQUIREMENTS = "agent_runtime/requirements.txt"
# The managed server imports google.cloud.aiplatform at startup; it is not in
# uv.lock. This pin resolves against the lock without changing any version.
SERVER_REQUIREMENT = "google-cloud-aiplatform[agent_engines]==2.12.0"
MAX_SOURCE_BYTES = 8 * 1024 * 1024

# Copied from civic-agent so both deployments use the same model and data.
COPIED_ENV = (
    "ACTIVE_SNAPSHOT_ID",
    "BQ_LOCATION",
    "EMBEDDING_DIM",
    "EMBEDDING_MODEL",
    "GEMINI_MODEL",
    "GOOGLE_CLOUD_LOCATION",
    "GOOGLE_GENAI_USE_ENTERPRISE",
    "MAX_AGENT_STEPS",
    "MAX_QUERY_BYTES",
    "MAX_QUERY_ROWS",
    "MCP_URL",
    "SERVICE_AUTH",
    "SNAPSHOT_COVERAGE_END",
    "SNAPSHOT_COVERAGE_START",
    "VECTOR_COLLECTION",
    "VECTOR_LOCATION",
)
RUNTIME_ENV = {
    "AGENT_READ_ONLY": "true",
    "ANALYTICS_BACKEND": "local",
    "APP_ENV": "cloud",
    "GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY": "true",
}
SCALING = {
    "min_instances": 0,
    "max_instances": 1,
    "resource_limits": {"cpu": "1", "memory": "2Gi"},
    "container_concurrency": 3,
}


def runtime_env(service_env: dict[str, str]) -> dict[str, str]:
    missing = [k for k in COPIED_ENV if not service_env.get(k)]
    if missing:
        raise SystemExit(f"civic-agent is missing settings: {', '.join(missing)}")
    return {**{k: service_env[k] for k in COPIED_ENV}, **RUNTIME_ENV}


def source_files(root: Path = ROOT) -> list[str]:
    files = sorted(
        str(path.relative_to(root))
        for package in PACKAGES
        for path in (root / package).rglob("*.py")
        if "__pycache__" not in path.parts
    )
    size = sum((root / f).stat().st_size for f in files)
    if size > MAX_SOURCE_BYTES:
        raise SystemExit(f"source is {size} bytes, over the 8 MB inline limit")
    return [*files, REQUIREMENTS]


def runtime_config(
    project: str, env: dict[str, str], files: list[str], class_methods: list[dict]
) -> dict:
    return {
        "display_name": DISPLAY_NAME,
        "description": "CivicAgent read-only supervisor (Phase 11, ADR 0012)",
        "labels": {"app": "civic-agent", "phase": "11"},
        "source_packages": files,
        "entrypoint_module": "agent_runtime.agent",
        "entrypoint_object": "adk_app",
        "requirements_file": REQUIREMENTS,
        "class_methods": class_methods,
        "agent_framework": "google-adk",
        "service_account": f"{SERVICE_ACCOUNT}@{project}.iam.gserviceaccount.com",
        "env_vars": env,
        **SCALING,
    }


def civic_agent_env(project: str) -> dict[str, str]:
    out = subprocess.run(
        [
            "gcloud",
            "run",
            "services",
            "describe",
            "civic-agent",
            "--region",
            REGION,
            "--project",
            project,
            "--format=json",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    containers = json.loads(out)["spec"]["template"]["spec"]["containers"]
    return {e["name"]: e.get("value", "") for e in containers[0].get("env", [])}


def write_requirements() -> None:
    subprocess.run(
        [
            "uv",
            "export",
            "--frozen",
            "--no-dev",
            "--no-hashes",
            "--no-emit-project",
            "--quiet",
            "-o",
            REQUIREMENTS,
        ],
        check=True,
        cwd=ROOT,
    )
    with (ROOT / REQUIREMENTS).open("a") as f:
        f.write(f"{SERVER_REQUIREMENT}\n")


def commit_label() -> str:
    """The deployed commit, since the built image is kept outside the project."""
    sha = (
        os.environ.get("GITHUB_SHA")
        or subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            cwd=ROOT,
        ).stdout.strip()
    )
    return sha[:12]


def class_methods(env: dict[str, str]) -> list[dict]:
    from agentplatform._genai import _runtimes_utils

    # Importing the agent reads its settings, which CI has no .env for.
    for key, value in env.items():
        os.environ.setdefault(key, value)

    from agent_runtime.agent import adk_app

    specs = _runtimes_utils._generate_class_methods_spec_or_raise(
        agent=adk_app, operations=adk_app.register_operations()
    )
    return [_runtimes_utils._to_dict(spec) for spec in specs]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="print the config only")
    parser.add_argument(
        "--update-only",
        action="store_true",
        help="fail instead of creating the agent (the deploy workflow)",
    )
    args = parser.parse_args()

    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    os.chdir(ROOT)
    env = runtime_env(civic_agent_env(project))
    write_requirements()
    files = source_files()
    config = runtime_config(project, env, files, class_methods(env))
    config["labels"]["commit"] = commit_label()
    shown = {**config, "class_methods": [m["name"] for m in config["class_methods"]]}
    shown["source_packages"] = f"{len(files)} files"
    print(json.dumps(shown, indent=2))
    if args.dry_run:
        return 0

    import agentplatform

    client = agentplatform.Client(project=project, location=REGION)
    existing = list(
        client.runtimes.list(config={"filter": f'display_name="{DISPLAY_NAME}"'})
    )
    if len(existing) > 1:
        raise SystemExit(f"{len(existing)} agents named {DISPLAY_NAME}; expected one")
    if existing:
        name = existing[0].api_resource.name
        print(f"Updating {name} (takes a few minutes)")
        runtime = client.runtimes.update(name=name, config=config)
    elif args.update_only:
        raise SystemExit(f"No agent named {DISPLAY_NAME}; create it manually first")
    else:
        print("Creating the agent (takes a few minutes)")
        runtime = client.runtimes.create(config=config)
    print(f"Deployed: {runtime.api_resource.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

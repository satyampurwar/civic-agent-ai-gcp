"""Phase 11 Agent Runtime: read-only entry point, deploy config, timing helpers."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import agent_runtime_deploy as deploy
from scripts import agent_runtime_query as query

ROOT = Path(__file__).resolve().parents[2]
RESERVED = {
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_QUOTA_PROJECT",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "PORT",
    "K_SERVICE",
    "K_REVISION",
}


def civic_agent_env() -> dict[str, str]:
    env = {k: f"value-{k}" for k in deploy.COPIED_ENV}
    return {**env, "GOOGLE_CLOUD_PROJECT": "p", "ACTION_SERVICE_URL": "https://a"}


def test_runtime_env_copies_civic_agent_and_forces_read_only():
    env = deploy.runtime_env(civic_agent_env())
    assert env["AGENT_READ_ONLY"] == "true" and env["ANALYTICS_BACKEND"] == "local"
    assert env["MCP_URL"] == "value-MCP_URL"
    assert "ACTION_SERVICE_URL" not in env and "MODEL_ARMOR_TEMPLATE" not in env
    assert not RESERVED & env.keys()
    assert not [k for k in env if k.startswith("X_GOOGLE_")]


def test_runtime_env_refuses_missing_settings():
    service_env = civic_agent_env()
    del service_env["MCP_URL"]
    with pytest.raises(SystemExit, match="MCP_URL"):
        deploy.runtime_env(service_env)


def test_source_files_package_the_code_and_requirements_only():
    files = deploy.source_files()
    assert "agent_runtime/agent.py" in files and "app/agent.py" in files
    assert files[-1] == deploy.REQUIREMENTS
    assert not [
        f for f in files if "__pycache__" in f or f.startswith(("tests", "frontend"))
    ]


def test_requirements_add_the_server_package_to_the_lock_export(tmp_path, monkeypatch):
    def export(cmd, **kwargs):
        path = tmp_path / cmd[cmd.index("-o") + 1]
        path.parent.mkdir(parents=True)
        path.write_text("google-adk==1.0\n")

    monkeypatch.setattr(deploy, "ROOT", tmp_path)
    monkeypatch.setattr(deploy.subprocess, "run", export)
    deploy.write_requirements()
    lines = (tmp_path / deploy.REQUIREMENTS).read_text().splitlines()
    assert lines == ["google-adk==1.0", deploy.SERVER_REQUIREMENT]
    assert "==" in deploy.SERVER_REQUIREMENT


def test_config_scales_to_zero_as_the_runtime_identity():
    config = deploy.runtime_config("proj", {"A": "1"}, ["x.py"], [{"name": "q"}])
    assert config["min_instances"] == 0 and config["max_instances"] == 1
    assert config["resource_limits"] == {"cpu": "1", "memory": "2Gi"}
    assert config["service_account"] == "civic-runtime@proj.iam.gserviceaccount.com"
    assert config["agent_framework"] == "google-adk"
    assert config["entrypoint_object"] == "adk_app"
    assert "staging_bucket" not in config and "keep_alive_probe" not in config


class FakeRuntimes:
    def __init__(self, existing):
        self.existing, self.calls = existing, []

    def list(self, config):
        return self.existing

    def update(self, name, config):
        self.calls.append(("update", name, config["labels"]))
        return SimpleNamespace(api_resource=SimpleNamespace(name=name))

    def create(self, config):
        self.calls.append(("create",))
        return SimpleNamespace(api_resource=SimpleNamespace(name="new"))


def run_main(monkeypatch, existing, *argv):
    import agentplatform

    runtimes = FakeRuntimes(existing)
    monkeypatch.setattr(
        agentplatform, "Client", lambda **_: SimpleNamespace(runtimes=runtimes)
    )
    monkeypatch.setattr(deploy, "civic_agent_env", lambda project: civic_agent_env())
    monkeypatch.setattr(deploy, "write_requirements", lambda: None)
    monkeypatch.setattr(deploy, "source_files", lambda: ["x.py"])
    monkeypatch.setattr(deploy, "class_methods", lambda env: [{"name": "q"}])
    monkeypatch.setattr(deploy.os, "chdir", lambda path: None)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "proj")
    monkeypatch.setenv("GITHUB_SHA", "abcdef0123456789")
    monkeypatch.setattr(sys, "argv", ["deploy", *argv])
    return runtimes, deploy.main


def test_update_only_updates_the_existing_agent_with_its_commit(monkeypatch):
    agent = SimpleNamespace(api_resource=SimpleNamespace(name="engines/1"))
    runtimes, main = run_main(monkeypatch, [agent], "--update-only")
    assert main() == 0
    [(kind, name, labels)] = runtimes.calls
    assert (kind, name, labels["commit"]) == ("update", "engines/1", "abcdef012345")


def test_update_only_never_creates_the_agent(monkeypatch):
    runtimes, main = run_main(monkeypatch, [], "--update-only")
    with pytest.raises(SystemExit, match="create it manually"):
        main()
    assert runtimes.calls == []


def test_read_only_deployment_refuses_proposals(monkeypatch):
    from app.agents import tools

    monkeypatch.setenv("AGENT_READ_ONLY", "true")
    result = asyncio.run(
        tools.propose_mock_ticket("pothole", "5th Ave", "deep hole", tool_context=None)
    )
    assert result == {"status": "error", "message": "read_only_deployment"}


def test_entry_point_builds_an_adk_app():
    env = {**os.environ, "GEMINI_MODEL": "gemini-test", "GOOGLE_CLOUD_PROJECT": "p"}
    env.pop("ANALYTICS_BACKEND", None)
    out = subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, agent_runtime.agent as m; "
            "print(type(m.adk_app).__name__, os.environ['ANALYTICS_BACKEND'], "
            "os.environ['AGENT_READ_ONLY'])",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.split() == ["AdkApp", "local", "true"]


def test_comparison_prompts_come_from_the_eval_cases():
    prompts = query.load_prompts()
    assert [p["id"] for p in prompts] == list(query.PROMPT_IDS)
    assert all(p["question"] for p in prompts)


def test_answers_are_redacted_before_they_are_written():
    sql = "FROM `123456789012.serving.request_analytics` and `my-proj.curated.x`"
    assert query.redact(sql + " my-proj", "my-proj") == (
        "FROM `PROJECT_ID.serving.request_analytics` and "
        "`PROJECT_ID.curated.x` PROJECT_ID"
    )
    assert query.redact("Request 63577994 is Closed.", "my-proj") == (
        "Request 63577994 is Closed."
    )


def test_summary_reports_p50_p95_and_stored_sessions():
    turns = [
        {"total_ms": ms, "error": None, "session_events": 3}
        for ms in (100, 200, 300, 400)
    ] + [{"total_ms": 50, "error": "boom", "session_events": 0}]
    summary = query.summarize(turns)
    assert summary == {
        "turns": 5,
        "ok": 4,
        "p50_ms": 250,
        "p95_ms": 400,
        "max_ms": 400,
        "sessions_stored": 4,
    }
    assert query.summarize([turns[-1]]) == {"turns": 1, "ok": 0}

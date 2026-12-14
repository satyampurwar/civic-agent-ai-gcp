"""Firestore emulator fixtures.

Uses FIRESTORE_EMULATOR_HOST when it is already set; otherwise starts
`gcloud emulators firestore start` (Java 25+ on PATH) for the test session.
Each test gets its own `demo-*` project, so tests never share documents and
never reach a real Google Cloud project.
"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import time
import uuid

import httpx
import pytest

# Importing `app` builds the root agent, which reads its model from the
# environment. Emulator tests never call the model.
os.environ.setdefault("GEMINI_MODEL", "emulator-test-model")

JAVA_HOMEBREW = "/opt/homebrew/opt/openjdk/bin"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_ready(host: str, timeout_s: float = 60.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"http://{host}", timeout=1.0).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    return False


@pytest.fixture(scope="session")
def emulator_host():
    if host := os.environ.get("FIRESTORE_EMULATOR_HOST"):
        yield host
        return
    if shutil.which("gcloud") is None:
        pytest.skip("gcloud not installed")
    env = dict(os.environ)
    if os.path.isdir(JAVA_HOMEBREW):
        env["PATH"] = f"{JAVA_HOMEBREW}:{env['PATH']}"
    host = f"127.0.0.1:{_free_port()}"
    proc = subprocess.Popen(
        ["gcloud", "emulators", "firestore", "start", f"--host-port={host}"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        if not _wait_ready(host):
            pytest.skip("Firestore emulator did not start")
        os.environ["FIRESTORE_EMULATOR_HOST"] = host
        yield host
    finally:
        os.environ.pop("FIRESTORE_EMULATOR_HOST", None)
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=20)


@pytest.fixture
def emulator_project(emulator_host) -> str:
    return f"demo-{uuid.uuid4().hex[:12]}"

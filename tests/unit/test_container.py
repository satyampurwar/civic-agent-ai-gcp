"""The image must contain every first-party package the services import."""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIRST_PARTY = {p.parent.name for p in ROOT.glob("*/__init__.py")} | {
    "frontend",
    "scripts",
}


def copied_packages() -> set[str]:
    dockerfile = (ROOT / "Dockerfile").read_text()
    return set(re.findall(r"^COPY (\w+) \./\1$", dockerfile, flags=re.MULTILINE))


def imported_packages(package: str) -> set[str]:
    found = set()
    for path in (ROOT / package).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                found.add(node.module.split(".")[0])
            elif isinstance(node, ast.Import):
                found.update(alias.name.split(".")[0] for alias in node.names)
    return found & FIRST_PARTY


def test_image_copies_every_imported_first_party_package():
    copied = copied_packages()
    pending = list(copied)
    while pending:
        for package in imported_packages(pending.pop()) - copied:
            copied.add(package)
            pending.append(package)
    assert copied == copied_packages(), (
        f"missing from image: {copied - copied_packages()}"
    )


def test_dockerignore_allows_only_copied_packages():
    lines = (ROOT / ".dockerignore").read_text().splitlines()
    allowed = {line[1:].rstrip("/") for line in lines if line.startswith("!")}
    assert allowed == copied_packages() | {"pyproject.toml", "uv.lock"}

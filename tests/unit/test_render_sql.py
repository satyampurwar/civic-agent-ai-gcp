from pathlib import Path

import pytest

from scripts.render_sql import render

SQL_DIR = Path(__file__).resolve().parents[2] / "sql"


def test_substitutes_validated_identifiers():
    sql = render(
        "SELECT 1 FROM `PROJECT_ID.raw.requests_SNAPSHOT_ID`",
        "my-lab-123",
        "0123456789abcdef",
    )
    assert sql == "SELECT 1 FROM `my-lab-123.raw.requests_0123456789abcdef`"


@pytest.mark.parametrize("project_id", ["", "Bad_Project", "x; DROP TABLE t", "a" * 40])
def test_rejects_invalid_project_id(project_id):
    with pytest.raises(ValueError, match="project ID"):
        render("SELECT 1 FROM `PROJECT_ID.d.t`", project_id, None)


@pytest.mark.parametrize(
    "snapshot_id", [None, "", "abc", "0123456789ABCDEF", "x' OR 1=1 --"]
)
def test_rejects_invalid_snapshot_id_when_template_needs_it(snapshot_id):
    with pytest.raises(ValueError, match="snapshot ID"):
        render("SELECT 'SNAPSHOT_ID'", "my-lab-123", snapshot_id)


@pytest.mark.parametrize("path", sorted(SQL_DIR.rglob("*.sql")), ids=lambda p: p.name)
def test_all_templates_render_without_leftover_tokens(path):
    sql = render(path.read_text(), "my-lab-123", "0123456789abcdef")
    assert "PROJECT_ID" not in sql
    assert "SNAPSHOT_ID" not in sql

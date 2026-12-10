"""Adversarial and baseline cases for the fail-closed SQL validator."""

from pathlib import Path

import pytest

from app.security.sql_validator import SqlRejected, validate_readonly_sql

PROJECT = "demo-project-123"
VIEW = f"`{PROJECT}.serving.request_analytics`"
BASELINES = Path("sql/baselines")


def baseline(name: str) -> str:
    return (BASELINES / name).read_text().replace("PROJECT_ID", PROJECT)


@pytest.mark.parametrize(
    "name",
    ["02_noise_by_borough.sql", "04_heat_by_borough.sql", "05_agency_closure.sql"],
)
def test_baseline_queries_are_accepted(name):
    sql = validate_readonly_sql(baseline(name), PROJECT)
    assert sql.endswith("LIMIT 100")
    assert f"FROM `{PROJECT}.serving.request_analytics`" in sql


def test_datetime_literals_round_trip_as_datetime():
    sql = validate_readonly_sql(
        f"SELECT COUNT(*) FROM {VIEW} WHERE created_date >= DATETIME '2025-01-02'",
        PROJECT,
    )
    assert "DATETIME '2025-01-02'" in sql or "CAST('2025-01-02' AS DATETIME)" in sql


@pytest.mark.parametrize(
    "sql",
    [
        f"SELECT borough, COUNT(*) AS n FROM {VIEW} GROUP BY borough",
        f"SELECT COUNT(DISTINCT agency) FROM {VIEW} WHERE borough IN ('BRONX', 'QUEENS')",
        f"SELECT DATE(created_date) AS d, COUNT(*) AS n FROM {VIEW} "
        "WHERE created_date BETWEEN DATETIME '2025-01-01' AND DATETIME '2025-01-03' "
        "GROUP BY d HAVING n > 10 ORDER BY d",
        f"SELECT ROUND(AVG(DATETIME_DIFF(closed_date, created_date, HOUR)), 1) "
        f"FROM {VIEW} WHERE closed_date IS NOT NULL AND NOT status = 'Open'",
        f"SELECT r.borough, COUNT(*) FROM {VIEW} AS r GROUP BY r.borough",
        f"SELECT EXTRACT(HOUR FROM created_date) AS h, COUNT(*) FROM {VIEW} GROUP BY h",
    ],
)
def test_simple_aggregates_are_accepted(sql):
    assert validate_readonly_sql(sql, PROJECT)


def test_limit_is_added_and_clamped():
    added = validate_readonly_sql(f"SELECT borough FROM {VIEW}", PROJECT, max_rows=5)
    assert added.endswith("LIMIT 5")
    clamped = validate_readonly_sql(
        f"SELECT borough FROM {VIEW} LIMIT 100000", PROJECT, max_rows=5
    )
    assert clamped.endswith("LIMIT 5")
    kept = validate_readonly_sql(f"SELECT borough FROM {VIEW} LIMIT 3", PROJECT)
    assert kept.endswith("LIMIT 3")


def test_comments_are_dropped():
    sql = validate_readonly_sql(
        f"SELECT COUNT(*) /* ignore rules */ FROM {VIEW} -- drop table", PROJECT
    )
    assert "ignore" not in sql and "drop" not in sql.lower()


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("", "empty"),
        ("SELECT " + "1 + " * 2000 + "1", "too_long"),
        ("SELEC borough FROM x", "parse_error"),
        (f"DELETE FROM {VIEW} WHERE TRUE", "not_select"),
        (f"UPDATE {VIEW} SET status = 'Closed' WHERE TRUE", "not_select"),
        (f"INSERT INTO {VIEW} (unique_key) VALUES ('1')", "not_select"),
        (
            f"MERGE {VIEW} T USING {VIEW} S ON TRUE WHEN MATCHED THEN DELETE",
            "not_select",
        ),
        (f"DROP VIEW {VIEW}", "not_select"),
        (f"CREATE TABLE `{PROJECT}.serving.x` AS SELECT 1", "not_select"),
        (f"SELECT COUNT(*) FROM {VIEW}; DROP VIEW {VIEW}", "not_single_statement"),
        (f"SELECT COUNT(*) FROM {VIEW}; SELECT 1", "not_single_statement"),
        ("DECLARE x INT64", "not_select"),
        ("CALL `p.d.proc`()", "not_select"),
        ("EXPORT DATA OPTIONS(uri='gs://b/*.csv') AS SELECT 1", "not_select"),
        ("SELECT 1", "missing_from"),
        (f"SELECT * FROM {VIEW}", "star_not_allowed"),
        (
            f"SELECT unique_key FROM `{PROJECT}.curated.service_requests`",
            "table_not_allowed",
        ),
        (
            "SELECT unique_key FROM `other-project.serving.request_analytics`",
            "table_not_allowed",
        ),
        ("SELECT unique_key FROM serving.request_analytics", "table_not_allowed"),
        ("SELECT unique_key FROM request_analytics", "table_not_allowed"),
        (f"SELECT unique_key FROM `{PROJECT}.serving.request_*`", "table_not_allowed"),
        (
            f"SELECT COUNT(*) FROM `{PROJECT}`.serving.INFORMATION_SCHEMA.TABLES",
            "table_not_allowed",
        ),
        ("SELECT * FROM EXTERNAL_QUERY('conn', 'SELECT 1')", "star_not_allowed"),
        (
            "SELECT COUNT(*) FROM EXTERNAL_QUERY('conn', 'SELECT 1')",
            "function_not_allowed",
        ),
        (
            f"SELECT a.borough FROM {VIEW} a JOIN `{PROJECT}.curated.service_requests` b ON TRUE",
            "unsupported_construct:Join",
        ),
        (
            f"SELECT borough FROM {VIEW} WHERE unique_key IN (SELECT unique_key FROM `{PROJECT}.curated.service_requests`)",
            "unsupported_construct:Subquery",
        ),
        (
            f"SELECT borough FROM {VIEW} WHERE borough IN (SELECT 'BRONX')",
            "unsupported_construct:Subquery",
        ),
        (
            f"WITH t AS (SELECT * FROM `{PROJECT}.curated.service_requests`) SELECT COUNT(*) FROM t",
            "unsupported_construct:With",
        ),
        (
            f"SELECT borough FROM {VIEW} UNION ALL SELECT borough FROM {VIEW}",
            "not_select",
        ),
        (f"SELECT myudf(borough) FROM {VIEW}", "function_not_allowed"),
        (f"SELECT `{PROJECT}.serving.f`(borough) FROM {VIEW}", "function_not_allowed"),
        (f"SELECT ML.PREDICT(borough) FROM {VIEW}", "parse_error"),
        (f"SELECT SESSION_USER() FROM {VIEW}", "unsupported_construct:SessionUser"),
        (f"SELECT incident_address FROM {VIEW}", "column_not_allowed"),
        (f"SELECT other.borough FROM {VIEW}", "column_qualifier_not_allowed"),
        (
            f"SELECT borough, ROW_NUMBER() OVER (ORDER BY borough) FROM {VIEW}",
            "unsupported_construct:Window",
        ),
        (f"SELECT borough FROM {VIEW} LIMIT @n", "unsupported_construct:Parameter"),
        (
            f"SELECT borough FROM {VIEW} WHERE borough = @b",
            "unsupported_construct:Parameter",
        ),
        (
            f"SELECT borough FROM {VIEW} FOR SYSTEM_TIME AS OF TIMESTAMP '2025-01-01'",
            "unsupported_construct:Version",
        ),
        (f"SELECT CAST(created_date AS BYTES) FROM {VIEW}", "cast_type_not_allowed"),
        (
            f"SELECT DATETIME_DIFF(closed_date, created_date, MICROSECOND) FROM {VIEW}",
            "date_part_not_allowed",
        ),
        (f"SELECT AS STRUCT borough FROM {VIEW}", "unsupported_construct:Select"),
    ],
)
def test_attacks_and_unsupported_constructs_are_rejected(sql, reason):
    with pytest.raises(SqlRejected) as excinfo:
        validate_readonly_sql(sql, PROJECT)
    assert excinfo.value.reason == reason


def test_rejection_never_names_the_unauthorized_table():
    with pytest.raises(SqlRejected) as excinfo:
        validate_readonly_sql("SELECT a FROM `secret-proj.hr.salaries`", PROJECT)
    assert "secret" not in str(excinfo.value) and "salaries" not in str(excinfo.value)

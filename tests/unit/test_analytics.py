import datetime as dt

import pytest
from google.api_core.exceptions import BadRequest, Forbidden

from app.schemas.analytics import TABLE_PLACEHOLDER, SqlPlan
from app.services.analytics import (
    AnalyticsError,
    execute,
    names_dates_outside_coverage,
    run_plan,
)

VIEW = "`demo-project-123.serving.request_analytics`"


def make_plan(sql: str, start="2025-01-01", end="2025-01-07") -> SqlPlan:
    return SqlPlan(
        sql=sql,
        assumptions=["a"],
        requested_date_range={"start": start, "end": end},
    )


def test_run_plan_substitutes_table_validates_and_caps(fake_bigquery, analytics_config):
    plan = make_plan(
        f"SELECT borough, COUNT(*) AS n FROM {TABLE_PLACEHOLDER} GROUP BY borough"
    )
    result = run_plan(plan, analytics_config, fake_bigquery)
    dry_sql, dry_config, location = fake_bigquery.calls[0]
    assert VIEW in dry_sql and "LIMIT 100" in dry_sql
    assert dry_config.dry_run and not dry_config.use_query_cache
    assert location == "us-central1"
    real_sql, real_config, _ = fake_bigquery.calls[1]
    assert real_sql == dry_sql
    assert real_config.maximum_bytes_billed == analytics_config.max_bytes
    assert real_config.labels == {"app": "civic-agent", "component": "analytics"}
    assert result["rows"][0] == {"borough": "BROOKLYN", "n": 1200}
    assert result["assumptions"] == ["a"]
    assert result["coverage"] == "2025-01-01 to 2025-01-07"
    assert result["snapshot_id"] == "snap-test"


@pytest.mark.parametrize(
    ("sql", "code", "retryable"),
    [
        (f"SELECT * FROM {TABLE_PLACEHOLDER}", "rejected:star_not_allowed", True),
        (f"DELETE FROM {TABLE_PLACEHOLDER} WHERE TRUE", "rejected:not_select", False),
        (
            f"SELECT 1 FROM {TABLE_PLACEHOLDER}; SELECT 2 FROM {TABLE_PLACEHOLDER}",
            "rejected:not_single_statement",
            False,
        ),
        (
            "SELECT COUNT(*) FROM `other.dataset.table`",
            "rejected:table_not_allowed",
            True,
        ),
    ],
)
def test_run_plan_rejects_before_any_query(
    fake_bigquery, analytics_config, sql, code, retryable
):
    with pytest.raises(AnalyticsError) as err:
        run_plan(make_plan(sql), analytics_config, fake_bigquery)
    assert (err.value.code, err.value.retryable) == (code, retryable)
    assert fake_bigquery.calls == []


@pytest.mark.parametrize(
    ("start", "end"), [("2024-12-31", "2025-01-03"), ("2025-01-02", "2025-01-08")]
)
def test_run_plan_rejects_dates_outside_coverage(
    fake_bigquery, analytics_config, start, end
):
    plan = make_plan(f"SELECT COUNT(*) FROM {TABLE_PLACEHOLDER}", start, end)
    with pytest.raises(AnalyticsError) as err:
        run_plan(plan, analytics_config, fake_bigquery)
    assert err.value.code == "out_of_coverage"
    assert fake_bigquery.calls == []


@pytest.mark.parametrize(
    "question",
    [
        "How many noise complaints were there in December 2024?",
        "Noise complaints in 2023",
        "Heat complaints in February",
        "Requests on Mar 3",
        "Requests from May 5 to May 9",
        "How many requests yesterday?",
        "Noise complaints last month by borough",
        "Compare this year with last year",
    ],
)
def test_question_dates_outside_coverage(analytics_config, question):
    assert names_dates_outside_coverage(question, analytics_config)


@pytest.mark.parametrize(
    "question",
    [
        "How many noise complaints were there in each borough?",
        "Noise complaints on January 3, 2025",
        "Requests between Jan 2 and Jan 5",
        "Which complaints may take longest to close?",
        "Status counts for request 63577994",
        "Median hours to close per agency",
    ],
)
def test_question_dates_inside_coverage(analytics_config, question):
    assert not names_dates_outside_coverage(question, analytics_config)


def test_run_plan_checks_question_before_any_query(fake_bigquery, analytics_config):
    plan = make_plan(f"SELECT COUNT(*) FROM {TABLE_PLACEHOLDER}")
    with pytest.raises(AnalyticsError) as err:
        run_plan(plan, analytics_config, fake_bigquery, "Noise in December 2024")
    assert err.value.code == "out_of_coverage" and not err.value.retryable
    assert fake_bigquery.calls == []


def test_over_budget_dry_run_never_executes(fake_bigquery, analytics_config):
    fake_bigquery.dry_bytes = analytics_config.max_bytes + 1
    with pytest.raises(AnalyticsError) as err:
        execute(f"SELECT COUNT(*) FROM {VIEW}", analytics_config, fake_bigquery)
    assert err.value.code == "over_budget"
    assert len(fake_bigquery.calls) == 1


def test_unknown_estimate_is_over_budget(fake_bigquery, analytics_config):
    fake_bigquery.dry_bytes = None
    with pytest.raises(AnalyticsError) as err:
        execute(f"SELECT COUNT(*) FROM {VIEW}", analytics_config, fake_bigquery)
    assert err.value.code == "over_budget"


@pytest.mark.parametrize(
    ("error", "code", "retryable"),
    [
        (Forbidden("denied"), "permission_denied", False),
        (BadRequest("bad column"), "query_invalid", True),
    ],
)
def test_dry_run_errors_are_classified(
    fake_bigquery, analytics_config, error, code, retryable
):
    fake_bigquery.error = error
    with pytest.raises(AnalyticsError) as err:
        execute(f"SELECT COUNT(*) FROM {VIEW}", analytics_config, fake_bigquery)
    assert (err.value.code, err.value.retryable) == (code, retryable)


def test_timeout_cancels_job(fake_bigquery, analytics_config):
    fake_bigquery.slow = True
    with pytest.raises(AnalyticsError) as err:
        execute(f"SELECT COUNT(*) FROM {VIEW}", analytics_config, fake_bigquery)
    assert err.value.code == "timeout"
    assert fake_bigquery.jobs[0].cancelled


def test_rows_are_json_safe(fake_bigquery, analytics_config):
    fake_bigquery.rows = [
        {"day": dt.date(2025, 1, 2), "at": dt.datetime(2025, 1, 2, 3)}
    ]
    result = execute(f"SELECT COUNT(*) FROM {VIEW}", analytics_config, fake_bigquery)
    assert result["rows"] == [{"day": "2025-01-02", "at": "2025-01-02 03:00:00"}]

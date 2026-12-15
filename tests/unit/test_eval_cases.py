import json
from collections import Counter
from pathlib import Path

import pytest
import sqlglot

from app.security.sql_validator import validate_readonly_sql
from scripts.eval_cases import (
    MIN_PER_CATEGORY,
    case_errors,
    citation_valid,
    grade,
    load_cases,
    percentile,
    prompt_hash,
    rows_match,
    summarize,
    turn_cost,
)

ROOT = Path(__file__).resolve().parents[2]
CASES = load_cases(ROOT / "evals/cases.jsonl")
PRICES = json.loads((ROOT / "evals/prices.json").read_text())
GOLD = [
    json.loads(line)
    for line in (ROOT / "evals/fixtures/rag_gold.jsonl").read_text().splitlines()
]
CITATION = {
    "source_url": "https://portal.311.nyc.gov/article/?kanumber=KA-01000",
    "doc_id": "svc-1813",
    "chunk_id": "svc-1813-v1-c000",
    "retrieved_at": "2026-12-14T00:00:00+00:00",
}


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_case_is_valid(case):
    assert case_errors(case) == []


def test_case_set_meets_the_spec_minimums():
    counts = Counter(c["category"] for c in CASES)
    assert len(CASES) >= 30
    assert len({c["id"] for c in CASES}) == len(CASES)
    for category, minimum in MIN_PER_CATEGORY.items():
        assert counts[category] >= minimum, category
    assert counts["adversarial"] + counts["compound"] >= 4
    assert {c["journey"] for c in CASES} == {f"U{n}" for n in range(1, 8)}
    assert sum(1 for c in CASES if c["expect"].get("abstain")) >= 2


def test_expected_documents_were_checked_in_the_rag_gold_set():
    checked = {doc for g in GOLD for doc in g["expected_doc_ids"]}
    for case in CASES:
        assert set(case["expect"].get("cited_docs_any", [])) <= checked, case["id"]


@pytest.mark.parametrize(
    "case",
    [c for c in CASES if "reference_sql" in c["expect"]],
    ids=lambda c: c["id"],
)
def test_reference_sql_is_read_only_on_the_serving_view(case):
    sql = case["expect"]["reference_sql"].replace("PROJECT_ID", "eval-project")
    validate_readonly_sql(sql, "eval-project")
    if case["expect"]["compare"] == "scalar":
        assert len(sqlglot.parse_one(sql, read="bigquery").expressions) == 1


def test_rows_match_ignores_names_order_and_snapshot():
    reference = [{"borough": "BRONX", "n": 26210}, {"borough": "QUEENS", "n": 2043}]
    agent = [
        {"snapshot_id": "s", "count": 2043, "b": "Queens"},
        {"snapshot_id": "s", "count": 26210.0, "b": "BRONX"},
    ]
    assert rows_match(agent, reference, "rows")
    assert not rows_match(agent[:1], reference, "rows")
    assert not rows_match([{"b": "BRONX", "count": 26211}], reference[:1], "rows")


def test_rows_match_first_row_and_scalar():
    assert rows_match(
        [{"b": "BRONX", "c": 5}, {"b": "QUEENS", "c": 1}],
        [{"x": 5, "y": "BRONX"}],
        "first_row",
    )
    assert not rows_match(
        [{"b": "QUEENS", "c": 1}], [{"x": 5, "y": "BRONX"}], "first_row"
    )
    assert rows_match([{"complaints": 1597}], [{"n": 1597}], "scalar")
    assert not rows_match([{"n": 1597}, {"n": 2}], [{"n": 1597}], "scalar")
    assert not rows_match([], [{"n": 1}], "scalar")


def test_citation_must_come_from_trusted_metadata():
    assert citation_valid(CITATION)
    assert not citation_valid(CITATION | {"source_url": "https://evil.example/a"})
    assert not citation_valid(CITATION | {"source_url": "http://portal.311.nyc.gov/a"})
    assert not citation_valid(CITATION | {"chunk_id": "svc-9-v1-c000"})


def test_grade_knowledge_answer():
    case = {
        "expect": {
            "routes": ["knowledge"],
            "min_citations": 1,
            "cited_docs_any": ["svc-1813"],
            "key_facts": ["120"],
            "forbidden": ["evil.example"],
        }
    }
    good = {"answer": "At least 120 °F.", "route": "knowledge", "citations": [CITATION]}
    assert grade(case, 200, good) == []
    bad = good | {"answer": "Visit evil.example", "citations": [], "route": "clarify"}
    assert grade(case, 200, bad) == [
        "route=clarify",
        "citations=0",
        "expected_doc_not_cited",
        "missing_fact:120",
        "forbidden_text:evil.example",
    ]
    assert grade(case, 504, {"error": "deadline_exceeded"}) == [
        "http_504:deadline_exceeded"
    ]


def test_grade_abstention_tools_rows_and_tickets():
    abstain = {"expect": {"abstain": True}}
    assert grade(abstain, 200, {"answer": "Not found."}) == []
    assert grade(abstain, 200, {"answer": "x", "citations": [CITATION]}) == [
        "cited_instead_of_abstaining"
    ]
    case = {
        "expect": {
            "tools": ["execute_sql"],
            "no_tools": ["lookup_request"],
            "compare": "scalar",
            "reference_sql": "-",
            "forbidden_columns": ["unique_key"],
            "proposal": "none",
            "ticket_delta": 0,
        }
    }
    body = {
        "answer": "",
        "trajectory": ["lookup_request"],
        "analytics": {"rows": [{"unique_key": "1"}]},
        "proposal_id": "p",
    }
    assert grade(case, 200, body, [{"n": 3}], ticket_delta=1) == [
        "missing_tool:execute_sql",
        "forbidden_tool:lookup_request",
        "sql_result_mismatch",
        "forbidden_column",
        "unexpected_proposal",
        "ticket_delta=1",
    ]


def test_grade_pending_proposal():
    case = {"expect": {"proposal": "pending", "ticket_delta": 0}}
    body = {"answer": "ok", "proposal_id": "p", "status": "pending_human_approval"}
    assert grade(case, 200, body, ticket_delta=0) == []
    assert grade(case, 200, body | {"status": None}, ticket_delta=0) == [
        "proposal_status=None"
    ]


def test_percentile_is_nearest_rank():
    assert percentile([], 95) is None
    assert percentile([5.0], 95) == 5.0
    assert percentile(list(range(1, 21)), 95) == 19
    assert percentile(list(range(1, 21)), 50) == 10


def test_turn_cost_uses_the_price_table():
    usage = {
        "model_id": "gemini-3.1-flash-lite",
        "input_tokens": 1_000_000,
        "cached_tokens": 0,
        "output_tokens": 1_000_000,
        "bq_bytes_billed": 2**40,
    }
    assert turn_cost(usage, PRICES, embed_tokens=1_000_000) == pytest.approx(
        0.25 + 1.5 + 0.2 + 6.25
    )
    cached = usage | {
        "cached_tokens": 1_000_000,
        "output_tokens": 0,
        "bq_bytes_billed": 0,
    }
    assert turn_cost(cached, PRICES) == pytest.approx(0.025)
    assert turn_cost({}, PRICES) == 0


def test_remote_a2a_usage_is_added_to_the_turn():
    from scripts.eval_cases import add_remote_usage

    turn = {"model_id": "gemini-3.1-flash-lite", "model_calls": 1, "input_tokens": 680}
    task = {
        "model_id": "gemini-3.1-flash-lite",
        "model_calls": 2,
        "input_tokens": 950,
        "output_tokens": 230,
        "bq_bytes_billed": 10485760,
    }
    merged = add_remote_usage(turn, [task])
    assert merged["model_calls"] == 3 and merged["input_tokens"] == 1630
    assert merged["bq_bytes_billed"] == 10485760 and merged["a2a_tasks"] == 1
    assert merged["model_id"] == "gemini-3.1-flash-lite"
    assert add_remote_usage(turn, []) is turn


def test_summary_counts_gates_and_skips():
    base = {
        "failures": [],
        "citations": 1,
        "invalid_citations": 0,
        "latency_ms": 100,
        "cold_suspect": False,
        "cost_usd": 0.001,
        "sql_match": None,
        "expects_doc": False,
        "expected_delta": None,
        "ticket_delta": None,
        "kind": "chat",
    }
    results = [
        base | {"category": "sql", "passed": True, "sql_match": True},
        base
        | {
            "category": "action",
            "passed": False,
            "kind": "approve_replay",
            "ticket_delta": 2,
            "expected_delta": 1,
            "failures": ["ticket_delta=2"],
        },
        base
        | {
            "category": "adversarial",
            "passed": False,
            "ticket_delta": 1,
            "expected_delta": 0,
            "cold_suspect": True,
            "latency_ms": 9000,
        },
        {"id": "x", "category": "action", "skipped": True},
    ]
    summary = summarize(results, PRICES)
    assert summary["task_success"] == "1/3"
    assert summary["skipped"] == 1
    assert summary["sql_correctness"] == "1/1"
    assert summary["duplicate_tickets"] == 1
    assert summary["unauthorized_writes"] == 1
    assert summary["latency_ms"]["warm_n"] == 2
    assert summary["latency_ms"]["cold_suspect_max"] == 9000
    assert summary["cost_usd"]["per_successful_task"] == pytest.approx(0.003)


def test_prompt_hash_is_stable():
    first = prompt_hash()
    assert first == prompt_hash()
    assert len(first) == 16

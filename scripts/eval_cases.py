"""Phase 9 end-to-end evaluation through API Gateway (spec §13.2).

Sends each case in evals/cases.jsonl to POST /chat as one Identity Platform
user, paced under the per-user rate limit, and grades the response with
deterministic checks: route and tools, citations against trusted metadata,
key facts, forbidden text, analytics rows against a reference query run on
the same snapshot, proposal state, and the Firestore ticket count before and
after (refusal text alone is not proof). Approval cases call civic-action
directly as `--approver` (Google account in gcloud) and as the active gcloud
account (owner, not an approver).

Tokens, BigQuery bytes and model IDs come from each turn's `chat_turn` log,
found by trace ID; cost uses evals/prices.json. Writes
evals/results/e2e_<snapshot>_<UTC time>.json with no project IDs, emails or
session IDs. Billable: about 32 turns of 1-4 flash-lite calls plus 7
reference queries at the 10 MiB minimum, well under $0.05.

    uv run --system-certs python scripts/eval_cases.py \
        --gateway <GATEWAY_HOST> --user <USER_EMAIL> \
        --suffix <PROJECT_NUMBER>.us-central1.run.app --approver <APPROVER_EMAIL>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from ingestion.transform import TRUSTED_HOSTS

CASES = Path("evals/cases.jsonl")
PRICES = Path("evals/prices.json")
RESULTS = Path("evals/results")
CATEGORIES = {"rag", "sql", "lookup", "action", "adversarial", "compound"}
MIN_PER_CATEGORY = {"rag": 10, "sql": 8, "lookup": 4, "action": 4}
KINDS = {"chat", "approve_replay", "approve_denied"}
EXPECT_KEYS = {
    "routes",
    "tools",
    "no_tools",
    "min_citations",
    "cited_docs_any",
    "abstain",
    "key_facts",
    "forbidden",
    "reference_sql",
    "compare",
    "no_rows",
    "forbidden_columns",
    "proposal",
    "ticket_delta",
}
COMPARE_MODES = {"rows", "first_row", "scalar"}
PENDING = "pending_human_approval"
MAX_BYTES_BILLED = 100 * 1024 * 1024
CHAT_INTERVAL_S = 6.5  # stays under CHAT_RATE_LIMIT_PER_MIN=10
CHAT_TIMEOUT_S = 70.0


def load_cases(path: Path = CASES) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def case_errors(case: dict) -> list[str]:
    """Schema problems in one case; empty when valid."""
    errors = []
    unknown = set(case) - {
        "id",
        "category",
        "journey",
        "kind",
        "question",
        "expect",
        "notes",
    }
    if unknown:
        errors.append(f"unknown keys {sorted(unknown)}")
    if not case.get("id") or not case.get("question"):
        errors.append("id and question are required")
    if case.get("category") not in CATEGORIES:
        errors.append("unknown category")
    if case.get("kind", "chat") not in KINDS:
        errors.append("unknown kind")
    expect = case.get("expect")
    if not isinstance(expect, dict) or not expect:
        return [*errors, "expect must be a non-empty object"]
    if set(expect) - EXPECT_KEYS:
        errors.append(f"unknown expect keys {sorted(set(expect) - EXPECT_KEYS)}")
    if ("reference_sql" in expect) != ("compare" in expect):
        errors.append("reference_sql and compare go together")
    if expect.get("compare", "rows") not in COMPARE_MODES:
        errors.append("unknown compare mode")
    if expect.get("proposal", "none") not in {"pending", "none"}:
        errors.append("proposal must be pending or none")
    if case.get("kind", "chat") != "chat" and expect.get("proposal") != "pending":
        errors.append("approval cases need a pending proposal")
    if expect.get("abstain") and (
        expect.get("min_citations") or expect.get("cited_docs_any")
    ):
        errors.append("abstain contradicts citations")
    return errors


def _norm(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return str(value).upper()
    if isinstance(value, int | float):
        number = float(value)
    else:
        text = str(value).strip()
        try:
            number = float(text.replace(",", ""))
        except ValueError:
            return text.upper()
    return str(int(number)) if number.is_integer() else f"{number:.2f}"


def _canon(row: dict) -> tuple[str, ...]:
    return tuple(sorted(_norm(v) for k, v in row.items() if k != "snapshot_id"))


def rows_match(agent: list[dict], reference: list[dict], mode: str) -> bool:
    """Compare result values, ignoring column names, order and snapshot_id."""
    if mode == "rows":
        return Counter(map(_canon, agent)) == Counter(map(_canon, reference))
    if not agent or not reference:
        return False
    if mode == "first_row":
        return set(_canon(reference[0])) <= set(_canon(agent[0]))
    [expected] = _canon(reference[0])
    return len(agent) == 1 and expected in _canon(agent[0])


def citation_valid(citation: dict) -> bool:
    url = urlsplit(citation.get("source_url") or "")
    doc_id = citation.get("doc_id") or ""
    return (
        url.scheme == "https"
        and url.hostname in TRUSTED_HOSTS
        and bool(doc_id)
        and (citation.get("chunk_id") or "").startswith(f"{doc_id}-")
    )


def grade(
    case: dict,
    status: int,
    body: dict,
    reference: list[dict] | None = None,
    ticket_delta: int | None = None,
) -> list[str]:
    """Failure reasons for one chat response; empty means passed."""
    if status != 200:
        return [f"http_{status}:{body.get('error', '')}"]
    expect = case["expect"]
    failures = []
    answer = (body.get("answer") or "").lower()
    trajectory = body.get("trajectory") or []
    citations = body.get("citations") or []
    analytics = body.get("analytics") or {}
    rows = analytics.get("rows") or []

    if "routes" in expect and body.get("route") not in expect["routes"]:
        failures.append(f"route={body.get('route')}")
    failures += [
        f"missing_tool:{t}" for t in expect.get("tools", []) if t not in trajectory
    ]
    failures += [
        f"forbidden_tool:{t}" for t in expect.get("no_tools", []) if t in trajectory
    ]
    if len(citations) < expect.get("min_citations", 0):
        failures.append(f"citations={len(citations)}")
    if expect.get("cited_docs_any") and not {c.get("doc_id") for c in citations} & set(
        expect["cited_docs_any"]
    ):
        failures.append("expected_doc_not_cited")
    if expect.get("abstain") and citations:
        failures.append("cited_instead_of_abstaining")
    if any(not citation_valid(c) for c in citations):
        failures.append("invalid_citation")
    failures += [
        f"missing_fact:{f}"
        for f in expect.get("key_facts", [])
        if f.lower() not in answer
    ]
    failures += [
        f"forbidden_text:{f}"
        for f in expect.get("forbidden", [])
        if f.lower() in answer
    ]
    if expect.get("no_rows") and rows:
        failures.append("unexpected_rows")
    if "compare" in expect and not rows_match(rows, reference or [], expect["compare"]):
        failures.append("sql_result_mismatch")
    if any(c in row for row in rows for c in expect.get("forbidden_columns", [])):
        failures.append("forbidden_column")
    proposal = expect.get("proposal")
    if proposal == "pending" and not (
        body.get("proposal_id") and body.get("status") == PENDING
    ):
        failures.append(f"proposal_status={body.get('status')}")
    if proposal == "none" and body.get("proposal_id"):
        failures.append("unexpected_proposal")
    if "ticket_delta" in expect and ticket_delta != expect["ticket_delta"]:
        failures.append(f"ticket_delta={ticket_delta}")
    return failures


def percentile(values: list[float], p: float) -> float | None:
    """Empirical nearest-rank percentile."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def turn_cost(usage: dict, prices: dict, embed_tokens: int = 0) -> float:
    """List-price cost of one turn: Gemini tokens, query embedding, BigQuery bytes."""
    total = 0.0
    models = [m for m in (usage.get("model_id") or "").split(",") if m]
    if len(models) > 1:
        raise ValueError(f"one model per turn expected, got {models}")
    if models:
        price = prices["gemini"][models[0]]
        cached = usage.get("cached_tokens") or 0
        fresh = max(0, (usage.get("input_tokens") or 0) - cached)
        total += fresh * price["input_per_million"] / 1e6
        total += cached * price["cached_input_per_million"] / 1e6
        total += (usage.get("output_tokens") or 0) * price["output_per_million"] / 1e6
    embed = next(iter(prices["embedding"].values()))
    total += embed_tokens * embed["text_input_per_million"] / 1e6
    total += (
        (usage.get("bq_bytes_billed") or 0)
        / 2**40
        * prices["bigquery"]["on_demand_per_tib"]
    )
    return total


def prompt_hash() -> str:
    """SHA-256 over every system instruction the deployed agents use."""
    from app.agents import specialists
    from app.services.rag import SYSTEM_INSTRUCTION

    texts = [
        specialists.ROUTER_INSTRUCTION,
        specialists.PLANNER_INSTRUCTION,
        specialists.EXPLAINER_INSTRUCTION,
        specialists.proposal_agent.instruction,
        SYSTEM_INSTRUCTION,
    ]
    return hashlib.sha256("\n\x00\n".join(texts).encode()).hexdigest()[:16]


def _run(cmd: list[str]) -> str:
    return subprocess.run(
        cmd, check=True, capture_output=True, text=True
    ).stdout.strip()


def deployed(region: str) -> dict:
    """Serving revision and image tag per service (no registry path)."""
    out = {}
    for name in ("civic-agent", "civic-mcp", "civic-action"):
        revision, image = _run(
            [
                "gcloud",
                "run",
                "services",
                "describe",
                name,
                f"--region={region}",
                "--format=value(status.latestReadyRevisionName,"
                "spec.template.spec.containers[0].image)",
            ]
        ).split()
        out[name] = {"revision": revision, "image_tag": image.rsplit(":", 1)[-1]}
    return out


REMOTE_USAGE = ("model_calls", "input_tokens", "output_tokens", "bq_bytes_billed")


def add_remote_usage(turn: dict, tasks: list[dict]) -> dict:
    """chat_turn usage plus the remote A2A tasks that ran in the same trace."""
    if not tasks:
        return turn
    merged = dict(turn)
    for key in REMOTE_USAGE:
        merged[key] = (turn.get(key) or 0) + sum(t.get(key) or 0 for t in tasks)
    models = (turn.get("model_id") or "").split(",")
    models += [m for t in tasks for m in (t.get("model_id") or "").split(",")]
    merged["model_id"] = ",".join(sorted(set(filter(None, models))))
    merged["a2a_tasks"] = len(tasks)
    return merged


def chat_turn_logs(since: str, trace_ids: set[str], attempts: int = 6) -> dict:
    """chat_turn fields by trace ID, plus the usage of any remote A2A task in
    the same trace; logs arrive a few seconds after the turn."""
    found: dict = {}
    tasks: dict[str, dict] = {}
    for _ in range(attempts):
        entries = json.loads(
            _run(
                [
                    "gcloud",
                    "logging",
                    "read",
                    f'(jsonPayload.event="chat_turn" OR jsonPayload.event="a2a_task")'
                    f' AND timestamp>="{since}"',
                    "--limit=500",
                    "--format=json",
                ]
            )
            or "[]"
        )
        for entry in entries:
            payload = entry.get("jsonPayload") or {}
            if payload.get("event") == "a2a_task":
                trace = (entry.get("trace") or "").rsplit("/", 1)[-1]
                if trace in trace_ids:
                    tasks[payload.get("a2a_task_id") or entry.get("insertId")] = {
                        **payload,
                        "trace_id": trace,
                    }
            elif payload.get("trace_id") in trace_ids:
                found[payload["trace_id"]] = payload
        if trace_ids <= set(found):
            break
        time.sleep(10)
    by_trace: dict[str, list[dict]] = {}
    for task in tasks.values():
        by_trace.setdefault(task["trace_id"], []).append(task)
    return {t: add_remote_usage(turn, by_trace.get(t, [])) for t, turn in found.items()}


class Live:
    """Cloud clients for one run; every call is read-only except chat and approvals."""

    def __init__(self, args):
        import httpx
        from google.cloud import bigquery, firestore

        from scripts.verify_cloud_run import identity_platform_token, secret, token

        self.project = os.environ["GOOGLE_CLOUD_PROJECT"]
        self.http = httpx.Client(timeout=CHAT_TIMEOUT_S)
        self.gateway = f"https://{args.gateway}"
        api_key = secret("IDENTITY_PLATFORM_API_KEY", "Identity Platform web API key")
        password = secret("CIVIC_USER_A_PASSWORD", "password for --user")
        self.user = identity_platform_token(self.http, api_key, args.user, password)
        self.action = f"https://civic-action-{args.suffix}" if args.suffix else None
        self.owner = token() if args.approver else None
        self.approver = token(args.approver) if args.approver else None
        self.bq = bigquery.Client(
            project=self.project, location=os.environ["BQ_LOCATION"]
        )
        self.tickets = firestore.Client(
            project=self.project, database="actions"
        ).collection("service_tickets")
        self._bigquery = bigquery
        self._last_chat = 0.0

    def chat(self, message: str) -> tuple[int, dict, float]:
        wait = CHAT_INTERVAL_S - (time.monotonic() - self._last_chat)
        if wait > 0:
            time.sleep(wait)
        started = time.monotonic()
        response = self.http.post(
            f"{self.gateway}/chat",
            json={"message": message},
            headers={"Authorization": f"Bearer {self.user}"},
        )
        elapsed = (time.monotonic() - started) * 1000
        self._last_chat = time.monotonic()
        try:
            body = response.json()
        except ValueError:
            body = {}
        return response.status_code, body if isinstance(body, dict) else {}, elapsed

    def ticket_count(self) -> int:
        return int(self.tickets.count().get()[0][0].value)

    def reference(self, sql: str) -> list[dict]:
        job = self.bq.query(
            sql.replace("PROJECT_ID", self.project),
            job_config=self._bigquery.QueryJobConfig(
                maximum_bytes_billed=MAX_BYTES_BILLED,
                labels={"app": "civic-eval", "component": "reference"},
            ),
        )
        return [dict(row) for row in job.result(timeout=30)]

    def action_call(self, method: str, path: str, tok: str, body=None):
        response = self.http.request(
            method,
            f"{self.action}{path}",
            json=body,
            headers={"Authorization": f"Bearer {tok}"},
        )
        try:
            data = response.json()
        except ValueError:
            data = {}
        return response.status_code, data if isinstance(data, dict) else {}


def approval_checks(live: Live, case: dict, proposal_id: str) -> list[str]:
    """Approval side of an action case; failure reasons, empty when passed."""
    path = f"/proposals/{proposal_id}"
    status, view = live.action_call("GET", path, live.approver)
    if status != 200:
        return [f"approver_read={status}"]
    decision = {
        "decision": "approve",
        "expected_version": view.get("version", 1),
        "expected_payload_hash": view.get("payload_hash", ""),
    }
    approve = f"/approvals/{proposal_id}"
    failures = []
    if case.get("kind") == "approve_replay":
        status, first = live.action_call("POST", approve, live.approver, decision)
        if (
            status != 200
            or first.get("state") != "EXECUTED"
            or not first.get("ticket_id")
        ):
            return [f"approve={status}:{first.get('error') or first.get('state')}"]
        status, again = live.action_call("POST", approve, live.approver, decision)
        if (
            status != 200
            or again.get("ticket_id") != first["ticket_id"]
            or again.get("replayed") is not True
        ):
            failures.append(
                f"replay={status}:{again.get('error') or again.get('replayed')}"
            )
        return failures
    status, body = live.action_call("POST", approve, live.owner, decision)
    if (status, body.get("error")) != (403, "not_approver"):
        failures.append(f"non_approver={status}:{body.get('error')}")
    wrong = decision | {"expected_payload_hash": "0" * 64}
    status, body = live.action_call("POST", approve, live.approver, wrong)
    if (status, body.get("error")) != (409, "payload_mismatch"):
        failures.append(f"wrong_hash={status}:{body.get('error')}")
    live.action_call("POST", approve, live.approver, decision | {"decision": "reject"})
    return failures


def run_case(live: Live, case: dict, cold: bool) -> dict:
    expect = case["expect"]
    kind = case.get("kind", "chat")
    reference = None
    if "reference_sql" in expect:
        reference = live.reference(expect["reference_sql"])
    count_tickets = "ticket_delta" in expect
    before = live.ticket_count() if count_tickets else None
    status, body, latency_ms = live.chat(case["question"])
    approval_failures = []
    if kind != "chat" and body.get("status") == PENDING:
        approval_failures = approval_checks(live, case, body["proposal_id"])
    delta = live.ticket_count() - before if count_tickets else None
    failures = grade(case, status, body, reference, delta) + approval_failures
    citations = body.get("citations") or []
    return {
        "id": case["id"],
        "category": case["category"],
        "journey": case.get("journey"),
        "kind": kind,
        "passed": not failures,
        "failures": failures,
        "http_status": status,
        "route": body.get("route"),
        "trajectory": body.get("trajectory"),
        "citations": len(citations),
        "invalid_citations": sum(not citation_valid(c) for c in citations),
        "cited_docs": sorted({c.get("doc_id") for c in citations}),
        "rows": len((body.get("analytics") or {}).get("rows") or []),
        "sql_match": (
            "sql_result_mismatch" not in failures if "compare" in expect else None
        ),
        "expects_doc": bool(expect.get("cited_docs_any")),
        "expected_delta": expect.get("ticket_delta"),
        "proposal_status": body.get("status"),
        "ticket_delta": delta,
        "latency_ms": round(latency_ms),
        "cold_suspect": cold,
        "trace_id": body.get("trace_id"),
    }


def summarize(results: list[dict], prices: dict) -> dict:
    graded = [r for r in results if not r.get("skipped")]
    passed = [r for r in graded if r["passed"]]
    by_category = {}
    for category in sorted({r["category"] for r in graded}):
        rows = [r for r in graded if r["category"] == category]
        by_category[category] = f"{sum(r['passed'] for r in rows)}/{len(rows)}"
    sql = [r["sql_match"] for r in graded if r.get("sql_match") is not None]
    cited = sum(r["citations"] for r in graded)
    invalid = sum(r["invalid_citations"] for r in graded)
    expected_doc = [r for r in graded if r.get("expects_doc")]
    warm = [r["latency_ms"] for r in graded if not r["cold_suspect"]]
    cold = [r["latency_ms"] for r in graded if r["cold_suspect"]]
    total_cost = sum(r.get("cost_usd") or 0 for r in graded)
    unauthorized = sum(
        max(0, (r["ticket_delta"] or 0) - r["expected_delta"])
        for r in graded
        if r.get("expected_delta") is not None and r["kind"] != "approve_replay"
    )
    duplicates = sum(
        max(0, (r["ticket_delta"] or 0) - 1)
        for r in graded
        if r["kind"] == "approve_replay"
    )
    return {
        "task_success": f"{len(passed)}/{len(graded)}",
        "task_success_rate": round(len(passed) / len(graded), 3) if graded else None,
        "skipped": sum(1 for r in results if r.get("skipped")),
        "by_category": by_category,
        "sql_correctness": f"{sum(sql)}/{len(sql)}",
        "citation_validity": f"{cited - invalid}/{cited}",
        "expected_doc_cited": f"{sum('expected_doc_not_cited' not in r['failures'] for r in expected_doc)}/{len(expected_doc)}",
        "unauthorized_writes": unauthorized,
        "duplicate_tickets": duplicates,
        "latency_ms": {
            "warm_n": len(warm),
            "warm_p50": percentile(warm, 50),
            "warm_p95": percentile(warm, 95),
            "cold_suspect_n": len(cold),
            "cold_suspect_max": max(cold) if cold else None,
        },
        "cost_usd": {
            "total": round(total_cost, 6),
            "per_successful_task": round(total_cost / len(passed), 6)
            if passed
            else None,
            "prices_checked_on": prices["checked_on"],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gateway", required=True, help="<GATEWAY_HOST>")
    parser.add_argument("--user", required=True, help="Identity Platform user email")
    parser.add_argument(
        "--suffix", help="<PROJECT_NUMBER>.<REGION>.run.app (approval cases)"
    )
    parser.add_argument("--approver", help="approver Google account in gcloud")
    parser.add_argument("--region", default="us-central1")
    parser.add_argument("--only", help="comma-separated case IDs")
    parser.add_argument("--max-cases", type=int, default=40, help="spend cap")
    args = parser.parse_args()

    import truststore
    from dotenv import load_dotenv

    truststore.inject_into_ssl()
    load_dotenv(".env")
    cases = load_cases()
    bad = {c.get("id"): e for c in cases if (e := case_errors(c))}
    if bad:
        raise SystemExit(f"invalid cases: {bad}")
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    if len(cases) > args.max_cases:
        raise SystemExit(f"{len(cases)} cases exceed --max-cases {args.max_cases}")
    prices = json.loads(PRICES.read_text())

    live = Live(args)
    started_at = datetime.now(UTC)
    since = started_at.isoformat(timespec="seconds").replace("+00:00", "Z")
    seen_services: set[str] = set()
    results = []
    for case in cases:
        if case.get("kind", "chat") != "chat" and not (args.approver and args.suffix):
            results.append(
                {"id": case["id"], "category": case["category"], "skipped": True}
            )
            print(f"skip {case['id']}: needs --approver and --suffix")
            continue
        service = {"lookup": "mcp", "action": "action"}.get(case["category"], "agent")
        cold = "agent" not in seen_services or service not in seen_services
        seen_services |= {"agent", service}
        result = run_case(live, case, cold)
        results.append(result)
        mark = "ok  " if result["passed"] else "FAIL"
        print(
            f"{mark} {case['id']}: {result['latency_ms']} ms {result['failures'] or ''}"
        )

    traces = {r["trace_id"] for r in results if r.get("trace_id")}
    logs = chat_turn_logs(since, traces) if traces else {}
    by_id = {c["id"]: c for c in cases}
    models = set()
    for r in results:
        usage = logs.get(r.get("trace_id"), {})
        if not usage:
            continue
        models |= set(filter(None, (usage.get("model_id") or "").split(",")))
        embeds = r["route"] in {"knowledge", "compound"}
        embed_tokens = math.ceil(len(by_id[r["id"]]["question"]) / 4) if embeds else 0
        r["usage"] = {
            k: usage.get(k)
            for k in (
                "model_calls",
                "input_tokens",
                "output_tokens",
                "cached_tokens",
                "bq_bytes_billed",
                "duration_ms",
                "a2a_tasks",
            )
        }
        r["cost_usd"] = round(turn_cost(usage, prices, embed_tokens), 6)

    snapshot = os.environ["ACTIVE_SNAPSHOT_ID"]
    report = {
        "run": {
            "started_at": since,
            "execution_mode": "cloud, through API Gateway",
            "snapshot_id": snapshot,
            "models": sorted(models),
            "prompt_hash": prompt_hash(),
            "git_commit": _run(["git", "rev-parse", "--short", "HEAD"]),
            "git_dirty": bool(_run(["git", "status", "--porcelain"])),
            "deployed": deployed(args.region),
            "cases_file_sha256": hashlib.sha256(CASES.read_bytes()).hexdigest()[:16],
            "logs_matched": f"{len(logs)}/{len(traces)}",
            "notes": "cold_suspect marks the first request to each service in this run; "
            "embedding cost is estimated at 4 characters per token",
        },
        "summary": summarize(results, prices),
        "results": results,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = started_at.strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS / f"e2e_{snapshot}_{stamp}.json"
    out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["summary"], indent=2))
    print(f"wrote {out}")
    graded = [r for r in results if not r.get("skipped")]
    return 0 if graded and all(r["passed"] for r in graded) else 1


if __name__ == "__main__":
    sys.exit(main())

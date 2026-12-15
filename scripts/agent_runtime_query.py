"""Phase 11: time the five comparison prompts against the Agent Runtime agent.

Read-only: each prompt runs in a new managed session, then the session is
read back to check that Agent Runtime stored the turn. The prompts are the
eval cases in `PROMPT_IDS`, so the answers can be compared with the Cloud
Run runs in `evals/results/`. Results go to
`evals/results/agent_runtime_<UTC time>.json`.

    uv run --system-certs python scripts/agent_runtime_query.py --runs 3
"""

import argparse
import asyncio
import datetime as dt
import json
import math
import os
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGION = "us-central1"
DISPLAY_NAME = "civic-agent-runtime"
PROMPT_IDS = ("rag-01", "sql-04", "lookup-01", "compound-01", "action-01")
USER_ID = "phase11-comparison"
MAX_RUNS = 5


def load_prompts(path: Path = ROOT / "evals" / "cases.jsonl") -> list[dict]:
    cases = {c["id"]: c for c in map(json.loads, path.read_text().splitlines())}
    return [{"id": i, "question": cases[i]["question"]} for i in PROMPT_IDS]


def percentile(values: list[int], q: float) -> int:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def summarize(turns: list[dict]) -> dict:
    ok = [t["total_ms"] for t in turns if t["error"] is None]
    if not ok:
        return {"turns": len(turns), "ok": 0}
    return {
        "turns": len(turns),
        "ok": len(ok),
        "p50_ms": int(statistics.median(ok)),
        "p95_ms": percentile(ok, 0.95),
        "max_ms": max(ok),
        "sessions_stored": sum(t["session_events"] > 0 for t in turns),
    }


def redact(text: str, project: str) -> str:
    """Answers quote SQL with the real project; result files are committed."""
    text = re.sub(
        r"`[^`.\s]+\.(raw|curated|serving|evaluation)\.", r"`PROJECT_ID.\1.", text
    )
    return text.replace(project, "PROJECT_ID") if project else text


def event_texts(event: dict) -> list[str]:
    parts = (event.get("content") or {}).get("parts") or []
    return [p["text"] for p in parts if p.get("text")]


async def ask(agent, prompt: dict) -> dict:
    turn = {"id": prompt["id"], "first_event_ms": None, "authors": [], "error": None}
    started = time.perf_counter()
    try:
        session = await agent.async_create_session(user_id=USER_ID)
        texts = []
        async for event in agent.async_stream_query(
            user_id=USER_ID, session_id=session["id"], message=prompt["question"]
        ):
            if turn["first_event_ms"] is None:
                turn["first_event_ms"] = int((time.perf_counter() - started) * 1000)
            if event.get("author") and event["author"] not in turn["authors"]:
                turn["authors"].append(event["author"])
            texts.extend(event_texts(event))
        turn["total_ms"] = int((time.perf_counter() - started) * 1000)
        stored = await agent.async_get_session(
            user_id=USER_ID, session_id=session["id"]
        )
        turn["session_events"] = len(stored.get("events") or [])
        turn["answer"] = texts[-1] if texts else ""
    except Exception as exc:  # recorded per turn so one failure does not hide the rest
        turn.update(
            total_ms=int((time.perf_counter() - started) * 1000),
            session_events=0,
            answer="",
            error=f"{type(exc).__name__}: {exc}"[:300],
        )
    return turn


async def run(agent, runs: int) -> list[dict]:
    turns = []
    for n in range(runs):
        for prompt in load_prompts():
            turn = await ask(agent, prompt)
            turn["run"] = n + 1
            print(
                f"run {n + 1} {turn['id']}: {turn['total_ms']} ms"
                f"{'  ERROR ' + turn['error'] if turn['error'] else ''}"
            )
            turns.append(turn)
    return turns


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=1)
    args = parser.parse_args()
    if not 1 <= args.runs <= MAX_RUNS:
        raise SystemExit(f"--runs must be 1..{MAX_RUNS} (spend cap)")

    import agentplatform
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    client = agentplatform.Client(
        project=os.environ["GOOGLE_CLOUD_PROJECT"], location=REGION
    )
    found = list(
        client.runtimes.list(config={"filter": f'display_name="{DISPLAY_NAME}"'})
    )
    if len(found) != 1:
        raise SystemExit(f"expected one agent named {DISPLAY_NAME}, found {len(found)}")
    agent = client.runtimes.get(name=found[0].api_resource.name)

    started = dt.datetime.now(dt.UTC)
    turns = asyncio.run(run(agent, args.runs))
    for turn in turns:
        turn["answer"] = redact(turn["answer"], os.environ["GOOGLE_CLOUD_PROJECT"])
    result = {
        "run": {
            "started_at": started.isoformat(timespec="seconds"),
            "runs": args.runs,
            "prompts": list(PROMPT_IDS),
            "note": "first turn of run 1 may be a cold start",
        },
        "summary": summarize(turns),
        "turns": turns,
    }
    out = ROOT / "evals" / "results" / f"agent_runtime_{started:%Y%m%dT%H%M%SZ}.json"
    out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result["summary"], indent=2))
    print(f"Wrote {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

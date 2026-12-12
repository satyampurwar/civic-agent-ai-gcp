"""End-to-end checks against the deployed civic-agent, civic-mcp and civic-action.

Uses Google-account ID tokens from gcloud: the requester is the active gcloud
account, the approver is `--approver` (signed in with
`gcloud auth login <approver> --no-activate`). Tokens are never printed.
Creates one synthetic mock proposal and approves it; prints each check and
exits 1 on any mismatch.

    uv run --system-certs python scripts/verify_cloud_run.py \
        --suffix <PROJECT_NUMBER>.us-central1.run.app --approver <APPROVER_EMAIL>
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

import httpx

TIMEOUT_S = 60.0
results: list[tuple[str, str, bool]] = []


def token(account: str | None = None) -> str:
    cmd = ["gcloud", "auth", "print-identity-token"]
    if account:
        cmd.append(f"--account={account}")
    return subprocess.run(
        cmd, check=True, capture_output=True, text=True
    ).stdout.strip()


def iam_members(service: str, region: str) -> set[str]:
    out = subprocess.run(
        [
            "gcloud",
            "run",
            "services",
            "get-iam-policy",
            service,
            f"--region={region}",
            "--format=json",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    policy = json.loads(out or "{}")
    return {m for b in policy.get("bindings", []) for m in b.get("members", [])}


def expect(name: str, shown: str, ok: bool) -> None:
    results.append((name, shown, ok))
    print(f"{'ok  ' if ok else 'FAIL'} {name}: {shown}")


def auth(tok: str | None) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"} if tok else {}


def check(name: str, response: httpx.Response, status: int, error: str | None = None):
    try:
        body = response.json()
    except ValueError:
        body = {}
    got_error = body.get("error") if isinstance(body, dict) else None
    ok = response.status_code == status and (error is None or got_error == error)
    shown = f"{response.status_code} {got_error or ''}".strip()
    results.append((name, shown, ok))
    print(f"{'ok  ' if ok else 'FAIL'} {name}: {shown}")
    return body if isinstance(body, dict) else {}


def chat(client: httpx.Client, url: str, tok: str, message: str, session_id=None):
    body = {"message": message} | ({"session_id": session_id} if session_id else {})
    return client.post(f"{url}/chat", json=body, headers=auth(tok))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--suffix", required=True, help="<PROJECT_NUMBER>.<REGION>.run.app"
    )
    parser.add_argument("--approver", required=True)
    parser.add_argument("--region", default="us-central1")
    args = parser.parse_args()
    agent, mcp, action = (
        f"https://civic-{name}-{args.suffix}" for name in ("agent", "mcp", "action")
    )
    owner, approver = token(), token(args.approver)

    for name in ("agent", "mcp", "action"):
        members = iam_members(f"civic-{name}", args.region)
        public = sorted(members & {"allUsers", "allAuthenticatedUsers"})
        expect(f"{name}: no public invoker", str(public), not public)

    with httpx.Client(timeout=TIMEOUT_S) as client:
        # Cloud Run reserves /healthz at the front end, so probe / instead.
        for name, url in (("agent", agent), ("mcp", mcp), ("action", action)):
            check(f"{name}: no token is refused by IAM", client.get(f"{url}/"), 403)
        check(
            "agent: approver (no invoker) is refused by IAM",
            client.get(f"{agent}/", headers=auth(approver)),
            403,
        )
        check(
            "mcp: approver (no invoker) is refused by IAM",
            client.post(f"{mcp}/mcp", json={}, headers=auth(approver)),
            403,
        )
        check(
            "action: human token cannot create proposals",
            client.post(
                f"{action}/proposals",
                json={
                    "requester_subject": "x",
                    "idempotency_key": "verify-cloud-run-1",
                    "payload": {
                        "action": "create_mock_ticket",
                        "is_mock": True,
                        "issue_summary": "synthetic",
                        "request_id": "12345678",
                    },
                },
                headers=auth(owner),
            ),
            403,
            "machine_required",
        )

        knowledge = check(
            "agent: knowledge answer",
            chat(client, agent, owner, "What is the minimum hot water temperature?"),
            200,
        )
        citations = len(knowledge.get("citations", []))
        expect(
            "agent: knowledge answer is grounded",
            f"route={knowledge.get('route')} citations={citations} "
            f"trajectory={knowledge.get('trajectory')}",
            knowledge.get("route") == "knowledge" and citations > 0,
        )
        follow_up = check(
            "agent: same Firestore session, second turn",
            chat(
                client,
                agent,
                owner,
                "And what about heat during the day?",
                knowledge.get("session_id"),
            ),
            200,
        )
        same = follow_up.get("session_id") == knowledge.get("session_id")
        expect("agent: second turn reused the session", f"same_session={same}", same)
        lookup = check(
            "agent: request lookup through civic-mcp",
            chat(
                client, agent, owner, "What is the status of service request 63577994?"
            ),
            200,
        )
        expect(
            "agent: lookup tool succeeded",
            f"route={lookup.get('route')} trajectory={lookup.get('trajectory')}",
            lookup.get("trajectory") == ["lookup_request"],
        )
        analytics = check(
            "agent: analytics through the serving view",
            chat(
                client,
                agent,
                owner,
                "How many noise complaints were there per borough?",
            ),
            200,
        )
        rows = (analytics.get("analytics") or {}).get("rows", [])
        expect(
            "agent: analytics returned rows",
            f"route={analytics.get('route')} rows={len(rows)}",
            analytics.get("route") == "analytics" and len(rows) > 0,
        )
        proposal = check(
            "agent: mock ticket proposal via civic-action",
            chat(
                client,
                agent,
                owner,
                "Please file a ticket: synthetic test pothole at 5th Ave and "
                "23rd St, deep hole in the right lane.",
            ),
            200,
        )
        proposal_id = proposal.get("proposal_id")
        expect(
            "agent: proposal is pending approval",
            f"status={proposal.get('status')} proposal_id={proposal_id}",
            bool(proposal_id) and proposal.get("status") == "pending_human_approval",
        )
        if proposal_id:
            url = f"{action}/proposals/{proposal_id}"
            view = check(
                "action: requester reads proposal",
                client.get(url, headers=auth(owner)),
                200,
            )
            decision = {
                "decision": "approve",
                "expected_version": view.get("version", 1),
                "expected_payload_hash": view.get("payload_hash", "0" * 64),
            }
            approve_url = f"{action}/approvals/{proposal_id}"
            check(
                "action: requester cannot approve",
                client.post(approve_url, json=decision, headers=auth(owner)),
                403,
                "not_approver",
            )
            done = check(
                "action: approver approves",
                client.post(approve_url, json=decision, headers=auth(approver)),
                200,
            )
            expect(
                "action: approval executed a mock ticket",
                f"state={done.get('state')} ticket={done.get('ticket_id')}",
                done.get("state") == "EXECUTED" and bool(done.get("ticket_id")),
            )
            replay = check(
                "action: approval replay is idempotent",
                client.post(approve_url, json=decision, headers=auth(approver)),
                200,
            )
            expect(
                "action: replay returns the same ticket",
                f"ticket={replay.get('ticket_id')} replayed={replay.get('replayed')}",
                replay.get("ticket_id") == done.get("ticket_id")
                and replay.get("replayed") is True,
            )

    failed = [r for r in results if not r[2]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

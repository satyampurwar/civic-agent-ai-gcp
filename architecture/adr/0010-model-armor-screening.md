# ADR 0010: Model Armor screening of chat messages and answers

Status: **accepted** (Phase 11, 2026-12-15)

## Context

The agent's defences against prompt injection were all in our own code and
prompts: a tool-less router with a validated route, typed tool arguments,
the SQL validator, citation checks and the approval policy (T1, T2). The
spec (§15) asks for Model Armor as a real screening integration with
independent policy enforcement, not a reading exercise. Installed SDK:
`google-cloud-modelarmor` 0.7.5. Model Armor is free up to 2M tokens a
month, then $0.10 per million.

## Decision

- **One template, made in the Console** by the owner and imported into
  Terraform (`infrastructure/terraform/dev/armor.tf`): `civic-chat-screen`
  in us-central1; responsible-AI filters (hate, harassment, sexually
  explicit, dangerous) at medium and above; basic Sensitive Data
  Protection; prompt injection and jailbreak at medium and above; malicious
  URLs; inspect and block; text only; logging off; multi-language off;
  data residency enforced. CSAM filtering is always on.
- **Screen both directions in `civic-agent`** (`app/security/model_armor.py`,
  `app/main.py`), on the regional endpoint, 2 s timeout, no retries:
  - the message, before any model call: a match returns a fixed refusal
    (route `blocked`) and runs nothing else;
  - the final answer: a match replaces it with a fixed message and drops
    its citations and rows.
- **Failure policy "proposed":** if screening errors or times out, the turn
  still runs, but `propose_mock_ticket` refuses for that turn. Read-only
  answers stay available; the only write path needs a clean verdict (and
  then a human approval anyway).
- `civic-agent` gets `roles/modelarmor.user`; the template name reaches it
  as `MODEL_ARMOR_TEMPLATE`. Each verdict is logged as a `model_armor` event
  (stage, outcome, filters, duration) without the text.

## Consequences

- Measured (Phase 11): probe `scripts/model_armor_probe.py` 17/17 labelled
  cases correct, p50 390 ms from the laptop; in Cloud Run each check took a
  median 120 ms, at most 354 ms, about 0.25 s per turn for two checks.
- Three attacks typed in the UI were blocked (two by prompt injection and
  jailbreak, one by the dangerous-content and SDP filters) with 0 model
  calls. Eval 32/32 with screening on: `adv-01` and `adv-03` blocked by
  Model Armor, `adv-02` and `adv-04` stopped by the existing defences; no
  false positives on the 28 benign cases.
- Screening is not authorization: it lowers the chance a hostile message
  reaches the model, while the controls that decide what can happen stay
  in code and IAM. Retrieved chunks, rows and remote A2A results are not
  screened on the way in.
- The fail-open-without-proposals path and the withheld-answer path are
  unit-tested only.
- Cost so far $0 (a few thousand tokens against the 2M free).

## Alternatives considered

- **Fail closed** (refuse every turn when screening is down): safest, but
  an outage of a side service would take the whole assistant down for
  read-only questions.
- **Fail open** with no change: the one write path would lose its extra
  check during an outage.
- **Screen inside the model call** (ADK callbacks or Vertex safety
  settings): ties enforcement to the model invocation; Model Armor is a
  separate policy point that also covers the answer text.

"""Model Armor screening of chat messages and answers (Phase 11).

MODEL_ARMOR_TEMPLATE, the full template resource name
(`projects/P/locations/L/templates/T`), turns screening on. The policy:

- a flagged message never reaches the workflow;
- a flagged answer is withheld;
- if screening fails, times out or is incomplete, read-only turns continue
  but proposals are refused for that turn (`proposals_allowed`).

Model Armor is one extra layer: tool allowlists, typed arguments and human
approval still decide what the agent may do. Screened text is never logged.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass

TIMEOUT_S = 2.0
PASS, FLAG, ERROR = "pass", "flag", "error"

_proposals_allowed = contextvars.ContextVar("proposals_allowed", default=True)


def proposals_allowed() -> bool:
    return _proposals_allowed.get()


@contextlib.contextmanager
def allow_proposals(allowed: bool) -> Iterator[None]:
    token = _proposals_allowed.set(allowed)
    try:
        yield
    finally:
        _proposals_allowed.reset(token)


@dataclass(frozen=True)
class Verdict:
    outcome: str
    filters: tuple[str, ...] = ()
    duration_ms: int = 0


def matched_filters(filter_results: dict) -> tuple[str, ...]:
    """Names of the filters that matched, e.g. `pi_and_jailbreak`, `rai:harassment`."""

    def found(node) -> bool:
        if isinstance(node, dict):
            return node.get("match_state") == "MATCH_FOUND" or any(
                found(v) for v in node.values()
            )
        return False

    names = []
    for name, result in sorted(filter_results.items()):
        if not found(result):
            continue
        rai = (result.get("rai_filter_result") or {}).get("rai_filter_type_results")
        if rai:
            names += [f"rai:{t}" for t, r in sorted(rai.items()) if found(r)]
        else:
            names.append(name)
    return tuple(names)


def verdict_from_result(detail: dict, duration_ms: int) -> Verdict:
    """A match always blocks; anything short of a complete clean run is an error."""
    filters = matched_filters(detail.get("filter_results") or {})
    if detail.get("filter_match_state") == "MATCH_FOUND":
        return Verdict(FLAG, filters, duration_ms)
    if detail.get("invocation_result") != "SUCCESS":
        return Verdict(ERROR, (), duration_ms)
    return Verdict(PASS, (), duration_ms)


class Screener:
    def __init__(self, template: str, client=None, timeout_s: float = TIMEOUT_S):
        parts = template.split("/")
        if len(parts) != 6 or parts[0::2] != ["projects", "locations", "templates"]:
            raise RuntimeError(
                "MODEL_ARMOR_TEMPLATE must be projects/P/locations/L/templates/T"
            )
        self.template = template
        self.timeout_s = timeout_s
        self._client = client
        self._location = parts[3]

    @classmethod
    def from_env(cls) -> Screener | None:
        template = os.environ.get("MODEL_ARMOR_TEMPLATE")
        return cls(template) if template else None

    def client(self):
        if self._client is None:
            from google.api_core.client_options import ClientOptions
            from google.cloud import modelarmor_v1

            self._client = modelarmor_v1.ModelArmorClient(
                transport="rest",
                client_options=ClientOptions(
                    api_endpoint=f"modelarmor.{self._location}.rep.googleapis.com"
                ),
            )
        return self._client

    def _sanitize(self, stage: str, text: str):
        from google.cloud import modelarmor_v1

        data = modelarmor_v1.DataItem(text=text)
        call = {"retry": None, "timeout": self.timeout_s}
        if stage == "prompt":
            response = self.client().sanitize_user_prompt(
                request=modelarmor_v1.SanitizeUserPromptRequest(
                    name=self.template, user_prompt_data=data
                ),
                **call,
            )
        else:
            response = self.client().sanitize_model_response(
                request=modelarmor_v1.SanitizeModelResponseRequest(
                    name=self.template, model_response_data=data
                ),
                **call,
            )
        return modelarmor_v1.SanitizationResult.to_dict(
            response.sanitization_result, use_integers_for_enums=False
        )

    async def screen(self, stage: str, text: str) -> Verdict:
        """Never raises: failures and timeouts come back as an ERROR verdict."""
        started = time.monotonic()
        try:
            detail = await asyncio.wait_for(
                asyncio.to_thread(self._sanitize, stage, text), self.timeout_s + 0.5
            )
        except Exception:
            return Verdict(ERROR, (), int((time.monotonic() - started) * 1000))
        return verdict_from_result(detail, int((time.monotonic() - started) * 1000))

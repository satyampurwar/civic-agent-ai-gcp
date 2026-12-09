"""Phase 1 smoke test: one capped Gemini call through the Google Gen AI SDK.

Uses Application Default Credentials and settings from `.env`. Environment
variables already set in the shell take precedence, e.g.:

    uv run python scripts/smoke_gemini.py
    GOOGLE_CLOUD_LOCATION=us-central1 uv run python scripts/smoke_gemini.py
"""

import os
import sys

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

REQUIRED = ("GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION", "GEMINI_MODEL")


def main() -> int:
    load_dotenv()
    missing = [name for name in REQUIRED if not os.environ.get(name)]
    if missing:
        print(f"Missing settings: {', '.join(missing)}", file=sys.stderr)
        return 2

    model = os.environ["GEMINI_MODEL"]
    location = os.environ["GOOGLE_CLOUD_LOCATION"]
    client = genai.Client(
        vertexai=True,
        project=os.environ["GOOGLE_CLOUD_PROJECT"],
        location=location,
    )
    print(f"model={model} location={location}")
    try:
        response = client.models.generate_content(
            model=model,
            contents="Reply with: civic-agent-ready",
            # Thinking tokens count against max_output_tokens.
            config=types.GenerateContentConfig(max_output_tokens=256),
        )
    except errors.APIError as exc:
        print(f"FAILED code={exc.code} status={exc.status}: {exc.message}")
        return 1

    finish_reason = (
        response.candidates[0].finish_reason if response.candidates else None
    )
    usage = response.usage_metadata
    print(f"text={response.text!r}")
    print(f"finish_reason={finish_reason}")
    print(
        f"tokens prompt={usage.prompt_token_count} "
        f"output={usage.candidates_token_count} "
        f"thinking={usage.thoughts_token_count} total={usage.total_token_count}"
    )
    return 0 if finish_reason == types.FinishReason.STOP else 1


if __name__ == "__main__":
    sys.exit(main())

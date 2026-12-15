"""Read-only supervisor on Agent Runtime (Phase 11, ADR 0012).

The same workflow as civic-agent, with analytics in-process and proposals
refused. Gateway auth and Model Armor live in `app/main.py` and do not run
here: Agent Runtime IAM (`aiplatform.reasoningEngines.query`) decides who
may call this agent, and it has no access to the action service.
"""

import os

# Read by app.agent and app.agents.tools at import and call time.
os.environ["ANALYTICS_BACKEND"] = "local"
os.environ["AGENT_READ_ONLY"] = "true"

from agentplatform.frameworks import AdkApp

from app.agent import app

adk_app = AdkApp(app=app)

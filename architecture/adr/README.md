# Architecture Decision Records

Required ADRs (spec §16.1):

1. Agent Retrieval exact KNN vs ANN vs Firestore/BigQuery vectors —
   [0001](0001-agent-retrieval-exact-knn.md), accepted
2. Cloud Run vs Agent Runtime —
   [0005](0005-cloud-run-deployment-and-service-identity.md), accepted
3. Agent routing vs deterministic orchestration —
   [0002](0002-graph-workflow-deterministic-routing.md), accepted
4. MCP vs OpenAPI/A2A — [0003](0003-mcp-readonly-lookup-server.md), accepted
5. Approval policy and state isolation —
   [0004](0004-approval-policy-and-state-isolation.md), accepted

Additional:

- Event-driven ingestion — [0006](0006-event-driven-ingestion.md), accepted
- API Gateway and Identity Platform —
  [0007](0007-api-gateway-and-identity-platform.md), accepted
- Observability, evaluation and FinOps signals —
  [0008](0008-observability-and-evaluation.md), accepted
- Terraform by import, credential-free CI, manual WIF deploy —
  [0009](0009-terraform-import-and-cicd.md), accepted
- Model Armor screening of messages and answers —
  [0010](0010-model-armor-screening.md), accepted
- Analytics specialist as a remote A2A agent —
  [0011](0011-a2a-remote-analytics-agent.md), accepted
- Read-only supervisor on Agent Runtime beside Cloud Run —
  [0012](0012-agent-runtime-read-only-supervisor.md), accepted

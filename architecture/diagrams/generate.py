# /// script
# requires-python = ">=3.12"
# dependencies = ["diagrams==0.25.1"]
# ///
"""Render the HLD and LLD diagrams in architecture/diagrams/.

Needs Graphviz (`dot`) on PATH. Icons in icons/ are the official Google
Cloud icons (rasterized); the rest come from the diagrams package.

    uv run --script architecture/diagrams/generate.py
"""

import os
from pathlib import Path

from diagrams import Cluster, Diagram, Edge
from diagrams.custom import Custom
from diagrams.onprem.ci import GithubActions
from diagrams.onprem.client import User, Users
from diagrams.onprem.container import Docker
from diagrams.onprem.iac import Terraform
from diagrams.onprem.network import Internet
from diagrams.onprem.vcs import Github
from diagrams.programming.framework import FastAPI, Nextjs
from diagrams.programming.language import Python

HERE = Path(__file__).parent
os.chdir(HERE)

GRAPH = {
    "fontname": "Helvetica",
    "fontsize": "22",
    "labelloc": "t",
    "pad": "0.6",
    "nodesep": "0.9",
    "ranksep": "1.2",
    "splines": "spline",
    "bgcolor": "white",
    "dpi": "130",
}
NODE = {"fontname": "Helvetica", "fontsize": "13"}
EDGE = {"fontname": "Helvetica", "fontsize": "11"}

REQUEST = "#1a73e8"
DATA = "#188038"
CONTROL = "#e37400"
SECURITY = "#d93025"
OPS = "#5f6368"


def cluster(label: str, color: str = "#e8f0fe") -> Cluster:
    return Cluster(
        label,
        graph_attr={
            "bgcolor": color,
            "fontname": "Helvetica Bold",
            "fontsize": "15",
            "style": "rounded",
            "margin": "22",
        },
    )


def gcp(icon: str, label: str) -> Custom:
    return Custom(label, f"icons/{icon}.png")


def flow(label: str = "", color: str = REQUEST, style: str = "solid") -> Edge:
    return Edge(label=label, color=color, fontcolor=color, style=style, penwidth="1.6")


def diagram(name: str, title: str, direction: str = "LR", **graph) -> Diagram:
    return Diagram(
        title,
        filename=name,
        show=False,
        direction=direction,
        outformat="png",
        graph_attr=GRAPH | graph,
        node_attr=NODE,
        edge_attr=EDGE,
    )


def hld_context() -> None:
    with diagram("hld-1-context", "CivicAgent AI: system context"):
        citizen = Users("Chat user\nasks NYC 311 questions,\ndrafts mock complaints")
        approver = User("Human approver\nsigns off every\nmock ticket (second person)")
        owner = User("Owner / operator\nreviews plans, runs deploys,\nwatches cost")
        nyc = Internet(
            "NYC Open Data\npublic 311 requests and\nservice pages (read-only)"
        )
        github = Github("GitHub\ncode, CI, manual deploy\n(no cloud keys stored)")

        with cluster("CivicAgent AI on Google Cloud (one dev project, us-central1)"):
            gateway = gcp(
                "cloud_api_gateway",
                "API Gateway\nsingle public entry:\nPOST /chat only",
            )
            armor = gcp(
                "security_command_center",
                "Model Armor\nscreens every message\nand every answer",
            )
            agent = gcp(
                "cloud_run",
                "civic-agent (supervisor)\nADK workflow on Cloud Run;\nroutes to specialists",
            )
            mcp = gcp(
                "cloud_run",
                "MCP server civic-mcp\nread-only lookup tools\n(Model Context Protocol)",
            )
            a2a = gcp(
                "cloud_run",
                "A2A analytics agent\ncivic-analytics-a2a:\ntext-to-SQL, own identity",
            )
            action = gcp("cloud_run", "civic-action\nproposals need a\nhuman approval")
            runtime = gcp(
                "vertexai",
                "Agent Runtime\nsame workflow, managed host;\nread-only (no drafts)",
            )
            ai = gcp(
                "vertexai",
                "Vertex AI\nGemini + Agent Retrieval:\nanswers grounded in sources",
            )
            data = gcp("bigquery", "Data stores\nBigQuery, Firestore,\nCloud Storage")
            idp = gcp(
                "identity_platform",
                "Identity Platform\ninvited users only;\nissues user ID tokens",
            )
            ingest = gcp(
                "eventarc",
                "Event-driven ingestion\nEventarc → Pub/Sub →\ncivic-ingest-worker",
            )
            ops = gcp(
                "cloud_monitoring",
                "Cloud Observability\nlogs, traces, metrics,\nalerts, budget",
            )

        citizen >> flow("sign in") >> idp
        (
            citizen
            >> flow("HTTPS POST /chat\n+ user ID token")
            >> gateway
            >> flow()
            >> agent
        )
        data >> flow("new files", DATA) >> ingest >> flow("load + index", DATA) >> data
        agent >> flow("logs, spans", OPS, "dotted") >> ops
        ops >> flow("alerts", OPS, "dotted") >> owner
        agent >> flow("screen in / out", SECURITY) >> armor
        agent >> flow("MCP tool call") >> mcp
        agent >> flow("A2A task") >> a2a
        agent >> flow("propose") >> action
        agent >> flow("prompts, retrieval") >> ai
        mcp >> flow(color=DATA) >> data
        a2a >> flow("validated SQL", DATA) >> data
        action >> flow(color=DATA) >> data
        runtime >> flow("same tools,\nread-only", style="dashed") >> mcp
        runtime >> flow(style="dashed") >> ai
        approver >> flow("approve / reject\n(Google ID token)", SECURITY) >> action
        nyc >> flow("bounded snapshot\ndownload", DATA) >> data
        owner >> flow("Terraform plan / apply,\nRun workflow", CONTROL) >> github
        owner >> flow("query (IAM)", style="dashed") >> runtime
        github >> flow("OIDC → WIF\nshort-lived token", CONTROL) >> agent
        github >> flow("update", CONTROL, "dashed") >> runtime


def hld_architecture() -> None:
    with diagram(
        "hld-2-architecture", "CivicAgent AI: platform architecture", ranksep="1.4"
    ):
        user = Users("Chat user")
        approver = User("Approver")
        with cluster("Client (local only)", "#f1f3f4"):
            ui = Nextjs("Next.js UI\nserver-side token handling,\nhttpOnly cookie")

        with cluster("Edge and identity", "#fce8e6"):
            idp = gcp(
                "identity_platform",
                "Identity Platform\nemail/password users,\nsign-up disabled",
            )
            gw = gcp(
                "cloud_api_gateway",
                "API Gateway civic-gw\nverifies user JWT,\ncalls agent as civic-gateway",
            )
            armor = gcp(
                "security_command_center",
                "Model Armor civic-chat-screen\nscreens message and answer;\ninjection, jailbreak, RAI, PII",
            )

        with cluster("Serving: private Cloud Run (min 0, max 1)", "#e8f0fe"):
            agent = gcp(
                "cloud_run",
                "civic-agent\nFastAPI + ADK supervisor:\nroutes, enforces limits",
            )
            mcp = gcp(
                "cloud_run",
                "civic-mcp (MCP server)\nstreamable HTTP, stateless;\n3 read-only tools",
            )
            a2a = gcp(
                "cloud_run",
                "civic-analytics-a2a (A2A)\nJSON-RPC + Agent Card;\ntext-to-SQL, own identity",
            )
            action = gcp(
                "cloud_run",
                "civic-action\npolicy service: machine may\nonly propose, human approves",
            )

        with cluster("Vertex AI Agent Runtime (read-only second host)", "#f3e8fd"):
            caller = User("IAM caller\nConsole Playground or\nagent_runtime_query.py")
            runtime = gcp(
                "vertexai",
                "civic-agent-runtime (AdkApp)\nsame workflow; analytics\nin-process; cannot draft",
            )
            rt_sessions = gcp("vertexai", "Agent Runtime sessions\nmanaged per user_id")

        with cluster("Generative AI (Vertex AI, global)", "#fef7e0"):
            gemini = gcp(
                "vertexai",
                "Gemini 3.1 Flash-Lite\nrouting, SQL plans,\ngrounded answers",
            )
            embeddings = gcp(
                "vertexai",
                "Gemini Embedding 2\n768-d vectors for\nquestions and chunks",
            )
            retrieval = gcp(
                "vertexai",
                "Agent Retrieval\ncivic-knowledge-v1,\nexact KNN search",
            )

        with cluster("Data (us-central1)", "#e6f4ea"):
            bq = gcp(
                "bigquery",
                "BigQuery\nraw → curated → serving view;\nagent sees only the view",
            )
            fs_sessions = gcp(
                "firestore", "Firestore sessions\nchat history per user,\nTTL expiry"
            )
            fs_actions = gcp(
                "firestore",
                "Firestore actions\nproposals, tickets, audit;\nonly civic-action can write",
            )
            gcs = gcp(
                "cloud_storage",
                "Cloud Storage raw\nimmutable snapshots,\ningest drop zone",
            )

        with cluster("Event-driven ingestion", "#e6f4ea"):
            eventarc = gcp("eventarc", "Eventarc\nobject finalized events")
            pubsub = gcp("pubsub", "Pub/Sub\nEventarc transport,\nretries, ack 600 s")
            worker = gcp(
                "cloud_run",
                "civic-ingest-worker\nmanifest-last loads,\nidempotent, leased runs",
            )
            fs_ingest = gcp(
                "firestore",
                "Firestore ingestion\nrun ledger: exactly-once\nper object generation",
            )

        with cluster("Operations", "#f1f3f4"):
            ops = gcp(
                "cloud_monitoring",
                "Logging, Trace, Monitoring\nallowlisted JSON logs,\n6 metrics, 4 alerts",
            )
            registry = gcp(
                "artifact_registry",
                "Artifact Registry\ncivic-images: one image\nfor all 5 services",
            )

        user >> flow("1 sign in") >> ui >> flow("ID token") >> idp
        (
            ui
            >> flow("2 POST /chat")
            >> gw
            >> flow("3 civic-gateway token\n+ forwarded user token")
            >> agent
        )
        agent >> flow("4 screen", SECURITY) >> armor
        agent >> flow("route / answer") >> gemini
        agent >> flow("embed question") >> embeddings
        agent >> flow("search") >> retrieval
        (
            agent
            >> flow("lookup (ID token)")
            >> mcp
            >> flow("parameterized query", DATA)
            >> bq
        )
        agent >> flow("A2A task (ID token)") >> a2a >> flow("validated SQL", DATA) >> bq
        (
            agent
            >> flow("propose (machine token)")
            >> action
            >> flow(color=DATA)
            >> fs_actions
        )
        agent >> flow(color=DATA) >> fs_sessions
        approver >> flow("approve (human token)", SECURITY) >> action
        caller >> flow("reasoningEngines.query", style="dashed") >> runtime
        runtime >> flow(color=DATA, style="dashed") >> rt_sessions
        runtime >> flow("MCP lookup (ID token)", style="dashed") >> mcp
        runtime >> flow("models", style="dashed") >> gemini
        runtime >> flow(style="dashed") >> embeddings
        runtime >> flow("search", style="dashed") >> retrieval
        runtime >> flow("validated SQL", DATA, "dashed") >> bq
        runtime >> flow("blocked: read_only_deployment", SECURITY, "dotted") >> action
        (
            gcs
            >> flow("finalized", DATA)
            >> eventarc
            >> flow(color=DATA)
            >> pubsub
            >> flow("push", DATA)
            >> worker
        )
        worker >> flow("MERGE", DATA) >> bq
        worker >> flow("embed chunks", DATA) >> embeddings
        worker >> flow("upsert new objects", DATA) >> retrieval
        worker >> flow(color=DATA) >> fs_ingest
        agent >> flow("logs, spans", OPS, "dotted") >> ops
        runtime >> flow("telemetry", OPS, "dotted") >> ops
        registry >> flow("image by digest", OPS, "dotted") >> agent


def hld_security() -> None:
    with diagram(
        "hld-3-identity",
        "Workload identities (1 of 2): serving path, least privilege, no keys",
        ranksep="2.6",
        nodesep="0.35",
    ):
        with cluster("Callers", "#fce8e6"):
            approver = User("Approver\nallowlisted Google\naccount (second person)")
            gateway = gcp(
                "identity_and_access_management",
                "civic-gateway\nAPI Gateway backend caller",
            )
            agent = gcp("identity_and_access_management", "civic-agent\nsupervisor")
            analytics = gcp(
                "identity_and_access_management", "civic-analytics\nA2A analytics agent"
            )
            runtime = gcp(
                "identity_and_access_management", "civic-runtime\nAgent Runtime host"
            )
            mcp = gcp("identity_and_access_management", "civic-mcp\nMCP server")
            action = gcp(
                "identity_and_access_management", "civic-action\npolicy service"
            )

        with cluster("Protected resources", "#e6f4ea"):
            run_agent = gcp("cloud_run", "civic-agent")
            run_mcp = gcp("cloud_run", "civic-mcp")
            run_a2a = gcp("cloud_run", "civic-analytics-a2a")
            run_action = gcp("cloud_run", "civic-action")
            armor = gcp("security_command_center", "Model Armor\ncivic-chat-screen")
            gemini = gcp("vertexai", "Gemini +\nGemini Embedding 2")
            retrieval = gcp(
                "vertexai", "Agent Retrieval\n(custom role\ncivicRetrievalReader)"
            )
            rt_engine = gcp("vertexai", "Agent Runtime\nmanaged sessions")
            serving = gcp("bigquery", "BigQuery serving view\n(dataViewer + jobUser)")
            sessions = gcp("firestore", "Firestore sessions")
            actions = gcp("firestore", "Firestore actions")
            obs = gcp("cloud_logging", "Logging, Trace,\nMonitoring")

        gateway >> flow("run.invoker", SECURITY) >> run_agent
        agent >> flow("run.invoker", SECURITY) >> run_mcp
        agent >> flow("run.invoker", SECURITY) >> run_a2a
        agent >> flow("run.invoker", SECURITY) >> run_action
        agent >> flow("modelarmor.user", SECURITY) >> armor
        agent >> flow("aiplatform.user", SECURITY) >> gemini
        agent >> flow("query only", SECURITY) >> retrieval
        agent >> flow(color=SECURITY) >> serving
        agent >> flow("datastore.user,\ncondition: sessions DB", SECURITY) >> sessions
        agent >> flow("cloudtrace.agent", OPS) >> obs
        analytics >> flow(color=SECURITY) >> serving
        analytics >> flow("aiplatform.user", SECURITY) >> gemini
        analytics >> flow("cloudtrace.agent", OPS) >> obs
        runtime >> flow("aiplatform.user", SECURITY) >> gemini
        runtime >> flow("aiplatform.sessionUser", SECURITY) >> rt_engine
        runtime >> flow(color=SECURITY) >> serving
        runtime >> flow("query only", SECURITY) >> retrieval
        runtime >> flow("run.invoker", SECURITY) >> run_mcp
        runtime >> flow("trace, logWriter,\nmetricWriter", OPS) >> obs
        mcp >> flow(color=SECURITY) >> serving
        mcp >> flow("cloudtrace.agent", OPS) >> obs
        action >> flow("datastore.user,\ncondition: actions DB", SECURITY) >> actions
        action >> flow("cloudtrace.agent", OPS) >> obs
        approver >> flow("run.invoker", SECURITY) >> run_action


def hld_security_ops() -> None:
    with diagram(
        "hld-3b-identity-ingest-delivery",
        "Workload identities (2 of 2): ingestion, events and delivery",
        ranksep="2.6",
        nodesep="0.45",
    ):
        with cluster("Principals", "#fce8e6"):
            owner = User("Owner\nproject Owner; Terraform\nplan/apply with ADC")
            ingest = gcp(
                "identity_and_access_management", "civic-ingest\ningestion worker"
            )
            eventarc = gcp(
                "identity_and_access_management", "civic-eventarc\nevent delivery"
            )
            storage_agent = gcp(
                "identity_and_access_management",
                "Cloud Storage\nservice agent\n(Google-managed)",
            )
            deployer = gcp(
                "workload_identity_pool",
                "civic-deployer\nGitHub deploy.yaml\nvia WIF only",
            )

        with cluster("Protected resources", "#e6f4ea"):
            bucket = gcp("cloud_storage", "Raw bucket")
            rawcur = gcp("bigquery", "BigQuery raw + curated")
            gemini = gcp("vertexai", "Gemini Embedding 2")
            retrieval = gcp("vertexai", "Agent Retrieval\ndata objects")
            ingestion = gcp("firestore", "Firestore ingestion")
            pubsub = gcp("pubsub", "Pub/Sub\n(Eventarc transport)")
            events = gcp("eventarc", "Eventarc trigger")
            run_worker = gcp("cloud_run", "civic-ingest-worker")
            registry = gcp("artifact_registry", "Artifact Registry\ncivic-images")
            run_all = gcp("cloud_run", "5 Cloud Run services\n+ their runtime accounts")
            rt_engine = gcp("vertexai", "Agent Runtime agent\n(update only)")

        ingest >> flow("objectViewer\n(bucket only)", SECURITY) >> bucket
        ingest >> flow("dataEditor + jobUser", SECURITY) >> rawcur
        ingest >> flow("aiplatform.user", SECURITY) >> gemini
        ingest >> flow("dataObjectWriter", SECURITY) >> retrieval
        (
            ingest
            >> flow("datastore.user,\ncondition: ingestion DB", SECURITY)
            >> ingestion
        )
        storage_agent >> flow("pubsub.publisher", SECURITY) >> pubsub
        eventarc >> flow("eventReceiver", SECURITY) >> events
        eventarc >> flow("run.invoker", SECURITY) >> run_worker
        (
            deployer
            >> flow("artifactregistry.writer\n(this repo only)", SECURITY)
            >> registry
        )
        (deployer >> flow("run.developer +\nserviceAccountUser", SECURITY) >> run_all)
        deployer >> flow("civicRuntimeDeployer\n(custom role)", SECURITY) >> rt_engine
        owner >> flow("dataset OWNER\n(Terraform ACL)", CONTROL, "dashed") >> rawcur


def hld_delivery() -> None:
    with diagram(
        "hld-4-delivery", "Delivery: CI, manual deploy through WIF, Terraform"
    ):
        dev = User("Developer / owner")
        github = Github("GitHub main")
        with cluster("GitHub Actions", "#f1f3f4"):
            ci = GithubActions(
                "ci.yaml\nruff, unit, emulator,\nfrontend, terraform validate;\nno cloud credentials"
            )
            deploy = GithubActions(
                "deploy.yaml\nmanual Run workflow on main;\nCI again first"
            )
            build = Docker("docker build on runner\nlinux/amd64, git-<sha12> tag")
        with cluster("Google Cloud", "#e8f0fe"):
            wif = gcp(
                "workload_identity_pool",
                "WIF pool github\naccepts only this repo, main,\nworkflow_dispatch, deploy.yaml",
            )
            deployer = gcp(
                "identity_and_access_management", "civic-deployer\n1 h token, no keys"
            )
            registry = gcp(
                "artifact_registry", "Artifact Registry civic-images\nimmutable tags"
            )
            run = gcp(
                "cloud_run",
                "5 Cloud Run services: agent,\nMCP, A2A analytics, action, worker;\nby digest, smoke test, rollback",
            )
            runtime = gcp(
                "vertexai",
                "Agent Runtime\nupdate-only job:\nnew revision, latest traffic",
            )
            state = gcp("cloud_storage", "Terraform state bucket\nversioned")
            infra = gcp(
                "identity_and_access_management",
                "IAM, data stores, services,\ngateway, Eventarc, monitoring",
            )
        tf = Terraform("Terraform\nowner reviews plan,\napplies tfplan by hand")
        with cluster("One-time owner bootstrap (Console / gcloud)", "#fef7e0"):
            project = gcp("project", "Dedicated dev project\ntrial billing linked")
            apis = gcp(
                "cloud_apis",
                "APIs enabled (Service Usage)\nVertex AI, BigQuery, Run, Eventarc,\nAPI Gateway, Model Armor, STS …",
            )
            budget = gcp("billing", "Billing budget\nemail at 50 / 90 / 100 %")
            idp = gcp(
                "identity_platform",
                "Identity Platform\nemail/password, sign-up off,\nowner-created users",
            )
            openapi = Python(
                "render_openapi.py\napi/openapi.yaml →\nAPI Gateway config"
            )
            data_load = Python(
                "data bootstrap scripts\ndownload, bq load, SQL,\nembed, upsert (LLD §10)"
            )
        cr_agent = gcp(
            "identity_and_access_management",
            "Cloud Run service agent\npulls the image by digest",
        )

        dev >> flow("push / PR") >> github >> flow() >> ci
        dev >> flow("Run workflow", CONTROL) >> deploy
        (
            deploy
            >> flow("OIDC token", CONTROL)
            >> wif
            >> flow("impersonate", CONTROL)
            >> deployer
        )
        (
            deploy
            >> flow(color=CONTROL)
            >> build
            >> flow("push as civic-deployer", CONTROL)
            >> registry
        )
        deployer >> flow("update image", CONTROL) >> run
        deployer >> flow("agent_runtime input", CONTROL) >> runtime
        dev >> flow("plan / apply", CONTROL) >> tf
        tf >> flow("state + lock", OPS) >> state
        tf >> flow("configuration", CONTROL) >> infra
        dev >> flow("once", CONTROL, "dashed") >> project
        project >> flow(color=CONTROL, style="dashed") >> apis
        project >> flow(color=CONTROL, style="dashed") >> budget
        project >> flow(color=CONTROL, style="dashed") >> idp
        project >> flow("hand-made\nstate bucket", CONTROL, "dashed") >> state
        openapi >> flow("config", CONTROL) >> infra
        data_load >> flow("snapshot data", DATA) >> infra
        registry >> flow(color=OPS) >> cr_agent >> flow(color=OPS) >> run


def hld_observability() -> None:
    with diagram("hld-5-observability", "Observability, alerting and cost control"):
        with cluster("Workloads", "#e8f0fe"):
            gw = gcp("cloud_api_gateway", "API Gateway\nstarts the trace")
            services = gcp(
                "cloud_run",
                "civic-agent, civic-mcp,\ncivic-analytics-a2a, civic-action,\nworker: JSON logs + trace ID",
            )
            runtime = gcp(
                "vertexai",
                "Agent Runtime\nmanaged telemetry on;\nlogs, traces, metrics",
            )
            armor = gcp(
                "security_command_center",
                "Model Armor verdicts\nstage, outcome, matched\nfilter names (no text)",
            )
        with cluster("Cloud Observability", "#f1f3f4"):
            trace = gcp("trace", "Cloud Trace\n10 % sampling;\nspans across services")
            logging = gcp(
                "cloud_logging",
                "Cloud Logging\nallowlisted fields only, no prompts/PII\nchat_turn, model_armor, a2a_task,\na2a_delegation, http_request,\nproposal_*, ingest_*",
            )
            metrics = gcp(
                "cloud_monitoring",
                "6 log-based metrics\nlatency, tokens, BQ bytes,\nturns, ingest problems",
            )
            alerts = gcp(
                "cloud_monitoring",
                "Dashboard + 4 alerts\nchat errors, ingestion,\n5xx, p95 > 20 s",
            )
        billing = gcp("billing", "Billing budget\n50 / 90 / 100 % emails")
        owner = User("Owner email")
        evals = Python("scripts/eval_cases.py\n32 cases via gateway,\ncost by trace ID")

        gw >> flow("traceparent", OPS) >> services
        services >> flow("spans", OPS) >> trace
        runtime >> flow("spans", OPS) >> trace
        runtime >> flow("logs", OPS) >> logging
        armor >> flow("model_armor event", OPS, "dotted") >> logging
        (
            services
            >> flow("structured logs", OPS)
            >> logging
            >> flow(color=OPS)
            >> metrics
            >> flow(color=OPS)
            >> alerts
        )
        alerts >> flow("notify", SECURITY) >> owner
        billing >> flow("notify", SECURITY) >> owner
        evals >> flow("regression run") >> gw


def lld_chat() -> None:
    with diagram(
        "lld-1-chat-request",
        "Chat request: authentication chain and checks (numbered in order)",
    ):
        browser = User("Browser\n127.0.0.1 only")
        with cluster("Next.js route handlers (server side)", "#f1f3f4"):
            login = Nextjs("/api/login\nAPI key never reaches\nthe browser")
            chat = Nextjs("/api/chat\nreads httpOnly cookie,\nadds user token")
        idp = gcp(
            "identity_platform",
            "Identity Platform\nsignInWithPassword\n→ user ID token",
        )
        gw = gcp(
            "cloud_api_gateway",
            "API Gateway\nchecks issuer, JWKS,\naudience → else 401",
        )
        with cluster(
            "civic-agent (Cloud Run, IAM: invoker = civic-gateway)", "#e8f0fe"
        ):
            auth = FastAPI("gateway_auth\ngateway SA token + UID\nallowlist → else 403")
            limits = Python("limits\n10 msgs/min per user,\n2,000 chars, session owner")
            workflow = Python("ADK Workflow\nsupervisor graph,\n30 s deadline")
        armor = gcp(
            "security_command_center",
            "Model Armor\nmessage in, answer out;\nmatch → fixed reply",
        )
        sessions = gcp(
            "firestore", "Firestore sessions\noptimistic revision;\nstale writer → 409"
        )

        browser >> flow("1 email + password") >> login >> flow("2") >> idp
        login >> flow("3 Set-Cookie\nSameSite=Strict") >> browser
        browser >> flow("4 message") >> chat >> flow("5 Bearer user token") >> gw
        gw >> flow("6 civic-gateway ID token +\nX-Forwarded-Authorization") >> auth
        auth >> flow("7") >> limits >> flow("8 screen message", SECURITY) >> armor
        (
            limits
            >> flow("9 run turn")
            >> workflow
            >> flow("10 events + state", DATA)
            >> sessions
        )
        workflow >> flow("11 screen answer", SECURITY) >> armor


def lld_workflow() -> None:
    with diagram(
        "lld-2-workflow",
        "Supervisor workflow (ADK graph): model nodes vs deterministic code nodes",
        direction="TB",
        ranksep="0.9",
    ):
        armor_in = gcp(
            "security_command_center",
            "Model Armor (input)\nbefore the graph runs;\nmatch → fixed refusal",
        )
        armor_out = gcp(
            "security_command_center",
            "Model Armor (output)\nevery final answer;\nmatch → withheld",
        )
        start = Python("intake\ncode: length and\nempty checks")
        router = gcp("vertexai", "router (LLM)\nstructured RouteDecision,\nno tools")
        dispatch = Python(
            "dispatch (code)\nvalidates route; lookup\nneeds an 8-9 digit ID"
        )
        with cluster("knowledge", "#fef7e0"):
            knowledge = gcp(
                "vertexai",
                "answer_knowledge\nretrieve top 5\n→ Gemini; citations\nvalidated in code",
            )
        with cluster("analytics", "#e6f4ea"):
            analytics = gcp(
                "cloud_run",
                "remote_analytics\nA2A client →\ncivic-analytics-a2a\n(in-process on\nAgent Runtime)",
            )
        with cluster("lookup", "#e8f0fe"):
            lookup = gcp(
                "cloud_run",
                "lookup\nMCP client →\ncivic-mcp\nallowlist: lookup_request;\nno model call",
            )
        with cluster("proposal", "#fce8e6"):
            proposal = gcp(
                "vertexai",
                "proposal_specialist\npropose_mock_ticket → pending;\nrefused on Agent Runtime",
            )
        with cluster("compound (parallel)", "#f3e8fd"):
            ck = gcp("vertexai", "compound_knowledge")
            ca = gcp("bigquery", "compound_analytics")
            join = Python("join + merge\npropose only if asked\nand both succeeded")
        fixed = Python("clarify / unsupported /\nreject: fixed replies,\nno data tools")

        armor_in >> flow("pass", SECURITY) >> start
        start >> flow("ok") >> router >> flow() >> dispatch
        knowledge >> flow("answer", SECURITY, "dotted") >> armor_out
        analytics >> flow("answer", SECURITY, "dotted") >> armor_out
        lookup >> flow("answer", SECURITY, "dotted") >> armor_out
        dispatch >> flow("knowledge") >> knowledge
        dispatch >> flow("analytics") >> analytics
        dispatch >> flow("lookup") >> lookup
        dispatch >> flow("proposal") >> proposal
        dispatch >> flow("compound") >> ck
        dispatch >> flow("compound") >> ca
        ck >> flow() >> join
        ca >> flow() >> join
        join >> flow("propose", style="dashed") >> proposal
        dispatch >> flow("clarify / unsupported", OPS) >> fixed
        start >> flow("reject", OPS) >> fixed


def lld_analytics() -> None:
    with diagram(
        "lld-3-analytics",
        "Analytics: remote agent over A2A and the SQL safety pipeline",
    ):
        agent = gcp(
            "cloud_run",
            "civic-agent\nA2A client: card cached 5 min,\n20 s deadline, CancelTask",
        )
        with cluster("civic-analytics-a2a (identity civic-analytics)", "#e6f4ea"):
            card = Python(
                "Agent Card\nserved after ID-token check;\nclient checks name + origin"
            )
            planner = gcp("vertexai", "planner (LLM)\nSqlPlan JSON:\nSQL + date range")
            validator = Python(
                "sql_validator (sqlglot)\nSELECT only, one view,\nallowlisted columns/functions"
            )
            coverage = Python(
                "coverage check\ndates inside snapshot\n2025-01-01 … 2025-01-07"
            )
            explainer = gcp("vertexai", "explainer (LLM)\nsummary from ≤ 50 rows")
        dry = gcp(
            "bigquery", "BigQuery dry run\nbytes estimate before\nany billed query"
        )
        query = gcp(
            "bigquery",
            "serving.request_analytics\nmaximum_bytes_billed 100 MB,\n≤ 100 rows, labelled job",
        )

        agent >> flow("1 GET card") >> card
        agent >> flow("2 SendStreamingMessage") >> planner
        planner >> flow("3") >> coverage >> flow("4") >> validator
        validator >> flow("fixable → retry (≤ 3)", CONTROL, "dashed") >> planner
        validator >> flow("5", DATA) >> dry >> flow("6", DATA) >> query
        query >> flow("7 rows", DATA) >> explainer
        (
            explainer
            >> flow("8 artifact: summary +\nAnalyticsResult (schema-checked)")
            >> agent
        )


def lld_approval() -> None:
    with diagram(
        "lld-4-approval", "Proposal and human approval (action policy service)"
    ):
        user = Users("Chat user")
        agent = gcp("cloud_run", "civic-agent\nmachine identity:\nmay only propose")
        approver = User("Approver\nallowlisted Google sub,\nnot the requester")
        with cluster("civic-action (Cloud Run)", "#fce8e6"):
            propose = FastAPI("POST /proposals\nverify machine token;\nidempotency key")
            read = FastAPI("GET /proposals/{id}\nrequester or approver\nonly, else 404")
            decide = FastAPI(
                "POST /approvals/{id}\nexpected version + payload\nhash; expiry 15 min"
            )
        with cluster("Firestore actions database", "#e6f4ea"):
            proposals = gcp(
                "firestore",
                "action_proposals\nstate, version, payload_hash,\nrequester, expires_at",
            )
            idem = gcp(
                "firestore", "idempotency_keys\nsame request → same\nproposal (TTL)"
            )
            tickets = gcp(
                "firestore", "service_tickets\ntkt-<hash(id)>:\none ticket per proposal"
            )
            audit = gcp("firestore", "audit_events\nwho did what, when")

        user >> flow("draft a complaint") >> agent >> flow("1 propose") >> propose
        propose >> flow("2 transaction: PENDING v1", DATA) >> proposals
        propose >> flow(color=DATA) >> idem
        approver >> flow("3 read", SECURITY) >> read >> flow(color=DATA) >> proposals
        approver >> flow("4 approve / reject", SECURITY) >> decide
        decide >> flow("5 EXECUTED v2 / REJECTED", DATA) >> proposals
        decide >> flow("6 exactly one", DATA) >> tickets
        decide >> flow(color=DATA) >> audit


def lld_ingestion() -> None:
    with diagram(
        "lld-5-ingestion", "Event-driven ingestion: manifest-last, leased, idempotent"
    ):
        owner = User("Uploader\nfiles first,\nmanifest.json last")
        bucket = gcp("cloud_storage", "Raw bucket\ningest/<run>/…")
        eventarc = gcp("eventarc", "Eventarc trigger\nobject finalized")
        pubsub = gcp(
            "pubsub", "Pub/Sub subscription\nack deadline 600 s,\nredelivery on 500"
        )
        with cluster(
            "civic-ingest-worker (internal ingress, 600 s timeout)", "#e8f0fe"
        ):
            handler = Python("POST /events\nnon-manifest → 200 ignored")
            verify = Python(
                "verify manifest\nSHA-256, sizes, counts;\nbad → QUARANTINED"
            )
            load = Python("load\nstaging → insert-only MERGE\n→ check → drop staging")
            embed = gcp("vertexai", "embed new chunks only\n≤ 250 new vectors per run")
        ledger = gcp(
            "firestore",
            "ingestion_runs\nkey sha256(object#generation);\nlease 900 s, ≤ 5 attempts",
        )
        bq = gcp(
            "bigquery",
            "curated.service_requests\npartitioned by day,\nclustered by snapshot",
        )
        retrieval = gcp(
            "vertexai", "Agent Retrieval\nskip identical objects,\nstop on conflict"
        )

        (
            owner
            >> flow("1 upload", DATA)
            >> bucket
            >> flow("2", DATA)
            >> eventarc
            >> flow(color=DATA)
            >> pubsub
        )
        (
            pubsub
            >> flow("3 push", DATA)
            >> handler
            >> flow("4 claim run", CONTROL)
            >> ledger
        )
        handler >> flow("5") >> verify >> flow("6") >> load >> flow("7", DATA) >> bq
        load >> flow("8") >> embed >> flow("9", DATA) >> retrieval
        load >> flow("10 COMPLETED if lease held", CONTROL, "dashed") >> ledger


def lld_data() -> None:
    with diagram(
        "lld-6-data-model",
        "Data model: where each piece of state lives and who can touch it",
        direction="TB",
        ranksep="0.8",
    ):
        with cluster("BigQuery (us-central1)", "#e6f4ea"):
            raw = gcp(
                "bigquery", "raw.requests_<snapshot>\nCSV load, one table\nper snapshot"
            )
            curated = gcp(
                "bigquery",
                "curated.service_requests\nunique_key, created_date,\nclosed_date, agency,\ncomplaint_type, borough,\nstatus, snapshot_id",
            )
            serving = gcp(
                "bigquery",
                "serving.request_analytics\nauthorized view: active\nsnapshot only",
            )
            evaluation = gcp(
                "bigquery",
                "evaluation\nreserved, empty: baselines\nare JSON fixtures in evals/",
            )
        with cluster("Agent Retrieval collection civic-knowledge-v1", "#fef7e0"):
            vectors = gcp(
                "vertexai",
                "data objects (one per chunk)\nchunk_id, doc_id, title,\nsource_url, chunk_text,\ncontent_hash, snapshot_id\n+ embedding (768-d)",
            )
        with cluster("Firestore named databases (database-scoped IAM)", "#e8f0fe"):
            sessions = gcp(
                "firestore",
                "sessions DB (civic-agent only)\nsessions/{id}: user_id, state_json,\nrevision, expire_at\n└ events: event_json, TTL",
            )
            actions = gcp(
                "firestore",
                "actions DB (civic-action only)\naction_proposals, service_tickets,\naudit_events, idempotency_keys",
            )
            ingestion = gcp(
                "firestore",
                "ingestion DB (civic-ingest only)\ningestion_runs: object, generation,\nstate, attempt, lease_until",
            )
        with cluster("Cloud Storage", "#f1f3f4"):
            snapshots = gcp(
                "cloud_storage",
                "<project>-civic-raw\nsnapshots/<id>/ (immutable)\ningest/<run>/ (events)",
            )

        (
            snapshots
            >> flow("bq load", DATA)
            >> raw
            >> flow("dedupe MERGE", DATA)
            >> curated
        )
        curated >> flow("filtered view", DATA) >> serving
        snapshots >> flow("transform → chunk\n→ embed → upsert", DATA) >> vectors
        serving >> Edge(style="invis") >> evaluation
        sessions >> Edge(style="invis") >> actions >> Edge(style="invis") >> ingestion


def lld_mcp() -> None:
    with diagram(
        "lld-7-mcp", "MCP: read-only tool server for record lookups and summaries"
    ):
        with cluster("Callers", "#f1f3f4"):
            agent = gcp(
                "cloud_run",
                "civic-agent MCP client\nallowlist: lookup_request only;\nfresh stateless session per call",
            )
            runtime = gcp(
                "vertexai",
                "Agent Runtime\nsame client and allowlist\n(identity civic-runtime)",
            )
        iam = gcp(
            "identity_and_access_management",
            "Cloud Run IAM\ninvoker: civic-agent,\ncivic-runtime only",
        )
        with cluster("civic-mcp (identity civic-mcp)", "#e8f0fe"):
            server = Python(
                "MCPServer civic-311-readonly\nstreamable HTTP /mcp,\nstateless, JSON responses",
            )
            lookup = Python(
                "lookup_request\nrequest_id: ^\\d{8,9}$\nstatus, agency, borough, dates",
            )
            borough = Python("get_borough_summary\nborough enum\ncounts by category")
            agency = Python(
                "get_agency_summary\nagency ^[A-Z]{2,6}$\nclosures, median close time"
            )
        bq = gcp(
            "bigquery",
            "serving.request_analytics\nparameterized queries,\njob labels, 100 MB cap",
        )
        trace = gcp("trace", "Trace + logs\nhttp_request event\nper call, trace ID")

        agent >> flow("1 ID token for MCP_URL") >> iam
        runtime >> flow("1 ID token", style="dashed") >> iam
        iam >> flow("2 initialize, tools/call") >> server
        server >> flow("3 read-only annotation") >> lookup
        server >> flow() >> borough
        server >> flow() >> agency
        lookup >> flow("4 @request_id", DATA) >> bq
        borough >> flow(color=DATA) >> bq
        agency >> flow(color=DATA) >> bq
        server >> flow("spans", OPS, "dotted") >> trace


def lld_model_armor() -> None:
    with diagram(
        "lld-8-model-armor", "Model Armor: screening on the way in and on the way out"
    ):
        user = Users("Chat user")
        with cluster("civic-agent", "#e8f0fe"):
            api = FastAPI("POST /chat\nafter auth and\nrate limit")
            screen_in = Python("screen('prompt')\n2 s timeout;\nnever raises")
            workflow = Python("ADK workflow\nruns only if the\nmessage passed")
            screen_out = Python(
                "screen('response')\nfinal text only;\nerror → answer kept"
            )
            policy = Python(
                "prompt ERROR / timeout:\nread-only turn continues,\nproposals refused"
            )
        with cluster("Model Armor (us-central1)", "#fce8e6"):
            template = gcp(
                "security_command_center",
                "template civic-chat-screen\nsanitizeUserPrompt /\nsanitizeModelResponse",
            )
            filters = gcp(
                "security_command_center",
                "filters: prompt injection\n+ jailbreak, RAI, sensitive\ndata, malicious URLs",
            )
        refusal = Python(
            "FLAG on prompt:\nfixed refusal, route\nblocked, no model call"
        )
        withheld = Python(
            "FLAG on response:\nanswer, citations and\nanalytics withheld"
        )
        logs = gcp(
            "cloud_logging",
            "model_armor event\nscreen_stage, screen_outcome,\nscreen_filters, duration_ms;\nscreened text never logged",
        )

        user >> flow("1 message") >> api >> flow("2") >> screen_in
        (
            screen_in
            >> flow("3 sanitize", SECURITY)
            >> template
            >> flow(color=SECURITY)
            >> filters
        )
        screen_in >> flow("4 PASS") >> workflow >> flow("5") >> screen_out
        screen_out >> flow("6 sanitize", SECURITY) >> template
        screen_in >> flow("FLAG", SECURITY) >> refusal
        screen_out >> flow("FLAG", SECURITY) >> withheld
        screen_in >> flow("ERROR", CONTROL, "dashed") >> policy
        screen_in >> flow("verdict", OPS, "dotted") >> logs
        screen_out >> flow("verdict", OPS, "dotted") >> logs


def lld_agent_runtime() -> None:
    with diagram(
        "lld-9-agent-runtime",
        "Agent Runtime: read-only supervisor on Vertex AI (deploy and call paths)",
    ):
        with cluster("Deploy (source, no image to manage)", "#f1f3f4"):
            script = Python(
                "agent_runtime_deploy.py\ncopies civic-agent settings;\nsource packages ≤ 8 MB",
            )
            job = GithubActions(
                "deploy.yaml agent-runtime job\nupdate only, as civic-deployer\n(civicRuntimeDeployer role)"
            )
        with cluster("Vertex AI Agent Runtime (us-central1)", "#f3e8fd"):
            build = gcp(
                "artifact_registry",
                "Google-managed build\nimage kept in a Google\ntenant project",
            )
            engine = gcp(
                "vertexai",
                "civic-agent-runtime\nAdkApp(app.agent), label\ncommit=<sha12>; min 0, max 1",
            )
            revisions = gcp(
                "vertexai",
                "runtime revisions\ntraffic: always latest\n(pinning a revision: untested)",
            )
            sessions = gcp(
                "vertexai",
                "managed sessions\nper user_id, stored\nby Agent Runtime",
            )
        caller = User(
            "IAM caller\naiplatform.reasoningEngines.query\n(Console Playground, script)"
        )
        with cluster("Tools, as civic-runtime", "#e6f4ea"):
            gemini = gcp("vertexai", "Gemini\nrouter, planner,\nanswers")
            retrieval = gcp("vertexai", "Agent Retrieval\nquery-only role")
            bq = gcp(
                "bigquery",
                "serving view\nanalytics in-process\n(ANALYTICS_BACKEND=local)",
            )
            mcp = gcp("cloud_run", "civic-mcp\ninvoker on this\nservice only")
        action = gcp(
            "cloud_run",
            "civic-action\nnot reachable: AGENT_READ_ONLY\n→ read_only_deployment",
        )

        (
            script
            >> flow("create / update", CONTROL)
            >> build
            >> flow(color=CONTROL)
            >> engine
        )
        job >> flow("update", CONTROL) >> build
        engine >> flow(color=CONTROL) >> revisions
        caller >> flow("query / stream_query") >> engine
        engine >> flow(color=DATA) >> sessions
        engine >> flow() >> gemini
        engine >> flow() >> retrieval
        engine >> flow("validated SQL", DATA) >> bq
        engine >> flow("lookup (ID token)") >> mcp
        engine >> flow("refused", SECURITY, "dotted") >> action


def lld_bootstrap() -> None:
    with diagram(
        "lld-10-data-bootstrap",
        "Initial data load: snapshot, BigQuery layers and knowledge index (run once by the owner)",
    ):
        owner = User("Owner\nADC; impersonates\ncivic-ingest for upserts")
        nyc = Internet(
            "NYC Open Data (Socrata)\n311 requests 2025-01-01 … 07\n+ 311 service pages"
        )
        with cluster("Developer machine (uv run)", "#f1f3f4"):
            download = Python(
                "download_data.py\nbounded: ≤ 150k requests,\n≤ 3k docs; manifest + SHA-256"
            )
            render = Python("render_sql.py\nfills PROJECT_ID,\nSNAPSHOT_ID into sql/")
            transform = Python(
                "ingestion.transform\nservice pages → chunks\n(~500 tokens each)"
            )
            embed = Python("ingestion.embed\nbatches, 768-d")
            create = Python("create_collection.py\nschema from\ncollection.json")
            upsert = Python("ingestion.upsert\nidempotent by\ncontent_hash")
            checks = Python(
                "verify_retrieval.py, eval_rag.py,\nrun_baselines.py →\nevals/fixtures/"
            )
        bucket = gcp(
            "cloud_storage", "Raw bucket\nsnapshots/<SNAP>/\n(SNAP = manifest hash)"
        )
        with cluster("BigQuery (us-central1)", "#e6f4ea"):
            raw = gcp("bigquery", "raw.requests_<SNAP>\nbq load, explicit schema")
            curated = gcp("bigquery", "curated.service_requests\nsql/01: dedupe MERGE")
            serving = gcp(
                "bigquery", "serving.request_analytics\nsql/02: authorized view"
            )
        gemini = gcp("vertexai", "Gemini Embedding 2\nglobal endpoint")
        retrieval = gcp(
            "vertexai", "Agent Retrieval\ncivic-knowledge-v1\n(later Terraform-managed)"
        )

        owner >> flow("1 run") >> download >> flow("2 GET", DATA) >> nyc
        download >> flow("3 gcloud storage cp", DATA) >> bucket
        bucket >> flow("4 bq load", DATA) >> raw
        render >> flow("5", CONTROL) >> curated
        raw >> flow(color=DATA) >> curated >> flow("6", DATA) >> serving
        download >> flow("7 data/raw (local)", DATA) >> transform
        transform >> flow("8 chunks.ndjson") >> embed >> flow(color=DATA) >> gemini
        create >> flow("9 create once", CONTROL) >> retrieval
        (
            embed
            >> flow("10 embeddings.ndjson")
            >> upsert
            >> flow("as civic-ingest", DATA)
            >> retrieval
        )
        checks >> flow("11 read-only checks", OPS, "dashed") >> serving
        checks >> flow(color=OPS, style="dashed") >> retrieval


def hld_universal() -> None:
    with diagram(
        "hld-0-universal",
        "CivicAgent AI: universal high-level design (every component, one view)",
        ranksep="1.3",
        nodesep="0.55",
    ):
        user = Users("Chat user")
        approver = User("Human approver\nsecond person")
        owner = User("Owner / operator")
        nyc = Internet("NYC Open Data\n311 requests +\nservice pages")

        with cluster("Client (developer machine)", "#f1f3f4"):
            ui = Nextjs("Next.js UI\nhttpOnly cookie")
            scripts = Python(
                "bootstrap + eval scripts\ndownload, SQL, embed,\nupsert, eval_cases"
            )

        with cluster("Delivery (GitHub + Google Cloud)", "#fef7e0"):
            github = Github("GitHub repo")
            ci = GithubActions("ci.yaml\nno cloud credentials")
            deploy = GithubActions("deploy.yaml\nmanual, main only")
            wif = gcp("workload_identity_pool", "WIF pool github\n→ civic-deployer")
            registry = gcp("artifact_registry", "Artifact Registry\ncivic-images")
            tf = Terraform("Terraform\nowner plan/apply")
            state = gcp("cloud_storage", "tfstate bucket")

        with cluster("Google Cloud project (us-central1)", "#ffffff"):
            with cluster("Edge and identity", "#fce8e6"):
                idp = gcp("identity_platform", "Identity Platform\ninvited users")
                gw = gcp(
                    "cloud_api_gateway", "API Gateway civic-gw\nPOST /chat, JWT check"
                )
                armor = gcp(
                    "security_command_center",
                    "Model Armor\ncivic-chat-screen\nprompt + response",
                )

            with cluster("Serving: private Cloud Run (min 0 / max 1)", "#e8f0fe"):
                agent = gcp("cloud_run", "civic-agent\nADK supervisor")
                mcp = gcp("cloud_run", "civic-mcp\nMCP server, 3 tools")
                a2a = gcp("cloud_run", "civic-analytics-a2a\nA2A agent, text-to-SQL")
                action = gcp("cloud_run", "civic-action\npropose / approve")

            with cluster("Vertex AI Agent Runtime (read-only)", "#f3e8fd"):
                runtime = gcp("vertexai", "civic-agent-runtime\nAdkApp, same workflow")
                rt_sessions = gcp("vertexai", "managed sessions\n+ revisions")

            with cluster("Generative AI (Vertex AI, global)", "#fef7e0"):
                gemini = gcp("vertexai", "Gemini 3.1\nFlash-Lite")
                embed = gcp("vertexai", "Gemini Embedding 2\n768-d")
                retrieval = gcp("vertexai", "Agent Retrieval\ncivic-knowledge-v1")

            with cluster("Data", "#e6f4ea"):
                gcs = gcp("cloud_storage", "Raw bucket\nsnapshots/, ingest/")
                bq = gcp("bigquery", "BigQuery\nraw → curated → serving")
                fs_sessions = gcp("firestore", "Firestore sessions")
                fs_actions = gcp("firestore", "Firestore actions")
                fs_ingest = gcp("firestore", "Firestore ingestion")

            with cluster("Event-driven ingestion", "#e6f4ea"):
                eventarc = gcp("eventarc", "Eventarc trigger")
                pubsub = gcp("pubsub", "Pub/Sub")
                worker = gcp("cloud_run", "civic-ingest-worker\ninternal ingress")

            with cluster("Security and operations", "#f1f3f4"):
                iam = gcp(
                    "identity_and_access_management",
                    "IAM: 9 service accounts,\nscoped roles, no keys",
                )
                obs = gcp("cloud_logging", "Logging + Trace")
                mon = gcp("cloud_monitoring", "Monitoring\n6 metrics, 4 alerts")
                budget = gcp("billing", "Billing budget")

        user >> flow("1 sign in") >> ui >> flow() >> idp
        ui >> flow("2 POST /chat") >> gw >> flow("3 civic-gateway token") >> agent
        agent >> flow("4 screen", SECURITY) >> armor
        agent >> flow("route, answer") >> gemini
        agent >> flow() >> embed
        agent >> flow("search") >> retrieval
        agent >> flow("MCP lookup") >> mcp >> flow(color=DATA) >> bq
        agent >> flow("A2A task") >> a2a >> flow("validated SQL", DATA) >> bq
        a2a >> flow() >> gemini
        agent >> flow("propose") >> action >> flow(color=DATA) >> fs_actions
        agent >> flow(color=DATA) >> fs_sessions
        approver >> flow("approve", SECURITY) >> action
        owner >> flow("IAM query", style="dashed") >> runtime
        runtime >> flow(color=DATA, style="dashed") >> rt_sessions
        runtime >> flow("MCP", style="dashed") >> mcp
        runtime >> flow(style="dashed") >> gemini
        runtime >> flow(style="dashed") >> retrieval
        runtime >> flow("in-process SQL", DATA, "dashed") >> bq
        runtime >> flow("refused", SECURITY, "dotted") >> action
        nyc >> flow(color=DATA) >> scripts >> flow("first load", DATA) >> gcs
        scripts >> flow(color=DATA, style="dashed") >> retrieval
        gcs >> flow("finalized", DATA) >> eventarc >> flow(color=DATA) >> pubsub
        pubsub >> flow("push", DATA) >> worker
        worker >> flow(color=DATA) >> bq
        worker >> flow(color=DATA) >> embed
        worker >> flow(color=DATA) >> retrieval
        worker >> flow(color=DATA) >> fs_ingest
        owner >> flow(color=CONTROL) >> github >> flow() >> ci
        owner >> flow("Run workflow", CONTROL) >> deploy
        deploy >> flow("OIDC", CONTROL) >> wif
        deploy >> flow("image", CONTROL) >> registry >> flow(color=CONTROL) >> agent
        wif >> flow("update", CONTROL, "dashed") >> runtime
        owner >> flow("plan / apply", CONTROL) >> tf >> flow(color=OPS) >> state
        tf >> flow("config", CONTROL) >> iam
        agent >> flow("logs, spans", OPS, "dotted") >> obs >> flow(color=OPS) >> mon
        mon >> flow("alerts", OPS) >> owner
        budget >> flow("emails", OPS) >> owner


def lld_universal() -> None:
    with diagram(
        "lld-0-universal",
        "CivicAgent AI: universal low-level design (internals, checks and stores)",
        ranksep="1.1",
        nodesep="0.4",
    ):
        user = Users("Chat user")
        approver = User("Approver\nallowlisted sub")
        caller = User("IAM caller\nreasoningEngines.query")

        with cluster("Next.js route handlers", "#f1f3f4"):
            login = Nextjs("/api/login\nsignInWithPassword")
            chat_ui = Nextjs("/api/chat\nBearer user token")
        idp = gcp("identity_platform", "Identity Platform\nuser ID token")
        gw = gcp("cloud_api_gateway", "API Gateway\nissuer, JWKS, audience")

        with cluster("civic-agent (Cloud Run, invoker: civic-gateway)", "#e8f0fe"):
            auth = FastAPI("gateway_auth\nSA token + UID allowlist")
            limits = Python("limits\n10/min, 2,000 chars,\nsession owner")
            screen_in = Python(
                "screen('prompt')\n2 s; FLAG → blocked;\nERROR → no proposals"
            )
            intake = Python("intake\nlength, empty")
            router = gcp("vertexai", "router (LLM)\nRouteDecision")
            dispatch = Python("dispatch (code)\nvalidated route")
            knowledge = gcp("vertexai", "answer_knowledge\ntop 5, cited")
            remote = Python("remote_analytics\nA2A client, 20 s,\nCancelTask")
            lookup = Python("lookup\nMCP client,\nallowlist")
            proposal = gcp("vertexai", "proposal_specialist\npropose_mock_ticket")
            compound = Python("compound\nknowledge ∥ count")
            fixed = Python("clarify / unsupported\n/ reject_input")
            screen_out = Python("screen('response')\nFLAG → withheld")

        with cluster("Model Armor (us-central1)", "#fce8e6"):
            armor = gcp(
                "security_command_center",
                "civic-chat-screen\nPI + jailbreak, RAI,\nSDP, malicious URLs",
            )

        with cluster("civic-mcp (MCPServer, streamable HTTP /mcp)", "#e8f0fe"):
            t_lookup = Python("lookup_request\n^\\d{8,9}$")
            t_borough = Python("get_borough_summary\nborough enum")
            t_agency = Python("get_agency_summary\n^[A-Z]{2,6}$")

        with cluster("civic-analytics-a2a (A2A 1.0 JSON-RPC)", "#e6f4ea"):
            card = Python("Agent Card\nauth required")
            planner = gcp("vertexai", "planner (LLM)\nSqlPlan")
            validator = Python("coverage + sqlglot\nvalidator, ≤ 3 tries")
            explainer = gcp("vertexai", "explainer (LLM)\n≤ 50 rows")

        with cluster("civic-action (policy service)", "#fce8e6"):
            p_create = FastAPI("POST /proposals\nmachine token,\nidempotency key")
            p_read = FastAPI("GET /proposals/{id}\nrequester/approver")
            p_decide = FastAPI("POST /approvals/{id}\nversion + hash, 15 min")

        with cluster("Agent Runtime (read-only AdkApp)", "#f3e8fd"):
            rt = gcp(
                "vertexai", "civic-agent-runtime\nAGENT_READ_ONLY,\nanalytics local"
            )
            rt_sessions = gcp("vertexai", "managed sessions")

        with cluster("Vertex AI (global)", "#fef7e0"):
            embed = gcp("vertexai", "Gemini Embedding 2\n768-d")
            retrieval = gcp(
                "vertexai", "Agent Retrieval\nexact KNN, filters:\nsnapshot, model"
            )

        with cluster("BigQuery", "#e6f4ea"):
            raw = gcp("bigquery", "raw.requests_<SNAP>")
            curated = gcp(
                "bigquery", "curated.service_requests\npartitioned, clustered"
            )
            serving = gcp(
                "bigquery",
                "serving.request_analytics\nauthorized view;\n100 MB, ≤ 100 rows",
            )

        with cluster("Firestore (database-scoped IAM)", "#e8f0fe"):
            fs_sessions = gcp(
                "firestore", "sessions DB\nsessions + events,\nrevision, TTL 7 d"
            )
            fs_actions = gcp(
                "firestore",
                "actions DB\nproposals, idempotency,\ntickets, audit",
            )
            fs_ingest = gcp("firestore", "ingestion DB\nruns, lease 900 s")

        with cluster("Ingestion", "#e6f4ea"):
            bucket = gcp("cloud_storage", "Raw bucket\nmanifest last")
            eventarc = gcp("eventarc", "Eventarc")
            pubsub = gcp("pubsub", "Pub/Sub\nack 600 s")
            worker = Python("civic-ingest-worker\nverify → MERGE →\nembed new → upsert")

        with cluster("Operations", "#f1f3f4"):
            logs = gcp(
                "cloud_logging",
                "Logging: chat_turn, model_armor,\na2a_*, http_request,\nproposal_*, ingest_*",
            )
            trace = gcp("trace", "Cloud Trace\n10 % sampling")
            mon = gcp("cloud_monitoring", "6 metrics, dashboard,\n4 alerts")

        user >> flow("1") >> login >> flow("2") >> idp
        user >> flow("3") >> chat_ui >> flow("4") >> gw >> flow("5") >> auth
        auth >> flow("6") >> limits >> flow("7") >> screen_in
        screen_in >> flow("sanitize", SECURITY) >> armor
        screen_in >> flow("8 PASS") >> intake >> flow() >> router >> flow() >> dispatch
        dispatch >> flow() >> knowledge
        dispatch >> flow() >> remote
        dispatch >> flow() >> lookup
        dispatch >> flow() >> proposal
        dispatch >> flow() >> compound
        dispatch >> flow(color=OPS) >> fixed
        knowledge >> flow() >> embed
        knowledge >> flow("search") >> retrieval
        compound >> flow(color=DATA) >> serving
        lookup >> flow("ID token") >> t_lookup
        t_lookup >> flow(color=DATA) >> serving
        t_borough >> flow(color=DATA) >> serving
        t_agency >> flow(color=DATA) >> serving
        remote >> flow("ID token") >> card
        remote >> flow("task") >> planner >> flow() >> validator
        validator >> flow("dry run, query", DATA) >> serving
        serving >> flow("rows", DATA) >> explainer
        proposal >> flow("machine token") >> p_create >> flow(color=DATA) >> fs_actions
        approver >> flow(color=SECURITY) >> p_read >> flow(color=DATA) >> fs_actions
        approver >> flow(color=SECURITY) >> p_decide >> flow(color=DATA) >> fs_actions
        knowledge >> flow("9", SECURITY) >> screen_out
        screen_out >> flow("sanitize", SECURITY) >> armor
        limits >> flow("events", DATA) >> fs_sessions
        caller >> flow() >> rt >> flow(color=DATA) >> rt_sessions
        rt >> flow(style="dashed") >> t_lookup
        rt >> flow("local SQL", DATA, "dashed") >> serving
        rt >> flow(style="dashed") >> retrieval
        bucket >> flow(color=DATA) >> eventarc >> flow(color=DATA) >> pubsub
        pubsub >> flow("push", DATA) >> worker
        worker >> flow(color=CONTROL) >> fs_ingest
        raw >> flow(color=DATA) >> curated >> flow(color=DATA) >> serving
        worker >> flow("staging → MERGE", DATA) >> curated
        worker >> flow(color=DATA) >> embed
        worker >> flow(color=DATA) >> retrieval
        auth >> flow(color=OPS, style="dotted") >> logs
        auth >> flow(color=OPS, style="dotted") >> trace
        logs >> flow(color=OPS) >> mon

        with cluster("Delivery", "#fef7e0"):
            deploy = GithubActions(
                "deploy.yaml\nCI → build git-<sha12>\n→ smoke → rollback"
            )
            wif = gcp("workload_identity_pool", "WIF → civic-deployer\n1 h token")
            registry = gcp("artifact_registry", "civic-images\nimmutable tags")
            rt_deploy = Python("agent_runtime_deploy.py\n--update-only")
            tf = Terraform("Terraform\nconfig + IAM")
        gemini = gcp("vertexai", "Gemini 3.1 Flash-Lite\ntemperature 0,\ncapped tokens")

        router >> flow(style="dashed") >> gemini
        knowledge >> flow(style="dashed") >> gemini
        planner >> flow(style="dashed") >> gemini
        rt >> flow(style="dashed") >> gemini
        deploy >> flow("OIDC", CONTROL) >> wif >> flow(color=CONTROL) >> registry
        registry >> flow("by digest", CONTROL) >> auth
        deploy >> flow(color=CONTROL) >> rt_deploy >> flow(color=CONTROL) >> rt
        tf >> flow("env, IAM", CONTROL, "dashed") >> auth


def main() -> None:
    for render in (
        hld_universal,
        lld_universal,
        hld_context,
        hld_architecture,
        hld_security,
        hld_security_ops,
        hld_delivery,
        hld_observability,
        lld_chat,
        lld_workflow,
        lld_analytics,
        lld_approval,
        lld_ingestion,
        lld_data,
        lld_mcp,
        lld_model_armor,
        lld_agent_runtime,
        lld_bootstrap,
    ):
        render()
        print(f"rendered {render.__name__}")


if __name__ == "__main__":
    main()

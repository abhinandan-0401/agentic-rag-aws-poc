# Agentic RAG on AWS — Bedrock + AgentCore (PoC)

A compact, **deployable** proof-of-concept that runs a multi-step RAG **agent** on AWS-native services in the Mumbai (`ap-south-1`) region:

> **Amazon Bedrock Knowledge Bases** (managed retrieval) · **OpenSearch Serverless** (vector store) · **Guardrails for Amazon Bedrock** (contextual grounding + PII) · a **Strands** `Planner → Retriever → Validator` agent · hosted on **Amazon Bedrock AgentCore Runtime** with CloudWatch observability.

The domain is a small, **synthetic** enterprise-policy assistant (corpus in [`corpus/`](corpus/)) — the point is to exercise the *service choices and production wiring* end-to-end, not scale. Swap `corpus/` for the own documents and it works unchanged.

📖 **Deep dive:** see [`docs/EXPLAINER.md`](docs/EXPLAINER.md) for the architecture, design decisions, the real gotchas hit during deployment, and the data-residency / cost analysis.

## Architecture

```mermaid
flowchart LR
    Q[User prompt] --> AC[AgentCore Runtime<br/>per-session isolation · OTEL → CloudWatch]
    AC --> PL[Plan: decompose]
    PL --> RT[search_policies tool]
    RT --> VA[Validate: grounded only]
    RT --> KB[Bedrock Knowledge Base]
    KB --> AOSS[(OpenSearch Serverless<br/>HNSW · Titan v2 · 1024-d)]
    KB --> S3[(S3 corpus)]
    VA --> GR[Guardrails<br/>grounding + PII + denied topic]
    GR --> ANS[Cited answer]
    GEN[Amazon Nova Lite<br/>APAC inference profile] --- AC
```

The agent never answers from parametric memory: it **plans** (decomposes the question), **retrieves** (calls the Knowledge Base), and **validates** (uses only retrieved passages, cites sources, abstains when evidence is weak).

## Prerequisites
1. An AWS account with **AWS CLI v2** configured (`aws configure`); region **`ap-south-1`**.
2. **Bedrock model access** — Amazon models (Titan Embeddings V2 + Nova) are enabled by default; verify with `aws bedrock get-foundation-model-availability`. (This PoC uses no Anthropic models, so there's no use-case form.)
3. An **AWS Budget alarm** (~$20). ⚠️ OpenSearch Serverless bills ~$1/hr while the collection exists — **run the teardown when you're done.**
4. Python 3.10+.

## Quickstart

```bash
# 1) configure
cp config.example.sh config.sh          # edit: set AWS_ACCOUNT_ID; defaults are fine otherwise
source config.sh
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2) Tier A — the RAG core (S3 + OpenSearch Serverless + Bedrock KB + Guardrail + smoke test)
cd scripts
bash run_all.sh                          # ends by printing grounded, *cited* answers from the KB

# 3) Tier B — host the agent on AgentCore Runtime (non-interactive)
bash 04_deploy_agentcore.sh              # creates a least-privilege exec role, builds via CodeBuild, deploys, invokes

# 4) teardown (stops the billing)
source ../config.sh && python3 99_teardown.py
# if you ran Tier B:  cd ../agent && agentcore destroy
```

## Repository layout

| Path | Purpose |
|---|---|
| [`config.example.sh`](config.example.sh) | copy to `config.sh`, set the account id (gitignored) |
| [`corpus/`](corpus/) | synthetic enterprise-policy docs (the retrieval data) |
| [`scripts/00_preflight.sh`](scripts/00_preflight.sh) | verifies CLI/creds/model access before spending |
| [`scripts/01_provision_kb.py`](scripts/01_provision_kb.py) | S3 + OpenSearch Serverless (policies, collection, vector index) + IAM role + Bedrock KB + ingestion |
| [`scripts/02_create_guardrail.py`](scripts/02_create_guardrail.py) | Bedrock Guardrail: contextual grounding + PII + denied topic |
| [`scripts/03_smoke_test.py`](scripts/03_smoke_test.py) | `RetrieveAndGenerate` with citations + guardrail |
| [`scripts/04_deploy_agentcore.sh`](scripts/04_deploy_agentcore.sh) | deploy the agent to AgentCore Runtime |
| [`scripts/_create_agent_exec_role.py`](scripts/_create_agent_exec_role.py) | least-privilege execution role (KB retrieve + model invoke + observability) |
| [`scripts/99_teardown.py`](scripts/99_teardown.py) | delete every created resource |
| [`agent/agent.py`](agent/agent.py) | the Strands `Planner → Retriever → Validator` agent + AgentCore entrypoint |
| [`docs/EXPLAINER.md`](docs/EXPLAINER.md) | architecture, design decisions, gotchas, residency & cost |

## Notes
- **Region/residency:** in `ap-south-1`, only **Titan embeddings** runs in-region; **Nova generation** is served via the **APAC** geo inference profile (`apac.*`, stays within Asia-Pacific). See the EXPLAINER for the full residency analysis.
- **Idempotent:** scripts write resource ids to `state.json` (gitignored) and skip what already exists, so re-runs are safe.
- **Cost discipline:** Nova-first generation; on-demand inference; the OpenSearch Serverless floor is the dominant cost — tear down between sessions.

## License
[MIT](LICENSE) © 2026 Abhinandan Mukherjee

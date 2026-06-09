# EXPLAINER — Agentic RAG on AWS (Bedrock + AgentCore)

This document explains *what* the PoC is, *why* each service was chosen, the *design decisions and gotchas* hit while deploying it, and the *residency, cost, and security* reasoning. It assumes familiarity with RAG and AWS basics.

---

## 1. Goal & scope

Build the smallest **honest** end-to-end agentic-RAG system on AWS-native services that exercises every real production concern — managed retrieval, a multi-step agent, output guardrails, isolated hosting, observability, least-privilege IAM, data residency, and cost — on a **synthetic** corpus so the focus stays on *engineering*, not data.

It deliberately re-implements, on AWS, an architecture pattern proven elsewhere (LangGraph + PGVector + an external governance plane), to validate that the capability transfers and to surface the trade-offs a customer would hit.

**Non-goals:** scale benchmarking, fine-tuning, a production UI, multi-tenancy (see *Limitations*).

---

## 2. Architecture

```mermaid
flowchart TB
    subgraph Ingest [Ingestion - one-time / on update]
      S3[(S3: corpus)] --> KB1[Bedrock KB: chunk -> embed -> index]
      KB1 --> AOSS[(OpenSearch Serverless<br/>HNSW · Titan v2 · 1024-d)]
    end
    subgraph Serve [Serving - per request]
      U[User prompt] --> AC[AgentCore Runtime<br/>microVM isolation · OTEL→CloudWatch]
      AC --> A{{Strands agent}}
      A -->|1 plan| A
      A -->|2 retrieve| RT[search_policies tool]
      RT --> KB2[Bedrock KB Retrieve API]
      KB2 --> AOSS
      A -->|3 validate + generate| GEN[Nova Lite · APAC profile]
      GEN --> GR[Guardrails: grounding + PII + denied topic]
      GR --> ANS[Cited answer]
    end
```

**Request flow:** the user prompt hits the agent on AgentCore Runtime → the agent **plans** (decomposes into sub-queries) → **retrieves** via the `search_policies` tool (Bedrock KB `Retrieve`, which does the embedding + ANN search in OpenSearch Serverless) → **validates** (answers only from retrieved passages, cites the source doc, abstains if evidence is weak) → generation runs on Nova Lite → Guardrails apply a contextual-grounding score and PII redaction before the answer is returned. Every step emits OpenTelemetry traces to CloudWatch.

---

## 3. Service choices & rationale

| Concern | Choice | Why | Alternative / when to switch |
|---|---|---|---|
| Retrieval | **Bedrock Knowledge Bases** | managed chunk → embed → index → **automatic citations**; low ops | custom pipeline if you need a bespoke chunker/reranker |
| Vector store | **OpenSearch Serverless** | default KB engine; HNSW; hybrid-search ready | **Aurora pgvector** if you already run Postgres; **S3 Vectors** for a cheap cold tier; **Neptune** for graph/multi-hop |
| Embeddings | **Titan Text Embeddings V2** (1024-d) | in-region in `ap-south-1`; strong price/perf | Cohere Embed (multilingual) |
| Orchestration | **Strands Agents** | model-driven ReAct loop; deploys natively to AgentCore | LangGraph (AgentCore hosts it framework-agnostically too) |
| Hosting | **AgentCore Runtime** | per-session microVM isolation, long run windows, managed memory/observability | ECS/EKS/Lambda for non-agent or full-control workloads |
| Generation | **Amazon Nova Lite** (APAC profile) | ~50× cheaper than frontier models; sufficient for RAG + tool use | tier up (Nova Pro / Claude) only when eval shows a reasoning gap |
| Output safety | **Guardrails for Bedrock** | contextual grounding score + PII redaction + denied topics, inline | add **Automated Reasoning** checks for provable factual constraints |

---

## 4. The agent loop

The system prompt enforces a four-step contract on every turn:

1. **Plan** — restate the need; decompose multi-policy questions into sub-queries.
2. **Retrieve** — call `search_policies` per sub-query; *never* answer from memory.
3. **Validate** — use only retrieved passages; if they don't cover the question, say so.
4. **Answer** — concise answer + cite the source document(s); never invent figures/dates.

This is what makes the output **auditable** (every claim traces to a retrieved chunk) and is the difference between "an LLM with search" and a RAG *agent*. To go genuinely multi-agent (separate Planner/Retriever/Validator agents wired with Strands `Graph`/`Swarm`), see the note in [`agent/agent.py`](../agent/agent.py).

---

## 5. Design decisions & gotchas (the parts worth reading)

These are real issues encountered deploying the PoC, with the resolution baked into the scripts.

**5.1 — The AgentCore auto-created execution role lacks Knowledge Base access.**
The starter toolkit's auto-role grants logs / X-Ray / ECR / model-invoke, but **not** `bedrock:Retrieve`. The agent works locally, then throws `AccessDenied` on retrieval once deployed. Fix: [`_create_agent_exec_role.py`](../scripts/_create_agent_exec_role.py) creates an explicit least-privilege role granting exactly `InvokeModel*` (on both the **foundation model** *and* the **inference profile** — both are needed, because cross-region inference invokes via the profile but the call lands on the destination foundation model in another region), `bedrock:Retrieve` scoped to this KB's ARN, plus observability and workload-identity permissions.

**5.2 — Don't hand-build an inference-profile ARN.**
`RetrieveAndGenerate` validates the model ARN via `GetInferenceProfile`, and the ARN's account segment differs by profile type — so a string-built ARN is brittle. [`03_smoke_test.py`](../scripts/03_smoke_test.py) resolves the canonical ARN through the API and, on failure, lists the region's available system-defined profiles.

**5.3 — There is no in-region text-generation model in `ap-south-1` (today).**
Only **Titan embeddings** runs in-region. Generation reaches you via the **APAC** geo inference profile (`apac.*`, routed within Asia-Pacific) or, for Anthropic, **Global** cross-region inference (worldwide). So embeddings are India-resident; generation is **APAC-geo-bounded** — a boundary you must document for a regulated/sovereignty-sensitive customer. See §6.

**5.4 — Nova-over-frontier is a deliberate cost decision.**
Nova Lite (~$0.06/$0.24 per 1M in/out) handles RAG + agent orchestration; frontier models (~$3/$15) are reserved for cases where evaluation shows a reasoning gap. Defaulting to frontier is the most common avoidable cost in agentic systems.

**5.5 — Idempotent IaC.**
Every step writes ids to `state.json` and skips/repairs what exists (including the OpenSearch data-access-policy "no changes detected" no-op), so re-runs are safe and partial failures are recoverable. Index creation distinguishes deterministic code errors (fail fast) from transient propagation (retry).

---

## 6. Data residency & sovereignty

| Component | Where it runs | Residency posture |
|---|---|---|
| S3 corpus, OpenSearch Serverless, **Titan embeddings**, AgentCore Runtime | `ap-south-1` (Mumbai) | **in-region (India)** |
| **Nova generation** (`apac.*` profile) | Asia-Pacific geography | leaves India, **stays within APAC**; geo set never widens |
| Anthropic (if used; **not used here**) | Global CRIS | **worldwide** |

For a strict in-country-generation requirement, this is a genuine gap to raise: you would self-host an open model in-region, or wait for in-region availability, and document the boundary in the interim. Network controls (VPC, PrivateLink), KMS, and IAM apply throughout; Bedrock does not train on the prompts/completions.

---

## 7. Cost model

- **Dominant cost: OpenSearch Serverless** — a ~$0.96/hr (~$700/mo) floor that bills the moment the collection exists. Tear down between sessions; for production, right-size or use S3 Vectors for a cold tier.
- **Inference:** Nova-first; on-demand for spiky/low volume; consider provisioned throughput only for steady high volume.
- **Levers:** model tiering, prompt caching for static context, batch inference for async jobs.
- A teardown-nightly dev loop on this PoC costs a few dollars.

---

## 8. Security model
- **Least privilege** on both roles (KB service role and agent execution role) — scoped to specific ARNs, no wildcards on data resources.
- **Guardrails** for PII redaction, denied topics, and contextual grounding on every response.
- **Per-session microVM isolation** on AgentCore Runtime prevents cross-session leakage.
- **No secrets in code:** account id and resource ids come from env/`state.json`, both gitignored.

---

## 9. Limitations & next steps
- **Multi-tenancy:** single-tenant. Next: Cognito-issued JWT with a `tenant_id` claim → AgentCore identity propagation → KB metadata filtering (pool model) or per-tenant KBs (silo model).
- **Evaluation:** smoke test only. Next: an evals harness (Bedrock Model Evaluation + Ragas) for faithfulness/answer-relevance/context-relevance on a labelled set.
- **Scale:** synthetic corpus. Next: chunking strategy tuning, hybrid search, reranking, and load testing.
- **Genuine multi-agent:** currently one agent with a tool. Next: separate Planner/Retriever/Validator agents via Strands multi-agent primitives.

---

## 10. References
- Amazon Bedrock Knowledge Bases — managed RAG & citations
- Amazon Bedrock AgentCore Runtime — agent hosting, isolation, observability
- Strands Agents SDK — model-driven agent loop
- Guardrails for Amazon Bedrock — contextual grounding, PII, Automated Reasoning
- Amazon OpenSearch Serverless — vector engine (HNSW)
- Amazon Bedrock cross-region inference — geo inference profiles

*This PoC was built and deployed in `ap-south-1`; resource identifiers and account-specific config are intentionally excluded from this repository.*

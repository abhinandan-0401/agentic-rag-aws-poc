#!/usr/bin/env python3
"""
agent.py  -  Agentic-RAG agent: Planner -> Retriever -> Validator, hosted on AgentCore Runtime.

Demonstrates (the capabilities the SSA role probes):
  * multi-step agentic orchestration (Strands ReAct loop)
  * tool use (a Knowledge Base retrieval tool)
  * grounded, citation-backed answering with an explicit validation step

Local test:   python3 agent.py            (runs a sample prompt)
Deployed:     packaged + run by AgentCore Runtime via 04_deploy_agentcore.sh

The KB id is read from POC_KB_ID (env) or ./state.json or ../state.json.
To extend to TRUE multi-agent, swap the single Agent for a Strands Swarm/Graph
(Planner, Retriever, Validator as separate agents) - noted inline below.
"""
import os, json, boto3

def _kb_id():
    if os.environ.get("POC_KB_ID"):
        return os.environ["POC_KB_ID"]
    for p in ("state.json", os.path.join("..", "state.json")):
        if os.path.exists(p):
            return json.load(open(p))["kb_id"]
    raise RuntimeError("KB id not found: set POC_KB_ID or provide state.json")

REGION = os.environ.get("AWS_REGION", "ap-south-1")
# Generation model: Nova via the APAC geo inference profile (no Claude). From config.sh.
GEN_MODEL_ID = os.environ.get("GEN_MODEL_ID", "apac.amazon.nova-lite-v1:0")
KB_ID  = _kb_id()
_rt    = boto3.client("bedrock-agent-runtime", region_name=REGION)

# ---- Retriever tool: semantic search over the Knowledge Base ----
from strands import Agent, tool
from strands.models import BedrockModel

@tool
def search_policies(query: str) -> str:
    """Search the company policy knowledge base and return the most relevant
    passages with their source document, for grounding and citation."""
    r = _rt.retrieve(knowledgeBaseId=KB_ID,
                     retrievalQuery={"text": query},
                     retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 4}})
    out = []
    for i, res in enumerate(r.get("retrievalResults", []), 1):
        text = res["content"]["text"]
        src  = res.get("location", {}).get("s3Location", {}).get("uri", "?")
        score= res.get("score", 0)
        out.append(f"[{i}] (source: {src}, score: {score:.3f})\n{text}")
    return "\n\n".join(out) if out else "No relevant passages found."

SYSTEM = """You are an enterprise policy assistant. Follow this loop on every question:
1) PLAN: restate the user's need; if it spans multiple policies, decompose into sub-queries.
2) RETRIEVE: call search_policies for each sub-query. Do not answer from memory.
3) VALIDATE: use ONLY retrieved passages. If the passages don't cover the question, say so.
4) ANSWER: give a concise answer and cite the source document(s) you used.
Never invent policy numbers, caps, or dates that are not in the retrieved passages."""

# Pin generation to Nova via the APAC geo inference profile (GEN_MODEL_ID from config.sh).
# Strands otherwise defaults to a Claude model on Bedrock -> cost + needs the Anthropic use-case form.
_model = BedrockModel(model_id=GEN_MODEL_ID, region_name=REGION)
agent = Agent(model=_model, system_prompt=SYSTEM, tools=[search_policies])
# --- To go genuinely multi-agent, replace the line above with a Strands Graph/Swarm:
#     planner = Agent(...); retriever = Agent(tools=[search_policies]); validator = Agent(...)
#     and wire them with strands.multiagent (Agents-as-Tools / Graph). ---

# ---- AgentCore Runtime entrypoint ----
try:
    from bedrock_agentcore import BedrockAgentCoreApp
    app = BedrockAgentCoreApp()

    @app.entrypoint
    def invoke(payload):
        prompt = payload.get("prompt", "")
        return str(agent(prompt))

    if __name__ == "__main__":
        app.run()
except ImportError:
    # local run without the AgentCore SDK
    if __name__ == "__main__":
        print(agent("How many PTO days do I accrue and what is the carryover limit?"))

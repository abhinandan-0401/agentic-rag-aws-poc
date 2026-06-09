#!/usr/bin/env bash
# One-command provision of the RAG core (Tier A). AgentCore hosting (Tier B) is a separate step.
# Usage:  cp ../config.example.sh ../config.sh  &&  edit ../config.sh  &&  source ../config.sh  &&  bash run_all.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"
: "${AWS_REGION:?source ../config.sh first}"

bash 00_preflight.sh
echo; echo ">>> Provisioning Knowledge Base (S3 + OpenSearch Serverless + Bedrock KB + ingest)..."
python3 01_provision_kb.py
echo; echo ">>> Creating Guardrail (contextual grounding + PII)..."
python3 02_create_guardrail.py
echo; echo ">>> Smoke test: RetrieveAndGenerate with citations + guardrail..."
python3 03_smoke_test.py
echo
echo "=========================================================="
echo "Tier A complete. You now have a working agentic-RAG core on AWS."
echo "Next:  bash 04_deploy_agentcore.sh     # Tier B: host on AgentCore Runtime"
echo "When done for the day:  python3 99_teardown.py   # STOP THE BILLING"
echo "=========================================================="

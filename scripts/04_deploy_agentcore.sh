#!/usr/bin/env bash
# Tier B: host the Planner->Retriever->Validator agent on Amazon Bedrock AgentCore Runtime.
#
# This is NON-INTERACTIVE: every choice the `agentcore configure` wizard would prompt for is
# pre-decided here, and here is what each one is and why:
#   * Execution role : created by us (scripts/_create_agent_exec_role.py) WITH Knowledge Base
#                      retrieve + Nova invoke perms. The toolkit's auto-created role omits KB
#                      access, which would AccessDenied the agent's retrieval tool at runtime.
#   * ECR repository : auto-created by the toolkit (holds the agent's container image).
#   * Deployment     : container, built in the CLOUD by CodeBuild -> no local Docker needed.
#   * Memory         : DISABLED. This agent is stateless RAG; it has nothing to remember, and
#                      enabling memory would provision a Memory resource the code never uses.
#   * Observability  : ENABLED (OpenTelemetry -> CloudWatch traces). This is the Tier B selling point.
#   * Inbound auth   : IAM / SigV4 (default). `agentcore invoke` authenticates with the AWS creds.
#                      (Cognito/JWT inbound auth is the Tier C stretch.)
#
# AgentCore Runtime is GA in ap-south-1, so this stays in-region.
# Usage:  source ../config.sh && bash 04_deploy_agentcore.sh
set -euo pipefail
: "${AWS_REGION:?source ../config.sh first}"
: "${AWS_ACCOUNT_ID:?source ../config.sh first}"
export AGENTCORE_SUPPRESS_RECOMMENDATION=1   # silence the 'migrate to npm @aws/agentcore' notice
SCRIPTS_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPTS_DIR/../agent"

[ -f ../state.json ] || { echo "No ../state.json - run Tier A (bash run_all.sh) first."; exit 1; }

echo "== Install AgentCore starter toolkit + Strands (local CLI) =="
python3 -m pip install --quiet --upgrade \
  "bedrock-agentcore-starter-toolkit>=0.1.21" "strands-agents" "strands-agents-tools" boto3

echo "== Bundle the KB id with the agent (read from state.json inside the container) =="
cp ../state.json ./state.json
export POC_KB_ID="$(python3 -c "import json;print(json.load(open('state.json'))['kb_id'])")"
export POC_KB_ARN="arn:aws:bedrock:${AWS_REGION}:${AWS_ACCOUNT_ID}:knowledge-base/${POC_KB_ID}"
echo "  -> KB ${POC_KB_ID}"

echo "== Create the runtime execution role (Bedrock model-invoke + KB-retrieve + observability) =="
export EXEC_ROLE_NAME="${POC_PREFIX:-agentic-poc}-agent-exec-role"
EXEC_ROLE_ARN="$(python3 "$SCRIPTS_DIR/_create_agent_exec_role.py")"
echo "  -> $EXEC_ROLE_ARN"

echo "== Configure (non-interactive; choices explained in this script's header) =="
agentcore configure \
  --entrypoint agent.py \
  --name agentic_poc_agent \
  --region "$AWS_REGION" \
  --execution-role "$EXEC_ROLE_ARN" \
  --deployment-type container \
  --requirements-file requirements.txt \
  --disable-memory \
  --non-interactive

echo "== Deploy (CodeBuild builds an ARM64 container in the cloud, then deploys - no local Docker) =="
agentcore launch

echo "== Smoke-invoke the deployed runtime =="
agentcore invoke '{"prompt": "How many PTO days do I accrue per year and what is the carryover limit?"}'

echo
echo "Deployed. Traces: CloudWatch console -> GenAI Observability / Application Signals (AgentCore)."
echo "Tier B teardown when you stop for the day (run from aws-poc/agent):"
echo "   agentcore destroy"
echo "   aws iam delete-role-policy --role-name \"$EXEC_ROLE_NAME\" --policy-name \"${EXEC_ROLE_NAME}-inline\""
echo "   aws iam delete-role        --role-name \"$EXEC_ROLE_NAME\""

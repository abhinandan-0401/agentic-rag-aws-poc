#!/usr/bin/env bash
# Preflight: verifies the environment is ready BEFORE you spend money.
# Usage:  source ../config.sh && bash 00_preflight.sh
set -uo pipefail
ok(){ echo "  [OK]  $1"; }
bad(){ echo "  [!!]  $1"; FAIL=1; }
FAIL=0
echo "== Preflight =="

command -v aws >/dev/null 2>&1 && ok "aws CLI present ($(aws --version 2>&1 | head -1))" || bad "aws CLI not found - install AWS CLI v2"
command -v python3 >/dev/null 2>&1 && ok "python3 present" || bad "python3 not found"
python3 -c "import boto3" 2>/dev/null && ok "boto3 importable" || bad "boto3 missing - run: pip install -r ../requirements.txt"

: "${AWS_REGION:?set AWS_REGION (source config.sh)}"
: "${AWS_ACCOUNT_ID:?set AWS_ACCOUNT_ID}"

CALLER=$(aws sts get-caller-identity --query Account --output text 2>/dev/null) || bad "cannot call STS - is the CLI configured? run: aws configure"
if [ -n "${CALLER:-}" ]; then
  [ "$CALLER" = "$AWS_ACCOUNT_ID" ] && ok "authenticated to account $CALLER" || bad "CLI account ($CALLER) != config AWS_ACCOUNT_ID ($AWS_ACCOUNT_ID)"
fi

echo "== Bedrock model access (region $AWS_REGION) =="
echo "  -> Amazon models (Titan, Nova) are enabled by default now; we VERIFY via API, not request in the console."
aws bedrock list-foundation-models --region "$AWS_REGION" >/dev/null 2>&1 \
  && ok "Bedrock reachable in $AWS_REGION" || bad "Bedrock not reachable - check region/permissions"

# Resolve the base foundation-model id from a (possibly geo-prefixed) generation id, e.g. apac.amazon.nova-lite-v1:0
case "${GEN_MODEL_ID:-}" in
  apac.*|global.*|us.*|eu.*|jp.*|au.*) BASE_GEN="${GEN_MODEL_ID#*.}";;
  *) BASE_GEN="${GEN_MODEL_ID:-}";;
esac

check_avail(){  # $1 = foundation-model id; needs AWS CLI >= 2.27.42
  [ -z "$1" ] && return 0
  local s
  s=$(aws bedrock get-foundation-model-availability --region "$AWS_REGION" \
        --model-id "$1" --query "agreementAvailability.status" --output text 2>/dev/null)
  if [ "$s" = "AVAILABLE" ]; then ok "model access AVAILABLE: $1"
  elif [ -z "$s" ]; then echo "  [~~]  could not query availability for $1 (need CLI >= 2.27.42; Amazon models auto-enable on first invoke)"
  else bad "model access '$s' for $1 - check region/permissions"; fi
}
check_avail "${EMBED_MODEL_ID:-amazon.titan-embed-text-v2:0}"
check_avail "$BASE_GEN"
echo "  -> Claude is skipped by design (cost). To add it later: list-foundation-model-agreement-offers -> put-use-case-for-model-access -> create-foundation-model-agreement."

if [ "${FAIL:-0}" = "1" ]; then echo; echo "Preflight FAILED - fix the [!!] items above before continuing."; exit 1; fi
echo; echo "Preflight PASSED. Safe to run 01_provision_kb.py"

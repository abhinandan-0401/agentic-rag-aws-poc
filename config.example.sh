#!/usr/bin/env bash
# Copy this file to config.sh and fill in the values, then: source config.sh
# config.sh is gitignored / never shared. Do NOT paste these values into any chat.

# --- Identity (from: aws sts get-caller-identity) ---
export AWS_ACCOUNT_ID="123456789012"     # the 12-digit account id
export AWS_REGION="ap-south-1"           # Mumbai (India residency story)
export AWS_PROFILE="default"             # the local CLI profile to use

# --- Names (defaults are fine; must be globally unique for the bucket) ---
export POC_PREFIX="agentic-poc"                         # used to name resources
export POC_BUCKET="${POC_PREFIX}-corpus-${AWS_ACCOUNT_ID}"  # S3 bucket for docs
export POC_KB_NAME="${POC_PREFIX}-kb"
export POC_COLLECTION="${POC_PREFIX}-vec"               # OpenSearch Serverless collection
export POC_INDEX="${POC_PREFIX}-index"
export POC_GUARDRAIL_NAME="${POC_PREFIX}-guardrail"

# --- Models (confirm exact IDs at runtime: aws bedrock list-foundation-models / list-inference-profiles) ---
# Access note: Amazon models (Titan, Nova) are ENABLED BY DEFAULT in Bedrock now -> nothing to request.
# Verify with:  aws bedrock get-foundation-model-availability --model-id <id>   (status AVAILABLE).
# We deliberately use NO Claude (premium tier + needs the access-agreement flow). Nova covers RAG + agents.

# Embeddings: the only model that runs IN-REGION in ap-south-1 (data stays in India), 1024-dim, ~$0.02/1M.
export EMBED_MODEL_ID="amazon.titan-embed-text-v2:0"
export EMBED_DIM="1024"

# Generation: Nova via the APAC geo inference profile (routes within Asia-Pacific only; never worldwide).
export GEN_MODEL_ID="apac.amazon.nova-lite-v1:0"        # default: multimodal, ~$0.06/$0.24 per 1M
#   apac.amazon.nova-micro-v1:0   # cheapest, text-only (~$0.035/$0.14) -> use for dev/iteration
#   apac.amazon.nova-pro-v1:0     # more capable, still APAC-geo (~$0.80/$3.20) -> the one good demo run
#   amazon.nova-2-lite-v1:0       # Nova 2 reasoning/agentic (newer); currently Global CRIS -> confirm apac.* profile
# RESIDENCY: only EMBED_MODEL_ID is strictly in-region (Mumbai). Nova generation is geo-bounded to APAC
# (may leave India, stays in Asia-Pacific). Claude (skipped) would be Global CRIS = worldwide. Say this out loud.

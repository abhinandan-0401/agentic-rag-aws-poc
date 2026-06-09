#!/usr/bin/env python3
"""
03_smoke_test.py  -  Prove the RAG core works: RetrieveAndGenerate with citations + guardrail.
Run:  source ../config.sh && python3 03_smoke_test.py
This is the screen-shareable moment: grounded answers + real citations from the own KB.
"""
import os, json, boto3
HERE   = os.path.dirname(os.path.abspath(__file__))
STATE  = json.load(open(os.path.join(HERE, "..", "state.json")))
REGION = os.environ["AWS_REGION"]
GEN_ID = os.environ["GEN_MODEL_ID"]
KB_ID  = STATE["kb_id"]

# Resolve GEN_MODEL_ID to a modelArn that RetrieveAndGenerate accepts. For a cross-region inference profile
# (apac.* / global.* / us.* / eu.* ...) do NOT hand-build the ARN: RetrieveAndGenerate validates it via
# GetInferenceProfile and the account segment differs by profile type, so a string-built ARN is brittle.
# Ask Bedrock for the canonical ARN instead. Plain ids are in-region foundation models.
_PROFILE_PREFIXES = ("apac", "global", "us", "eu", "jp", "au")
def _resolve_model_arn():
    if GEN_ID.split(".")[0] not in _PROFILE_PREFIXES:
        return f"arn:aws:bedrock:{REGION}::foundation-model/{GEN_ID}"
    br = boto3.client("bedrock", region_name=REGION)
    try:
        return br.get_inference_profile(inferenceProfileIdentifier=GEN_ID)["inferenceProfileArn"]
    except Exception as e:
        avail = sorted(p["inferenceProfileId"] for p in
                       br.list_inference_profiles(typeEquals="SYSTEM_DEFINED")
                         .get("inferenceProfileSummaries", []))
        raise SystemExit(
            f"\nCould not resolve inference profile '{GEN_ID}' in {REGION}: {e}\n"
            f"Available system-defined profiles in {REGION}:\n  " + "\n  ".join(avail) +
            "\nSet GEN_MODEL_ID in config.sh to one of these (or to a plain foundation-model id).\n")
MODEL_ARN = _resolve_model_arn()

rt = boto3.client("bedrock-agent-runtime", region_name=REGION)

gen_cfg = {}
if STATE.get("guardrail_id"):
    gen_cfg = {"generationConfiguration":{"guardrailConfiguration":{
        "guardrailId":STATE["guardrail_id"],
        "guardrailVersion":str(STATE.get("guardrail_version","DRAFT"))}}}

QUESTIONS = [
    "How many PTO days do I accrue per year and what is the carryover limit?",
    "Where must Restricted data for India-based customers be stored?",
    "What is the meal cap for a Tier 1 city and is alcohol reimbursable?",
]
for q in QUESTIONS:
    cfg = {"type":"KNOWLEDGE_BASE",
           "knowledgeBaseConfiguration":{"knowledgeBaseId":KB_ID,"modelArn":MODEL_ARN, **gen_cfg}}
    r = rt.retrieve_and_generate(input={"text":q}, retrieveAndGenerateConfiguration=cfg)
    print("\nQ:", q)
    print("A:", r["output"]["text"])
    cites = []
    for c in r.get("citations", []):
        for ref in c.get("retrievedReferences", []):
            src = ref.get("location", {}).get("s3Location", {}).get("uri", "?")
            cites.append(src)
    print("Citations:", sorted(set(cites)) or "(none)")
print("\nSmoke test done. If answers are grounded and cited, Tier A is COMPLETE.")
print("Next: bash 04_deploy_agentcore.sh   (Tier B)   |   python3 99_teardown.py   (stop billing)")

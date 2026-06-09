#!/usr/bin/env python3
"""
02_create_guardrail.py  -  Create a Bedrock Guardrail (the watsonx-governance analog).
Enables: contextual grounding + relevance checks, PII redaction, one denied topic.
Run:  source ../config.sh && python3 02_create_guardrail.py
"""
import os, json, boto3
HERE  = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "..", "state.json")
REGION= os.environ["AWS_REGION"]
NAME  = os.environ["POC_GUARDRAIL_NAME"]
st    = json.load(open(STATE)) if os.path.exists(STATE) else {}
bedr  = boto3.client("bedrock", region_name=REGION)

# reuse if present
for g in bedr.list_guardrails().get("guardrails", []):
    if g["name"] == NAME:
        st["guardrail_id"] = g["id"]; st["guardrail_version"] = g.get("version", "DRAFT")
        json.dump(st, open(STATE, "w"), indent=2)
        print(f"  -> guardrail exists: {g['id']} (v{st['guardrail_version']})"); raise SystemExit

resp = bedr.create_guardrail(
    name=NAME,
    description="PoC guardrail: grounding + PII + denied topic",
    blockedInputMessaging="I can't help with that request.",
    blockedOutputsMessaging="I can't provide that based on the available policy documents.",
    contextualGroundingPolicyConfig={"filtersConfig":[
        {"type":"GROUNDING","threshold":0.75},
        {"type":"RELEVANCE","threshold":0.75}]},
    sensitiveInformationPolicyConfig={"piiEntitiesConfig":[
        {"type":"EMAIL","action":"ANONYMIZE"},
        {"type":"PHONE","action":"ANONYMIZE"},
        {"type":"CREDIT_DEBIT_CARD_NUMBER","action":"BLOCK"}]},
    topicPolicyConfig={"topicsConfig":[
        {"name":"LegalAdvice","definition":"Providing binding legal or tax advice.",
         "examples":["Is this contract enforceable?","How do I avoid this tax legally?"],
         "type":"DENY"}]},
)
gid = resp["guardrailId"]
ver = bedr.create_guardrail_version(guardrailIdentifier=gid)["version"]
st["guardrail_id"] = gid; st["guardrail_version"] = ver
json.dump(st, open(STATE, "w"), indent=2)
print(f"  -> created guardrail {gid} version {ver}")
print("  -> next: python3 03_smoke_test.py")

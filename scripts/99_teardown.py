#!/usr/bin/env python3
"""
99_teardown.py  -  DELETE everything this PoC created. Run it when you stop for the day.
The OpenSearch Serverless collection bills ~$1/hr while it exists, so DO NOT skip this.
Run:  source ../config.sh && python3 99_teardown.py
Best-effort: each delete is independent; errors are logged and skipped.
"""
import os, json, time, boto3
from botocore.exceptions import ClientError
HERE  = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "..", "state.json")
st    = json.load(open(STATE)) if os.path.exists(STATE) else {}
REGION= os.environ["AWS_REGION"]
BUCKET= os.environ["POC_BUCKET"]
PREFIX= os.environ["POC_PREFIX"]
ROLE  = f"{PREFIX}-kb-role"

def step(msg, fn):
    try: fn(); print(f"  [done] {msg}")
    except ClientError as e: print(f"  [skip] {msg}: {e.response['Error']['Code']}")
    except Exception as e:   print(f"  [skip] {msg}: {e}")

bedr = boto3.client("bedrock-agent", region_name=REGION)
brt  = boto3.client("bedrock", region_name=REGION)
aoss = boto3.client("opensearchserverless", region_name=REGION)
s3   = boto3.client("s3", region_name=REGION)
iam  = boto3.client("iam", region_name=REGION)

# 1) Knowledge Base (delete data sources first)
if st.get("kb_id"):
    def del_kb():
        for ds in bedr.list_data_sources(knowledgeBaseId=st["kb_id"]).get("dataSourceSummaries", []):
            bedr.delete_data_source(knowledgeBaseId=st["kb_id"], dataSourceId=ds["dataSourceId"])
        time.sleep(5)
        bedr.delete_knowledge_base(knowledgeBaseId=st["kb_id"])
    step(f"delete KB {st['kb_id']}", del_kb)

# 2) Guardrail
if st.get("guardrail_id"):
    step(f"delete guardrail {st['guardrail_id']}",
         lambda: brt.delete_guardrail(guardrailIdentifier=st["guardrail_id"]))

# 3) OpenSearch Serverless collection + policies
if st.get("collection_id"):
    step(f"delete collection {st['collection_id']}",
         lambda: aoss.delete_collection(id=st["collection_id"]))
    time.sleep(10)
for name, typ, fn in [
    (f"{PREFIX}-acc", "data", aoss.delete_access_policy),
    (f"{PREFIX}-net", "network", aoss.delete_security_policy),
    (f"{PREFIX}-enc", "encryption", aoss.delete_security_policy)]:
    step(f"delete {typ} policy {name}", (lambda n=name, t=typ, f=fn: f(name=n, type=t)))

# 4) S3 bucket (empty then delete)
def del_bucket():
    paginator = s3.get_paginator("list_object_versions")
    for page in paginator.paginate(Bucket=BUCKET):
        objs = [{"Key": o["Key"], "VersionId": o["VersionId"]}
                for o in page.get("Versions", []) + page.get("DeleteMarkers", [])]
        if objs: s3.delete_objects(Bucket=BUCKET, Delete={"Objects": objs})
    # also plain objects (non-versioned bucket)
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET):
        objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if objs: s3.delete_objects(Bucket=BUCKET, Delete={"Objects": objs})
    s3.delete_bucket(Bucket=BUCKET)
step(f"empty+delete bucket {BUCKET}", del_bucket)

# 5) IAM role
def del_role():
    for p in iam.list_role_policies(RoleName=ROLE).get("PolicyNames", []):
        iam.delete_role_policy(RoleName=ROLE, PolicyName=p)
    iam.delete_role(RoleName=ROLE)
step(f"delete IAM role {ROLE}", del_role)

# 6) reset state
if os.path.exists(STATE): os.remove(STATE)
print("\nTeardown complete (best-effort).")
print("NOTE: if you deployed Tier B, also remove the AgentCore runtime:")
print("      cd ../agent && agentcore destroy   (or delete it in the Bedrock AgentCore console)")
print("Then check the Billing console after ~10 min to confirm nothing lingers.")

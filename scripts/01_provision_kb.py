#!/usr/bin/env python3
"""
01_provision_kb.py  -  Provision the RAG retrieval core on AWS (Tier A).

Creates, end to end:
  S3 bucket + uploads ./corpus  ->  IAM service role  ->  OpenSearch Serverless
  (encryption/network/data-access policies + VECTORSEARCH collection + vector index)
  ->  Bedrock Knowledge Base + S3 data source  ->  starts ingestion.

Run:  source ../config.sh && python3 01_provision_kb.py
Idempotent-ish: writes resource IDs to ../state.json and skips what already exists.

This is the most failure-prone step (IAM propagation, AOSS readiness). If it errors,
paste the FULL output back and it gets fixed - that is the expected first-run loop.
"""
import os, sys, json, time, boto3
from botocore.exceptions import ClientError

# ---- config from env (config.sh) ----
REGION   = os.environ["AWS_REGION"]
ACCOUNT  = os.environ["AWS_ACCOUNT_ID"]
BUCKET   = os.environ["POC_BUCKET"]
KB_NAME  = os.environ["POC_KB_NAME"]
COLL     = os.environ["POC_COLLECTION"]
INDEX    = os.environ["POC_INDEX"]
EMBED_ID = os.environ["EMBED_MODEL_ID"]
EMBED_DIM= int(os.environ.get("EMBED_DIM", "1024"))
PREFIX   = os.environ["POC_PREFIX"]
HERE     = os.path.dirname(os.path.abspath(__file__))
CORPUS   = os.path.join(HERE, "..", "corpus")
STATE    = os.path.join(HERE, "..", "state.json")

s3    = boto3.client("s3", region_name=REGION)
iam   = boto3.client("iam", region_name=REGION)
aoss  = boto3.client("opensearchserverless", region_name=REGION)
bedr  = boto3.client("bedrock-agent", region_name=REGION)
sts   = boto3.client("sts", region_name=REGION)
CALLER_ARN = sts.get_caller_identity()["Arn"]
ROLE_NAME  = f"{PREFIX}-kb-role"
EMBED_ARN  = f"arn:aws:bedrock:{REGION}::foundation-model/{EMBED_ID}"

def log(m): print(f"  -> {m}", flush=True)
def load_state():
    return json.load(open(STATE)) if os.path.exists(STATE) else {}
def save_state(st): json.dump(st, open(STATE, "w"), indent=2)
st = load_state()

# ---------------- S3 ----------------
def ensure_bucket():
    try:
        s3.head_bucket(Bucket=BUCKET); log(f"bucket exists: {BUCKET}")
    except ClientError:
        kw = {"Bucket": BUCKET}
        if REGION != "us-east-1":
            kw["CreateBucketConfiguration"] = {"LocationConstraint": REGION}
        s3.create_bucket(**kw); log(f"created bucket: {BUCKET}")
    n = 0
    for f in sorted(os.listdir(CORPUS)):
        if f.startswith("."): continue
        s3.upload_file(os.path.join(CORPUS, f), BUCKET, f); n += 1
    log(f"uploaded {n} corpus files")
st["bucket"] = BUCKET; ensure_bucket(); save_state(st)

# ---------------- IAM role for the KB ----------------
def ensure_role():
    trust = {"Version":"2012-10-17","Statement":[{"Effect":"Allow",
             "Principal":{"Service":"bedrock.amazonaws.com"},"Action":"sts:AssumeRole"}]}
    try:
        arn = iam.get_role(RoleName=ROLE_NAME)["Role"]["Arn"]; log(f"role exists: {arn}")
    except ClientError:
        arn = iam.create_role(RoleName=ROLE_NAME,
              AssumeRolePolicyDocument=json.dumps(trust),
              Description="Bedrock KB service role (PoC)")["Role"]["Arn"]
        log(f"created role: {arn}")
    policy = {"Version":"2012-10-17","Statement":[
        {"Effect":"Allow","Action":["s3:GetObject","s3:ListBucket"],
         "Resource":[f"arn:aws:s3:::{BUCKET}",f"arn:aws:s3:::{BUCKET}/*"]},
        {"Effect":"Allow","Action":["aoss:APIAccessAll"],
         "Resource":[f"arn:aws:aoss:{REGION}:{ACCOUNT}:collection/*"]},
        {"Effect":"Allow","Action":["bedrock:InvokeModel"],"Resource":[EMBED_ARN]}]}
    iam.put_role_policy(RoleName=ROLE_NAME, PolicyName=f"{PREFIX}-kb-inline",
                        PolicyDocument=json.dumps(policy))
    log("attached inline policy to role")
    return arn
ROLE_ARN = ensure_role(); st["role_arn"] = ROLE_ARN; save_state(st)

# ---------------- OpenSearch Serverless ----------------
def ensure_aoss_policies():
    enc = {"Rules":[{"ResourceType":"collection","Resource":[f"collection/{COLL}"]}],
           "AWSOwnedKey":True}
    try:
        aoss.create_security_policy(name=f"{PREFIX}-enc", type="encryption",
                                    policy=json.dumps(enc)); log("created encryption policy")
    except ClientError as e:
        if "ConflictException" in str(e): log("encryption policy exists")
        else: raise
    net = [{"Rules":[{"ResourceType":"collection","Resource":[f"collection/{COLL}"]},
                     {"ResourceType":"dashboard","Resource":[f"collection/{COLL}"]}],
            "AllowFromPublic":True}]
    try:
        aoss.create_security_policy(name=f"{PREFIX}-net", type="network",
                                    policy=json.dumps(net)); log("created network policy")
    except ClientError as e:
        if "ConflictException" in str(e): log("network policy exists")
        else: raise
    # data-access: both the KB role AND the current caller (so we can create the index)
    principals = sorted({ROLE_ARN, CALLER_ARN})
    acc = [{"Rules":[
            {"ResourceType":"collection","Resource":[f"collection/{COLL}"],
             "Permission":["aoss:*"]},
            {"ResourceType":"index","Resource":[f"index/{COLL}/*"],
             "Permission":["aoss:*"]}],
            "Principal":principals}]
    try:
        aoss.create_access_policy(name=f"{PREFIX}-acc", type="data",
                                  policy=json.dumps(acc)); log("created data-access policy")
    except ClientError as e:
        if "ConflictException" not in str(e):
            raise
        # policy already exists from a prior run -> update it to match (idempotent re-run)
        try:
            ver = aoss.get_access_policy(name=f"{PREFIX}-acc", type="data")["accessPolicyDetail"]["policyVersion"]
            aoss.update_access_policy(name=f"{PREFIX}-acc", type="data",
                                      policyVersion=ver, policy=json.dumps(acc))
            log("updated data-access policy")
        except ClientError as e2:
            # identical policy -> AOSS rejects the no-op update; that just means it's already correct
            if "No changes detected" in str(e2): log("data-access policy already up to date")
            else: raise

def ensure_collection():
    existing = aoss.list_collections(collectionFilters={"name":COLL})["collectionSummaries"]
    if existing:
        cid = existing[0]["id"]; log(f"collection exists: {cid}")
    else:
        cid = aoss.create_collection(name=COLL, type="VECTORSEARCH",
              description="PoC vector store")["createCollectionDetail"]["id"]
        log(f"creating collection: {cid}")
    # wait ACTIVE
    for _ in range(60):
        d = aoss.batch_get_collection(ids=[cid])["collectionDetails"][0]
        if d["status"] == "ACTIVE":
            log(f"collection ACTIVE; endpoint {d['collectionEndpoint']}")
            return cid, d["collectionEndpoint"], d["arn"]
        time.sleep(10)
    raise RuntimeError("collection did not reach ACTIVE in time")

ensure_aoss_policies()
COLL_ID, COLL_EP, COLL_ARN = ensure_collection()
st.update({"collection_id":COLL_ID,"collection_endpoint":COLL_EP,"collection_arn":COLL_ARN})
save_state(st)

# ---------------- vector index (via opensearch-py + SigV4) ----------------
def ensure_index():
    from opensearchpy import OpenSearch, RequestsHttpConnection, AWSV4SignerAuth
    host = COLL_EP.replace("https://","")
    auth = AWSV4SignerAuth(boto3.Session().get_credentials(), REGION, "aoss")
    client = OpenSearch(hosts=[{"host":host,"port":443}], http_auth=auth,
                        use_ssl=True, verify_certs=True,
                        connection_class=RequestsHttpConnection, pool_maxsize=20)
    body = {"settings":{"index":{"knn":True}},
            "mappings":{"properties":{
                "vector":{"type":"knn_vector","dimension":EMBED_DIM,
                          "method":{"name":"hnsw","engine":"faiss","space_type":"l2"}},
                "text":{"type":"text"},
                "metadata":{"type":"text","index":False}}}}
    # AOSS index creation can lag behind data-access policy propagation; retry
    last = None
    for i in range(12):
        try:
            if client.indices.exists(index=INDEX):
                log(f"index exists: {INDEX}")
            else:
                client.indices.create(index=INDEX, body=body); log(f"created index: {INDEX}")
            time.sleep(30)  # let the index settle before KB references it
            return
        except (TypeError, AttributeError, NameError, KeyError) as e:
            # deterministic code/signature bug (e.g. opensearch-py API drift) - retrying won't help
            raise RuntimeError(f"index creation has a code bug, not a transient error: {e!r}") from e
        except Exception as e:
            last = e; log(f"index attempt {i+1} not ready ({type(e).__name__}); retrying in 15s")
            time.sleep(15)
    raise RuntimeError(f"could not create index: {last}")
ensure_index()

# ---------------- Bedrock Knowledge Base ----------------
def ensure_kb():
    for kb in bedr.list_knowledge_bases(maxResults=100).get("knowledgeBaseSummaries",[]):
        if kb["name"] == KB_NAME:
            log(f"KB exists: {kb['knowledgeBaseId']}"); return kb["knowledgeBaseId"]
    cfg = {"type":"VECTOR",
           "vectorKnowledgeBaseConfiguration":{"embeddingModelArn":EMBED_ARN}}
    store = {"type":"OPENSEARCH_SERVERLESS",
             "opensearchServerlessConfiguration":{
                "collectionArn":COLL_ARN,"vectorIndexName":INDEX,
                "fieldMapping":{"vectorField":"vector","textField":"text",
                                "metadataField":"metadata"}}}
    # IAM role can take time to propagate -> retry create
    last = None
    for i in range(10):
        try:
            kbid = bedr.create_knowledge_base(name=KB_NAME, roleArn=ROLE_ARN,
                    knowledgeBaseConfiguration=cfg, storageConfiguration=store
                    )["knowledgeBase"]["knowledgeBaseId"]
            log(f"created KB: {kbid}"); return kbid
        except ClientError as e:
            last = e; log(f"KB create attempt {i+1} failed ({e.response['Error']['Code']}); retry 15s")
            time.sleep(15)
    raise RuntimeError(f"could not create KB: {last}")
KB_ID = ensure_kb(); st["kb_id"] = KB_ID; save_state(st)

def ensure_data_source():
    for ds in bedr.list_data_sources(knowledgeBaseId=KB_ID).get("dataSourceSummaries",[]):
        log(f"data source exists: {ds['dataSourceId']}"); return ds["dataSourceId"]
    dsid = bedr.create_data_source(knowledgeBaseId=KB_ID, name=f"{PREFIX}-s3",
            dataSourceConfiguration={"type":"S3",
                "s3Configuration":{"bucketArn":f"arn:aws:s3:::{BUCKET}"}},
            vectorIngestionConfiguration={"chunkingConfiguration":{
                "chunkingStrategy":"FIXED_SIZE",
                "fixedSizeChunkingConfiguration":{"maxTokens":300,"overlapPercentage":20}}}
            )["dataSource"]["dataSourceId"]
    log(f"created data source: {dsid}"); return dsid
DS_ID = ensure_data_source(); st["ds_id"] = DS_ID; save_state(st)

job = bedr.start_ingestion_job(knowledgeBaseId=KB_ID, dataSourceId=DS_ID)["ingestionJob"]
log(f"started ingestion job {job['ingestionJobId']} (status {job['status']})")
for _ in range(60):
    j = bedr.get_ingestion_job(knowledgeBaseId=KB_ID, dataSourceId=DS_ID,
                               ingestionJobId=job["ingestionJobId"])["ingestionJob"]
    if j["status"] in ("COMPLETE","FAILED"):
        log(f"ingestion {j['status']}: {j.get('statistics',{})}"); break
    time.sleep(10)

print("\nKnowledge Base ready.")
print(json.dumps({"kb_id":KB_ID,"data_source":DS_ID,"collection":COLL_ID}, indent=2))
print("State saved to ../state.json  ->  next: python3 02_create_guardrail.py")

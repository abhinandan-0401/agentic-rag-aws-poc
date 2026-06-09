#!/usr/bin/env python3
"""
Create (idempotently) the AgentCore Runtime EXECUTION ROLE that the PoC agent runs as.

Why we don't let the toolkit auto-create it: the auto-created role covers logs / X-Ray /
ECR pull / model-invoke, but NOT Knowledge Base retrieval -- so the agent's `search_policies`
tool (bedrock:Retrieve) would get AccessDenied at runtime. We create the role explicitly and
grant exactly what this agent needs:
  * bedrock:InvokeModel*  -> Nova via the apac inference profile + its destination foundation models
  * bedrock:Retrieve      -> query OUR Knowledge Base
  * logs / X-Ray / CloudWatch -> AgentCore Observability (traces in CloudWatch)
  * ecr pull + workload-identity tokens -> runtime basics

Reads AWS_REGION, AWS_ACCOUNT_ID, EXEC_ROLE_NAME, POC_KB_ARN from the environment.
Prints the role ARN on stdout (consumed by 04_deploy_agentcore.sh). Idempotent: reuses the
role if it already exists and refreshes its trust + inline policy.
"""
import os, json, time, boto3
from botocore.exceptions import ClientError

REGION = os.environ["AWS_REGION"]
ACCT   = os.environ["AWS_ACCOUNT_ID"]
NAME   = os.environ["EXEC_ROLE_NAME"]
KB_ARN = os.environ["POC_KB_ARN"]
iam = boto3.client("iam", region_name=REGION)

# AgentCore Runtime assumes the role; scope the trust to this account + the AgentCore service.
TRUST = {"Version": "2012-10-17", "Statement": [{
    "Sid": "AssumeRole", "Effect": "Allow",
    "Principal": {"Service": "bedrock-agentcore.amazonaws.com"}, "Action": "sts:AssumeRole",
    "Condition": {"StringEquals": {"aws:SourceAccount": ACCT},
                  "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCT}:*"}}}]}

POLICY = {"Version": "2012-10-17", "Statement": [
    {"Sid": "Logs", "Effect": "Allow",
     "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents",
                "logs:DescribeLogStreams", "logs:DescribeLogGroups"],
     "Resource": [f"arn:aws:logs:{REGION}:{ACCT}:log-group:/aws/bedrock-agentcore/runtimes/*",
                  f"arn:aws:logs:{REGION}:{ACCT}:log-group:*"]},
    {"Sid": "Xray", "Effect": "Allow",
     "Action": ["xray:PutTraceSegments", "xray:PutTelemetryRecords",
                "xray:GetSamplingRules", "xray:GetSamplingTargets"], "Resource": ["*"]},
    {"Sid": "Metrics", "Effect": "Allow", "Action": ["cloudwatch:PutMetricData"], "Resource": "*",
     "Condition": {"StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}}},
    {"Sid": "EcrPull", "Effect": "Allow",
     "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
     "Resource": [f"arn:aws:ecr:{REGION}:{ACCT}:repository/*"]},
    {"Sid": "EcrToken", "Effect": "Allow", "Action": ["ecr:GetAuthorizationToken"], "Resource": "*"},
    {"Sid": "WorkloadIdentity", "Effect": "Allow",
     "Action": ["bedrock-agentcore:GetWorkloadAccessToken",
                "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
                "bedrock-agentcore:GetWorkloadAccessTokenForUserId"],
     "Resource": [f"arn:aws:bedrock-agentcore:{REGION}:{ACCT}:workload-identity-directory/default",
                  f"arn:aws:bedrock-agentcore:{REGION}:{ACCT}:workload-identity-directory/default/workload-identity/*"]},
    # Nova via the apac inference profile: need InvokeModel on the profile (account-scoped) AND on the
    # destination foundation models in any region (account-less, AWS-owned) for cross-region inference.
    {"Sid": "BedrockInvoke", "Effect": "Allow",
     "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
     "Resource": ["arn:aws:bedrock:*::foundation-model/*",
                  f"arn:aws:bedrock:{REGION}:{ACCT}:inference-profile/*"]},
    {"Sid": "BedrockKBRetrieve", "Effect": "Allow",
     "Action": ["bedrock:Retrieve", "bedrock:RetrieveAndGenerate"], "Resource": [KB_ARN]},
]}

try:
    arn = iam.get_role(RoleName=NAME)["Role"]["Arn"]
    iam.update_assume_role_policy(RoleName=NAME, PolicyDocument=json.dumps(TRUST))
except ClientError:
    arn = iam.create_role(RoleName=NAME, AssumeRolePolicyDocument=json.dumps(TRUST),
                          Description="AgentCore Runtime execution role (PoC agent)")["Role"]["Arn"]
    time.sleep(10)  # let the new role propagate before AgentCore tries to assume it
iam.put_role_policy(RoleName=NAME, PolicyName=f"{NAME}-inline", PolicyDocument=json.dumps(POLICY))
print(arn)

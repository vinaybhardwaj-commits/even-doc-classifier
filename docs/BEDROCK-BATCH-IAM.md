# Bedrock batch inference: IAM and S3 needed

`python -m classifier.readextract batch ... --enable-batch` creates Bedrock model-invocation jobs (50% price). As of 2026-12-11 the `page-classifier` role
(`GCPBedrockRole`, account 782595373278) cannot: `CreateModelInvocationJob` fails with AccessDenied on `iam:PassRole`; Bedrock/S3/IAM list calls are denied too.
Nothing below exists yet. Replace `<ACCOUNT>`, `<BUCKET>`, `<BATCH_ROLE>`; region ap-south-1.

## 1. S3 bucket
One private bucket in ap-south-1 (block public access, SSE-S3 or KMS). Prefix `readextract-v21/` holds input shards and `readextract-v21/out/` the results. Pages are PHI: no public access, short lifecycle (e.g. delete after 7 days).

## 2. Service role `<BATCH_ROLE>` (assumed by Bedrock)
Trust policy:
```json
{"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "bedrock.amazonaws.com"}, "Action": "sts:AssumeRole",
  "Condition": {"StringEquals": {"aws:SourceAccount": "<ACCOUNT>"},
                "ArnEquals": {"aws:SourceArn": "arn:aws:bedrock:ap-south-1:<ACCOUNT>:model-invocation-job/*"}}}]}
```
Permissions policy:
```json
{"Version": "2012-10-17", "Statement": [
 {"Effect": "Allow", "Action": ["s3:GetObject", "s3:ListBucket"], "Resource": ["arn:aws:s3:::<BUCKET>", "arn:aws:s3:::<BUCKET>/readextract-v21/*"],
  "Condition": {"StringEquals": {"aws:ResourceAccount": "<ACCOUNT>"}}},
 {"Effect": "Allow", "Action": ["s3:PutObject"], "Resource": "arn:aws:s3:::<BUCKET>/readextract-v21/out/*",
  "Condition": {"StringEquals": {"aws:ResourceAccount": "<ACCOUNT>"}}},
 {"Effect": "Allow", "Action": ["bedrock:InvokeModel"], "Resource": [
   "arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-5-5*", "arn:aws:bedrock:*::foundation-model/anthropic.claude-opus-5-5*",
   "arn:aws:bedrock:*:<ACCOUNT>:inference-profile/global.anthropic.claude-sonnet-5-5", "arn:aws:bedrock:*:<ACCOUNT>:inference-profile/global.anthropic.claude-opus-5-5"]}]}
```

## 3. Caller (the identity behind the `bedrock` / `page-classifier` profile)
```json
{"Version": "2012-10-17", "Statement": [
 {"Effect": "Allow", "Action": ["bedrock:CreateModelInvocationJob", "bedrock:GetModelInvocationJob", "bedrock:ListModelInvocationJobs", "bedrock:StopModelInvocationJob"],
  "Resource": "arn:aws:bedrock:ap-south-1:<ACCOUNT>:model-invocation-job/*"},
 {"Effect": "Allow", "Action": "iam:PassRole", "Resource": "arn:aws:iam::<ACCOUNT>:role/<BATCH_ROLE>",
  "Condition": {"StringEquals": {"iam:PassedToService": "bedrock.amazonaws.com"}}},
 {"Effect": "Allow", "Action": ["s3:PutObject", "s3:GetObject", "s3:ListBucket"], "Resource": ["arn:aws:s3:::<BUCKET>", "arn:aws:s3:::<BUCKET>/readextract-v21/*"]}]}
```
`CreateModelInvocationJob` also needs permission on the model/inference profile it is given; add the same two `foundation-model` / `inference-profile` ARNs under `bedrock:CreateModelInvocationJob` if it still denies.

## Unverified until the first job runs
Whether batch accepts the `global.` inference-profile ids or needs the regional foundation-model id; minimum records per job (code assumes 100); whether batch honours `cache_control` (ingest reports `cache_read_tokens`).

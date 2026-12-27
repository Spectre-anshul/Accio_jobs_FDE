#!/usr/bin/env bash
# One-command deploy: EC2 (Docker + Caddy) behind CloudFront, Bedrock via instance role.
# Usage (from repo root, with AWS CLI configured and a filled-in .env):  bash deploy/aws_up.sh
# Re-running is safe: existing resources are reused. State is kept in deploy/.state (gitignored).
set -euo pipefail

REGION="${AWS_REGION_DEPLOY:-ap-south-1}"
NAME="ndr-rescue"
REPO="${REPO_URL:-https://github.com/Spectre-anshul/Accio_jobs_FDE.git}"
TYPE="${INSTANCE_TYPE:-t3.small}"
STATE="deploy/.state"
export AWS_DEFAULT_REGION="$REGION" AWS_PAGER="" MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*"
TMPD="deploy/.tmp"; mkdir -p "$TMPD"

[ -f .env ] || { echo "Missing .env (copy .env.example and fill it in)"; exit 1; }
touch "$STATE"
get() { grep "^$1=" "$STATE" | tail -1 | cut -d= -f2- || true; }
put() { echo "$1=$2" >> "$STATE"; }

ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
echo "Account $ACCOUNT, region $REGION"

# ---- IAM role: Bedrock invoke (Haiku only) + SSM for keyless redeploys
ROLE="$NAME-ec2"
if ! aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam create-role --role-name "$ROLE" --assume-role-policy-document '{
    "Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  aws iam attach-role-policy --role-name "$ROLE" --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore
fi
aws iam put-role-policy --role-name "$ROLE" --policy-name bedrock-small-models-only --policy-document "{
  \"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",
  \"Action\":[\"bedrock:InvokeModel\",\"bedrock:InvokeModelWithResponseStream\"],
  \"Resource\":[\"arn:aws:bedrock:*::foundation-model/anthropic.claude-haiku-*\",\"arn:aws:bedrock:*::foundation-model/amazon.nova-*\",\"arn:aws:bedrock:*:$ACCOUNT:inference-profile/*amazon.nova-*\",
               \"arn:aws:bedrock:*:$ACCOUNT:inference-profile/*anthropic.claude-haiku-*\"]}]}"
if ! aws iam get-instance-profile --instance-profile-name "$ROLE" >/dev/null 2>&1; then
  aws iam create-instance-profile --instance-profile-name "$ROLE" >/dev/null
  aws iam add-role-to-instance-profile --instance-profile-name "$ROLE" --role-name "$ROLE"
  echo "waiting for instance profile to propagate..."; sleep 15
fi

# ---- security group: port 80 only from CloudFront origin-facing IPs, no SSH (use SSM)
VPC=$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query "Vpcs[0].VpcId" --output text)
SG=$(get SG)
if [ -z "$SG" ]; then
  SG=$(aws ec2 create-security-group --group-name "$NAME-sg" --description "NDR rescue: CloudFront only" --vpc-id "$VPC" --query GroupId --output text 2>/dev/null \
       || aws ec2 describe-security-groups --filters Name=group-name,Values="$NAME-sg" --query "SecurityGroups[0].GroupId" --output text)
  PL=$(aws ec2 describe-managed-prefix-lists --filters Name=prefix-list-name,Values=com.amazonaws.global.cloudfront.origin-facing --query "PrefixLists[0].PrefixListId" --output text)
  aws ec2 authorize-security-group-ingress --group-id "$SG" --ip-permissions "IpProtocol=tcp,FromPort=80,ToPort=80,PrefixListIds=[{PrefixListId=$PL}]" >/dev/null 2>&1 || true
  put SG "$SG"
fi

# ---- EC2 instance with user-data that installs Docker and starts the app
IID=$(get IID)
if [ -z "$IID" ]; then
  AMI=$(aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id --query Parameter.Value --output text)
  ENV_B64=$(base64 -w0 .env 2>/dev/null || base64 .env | tr -d '\n')
  cat > $TMPD/ndr-userdata.sh <<EOF
#!/bin/bash
set -eux
apt-get update -y
apt-get install -y ca-certificates curl git
curl -fsSL https://get.docker.com | sh
mkdir -p /opt && cd /opt && git clone $REPO ndr && cd ndr
echo "$ENV_B64" | base64 -d > .env
chmod 600 .env
mkdir -p data
docker compose up -d --build
EOF
  IID=$(aws ec2 run-instances --image-id "$AMI" --instance-type "$TYPE" --security-group-ids "$SG" \
        --iam-instance-profile Name="$ROLE" --user-data file://$TMPD/ndr-userdata.sh \
        --metadata-options HttpTokens=required,HttpEndpoint=enabled,HttpPutResponseHopLimit=2 \
        --block-device-mappings 'DeviceName=/dev/sda1,Ebs={VolumeSize=20,VolumeType=gp3}' \
        --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$NAME}]" \
        --query "Instances[0].InstanceId" --output text)
  rm -f $TMPD/ndr-userdata.sh
  put IID "$IID"
fi
echo "instance $IID"
aws ec2 wait instance-running --instance-ids "$IID"
DNS=$(aws ec2 describe-instances --instance-ids "$IID" --query "Reservations[0].Instances[0].PublicDnsName" --output text)
echo "origin $DNS"

# ---- CloudFront: HTTPS, all methods, caching off, 60 s origin timeout
CF=$(get CF)
if [ -z "$CF" ]; then
  REF="$NAME-$(date +%s)"
  cat > $TMPD/ndr-cf.json <<EOF
{
  "CallerReference": "$REF",
  "Comment": "$NAME",
  "Enabled": true,
  "PriceClass": "PriceClass_200",
  "Origins": {"Quantity": 1, "Items": [{
    "Id": "ec2", "DomainName": "$DNS",
    "CustomOriginConfig": {"HTTPPort": 80, "HTTPSPort": 443, "OriginProtocolPolicy": "http-only",
      "OriginReadTimeout": 60, "OriginKeepaliveTimeout": 60,
      "OriginSslProtocols": {"Quantity": 1, "Items": ["TLSv1.2"]}}}]},
  "DefaultCacheBehavior": {
    "TargetOriginId": "ec2",
    "ViewerProtocolPolicy": "redirect-to-https",
    "AllowedMethods": {"Quantity": 7, "Items": ["GET","HEAD","OPTIONS","PUT","POST","PATCH","DELETE"],
      "CachedMethods": {"Quantity": 2, "Items": ["GET","HEAD"]}},
    "CachePolicyId": "4135ea2d-6df8-44a3-9df3-4b5a84be39ad",
    "OriginRequestPolicyId": "b689b0a8-53d0-40ab-baf2-68738e2966ac",
    "Compress": true
  }
}
EOF
  OUT=$(aws cloudfront create-distribution --distribution-config file://$TMPD/ndr-cf.json --query "Distribution.[Id,DomainName]" --output text)
  rm -f $TMPD/ndr-cf.json
  CF=$(echo "$OUT" | cut -f1); CFDNS=$(echo "$OUT" | cut -f2)
  put CF "$CF"; put CFDNS "$CFDNS"
fi
CFDNS=$(get CFDNS)
echo
echo "CloudFront: https://$CFDNS   (takes ~5 min to deploy globally)"
echo "Instance boot + docker build takes ~3-4 min. Check: curl https://$CFDNS/health"
echo "Redeploy after a git push:  bash deploy/aws_redeploy.sh"

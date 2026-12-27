#!/usr/bin/env bash
# Give the instance a fixed Elastic IP so the sslip.io hostname survives stop/start (link must stay up for weeks).
set -euo pipefail
REGION="${AWS_REGION_DEPLOY:-ap-south-1}"
export AWS_DEFAULT_REGION="$REGION" AWS_PAGER="" MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*"
IID=$(grep '^IID=' deploy/.state | tail -1 | cut -d= -f2)
ALLOC=$(grep '^EIP_ALLOC=' deploy/.state | tail -1 | cut -d= -f2 || true)
if [ -z "$ALLOC" ]; then
  ALLOC=$(aws ec2 allocate-address --domain vpc --tag-specifications 'ResourceType=elastic-ip,Tags=[{Key=Name,Value=ndr-rescue}]' --query AllocationId --output text)
  echo "EIP_ALLOC=$ALLOC" >> deploy/.state
fi
aws ec2 associate-address --instance-id "$IID" --allocation-id "$ALLOC" >/dev/null
IP=$(aws ec2 describe-addresses --allocation-ids "$ALLOC" --query "Addresses[0].PublicIp" --output text)
HOST="$(echo "$IP" | tr . -).sslip.io"
sed -i "s/^SITE_ADDRESS=.*/SITE_ADDRESS=$HOST/; s#^PUBLIC_BASE_URL=.*#PUBLIC_BASE_URL=https://$HOST#" .env
echo "HOST=$HOST" >> deploy/.state
echo "https://$HOST"

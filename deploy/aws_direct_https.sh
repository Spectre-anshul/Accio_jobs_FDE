#!/usr/bin/env bash
# Fallback when CloudFront is unavailable (e.g. account not yet verified):
# open 80/443 on the instance and let Caddy get a Let's Encrypt cert for <ip>.sslip.io.
set -euo pipefail
REGION="${AWS_REGION_DEPLOY:-ap-south-1}"
export AWS_DEFAULT_REGION="$REGION" AWS_PAGER="" MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*"
SG=$(grep '^SG=' deploy/.state | tail -1 | cut -d= -f2)
IID=$(grep '^IID=' deploy/.state | tail -1 | cut -d= -f2)
for p in 80 443; do
  aws ec2 authorize-security-group-ingress --group-id "$SG" --protocol tcp --port $p --cidr 0.0.0.0/0 >/dev/null 2>&1 || true
done
IP=$(aws ec2 describe-instances --instance-ids "$IID" --query "Reservations[0].Instances[0].PublicIpAddress" --output text)
HOST="$(echo "$IP" | tr . -).sslip.io"
grep -q '^SITE_ADDRESS=' .env && sed -i "s/^SITE_ADDRESS=.*/SITE_ADDRESS=$HOST/" .env || echo "SITE_ADDRESS=$HOST" >> .env
grep -q '^PUBLIC_BASE_URL=' .env && sed -i "s#^PUBLIC_BASE_URL=.*#PUBLIC_BASE_URL=https://$HOST#" .env || echo "PUBLIC_BASE_URL=https://$HOST" >> .env
echo "HOST=$HOST" >> deploy/.state
echo "https://$HOST"

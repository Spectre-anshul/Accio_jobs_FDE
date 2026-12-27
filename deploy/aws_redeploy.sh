#!/usr/bin/env bash
# Pull the latest main on the instance and rebuild, via SSM (no SSH keys needed).
# Pass --env to also push the local .env to the server.
set -euo pipefail
REGION="${AWS_REGION_DEPLOY:-ap-south-1}"
export AWS_DEFAULT_REGION="$REGION" AWS_PAGER="" MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*"
IID=$(grep '^IID=' deploy/.state | tail -1 | cut -d= -f2)
CMD="cd /opt/ndr && git pull -q"
if [ "${1:-}" = "--env" ]; then
  ENV_B64=$(base64 -w0 .env 2>/dev/null || base64 .env | tr -d '\n')
  CMD="$CMD && echo $ENV_B64 | base64 -d > .env && chmod 600 .env"
fi
CMD="$CMD && docker compose up -d --build && sleep 3 && curl -s localhost/health"
CID=$(aws ssm send-command --instance-ids "$IID" --document-name AWS-RunShellScript \
      --parameters "commands=[\"$CMD\"]" --query Command.CommandId --output text)
echo "command $CID sent; waiting..."
aws ssm wait command-executed --command-id "$CID" --instance-id "$IID" || true
aws ssm get-command-invocation --command-id "$CID" --instance-id "$IID" --query "[Status,StandardOutputContent,StandardErrorContent]" --output text | tail -20

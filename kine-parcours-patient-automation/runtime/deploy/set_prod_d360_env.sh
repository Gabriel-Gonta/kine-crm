#!/usr/bin/env bash
# Met à jour D360_API_KEY sur le VPS et redémarre cabinet-runtime.
# Usage (depuis ta machine, SSH configuré) :
#   export DEPLOY_HOST=belkhaan-vps
#   export D360_API_KEY='ta_cle'
#   bash runtime/deploy/set_prod_d360_env.sh
#
set -euo pipefail

DEPLOY_HOST="${DEPLOY_HOST:?Définis DEPLOY_HOST}"
DEPLOY_USER="${DEPLOY_USER:-ubuntu}"
REMOTE_BASE="${REMOTE_BASE:-/home/ubuntu/kine-server-whatsapp}"
D360_API_KEY="${D360_API_KEY:?Définis D360_API_KEY}"
SSH_OPTS="${SSH_OPTS:--o BatchMode=yes}"

ENV_PATH="${REMOTE_BASE}/kine-parcours-patient-automation/runtime/.env"

ssh ${SSH_OPTS} "${DEPLOY_USER}@${DEPLOY_HOST}" bash <<EOF
set -euo pipefail
ENV="${ENV_PATH}"
touch "\${ENV}"
if grep -q '^D360_API_KEY=' "\${ENV}"; then
  sed -i 's|^D360_API_KEY=.*|D360_API_KEY=${D360_API_KEY}|' "\${ENV}"
else
  echo 'D360_API_KEY=${D360_API_KEY}' >> "\${ENV}"
fi
if ! grep -q '^D360_MESSAGES_URL=' "\${ENV}"; then
  echo 'D360_MESSAGES_URL=https://waba-v2.360dialog.io/messages' >> "\${ENV}"
fi
sudo systemctl restart cabinet-runtime
sleep 2
curl -sS http://127.0.0.1:8080/healthz
EOF

echo "OK: D360_API_KEY mis à jour, cabinet-runtime redémarré."

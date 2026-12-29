#!/usr/bin/env bash
# Bascule temporairement le VPS sur le canal sandbox +1 (360dialog).
# Sauvegarde la clé prod FR dans D360_API_KEY_PROD_FR.
#
# Usage :
#   export DEPLOY_HOST=belkhaan-vps
#   export D360_API_KEY='cle_canal_+1_360dialog'
#   export D360_API_KEY_PROD_FR='cle_canal_+33'   # optionnel : sauvegarde la clé prod
#   bash runtime/deploy/set_sandbox_d360_env.sh
#
set -euo pipefail

DEPLOY_HOST="${DEPLOY_HOST:?Définis DEPLOY_HOST}"
DEPLOY_USER="${DEPLOY_USER:-ubuntu}"
REMOTE_BASE="${REMOTE_BASE:-/home/ubuntu/kine-server-whatsapp}"
D360_API_KEY="${D360_API_KEY:?Définis D360_API_KEY (clé canal +1 sandbox)}"
D360_API_KEY_PROD_FR="${D360_API_KEY_PROD_FR:-}"
SSH_OPTS="${SSH_OPTS:--o BatchMode=yes}"

ENV_PATH="${REMOTE_BASE}/kine-parcours-patient-automation/runtime/.env"
CFG_PATH="${REMOTE_BASE}/kine-parcours-patient-automation/automation-core/config/cabinet-config.json"
WEBHOOK_URL="${WEBHOOK_URL:-https://api.belkhaan-kine.fr/webhooks/360dialog}"

ssh ${SSH_OPTS} "${DEPLOY_USER}@${DEPLOY_HOST}" bash <<EOF
set -euo pipefail
ENV="${ENV_PATH}"
CFG="${CFG_PATH}"
touch "\${ENV}"

if [ -n '${D360_API_KEY_PROD_FR}' ]; then
  if grep -q '^D360_API_KEY_PROD_FR=' "\${ENV}"; then
    sed -i 's|^D360_API_KEY_PROD_FR=.*|D360_API_KEY_PROD_FR=${D360_API_KEY_PROD_FR}|' "\${ENV}"
  else
    echo 'D360_API_KEY_PROD_FR=${D360_API_KEY_PROD_FR}' >> "\${ENV}"
  fi
fi

if grep -q '^D360_API_KEY=' "\${ENV}"; then
  sed -i 's|^D360_API_KEY=.*|D360_API_KEY=${D360_API_KEY}|' "\${ENV}"
else
  echo 'D360_API_KEY=${D360_API_KEY}' >> "\${ENV}"
fi

if grep -q '^D360_MESSAGES_URL=' "\${ENV}"; then
  sed -i 's|^D360_MESSAGES_URL=.*|D360_MESSAGES_URL=https://waba-v2.360dialog.io/messages|' "\${ENV}"
else
  echo 'D360_MESSAGES_URL=https://waba-v2.360dialog.io/messages' >> "\${ENV}"
fi

python3 -c "import json, pathlib; p=pathlib.Path('${CFG_PATH}'); d=json.loads(p.read_text()); d['cabinet_whatsapp_phone']='+15559632607'; p.write_text(json.dumps(d, ensure_ascii=False, indent=2)+chr(10))"

curl -sS -m 20 -X POST 'https://waba.360dialog.io/v1/configs/webhook' \\
  -H 'D360-API-KEY: ${D360_API_KEY}' \\
  -H 'Content-Type: application/json' \\
  -d '{"url":"${WEBHOOK_URL}"}' || true

sudo systemctl restart cabinet-runtime
sleep 2
curl -sS http://127.0.0.1:8080/healthz
grep cabinet_whatsapp_phone "\${CFG}"
EOF

echo "OK: VPS basculé sur sandbox +1, clé prod FR sauvegardée dans D360_API_KEY_PROD_FR."

#!/usr/bin/env bash
# À lancer depuis ton Mac uniquement. Enchaîne deploy + logs + crontab + WEBHOOK_SECRET (si absent) + test curl.
#
#   cd .../kine-parcours-patient-automation/runtime/deploy
#   export DEPLOY_HOST=belkhaan-vps
#   export DEPLOY_USER=ubuntu
#   export REMOTE_BASE=/home/ubuntu/kine-server-whatsapp
#   chmod +x provision_vps_from_mac.sh
#   ./provision_vps_from_mac.sh
#
set -euo pipefail

DEPLOY_HOST="${DEPLOY_HOST:?Définis DEPLOY_HOST (ex. belkhaan-vps)}"
DEPLOY_USER="${DEPLOY_USER:-ubuntu}"
REMOTE_BASE="${REMOTE_BASE:-/home/ubuntu/kine-server-whatsapp}"
SSH_OPTS="${SSH_OPTS:--o BatchMode=yes -o StrictHostKeyChecking=accept-new}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "==> 1/3 deploy_prod (rsync + venv + pip + restart cabinet-runtime)"
bash "${SCRIPT_DIR}/deploy_prod.sh"

echo ""
echo "==> 2/3 Configuration sur le VPS (logs, crontab, WEBHOOK_SECRET si absent, restart, curl test)"
# Variables passées au bash distant (pas d'expansion fragile dans le heredoc)
ssh ${SSH_OPTS} "${DEPLOY_USER}@${DEPLOY_HOST}" \
  "REMOTE_BASE=${REMOTE_BASE} DEPLOY_USER=${DEPLOY_USER} bash -s" <<'EOS'
set -euo pipefail
RB="${REMOTE_BASE}"
ENV="${RB}/kine-parcours-patient-automation/runtime/.env"
SAMPLE="${RB}/kine-parcours-patient-automation/runtime/examples/meta_webhook_inbound_text.sample.json"

sudo touch /var/log/cabinet-reminders.log /var/log/cabinet-postconsult.log /var/log/cabinet-imap.log
sudo chown "${DEPLOY_USER}:${DEPLOY_USER}" /var/log/cabinet-reminders.log /var/log/cabinet-postconsult.log /var/log/cabinet-imap.log

if [[ -f "${ENV}" ]] && ! grep -qE '^[[:space:]]*WEBHOOK_SECRET=[^[:space:]]+' "${ENV}"; then
  echo "" >> "${ENV}"
  echo "WEBHOOK_SECRET=$(openssl rand -hex 32)" >> "${ENV}"
  echo ">>> WEBHOOK_SECRET ajouté dans .env (ne pas committer .env)"
fi

crontab "${RB}/kine-parcours-patient-automation/runtime/deploy/crontab.example"
echo ">>> crontab installé"

sudo systemctl restart cabinet-runtime
sleep 2

echo ">>> Test POST webhook local (payload Meta exemple):"
curl -sS -m 15 -X POST "http://127.0.0.1:8080/webhooks/360dialog" \
  -H "Content-Type: application/json" \
  -d @"${SAMPLE}" || echo "curl webhook a échoué"
echo ""
EOS

echo ""
echo "==> 3/3 Terminé."
echo "    Logs : ssh ${DEPLOY_USER}@${DEPLOY_HOST} 'journalctl -u cabinet-runtime -n 40 --no-pager'"

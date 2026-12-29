#!/usr/bin/env bash
# Déploiement prod : rsync du dossier kine-parcours-patient-automation vers le VPS puis pip + restart systemd.
#
# Prérequis sur ta machine locale :
#   - ssh ubuntu@TON_IP   fonctionne (clé SSH recommandée)
#   - le dépôt est déjà cloné une première fois sur le VPS sous REMOTE_BASE (structure identique au repo)
#
# Usage (depuis n'importe où, en adaptant l'hôte) :
#   export DEPLOY_HOST=151.80.232.253   # ou un alias défini dans ~/.ssh/config (ex. belkhaan-vps)
#   export DEPLOY_USER=ubuntu
#   export REMOTE_BASE=/home/ubuntu/kine-server-whatsapp   # optionnel
#   ./deploy_prod.sh
#
# Dry-run rsync uniquement :
#   DRY_RUN=1 ./deploy_prod.sh
#
# Important : .env sur le VPS n'est PAS écrasé (exclu du rsync). Les secrets restent sur le serveur.
#
set -euo pipefail

DEPLOY_HOST="${DEPLOY_HOST:?Définis DEPLOY_HOST (IP ou hostname du VPS)}"
DEPLOY_USER="${DEPLOY_USER:-ubuntu}"
REMOTE_BASE="${REMOTE_BASE:-/home/ubuntu/kine-server-whatsapp}"
SERVICE_NAME="${SERVICE_NAME:-cabinet-runtime}"
SSH_OPTS="${SSH_OPTS:--o BatchMode=yes -o StrictHostKeyChecking=accept-new}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Ce script vit dans .../kine-parcours-patient-automation/runtime/deploy/
LOCAL_KPA="$(cd "${SCRIPT_DIR}/../.." && pwd)"

if [[ ! -f "${LOCAL_KPA}/runtime/app/main.py" ]]; then
  echo "Erreur: structure attendue kine-parcours-patient-automation/runtime/app/main.py"
  echo "Répertoire calculé: ${LOCAL_KPA}"
  exit 1
fi

RSYNC_EXCLUDES=(
  --exclude '.venv'
  --exclude '__pycache__'
  --exclude '*.pyc'
  --exclude '.env'
  --exclude '*.db'
  --exclude '.git'
  --exclude 'automation-core/config/use-cases.json'
  --exclude 'automation-core/config/use-cases.json.bak'
  --exclude 'runtime/data/doctolib-pro.json'
  --exclude 'runtime/data/doctolib-profile'
)

DRY=0
if [[ "${DRY_RUN:-0}" == "1" ]]; then
  DRY=1
fi

echo "==> Sync vers ${DEPLOY_USER}@${DEPLOY_HOST}:${REMOTE_BASE}/kine-parcours-patient-automation/"
if [[ "${DRY}" == "1" ]]; then
  rsync -azn -e "ssh ${SSH_OPTS}" "${RSYNC_EXCLUDES[@]}" \
    "${LOCAL_KPA}/" "${DEPLOY_USER}@${DEPLOY_HOST}:${REMOTE_BASE}/kine-parcours-patient-automation/"
  echo "==> Dry-run terminé (aucun fichier copié)."
  exit 0
fi

rsync -az -e "ssh ${SSH_OPTS}" "${RSYNC_EXCLUDES[@]}" \
  "${LOCAL_KPA}/" "${DEPLOY_USER}@${DEPLOY_HOST}:${REMOTE_BASE}/kine-parcours-patient-automation/"

echo "==> À distance : paquets Python + venv + pip + restart ${SERVICE_NAME}"
ssh ${SSH_OPTS} "${DEPLOY_USER}@${DEPLOY_HOST}" bash <<EOF
set -euo pipefail
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y python3-venv python3-pip
cd "${REMOTE_BASE}/kine-parcours-patient-automation/runtime"
if [[ -d .venv ]] && [[ ! -x .venv/bin/pip ]]; then
  echo "==> Suppression d'un .venv incomplet"
  rm -rf .venv
fi
if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi
.venv/bin/pip install -q -U pip
.venv/bin/pip install -q -r requirements.txt
if systemctl is-enabled "${SERVICE_NAME}" &>/dev/null; then
  sudo systemctl restart "${SERVICE_NAME}"
  sudo systemctl --no-pager -l status "${SERVICE_NAME}" || true
else
  echo "Service systemd '${SERVICE_NAME}' absent — installe-le avec runtime/deploy/bootstrap_vps.sh sur le VPS."
fi
EOF

echo "==> Terminé. Test : curl -sS https://TON_DOMAINE/healthz"

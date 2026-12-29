#!/usr/bin/env bash
# Bootstrap Ubuntu VPS (OVH) : paquets, pare-feu, nginx reverse-proxy, TLS, systemd pour le runtime FastAPI.
#
# Prérequis : dépôt déjà cloné sur le VPS (ex. ~/kine-server-whatsapp) et DNS A du domaine → IP du VPS.
# Ne pas commiter de secrets : copier runtime/.env à la main après le premier déploiement.
#
# Usage (sur le VPS, en SSH) :
#   cd .../kine-parcours-patient-automation/runtime/deploy
#   chmod +x bootstrap_vps.sh
#   export DOMAIN=belkhaan-kine.fr
#   export CERTBOT_EMAIL='ton-email@example.com'   # pour Let's Encrypt
#   ./bootstrap_vps.sh
#
set -euo pipefail

DOMAIN="${DOMAIN:-belkhaan-kine.fr}"
CERTBOT_EMAIL="${CERTBOT_EMAIL:-}"

RUNTIME_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICE_USER="${SUDO_USER:-$USER}"
if [[ "${SERVICE_USER}" == "root" ]]; then
  SERVICE_USER="ubuntu"
fi

echo "==> Runtime directory: ${RUNTIME_DIR}"
echo "==> Domain: ${DOMAIN}"

if [[ ! -f "${RUNTIME_DIR}/app/main.py" ]]; then
  echo "Erreur: app/main.py introuvable. Lance ce script depuis le dépôt cloné sur le VPS."
  exit 1
fi

if ! command -v sudo >/dev/null 2>&1; then
  echo "sudo requis"
  exit 1
fi

echo "==> Paquets (Python, nginx, certbot, ufw)…"
sudo apt-get update -qq
sudo apt-get install -y python3 python3-venv python3-pip nginx certbot python3-certbot-nginx ufw git

echo "==> Pare-feu UFW (SSH + HTTP/HTTPS)…"
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw --force enable || true

echo "==> Venv Python + dépendances…"
if [[ ! -d "${RUNTIME_DIR}/.venv" ]]; then
  python3 -m venv "${RUNTIME_DIR}/.venv"
fi
"${RUNTIME_DIR}/.venv/bin/pip" install -q -U pip
"${RUNTIME_DIR}/.venv/bin/pip" install -q -r "${RUNTIME_DIR}/requirements.txt"

if [[ ! -f "${RUNTIME_DIR}/.env" ]]; then
  echo ""
  echo ">>> Crée ${RUNTIME_DIR}/.env (copie depuis .env.example) avec au minimum D360_API_KEY."
  echo ">>> Puis relance : sudo systemctl restart cabinet-runtime"
  echo ""
fi

NGINX_SITE="/etc/nginx/sites-available/cabinet-runtime.conf"
sudo cp "${RUNTIME_DIR}/deploy/nginx-site.conf" "${NGINX_SITE}"
sudo sed -i "s/__DOMAIN__/${DOMAIN}/g" "${NGINX_SITE}"

if [[ ! -L "/etc/nginx/sites-enabled/cabinet-runtime.conf" ]]; then
  sudo ln -sf "${NGINX_SITE}" /etc/nginx/sites-enabled/cabinet-runtime.conf
fi
# Désactive le site par défaut si présent (évite conflit server_name _)
if [[ -L /etc/nginx/sites-enabled/default ]]; then
  sudo rm -f /etc/nginx/sites-enabled/default
fi

sudo nginx -t
sudo systemctl enable nginx
sudo systemctl reload nginx

if [[ -n "${CERTBOT_EMAIL}" ]]; then
  echo "==> Certificat TLS (certbot)…"
  if ! sudo certbot certificates 2>/dev/null | grep -q "${DOMAIN}"; then
    sudo certbot --nginx -d "${DOMAIN}" --non-interactive --agree-tos -m "${CERTBOT_EMAIL}" --redirect
  else
    echo "Certificat déjà présent pour ${DOMAIN}, renouvellement géré par certbot."
  fi
else
  echo ">>> Sans CERTBOT_EMAIL : nginx tourne en HTTP. Quand le DNS est OK, lance :"
  echo "    export CERTBOT_EMAIL='ton@email.fr'"
  echo "    sudo certbot --nginx -d ${DOMAIN} --non-interactive --agree-tos -m \"\$CERTBOT_EMAIL\" --redirect"
fi

SERVICE_PATH="/etc/systemd/system/cabinet-runtime.service"
sudo tee "${SERVICE_PATH}" >/dev/null <<EOF
[Unit]
Description=Cabinet WhatsApp runtime (FastAPI / 360dialog)
After=network.target

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_USER}
WorkingDirectory=${RUNTIME_DIR}
Environment=PATH=${RUNTIME_DIR}/.venv/bin:/usr/bin:/bin
ExecStart=${RUNTIME_DIR}/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8080
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable cabinet-runtime
sudo systemctl restart cabinet-runtime

echo ""
echo "==> Terminé."
echo "    Santé : curl -sS https://${DOMAIN}/healthz"
echo "    Webhook 360dialog : https://${DOMAIN}/webhooks/360dialog"
echo "    Logs : journalctl -u cabinet-runtime -f"
echo ""
echo "SÉCURITÉ : si tu as partagé des mots de passe dans un chat, change-les tout de suite (SSH, FTP, panels OVH)."

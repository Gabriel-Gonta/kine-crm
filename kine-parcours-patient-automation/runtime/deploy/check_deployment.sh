#!/usr/bin/env bash
# À lancer SUR le VPS (ou : ssh belkhaan-vps 'bash -s' < check_deployment.sh)
# Depuis le dossier runtime/ : bash deploy/check_deployment.sh
# Ou : cd .../runtime && bash deploy/check_deployment.sh
#
# Optionnel : URL HTTPS publique testée en fin de script
#   export PUBLIC_HEALTH_URL=https://api.belkhaan-kine.fr/healthz
#
set -euo pipefail

RUNTIME_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${RUNTIME_DIR}"

echo "========== Déploiement — état =========="
echo "Répertoire runtime: ${RUNTIME_DIR}"
echo ""

echo "--- Fichiers ---"
for f in .env requirements.txt app/main.py; do
  if [[ -f "${f}" ]]; then echo "  OK  ${f}"; else echo "  MANQUANT  ${f}"; fi
done
if [[ -d .venv ]]; then echo "  OK  .venv"; else echo "  MANQUANT  .venv (lance: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt)"; fi
echo ""

echo "--- Variables .env (présence / non vide, sans afficher les secrets) ---"
if [[ -f .env ]]; then
  while IFS= read -r key; do
    if [[ "${key}" == "WEBHOOK_SECRET" ]]; then
      line=$(grep "^WEBHOOK_SECRET=" .env 2>/dev/null | tail -1 || true)
    else
      line=$(grep "^${key}=" .env 2>/dev/null | head -1 || true)
    fi
    val="${line#*=}"
    val_trim="${val//[[:space:]]/}"
    if [[ -n "${line}" && -n "${val_trim}" ]]; then
      echo "  OK  ${key}"
    else
      echo "  --  ${key} absent ou vide"
    fi
  done <<'KEYS'
D360_API_KEY
BREVO_API_KEY
IMAP_HOST
IMAP_USER
IMAP_PASSWORD
WEBHOOK_SECRET
KEYS
else
  echo "  Pas de .env"
fi
echo ""

echo "--- systemd : cabinet-runtime ---"
if [[ -f /etc/systemd/system/cabinet-runtime.service ]] || systemctl cat cabinet-runtime.service &>/dev/null; then
  systemctl is-active cabinet-runtime &>/dev/null && echo "  OK  service actif" || echo "  !!  service installé mais inactif → sudo systemctl start cabinet-runtime"
  systemctl is-enabled cabinet-runtime &>/dev/null && echo "  OK  activé au boot" || echo "  --  pas activé au boot"
else
  echo "  !!  service absent → lancer une fois: cd deploy && ./bootstrap_vps.sh (DOMAIN=api.belkhaan-kine.fr ...)"
fi
echo ""

echo "--- Port local 8080 (uvicorn) ---"
if curl -sS -m 2 http://127.0.0.1:8080/healthz &>/dev/null; then
  echo "  OK  $(curl -sS -m 2 http://127.0.0.1:8080/healthz)"
else
  echo "  !!  rien sur 127.0.0.1:8080 (nginx OK mais app arrêtée, ou pas encore démarrée)"
fi
echo ""

echo "--- nginx ---"
if command -v nginx &>/dev/null; then
  sudo nginx -t 2>&1 | sed 's/^/  /' || true
else
  echo "  --  nginx non installé (normal avant bootstrap)"
fi
echo ""

echo "--- SQLite ---"
if [[ -f data/cabinet.db ]]; then echo "  OK  data/cabinet.db"; else echo "  --  data/cabinet.db absent (créé au premier démarrage uvicorn)"; fi
echo ""

if [[ -n "${PUBLIC_HEALTH_URL:-}" ]]; then
  echo "--- Test HTTPS public ---"
  code=$(curl -sS -m 15 -o /tmp/hz.json -w "%{http_code}" "${PUBLIC_HEALTH_URL}" || echo "000")
  if [[ "${code}" == "200" ]]; then
    echo "  OK  HTTP ${code} ${PUBLIC_HEALTH_URL} → $(tr -d '\n' </tmp/hz.json | head -c 200)"
  else
    echo "  !!  HTTP ${code} ${PUBLIC_HEALTH_URL}"
  fi
  rm -f /tmp/hz.json
  echo ""
fi

echo "--- Cron (workers) ---"
if crontab -l 2>/dev/null | grep -q app.workers; then
  crontab -l 2>/dev/null | grep app.workers | sed 's/^/  /'
else
  echo "  --  aucune ligne crontab pour app.workers (voir deploy/crontab.example)"
fi
echo ""
echo "========== Fin =========="
echo "360dialog webhook attendu (exemple) : https://api.belkhaan-kine.fr/webhooks/360dialog"
echo "Mises à jour code depuis ton Mac : runtime/deploy/deploy_prod.sh"

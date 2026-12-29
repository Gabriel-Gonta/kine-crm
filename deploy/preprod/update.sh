#!/usr/bin/env bash
# Lancé toutes les 5 minutes par kinecrm-update.timer (root).
# La branche deploy-preprod n'est écrite que par la CI, après la réussite de tous les tests et contrôles de sécurité :
# ce script ne fait donc que suivre une version déjà validée. Aucun secret n'est stocké sur GitHub.
set -euo pipefail

APP=/opt/kine-crm
VAR=/var/lib/kine-crm
BRANCH=deploy-preprod
RUNTIME="$APP/kine-parcours-patient-automation/runtime"

git -C $APP fetch --quiet --depth 1 origin $BRANCH
LOCAL=$(git -C $APP rev-parse HEAD)
REMOTE=$(git -C $APP rev-parse FETCH_HEAD)
[[ "$LOCAL" == "$REMOTE" ]] && exit 0

echo "Nouvelle version validée : ${REMOTE:0:12}"
OLD_REQ=$(sha256sum $RUNTIME/requirements.txt | cut -d' ' -f1)
git -C $APP reset --quiet --hard FETCH_HEAD
chown -R root:root $APP && chmod -R go-w $APP
NEW_REQ=$(sha256sum $RUNTIME/requirements.txt | cut -d' ' -f1)
if [[ "$OLD_REQ" != "$NEW_REQ" ]]; then
  sudo -u kinecrm $VAR/venv/bin/pip install -q -r $RUNTIME/requirements.txt
fi
install -m 644 $APP/deploy/preprod/kinecrm-headers.conf /etc/nginx/snippets/kinecrm-headers.conf
install -m 644 $APP/deploy/preprod/kinecrm-proxy.conf /etc/nginx/snippets/kinecrm-proxy.conf
install -m 644 $APP/deploy/preprod/nginx-crm.conf /etc/nginx/sites-available/kinecrm.conf
install -m 755 $APP/deploy/preprod/update.sh /usr/local/sbin/kinecrm-update
# Anti force brute sur le mot de passe d'accès : fail2ban (idempotent).
if ! command -v fail2ban-client >/dev/null; then
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq fail2ban >/dev/null
fi
if ! cmp -s $APP/deploy/preprod/fail2ban-kinecrm.conf /etc/fail2ban/jail.d/kinecrm.conf; then
  install -m 644 $APP/deploy/preprod/fail2ban-kinecrm.conf /etc/fail2ban/jail.d/kinecrm.conf
  systemctl enable fail2ban >/dev/null 2>&1 || true
  systemctl restart fail2ban || echo "fail2ban n'a pas redémarré (la pré-prod continue)"
fi
nginx -t -q && systemctl reload nginx
systemctl restart kinecrm

for i in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8090/healthz >/dev/null 2>&1; then echo "Pré-prod à jour (${REMOTE:0:12})"; exit 0; fi
  sleep 1
done
echo "Le service ne répond pas après la mise à jour : retour à la version précédente ${LOCAL:0:12}"
git -C $APP fetch --quiet --depth 1 origin "$LOCAL" 2>/dev/null || true
git -C $APP reset --quiet --hard "$LOCAL" && systemctl restart kinecrm
exit 1

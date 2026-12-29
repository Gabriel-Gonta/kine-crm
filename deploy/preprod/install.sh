#!/usr/bin/env bash
# Installe (ou répare) la PRÉ-PROD du CRM sur le VPS, à côté de la prod existante sans la toucher.
#
#   À lancer une seule fois, en root, sur le VPS :
#     curl -fsSL https://raw.githubusercontent.com/Gabriel-Gonta/kine-crm/main/deploy/preprod/install.sh -o /tmp/kinecrm-install.sh
#     sudo bash /tmp/kinecrm-install.sh
#
# Ce que fait le script (et rien d'autre) :
#   - crée un compte système « kinecrm » sans shell ni mot de passe, qui fait tourner l'appli ;
#   - récupère le code (branche « deploy-preprod », construite par la CI seulement quand tous les tests passent) dans /opt/kine-crm ;
#   - crée /var/lib/kine-crm (données, clés générées sur place, jamais envoyées ailleurs) ;
#   - ajoute un site nginx crm.belkhaan-kine.fr protégé par mot de passe + certificat HTTPS ;
#   - installe un service systemd isolé (127.0.0.1:8090) et une mise à jour automatique toutes les 5 minutes ;
#   - remplit la base avec des données FACTICES (aucun vrai patient en pré-prod).
#
# Le mot de passe d'accès est demandé à la fin : tu le tapes toi-même, il n'est écrit nulle part ailleurs.
set -euo pipefail

DOMAIN="crm.belkhaan-kine.fr"
REPO="https://github.com/Gabriel-Gonta/kine-crm.git"
BRANCH="deploy-preprod"
APP=/opt/kine-crm
VAR=/var/lib/kine-crm
SVC=kinecrm
RUNTIME="$APP/kine-parcours-patient-automation/runtime"
CERT_EMAIL="${CERT_EMAIL:-contact@belkhaan-kine.fr}"
HTUSER="${HTUSER:-gabriel}"

[[ $EUID -eq 0 ]] || { echo "Lance ce script avec sudo."; exit 1; }
say() { printf '\n==> %s\n' "$*"; }

say "Paquets nécessaires"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq git python3 python3-venv python3-pip nginx certbot apache2-utils ufw fail2ban >/dev/null

say "Pare-feu : seulement SSH, HTTP et HTTPS"
# Le VPS héberge aussi la prod WhatsApp : on n'active PAS un pare-feu qui pourrait lui couper un port.
# S'il est déjà actif, on ouvre seulement SSH et le web.
if ufw status 2>/dev/null | grep -q "Status: active"; then
  ufw allow OpenSSH >/dev/null; ufw allow 'Nginx Full' >/dev/null
fi

say "Compte système $SVC (sans shell, sans mot de passe)"
id -u $SVC >/dev/null 2>&1 || useradd --system --home-dir $VAR --shell /usr/sbin/nologin $SVC

say "Code : branche $BRANCH"
if [[ ! -d $APP/.git ]]; then
  git clone --quiet --depth 1 --branch $BRANCH $REPO $APP
else
  git -C $APP fetch --quiet --depth 1 origin $BRANCH && git -C $APP reset --quiet --hard origin/$BRANCH
fi
chown -R root:root $APP && chmod -R go-w $APP

say "Données et secrets dans $VAR (lisibles seulement par $SVC)"
install -d -m 700 -o $SVC -g $SVC $VAR $VAR/data $VAR/config
install -d -m 750 -o $SVC -g www-data /var/www/kinecrm-demo
if [[ -z "$(ls -A $VAR/config)" ]]; then
  cp -r $APP/kine-parcours-patient-automation/automation-core/config/. $VAR/config/
fi
chown -R $SVC:$SVC $VAR/config

say "Environnement Python"
[[ -d $VAR/venv ]] || sudo -u $SVC python3 -m venv $VAR/venv
sudo -u $SVC $VAR/venv/bin/pip install -q -U pip
sudo -u $SVC $VAR/venv/bin/pip install -q -r $RUNTIME/requirements.txt

ENVF=$VAR/preprod.env
if [[ ! -f $ENVF ]]; then
  say "Génération des clés (une seule fois, sur ce serveur uniquement)"
  rnd() { python3 -c "import secrets; print(secrets.token_urlsafe($1))"; }
  FERNET=$($VAR/venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
  umask 077
  cat > $ENVF <<EOF
CRM_ENV=preprod
CRM_DATA_DIR=$VAR/data
SQLITE_PATH=$VAR/data/cabinet.db
CONFIG_DIR=$VAR/config
CRM_ENCRYPTION_KEY=$FERNET
CRM_HASH_PEPPER=$(rnd 48)
ADMIN_PASSWORD=$(rnd 32)
ADMIN_JWT_SECRET=$(rnd 48)
WEBHOOK_SECRET=$(rnd 32)
WEBHOOK_PATH_TOKEN=$(rnd 32)
CRM_GATE_DEVICE_KEY=$(rnd 32)
CRM_ALLOWED_HOSTS=$DOMAIN
CRM_ALLOWED_ORIGINS=https://$DOMAIN
CRM_PORTAL_URL=https://$DOMAIN/patient
CRM_COOKIE_SECURE=true
CRM_JOBS=on
# Pré-prod : aucun envoi réel (WhatsApp, e-mail, IA). Les messages sont enregistrés « non envoyés ».
D360_API_KEY=
BREVO_API_KEY=
ANTHROPIC_API_KEY=
EOF
  chown $SVC:$SVC $ENVF; chmod 600 $ENVF
fi

say "Service systemd isolé"
cat > /etc/systemd/system/$SVC.service <<EOF
[Unit]
Description=CRM Cabinet Belkhaan (pré-prod)
After=network-online.target
Wants=network-online.target

[Service]
User=$SVC
Group=$SVC
WorkingDirectory=$RUNTIME
EnvironmentFile=$ENVF
ExecStart=$VAR/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8090 --workers 1 --proxy-headers --forwarded-allow-ips 127.0.0.1 --no-server-header
Restart=on-failure
RestartSec=3
# Cloisonnement : l'appli ne peut écrire que dans $VAR, ne voit pas /home ni les autres services
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=$VAR
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
RestrictSUIDSGID=yes
RestrictRealtime=yes
RestrictNamespaces=yes
LockPersonality=yes
MemoryDenyWriteExecute=no
CapabilityBoundingSet=
AmbientCapabilities=
SystemCallArchitectures=native
SystemCallFilter=@system-service
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
UMask=0077

[Install]
WantedBy=multi-user.target
EOF

say "Mise à jour automatique (toutes les 5 minutes, seulement ce que la CI a validé)"
install -m 755 $APP/deploy/preprod/update.sh /usr/local/sbin/kinecrm-update
cat > /etc/systemd/system/kinecrm-update.service <<'EOF'
[Unit]
Description=Mise à jour de la pré-prod du CRM depuis la branche validée par la CI

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/kinecrm-update
EOF
cat > /etc/systemd/system/kinecrm-update.timer <<'EOF'
[Unit]
Description=Vérifie toutes les 5 minutes s'il y a une nouvelle version validée

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
RandomizedDelaySec=30

[Install]
WantedBy=timers.target
EOF

say "Données factices (première installation seulement)"
if [[ ! -f $VAR/data/cabinet.db ]]; then
  DEMO_PWD=$(python3 -c "import secrets; print('Pp-' + secrets.token_urlsafe(18))")
  ( set -a; . $ENVF; set +a
    cd $RUNTIME
    sudo -u $SVC --preserve-env env CRM_ENV=development CRM_DEMO=1 CRM_JOBS=off CRM_COOKIE_SECURE=false \
      CRM_ALLOWED_HOSTS= CRM_BOOTSTRAP_EMAIL=samir@demo.belkhaan.fr CRM_BOOTSTRAP_PASSWORD="$DEMO_PWD" CRM_BOOTSTRAP_FIRST_NAME=Samir CRM_BOOTSTRAP_LAST_NAME=Belkhaan \
      CRM_DEMO_PASSWORD="$DEMO_PWD" CRM_DEMO_OUT=/var/www/kinecrm-demo/acces.json \
      $VAR/venv/bin/python scripts/demo_seed.py )
  install -m 640 -o $SVC -g www-data $APP/belkhaan-admin/demo/index.html /var/www/kinecrm-demo/index.html
  chown $SVC:www-data /var/www/kinecrm-demo/acces.json; chmod 640 /var/www/kinecrm-demo/acces.json
fi

systemctl daemon-reload
systemctl enable --now $SVC >/dev/null
systemctl restart $SVC
systemctl enable --now kinecrm-update.timer >/dev/null

install -m 644 $APP/deploy/preprod/fail2ban-kinecrm.conf /etc/fail2ban/jail.d/kinecrm.conf
systemctl enable fail2ban >/dev/null 2>&1; systemctl restart fail2ban || true

say "nginx + certificat HTTPS"
install -d /var/www/letsencrypt /etc/nginx/snippets
install -m 644 $APP/deploy/preprod/kinecrm-headers.conf /etc/nginx/snippets/kinecrm-headers.conf
install -m 644 $APP/deploy/preprod/kinecrm-proxy.conf /etc/nginx/snippets/kinecrm-proxy.conf
SITE=/etc/nginx/sites-available/kinecrm.conf
if [[ ! -f /etc/letsencrypt/live/$DOMAIN/fullchain.pem ]]; then
  # Site HTTP minimal le temps d'obtenir le certificat
  cat > $SITE <<EOF
server { listen 80; listen [::]:80; server_name $DOMAIN; server_tokens off;
  location ^~ /.well-known/acme-challenge/ { root /var/www/letsencrypt; }
  location / { return 404; } }
EOF
  ln -sf $SITE /etc/nginx/sites-enabled/kinecrm.conf
  nginx -t && systemctl reload nginx
  certbot certonly --webroot -w /var/www/letsencrypt -d $DOMAIN --non-interactive --agree-tos -m "$CERT_EMAIL" --quiet
fi
install -m 644 $APP/deploy/preprod/nginx-crm.conf $SITE
ln -sf $SITE /etc/nginx/sites-enabled/kinecrm.conf

if [[ ! -s /etc/nginx/kinecrm.htpasswd ]]; then
  say "Mot de passe d'accès à la pré-prod (identifiant : $HTUSER)"
  echo "Choisis un mot de passe long (au moins 16 caractères). Il ne sera écrit que sous forme chiffrée."
  htpasswd -B -C 12 -c /etc/nginx/kinecrm.htpasswd "$HTUSER"
  chown root:www-data /etc/nginx/kinecrm.htpasswd; chmod 640 /etc/nginx/kinecrm.htpasswd
fi
nginx -t && systemctl reload nginx

say "Vérification"
for i in $(seq 1 20); do curl -fsS http://127.0.0.1:8090/healthz >/dev/null 2>&1 && break; sleep 1; done
curl -fsS http://127.0.0.1:8090/healthz && echo
code=$(curl -s -o /dev/null -w '%{http_code}' https://$DOMAIN/)
echo "Sans mot de passe, https://$DOMAIN/ répond : $code (attendu : 401)"
echo
echo "Python : $(python3 --version)"
echo "Terminé. Ouvre https://$DOMAIN (identifiant : $HTUSER), puis https://$DOMAIN/demo/ pour les comptes de démonstration."

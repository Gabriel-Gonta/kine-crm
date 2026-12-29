#!/usr/bin/env bash
# Démo locale complète du CRM Cabinet Belkhaan avec des données factices.
#   ./scripts/demo.sh   → prépare tout (environnement Python isolé, dépendances), recrée la base de démo,
#                         lance le serveur (8080) et l'appli (5174).
# Puis ouvrez http://localhost:5174/demo/  — laissez cette fenêtre du Terminal ouverte pendant les tests.
set -euo pipefail
cd "$(dirname "$0")/.."
RUNTIME="$(pwd)"
ADMIN="$(cd "$RUNTIME/../../belkhaan-admin" && pwd)"
DEMO_DIR="$RUNTIME/data/demo"
VENV="$RUNTIME/.venv-demo"

fail() { echo ""; echo "✗ $1"; echo ""; exit 1; }

# ---- Python 3.10 ou plus, dans un environnement isolé (n'abîme rien sur le Mac) ----
PY_BASE="${PYTHON:-}"
if [ -z "$PY_BASE" ]; then
  for c in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then PY_BASE="$c"; break; fi
  done
fi
[ -n "$PY_BASE" ] || fail "Python 3.10 ou plus est nécessaire. Installez-le avec : brew install python@3.12  (ou depuis python.org), puis relancez."
command -v npm >/dev/null 2>&1 || fail "Node.js est nécessaire pour l'appli. Installez-le avec : brew install node  (ou depuis nodejs.org), puis relancez."

for port in 8080 5174; do
  if command -v lsof >/dev/null 2>&1 && lsof -nP -iTCP:$port -sTCP:LISTEN >/dev/null 2>&1; then
    fail "Le port $port est déjà utilisé (une ancienne démo ou le serveur tourne encore ?). Fermez-le ou lancez : lsof -ti tcp:$port | xargs kill"
  fi
done

if [ ! -x "$VENV/bin/python" ]; then
  echo "→ Création de l'environnement Python de démo ($PY_BASE)…"
  "$PY_BASE" -m venv "$VENV" || fail "Impossible de créer l'environnement Python."
fi
PY="$VENV/bin/python"
echo "→ Installation des dépendances Python (1re fois : 1 à 2 minutes)…"
grep -v -i '^playwright' requirements.txt > "$VENV/requirements-demo.txt"   # Playwright n'est pas utile pour la démo
"$PY" -m pip install -q --upgrade pip >/dev/null 2>&1 || true
"$PY" -m pip install -q -r "$VENV/requirements-demo.txt" || fail "L'installation des dépendances Python a échoué (voir le message ci-dessus)."
echo "→ Installation des dépendances de l'appli…"
(cd "$ADMIN" && { [ -d node_modules ] || npm install --no-audit --no-fund; }) || fail "npm install a échoué (voir le message ci-dessus)."

# ---- Réglages de la démo (n'affectent pas le .env du serveur) ----
export CRM_ENV=development CRM_DEMO=1 CRM_DEMO_OTP=424242 CRM_COOKIE_SECURE=false
export CRM_DATA_DIR="$DEMO_DIR" SQLITE_PATH="$DEMO_DIR/cabinet-demo.db"
export CRM_BOOTSTRAP_EMAIL=samir@demo.belkhaan.fr CRM_BOOTSTRAP_PASSWORD='Demo-Belkhaan-2026!' CRM_BOOTSTRAP_FIRST_NAME=Samir CRM_BOOTSTRAP_LAST_NAME=Belkhaan
export CRM_GATE_DEVICE_KEY=demo-gate-key-local-only CRM_PORTAL_URL=http://localhost:5174/patient
# Faux WhatsApp local : tous les envois « réussissent » et s'affichent dans la messagerie, rien ne part vraiment.
export D360_API_KEY=demo D360_MESSAGES_URL=http://127.0.0.1:8080/internal/demo/d360 D360_TEMPLATE_CONFIRMATION= D360_TEMPLATE_CANCELLATION=
export BREVO_API_KEY= ANTHROPIC_API_KEY="${ANTHROPIC_API_KEY:-}" IMAP_HOST= DOCTOLIB_PRO_EMAIL= DOCTOLIB_PRO_PASSWORD= ADMIN_PASSWORD=demo-admin

rm -rf "$DEMO_DIR" && mkdir -p "$DEMO_DIR"
echo "→ Création des données factices…"
"$PY" scripts/demo_seed.py || fail "La création des données de démo a échoué (voir le message ci-dessus)."

echo "→ Lancement du serveur (port 8080)…"
CRM_JOBS=on "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port 8080 --workers 1 > "$DEMO_DIR/serveur.log" 2>&1 &
API_PID=$!
trap 'kill $API_PID 2>/dev/null || true' EXIT INT TERM
for _ in $(seq 1 30); do
  curl -s http://127.0.0.1:8080/admin/api/v2/health >/dev/null 2>&1 && break
  kill -0 $API_PID 2>/dev/null || { tail -30 "$DEMO_DIR/serveur.log"; fail "Le serveur s'est arrêté (journal ci-dessus)."; }
  sleep 1
done

echo ""
echo "  ✓ Démo prête. Ouvrez :  http://localhost:5174/demo/"
echo "    Laissez cette fenêtre ouverte. Ctrl+C pour tout arrêter."
echo ""
(sleep 3 && command -v open >/dev/null 2>&1 && open "http://localhost:5174/demo/" >/dev/null 2>&1) &
cd "$ADMIN" && npx vite --port 5174 --strictPort

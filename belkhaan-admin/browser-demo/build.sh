#!/usr/bin/env bash
# Construit la démo AUTONOME (tout tourne dans le navigateur, aucun serveur) dans belkhaan-admin/dist-demo/.
# Le vrai serveur Python du CRM est exécuté par Pyodide ; la base de démo est générée par scripts/demo_seed.py.
#   PYTHON=/chemin/python ./browser-demo/build.sh
set -euo pipefail
cd "$(dirname "$0")/.."
ADMIN="$(pwd)"
RUNTIME="$(cd ../kine-parcours-patient-automation/runtime && pwd)"
CONFIG="$(cd ../kine-parcours-patient-automation/automation-core/config && pwd)"
PY="${PYTHON:-python3}"
PYODIDE_VERSION=0.27.7
OUT="$ADMIN/dist-demo"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

echo "→ Base de démo (données factices)…"
(
  cd "$RUNTIME"
  export CRM_ENV=development CRM_DEMO=1 CRM_DEMO_OTP=424242 CRM_COOKIE_SECURE=false CRM_DATA_DIR="$WORK/seed" SQLITE_PATH="$WORK/seed/cabinet-demo.db"
  export CRM_BOOTSTRAP_EMAIL=samir@demo.belkhaan.fr CRM_BOOTSTRAP_PASSWORD='Demo-Belkhaan-2026!' CRM_BOOTSTRAP_FIRST_NAME=Samir CRM_BOOTSTRAP_LAST_NAME=Belkhaan
  export CRM_GATE_DEVICE_KEY=demo-gate-key-local-only D360_API_KEY= BREVO_API_KEY= ANTHROPIC_API_KEY= ADMIN_PASSWORD=demo-admin CONFIG_DIR="$CONFIG"
  mkdir -p "$WORK/seed" && "$PY" scripts/demo_seed.py
)

echo "→ Système de fichiers du serveur…"
mkdir -p "$WORK/fs/srv" "$WORK/fs/data" "$WORK/fs/config"
cp -r "$RUNTIME/app" "$WORK/fs/srv/app"
find "$WORK/fs/srv" -name __pycache__ -prune -exec rm -rf {} +
cp -r "$CONFIG/." "$WORK/fs/config/"
cp "$WORK/seed/cabinet-demo.db" "$WORK/seed/.crm_dev_keys" "$WORK/fs/data/"
cp "$ADMIN/browser-demo/boot.py" "$WORK/fs/srv/boot.py"
"$PY" - "$ADMIN/demo/acces.json" "$WORK/fs/srv/demo.json" <<'EOF'
import json, sys, datetime
d = json.load(open(sys.argv[1])); d["seed_day"] = datetime.date.today().isoformat()
json.dump(d, open(sys.argv[2], "w"), ensure_ascii=False)
EOF

echo "→ Appli (version démo)…"
rm -rf "$OUT"
VITE_BROWSER_DEMO=1 npx vite build --base ./ --outDir "$OUT" --emptyOutDir
(cd "$WORK/fs" && zip -qr "$OUT/fs.zip" .)
"$PY" - "$OUT/index.html" <<'EOF'
import sys
p = sys.argv[1]; s = open(p).read()
s = s.replace("<head>", '<head>\n    <script src="./bridge.js"></script>', 1)
s = s.replace("<title>", '<meta name="claude:search" content="Démo autonome du CRM d\'un cabinet de kinésithérapie : agenda multi-kinés, dossiers patients, messagerie WhatsApp simulée, porte à code, facturation et comptabilité, avec des données factices.">\n    <title>', 1)
open(p, "w").write(s)
EOF
cp "$ADMIN/browser-demo/bridge.js" "$OUT/bridge.js"

echo "→ Python dans le navigateur (Pyodide $PYODIDE_VERSION) et bibliothèques…"
mkdir -p "$OUT/pyodide" "$OUT/wheels"
CDN="https://cdn.jsdelivr.net/pyodide/v$PYODIDE_VERSION/full"
for f in pyodide.js pyodide.asm.js pyodide.asm.wasm python_stdlib.zip pyodide-lock.json; do curl -sfL -o "$OUT/pyodide/$f" "$CDN/$f"; done
"$PY" - "$OUT/pyodide/pyodide-lock.json" > "$WORK/pkgs.txt" <<'EOF'
import json, sys
lock = json.load(open(sys.argv[1]))["packages"]
norm = {k.lower().replace("_", "-"): k for k in lock}
seen = []
def add(n):
    k = norm.get(n.lower().replace("_", "-"))
    if not k or k in seen: return
    seen.append(k)
    for d in lock[k]["depends"]: add(d)
for n in ("pydantic", "cryptography", "sqlite3", "ssl"): add(n)
print("\n".join(lock[k]["file_name"] for k in seen))
EOF
while read -r f; do curl -sfL -o "$OUT/pyodide/$f" "$CDN/$f"; done < "$WORK/pkgs.txt"
"$PY" -m pip download -q --no-deps --only-binary=:all: --platform any --python-version 3.12 -d "$OUT/wheels" \
  fastapi starlette anyio sniffio idna "pydantic-settings==2.7.1" python-dotenv email-validator dnspython python-multipart \
  httpx httpcore h11 certifi typing-inspection annotated-doc opentelemetry-api importlib-metadata zipp typing-extensions tzdata
(cd "$OUT/wheels" && ls *.whl | "$PY" -c 'import sys, json; print(json.dumps([l.strip() for l in sys.stdin]))' > list.json)

# L'hébergeur des artefacts ne sert pas les archives : chaque .zip / .whl devient un .json (base64), que bridge.js redécode.
"$PY" - "$OUT" <<'EOF'
import base64, json, pathlib, sys
for p in pathlib.Path(sys.argv[1]).rglob("*"):
    if p.suffix in (".zip", ".whl"):
        p.with_name(p.name + ".json").write_text(json.dumps(base64.b64encode(p.read_bytes()).decode()))
        p.unlink()
EOF

echo ""
echo "✓ Démo autonome prête dans $OUT ($(du -sh "$OUT" | cut -f1))"
echo "  Pour l'essayer : cd $OUT && $PY -m http.server 8000  puis http://localhost:8000/"

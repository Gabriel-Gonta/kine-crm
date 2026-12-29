#!/usr/bin/env bash
# Vérifications locales avant déploiement (Mac ou CI).
# Usage : depuis runtime/ → bash deploy/verify_local.sh
set -euo pipefail

RUNTIME_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${RUNTIME_DIR}"

PY=""
for cand in "${RUNTIME_DIR}/.venv/bin/python3" "${RUNTIME_DIR}/.venv-ci/bin/python3"; do
  if [[ -x "${cand}" ]] && "${cand}" -m pytest --version &>/dev/null; then
    PY="${cand}"
    break
  fi
done
if [[ -z "${PY}" ]]; then
  echo "Installe les deps de test : python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt"
  exit 1
fi

echo "== compileall =="
"${PY}" -m compileall -q app

echo "== pytest =="
"${PY}" -m pytest tests/ -q

echo "OK — runtime prêt (compileall + pytest)."

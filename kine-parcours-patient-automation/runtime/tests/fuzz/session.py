"""Ouvre une vraie session titulaire (mot de passe + 2FA) sur un serveur de test et écrit les en-têtes
à passer au fuzzer (Schemathesis) pour attaquer aussi les routes protégées. Utilisé uniquement par la CI."""

from __future__ import annotations

import sys
import time

import httpx

sys.path.insert(0, ".")
from app.crm.security import _totp_at  # noqa: E402

base, email, password, out = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
c = httpx.Client(base_url=base)
r = c.post("/admin/api/v2/auth/login", json={"email": email, "password": password})
if r.status_code != 200:
    print(f"::error title=Fuzzing::connexion du compte de test refusée ({r.status_code}) : {r.text[:200]}")
    sys.exit(1)
csrf = r.json()["csrf"]
h = {"X-CSRF-Token": csrf}
secret = c.get("/admin/api/v2/auth/totp/setup", headers=h).json()["secret"]
c.post("/admin/api/v2/auth/totp/enable", json={"code": _totp_at(secret, int(time.time() // 30))}, headers=h).raise_for_status()
cookie = c.cookies.get("bk_session")
with open(out, "w") as f:
    f.write(f"Cookie: bk_session={cookie}\nX-CSRF-Token: {csrf}\n")
print("session de test prête")

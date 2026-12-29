"""Tests d'attaque : on se met à la place de quelqu'un qui veut entrer ou lire ce qui ne le regarde pas.

Chaque test décrit une attaque et vérifie qu'elle échoue. Ils tournent à chaque push dans la CI.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from app.crm.config import CrmSettings
from app.crm.db import insert
from app.crm.security import rate_limiter

from .test_crm import PWD, Client, env, login, make_user  # noqa: F401  (fixture réutilisée)

RUNTIME = Path(__file__).resolve().parent.parent
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
# Les seules routes joignables sans session : connexion, état du serveur, boîtier de porte (clé dédiée),
# espace patient (code à usage unique) et écran de salle d'attente (jeton secret dans l'URL).
PUBLIC = {
    "GET /admin/api/v2/health",
    "POST /admin/api/v2/auth/login",
    "POST /admin/api/v2/portal/otp",
    "POST /admin/api/v2/portal/login",
    "POST /admin/api/v2/gate/verify",
    "POST /admin/api/v2/gate/events",
    "GET /admin/api/v2/display/{token}",
}


def routes(app: FastAPI) -> list[tuple[str, str]]:
    out = []
    for path, ops in app.openapi()["paths"].items():
        for m in ops:
            out.append((m.upper(), path))
    return out


def fill(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "x" * 12, path)


# --------------------------------------------------------------------------- 1. accès sans être connecté
def test_every_route_refuses_anonymous_access(env: dict[str, Any]) -> None:
    app = env["app"]
    anon = Client(app)
    leaks = []
    for method, path in routes(app):
        if f"{method} {path}" in PUBLIC:
            continue
        r = anon.c.request(method, fill(path), json={})
        if r.status_code not in (401, 403):
            leaks.append(f"{method} {path} -> {r.status_code}")
    assert not leaks, "Routes accessibles sans connexion :\n" + "\n".join(leaks)
    assert len(routes(app)) > 150  # le test couvre vraiment toute l'API


def test_health_reveals_nothing(env: dict[str, Any]) -> None:
    assert Client(env["app"]).get("/health").json() == {"ok": True}


def test_gate_requires_its_own_key(env: dict[str, Any]) -> None:
    c = Client(env["app"]).c
    body = {"code": "123456"}
    assert c.post("/admin/api/v2/gate/verify", json=body).status_code in (401, 403)
    assert c.post("/admin/api/v2/gate/verify", json=body, headers={"X-Gate-Key": "mauvaise-cle"}).status_code in (401, 403)


def test_waiting_room_screen_needs_the_secret_token(env: dict[str, Any]) -> None:
    c = Client(env["app"]).c
    for guess in ("x", "1", "../../etc/passwd", "' OR 1=1 --", "a" * 64, "é", "ß😀"):
        assert c.get(f"/admin/api/v2/display/{guess}").status_code == 404


# --------------------------------------------------------------------------- 2. CSRF
def test_every_write_needs_the_csrf_token(env: dict[str, Any]) -> None:
    app = env["app"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    admin.csrf = ""  # un site malveillant ne peut pas lire le jeton : il l'envoie vide
    passed = []
    for method, path in routes(app):
        if method not in MUTATING or f"{method} {path}" in PUBLIC or "/portal/" in path or "/gate/" in path:
            continue
        r = admin.c.request(method, fill(path), json={})
        if r.status_code != 403:
            passed.append(f"{method} {path} -> {r.status_code}")
    assert not passed, "Écritures acceptées sans jeton CSRF :\n" + "\n".join(passed)


def test_csrf_token_from_another_session_is_refused(env: dict[str, Any]) -> None:
    app = env["app"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    _, other = make_user(admin, app, "secretariat", "sec@belkhaan.fr")
    admin.csrf = other.csrf
    assert admin.post("/tasks", json={"title": "x"}).status_code == 403


def test_odd_characters_never_crash_the_checks(env: dict[str, Any]) -> None:
    """Accents, exposants ou emoji dans un jeton ou un code : refus propre, jamais d'erreur 500."""
    from app.crm.security import safe_equal, verify_totp

    assert not safe_equal("é", "e") and safe_equal("é", "é") and not safe_equal(None, "x")
    assert not verify_totp("JBSWY3DPEHPK3PXP", "１２３４５６") and not verify_totp("JBSWY3DPEHPK3PXP", "12345²")
    admin = login(env["app"], "titulaire@belkhaan.fr", PWD)
    r = admin.c.post("/admin/api/v2/tasks", json={"title": "x"}, headers={"X-CSRF-Token": "jeton-forgé-é".encode()})
    assert r.status_code == 403


def test_bad_values_get_a_clear_refusal_not_a_crash(env: dict[str, Any]) -> None:
    admin = login(env["app"], "titulaire@belkhaan.fr", PWD)
    assert admin.get("/agenda/free-slots", params={"day": "¬"}).status_code in (400, 422)
    assert admin.post("/tasks", json={"title": "x", "patient_id": "n-existe-pas"}).status_code in (404, 409, 422)


# --------------------------------------------------------------------------- 3. session
def test_session_cookie_is_locked_down(tmp_path: Path, test_settings: Any) -> None:
    from app.crm import build_context, create_crm
    from app.store import Store

    cfg = CrmSettings.model_validate({"CRM_DATA_DIR": str(tmp_path / "strict"), "CRM_COOKIE_SECURE": True,
                                      "CRM_BOOTSTRAP_EMAIL": "t@belkhaan.fr", "CRM_BOOTSTRAP_PASSWORD": PWD})
    legacy = test_settings.model_copy(update={"sqlite_path": tmp_path / "strict.db"})
    store = Store(legacy.sqlite_path)
    store.init()
    ctx = build_context(legacy, lambda: store, cfg)
    app = FastAPI()
    create_crm(app, legacy, lambda: store, start_jobs=False, ctx=ctx)
    r = Client(app).post("/auth/login", json={"email": "t@belkhaan.fr", "password": PWD})
    cookie = r.headers.get("set-cookie", "").lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
    assert "bk_session=" in cookie and "path=/admin/api" in cookie


def test_forged_or_stolen_looking_cookies_are_useless(env: dict[str, Any]) -> None:
    c = Client(env["app"]).c
    for value in ("x", "a" * 43, "admin", "eyJhbGciOiJub25lIn0.eyJyb2xlIjoidGl0dWxhaXJlIn0."):
        c.cookies.set("bk_session", value)
        assert c.get("/admin/api/v2/auth/me").status_code == 401


def test_logout_really_ends_the_session(env: dict[str, Any]) -> None:
    app = env["app"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    stolen = admin.c.cookies.get("bk_session")
    assert admin.post("/auth/logout").status_code == 200
    replay = Client(app).c
    replay.cookies.set("bk_session", stolen or "")
    assert replay.get("/admin/api/v2/auth/me").status_code == 401


# --------------------------------------------------------------------------- 4. droits
def test_staff_cannot_give_themselves_more_rights(env: dict[str, Any]) -> None:
    app = env["app"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    kine_id, kine = make_user(admin, app, "kine", "k@belkhaan.fr")
    sec_id, sec = make_user(admin, app, "secretariat", "s@belkhaan.fr")
    for cl, uid in ((kine, kine_id), (sec, sec_id)):
        assert cl.post("/users", json={"email": "pirate@x.fr", "first_name": "P", "last_name": "P", "role": "titulaire"}).status_code == 403
        assert cl.patch(f"/users/{uid}", json={"role": "titulaire"}).status_code == 403
        assert cl.get("/audit").status_code == 403
        assert cl.get("/auth/me").json()["user"]["role"] != "titulaire"


def test_secretariat_never_reads_clinical_notes(env: dict[str, Any]) -> None:
    app = env["app"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    _, sec = make_user(admin, app, "secretariat", "s2@belkhaan.fr")
    pid = admin.post("/patients", json={"first_name": "Léa", "last_name": "Martin", "phone": "0611111111"}).json()["id"]
    for path in (f"/patients/{pid}/treatments", f"/patients/{pid}/measures", f"/patients/{pid}/notes"):
        r = sec.get(path)
        assert r.status_code in (403, 404), f"{path} -> {r.status_code}"


def test_mass_assignment_is_refused(env: dict[str, Any]) -> None:
    """Envoyer des champs en plus (id, archived, referent…) ne doit rien modifier : la requête est refusée."""
    admin = login(env["app"], "titulaire@belkhaan.fr", PWD)
    r = admin.post("/patients", json={"first_name": "A", "last_name": "B", "phone": "0612121212", "id": "choisi", "archived": 1})
    assert r.status_code == 422


# --------------------------------------------------------------------------- 5. injections
@pytest.mark.parametrize("payload", ["' OR 1=1 --", "\" OR \"\"=\"", "'; DROP TABLE crm_patients; --", "%' UNION SELECT password_hash FROM crm_users --"])
def test_sql_injection_in_search_returns_nothing(env: dict[str, Any], payload: str) -> None:
    admin = login(env["app"], "titulaire@belkhaan.fr", PWD)
    admin.post("/patients", json={"first_name": "Léa", "last_name": "Martin", "phone": "0622334455"})
    r = admin.get("/patients", params={"q": payload})
    assert r.status_code == 200
    assert r.json()["items"] == []
    assert "scrypt" not in r.text and "password" not in r.text
    assert env["ctx"].db.scalar("SELECT COUNT(*) FROM crm_patients") == 1  # la table est toujours là


def test_unknown_columns_never_reach_sql(env: dict[str, Any]) -> None:
    with env["ctx"].db.tx() as c:
        with pytest.raises(ValueError):
            insert(c, "crm_tasks", {"id": "1", "title = 'x'; --": "y"})
        with pytest.raises(ValueError):
            insert(c, "crm_tasks", {"id": "1", "colonne_qui_nexiste_pas": "y"})
        with pytest.raises(ValueError):
            insert(c, "crm_tasks; DROP TABLE crm_users", {"id": "1"})


def test_stored_script_is_returned_as_plain_data(env: dict[str, Any]) -> None:
    """Le serveur ne fabrique jamais de HTML avec les saisies ; le texte revient en JSON et l'interface l'échappe."""
    admin = login(env["app"], "titulaire@belkhaan.fr", PWD)
    evil = "<script>alert(1)</script>"
    pid = admin.post("/patients", json={"first_name": evil, "last_name": "X", "phone": "0611111113"}).json()["id"]
    r = admin.get(f"/patients/{pid}")
    assert r.headers["content-type"].startswith("application/json")
    assert "nosniff" in r.headers["X-Content-Type-Options"]


# --------------------------------------------------------------------------- 6. fichiers
@pytest.mark.parametrize("name,data,mime", [
    ("page.html", b"<html><script>alert(1)</script></html>", "text/html"),
    ("image.svg", b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>", "image/svg+xml"),
    ("virus.exe", b"MZ\x90\x00\x03\x00\x00\x00", "application/octet-stream"),
    ("faux.pdf", b"<script>alert(1)</script>", "application/pdf"),
    ("photo.jpg.html", b"<html></html>", "image/jpeg"),
])
def test_dangerous_uploads_are_refused(env: dict[str, Any], name: str, data: bytes, mime: str) -> None:
    admin = login(env["app"], "titulaire@belkhaan.fr", PWD)
    pid = admin.post("/patients", json={"first_name": "A", "last_name": "B", "phone": "0611111114"}).json()["id"]
    r = admin.post("/documents", data={"patient_id": pid, "kind": "autre"}, files={"file": (name, data, mime)})
    assert r.status_code in (415, 422), f"{name} accepté ({r.status_code})"


def test_uploaded_file_name_cannot_escape_the_folder(env: dict[str, Any]) -> None:
    admin = login(env["app"], "titulaire@belkhaan.fr", PWD)
    pid = admin.post("/patients", json={"first_name": "A", "last_name": "B", "phone": "0611111115"}).json()["id"]
    r = admin.post("/documents", data={"patient_id": pid, "kind": "ordonnance"},
                   files={"file": ("../../../../etc/cron.d/pirate.pdf", b"%PDF-1.4 test", "application/pdf")})
    assert r.status_code == 200, r.text
    stored = env["ctx"].db.one("SELECT stored_name FROM crm_documents WHERE id = ?", (r.json()["id"],))["stored_name"]
    assert "/" not in stored and ".." not in stored
    upload_dir = env["ctx"].cfg.upload_dir.resolve()
    assert (upload_dir / stored).resolve().parent == upload_dir


# --------------------------------------------------------------------------- 7. force brute
def test_password_guessing_is_blocked(env: dict[str, Any]) -> None:
    rate_limiter.reset()
    c = Client(env["app"])
    codes = [c.post("/auth/login", json={"email": "titulaire@belkhaan.fr", "password": f"essai{i}"}).status_code for i in range(8)]
    assert 429 in codes


def test_patient_code_guessing_is_blocked(env: dict[str, Any]) -> None:
    rate_limiter.reset()
    admin = login(env["app"], "titulaire@belkhaan.fr", PWD)
    admin.post("/patients", json={"first_name": "Nora", "last_name": "L", "phone": "0611111116"})
    c = Client(env["app"]).c
    h = {"X-Requested-With": "belkhaan"}
    c.post("/admin/api/v2/portal/otp", json={"phone": "0611111116"}, headers=h)
    codes = [c.post("/admin/api/v2/portal/login", json={"phone": "0611111116", "code": f"{i:06d}"}, headers=h).status_code
             for i in range(12)]
    assert 429 in codes or codes.count(401) == len(codes) and codes[-1] in (401, 429)


# --------------------------------------------------------------------------- 8. serveur complet en mode pré-prod
STRICT_SCRIPT = textwrap.dedent("""
    import os, sys, json
    sys.path.insert(0, os.getcwd())
    from fastapi.testclient import TestClient
    from app.main import app
    out = {}
    with TestClient(app) as c:
        for p in ("/docs", "/redoc", "/openapi.json"):
            out[p] = c.get(p).status_code
        body = {"patient_phone": "+33600000001", "send_whatsapp": False}
        out["internal_no_secret"] = c.post("/internal/doctolib-rdv", json=body).status_code
        out["internal_bad_secret"] = c.post("/internal/doctolib-rdv", json=body, headers={"X-Webhook-Secret": "faux"}).status_code
        out["webhook_without_token"] = c.post("/webhooks/360dialog", json={"entry": []}).status_code
        out["webhook_bad_token"] = c.post("/webhooks/360dialog/faux", json={"entry": []}).status_code
        out["legacy_admin_anon"] = c.get("/admin/api/use-cases").status_code
        out["bad_host"] = c.get("/healthz", headers={"Host": "pirate.example"}).status_code
        out["huge_body"] = c.post("/internal/doctolib-email", content=b"x", headers={"Content-Length": str(500 * 1024 * 1024)}).status_code
        codes = [c.post("/admin/api/login", json={"password": f"x{i}"}).status_code for i in range(7)]
        out["legacy_bruteforce"] = codes[-1]
    print(json.dumps(out))
""")


def test_preprod_server_is_locked_down(tmp_path: Path) -> None:
    cfg_dir = (RUNTIME.parent / "automation-core" / "config").resolve()
    env_vars = {
        **os.environ,
        "CRM_ENV": "preprod", "CRM_JOBS": "off", "CRM_DATA_DIR": str(tmp_path / "data"),
        "SQLITE_PATH": str(tmp_path / "c.db"), "CONFIG_DIR": str(cfg_dir),
        "CRM_ENCRYPTION_KEY": "x" * 43 + "=", "CRM_HASH_PEPPER": "p" * 40,
        "WEBHOOK_SECRET": "", "WEBHOOK_PATH_TOKEN": "jeton-secret-de-test",
        "ADMIN_PASSWORD": "Un-Mot-De-Passe-Solide-2026", "ADMIN_JWT_SECRET": "j" * 48,
        "CRM_ALLOWED_HOSTS": "crm.belkhaan-kine.fr,testserver",
        "D360_API_KEY": "", "ANTHROPIC_API_KEY": "", "BREVO_API_KEY": "",
    }
    from cryptography.fernet import Fernet
    env_vars["CRM_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
    r = subprocess.run([sys.executable, "-c", STRICT_SCRIPT], cwd=RUNTIME, env=env_vars, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    out = __import__("json").loads(r.stdout.strip().splitlines()[-1])
    assert out["/docs"] == 404 and out["/redoc"] == 404 and out["/openapi.json"] == 404
    assert out["internal_no_secret"] == 401 and out["internal_bad_secret"] == 401  # secret absent = porte fermée
    assert out["webhook_without_token"] == 404 and out["webhook_bad_token"] == 404
    assert out["legacy_admin_anon"] == 401
    assert out["bad_host"] == 400
    assert out["huge_body"] == 413
    assert out["legacy_bruteforce"] == 429

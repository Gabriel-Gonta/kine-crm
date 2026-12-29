"""Tests du CRM : sécurité (connexion, 2FA, CSRF, droits, IDOR), agenda, porte, messagerie, facturation,
comptabilité, espace patient."""

from __future__ import annotations

import sqlite3
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.crm import build_context, create_crm, door, jobs, portal, routes_messaging
from app.crm.config import CrmSettings
from app.crm.security import _totp_at, rate_limiter
from app.settings import Settings
from app.store import Store

PWD = "Kine-Belkhaan-2026!"


@pytest.fixture
def env(tmp_path: Path, test_settings: Settings, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    rate_limiter.reset()
    test_settings.d360_api_key = ""  # aucun envoi réel
    cfg = CrmSettings.model_validate({"CRM_DATA_DIR": str(tmp_path / "data"), "CRM_COOKIE_SECURE": False,
                                      "CRM_BOOTSTRAP_EMAIL": "titulaire@belkhaan.fr", "CRM_BOOTSTRAP_PASSWORD": PWD,
                                      "CRM_BOOTSTRAP_FIRST_NAME": "Samir", "CRM_BOOTSTRAP_LAST_NAME": "Belkhaan",
                                      "CRM_GATE_DEVICE_KEY": "gate-secret-key-for-tests"})
    store = Store(test_settings.sqlite_path)
    store.init()
    ctx = build_context(test_settings, lambda: store, cfg)
    app = FastAPI()
    create_crm(app, test_settings, lambda: store, start_jobs=False, ctx=ctx)
    return {"app": app, "ctx": ctx, "store": store}


class Client:
    def __init__(self, app: FastAPI) -> None:
        self.c = TestClient(app, raise_server_exceptions=True)
        self.csrf = ""

    def req(self, method: str, path: str, **kw: Any) -> Any:
        headers = kw.pop("headers", {})
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        return self.c.request(method, "/admin/api/v2" + path, headers=headers, **kw)

    def get(self, p: str, **kw: Any) -> Any:
        return self.req("GET", p, **kw)

    def post(self, p: str, **kw: Any) -> Any:
        return self.req("POST", p, **kw)

    def patch(self, p: str, **kw: Any) -> Any:
        return self.req("PATCH", p, **kw)

    def put(self, p: str, **kw: Any) -> Any:
        return self.req("PUT", p, **kw)


def login(app: FastAPI, email: str, password: str) -> Client:
    cl = Client(app)
    r = cl.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    cl.csrf = r.json()["csrf"]
    if r.json()["mfa_setup_required"]:
        s = cl.get("/auth/totp/setup").json()
        r2 = cl.post("/auth/totp/enable", json={"code": _totp_at(s["secret"], int(time.time() // 30))})
        assert r2.status_code == 200, r2.text
        cl.secret = s["secret"]  # type: ignore[attr-defined]
    return cl


def make_user(admin: Client, app: FastAPI, role: str, email: str) -> tuple[str, Client]:
    r = admin.post("/users", json={"email": email, "first_name": role.title(), "last_name": "Test", "role": role})
    assert r.status_code == 200, r.text
    uid, tmp = r.json()["id"], r.json()["temporary_password"]
    cl = login(app, email, tmp)
    return uid, cl


def week_schedule(admin: Client, uid: str) -> None:
    slots = [{"weekday": d, "start_time": "07:00", "end_time": "21:00"} for d in range(7)]
    assert admin.put(f"/users/{uid}/schedules", json={"slots": slots}).status_code == 200


# --------------------------------------------------------------------------- sécurité
def test_login_mfa_csrf_and_lockout(env: dict[str, Any]) -> None:
    app = env["app"]
    anon = Client(app)
    assert anon.get("/auth/me").status_code == 401
    r = anon.post("/auth/login", json={"email": "titulaire@belkhaan.fr", "password": PWD})
    assert r.json()["mfa_setup_required"] is True
    anon.csrf = r.json()["csrf"]
    # Session en attente de 2FA : pas d'accès aux données
    assert anon.get("/patients").status_code == 401
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    assert admin.get("/auth/me").json()["user"]["role"] == "titulaire"
    assert "password_hash" not in admin.get("/auth/me").json()["user"]
    # Écriture sans jeton CSRF refusée
    saved = admin.csrf
    admin.csrf = ""
    assert admin.post("/tasks", json={"title": "x"}).status_code == 403
    admin.csrf = saved
    # Connexion suivante : code TOTP exigé
    again = Client(app)
    r = again.post("/auth/login", json={"email": "titulaire@belkhaan.fr", "password": PWD})
    assert r.json()["mfa_required"] is True
    again.csrf = r.json()["csrf"]
    assert again.post("/auth/mfa", json={"code": "000000"}).status_code == 401
    assert again.post("/auth/mfa", json={"code": _totp_at(admin.secret, int(time.time() // 30))}).status_code == 200  # type: ignore[attr-defined]
    # Verrouillage après 5 mauvais mots de passe
    bad = Client(app)
    for _ in range(5):
        assert bad.post("/auth/login", json={"email": "titulaire@belkhaan.fr", "password": "mauvais"}).status_code == 401
    assert bad.post("/auth/login", json={"email": "titulaire@belkhaan.fr", "password": PWD}).status_code == 429
    # Message identique pour un compte inexistant
    rate_limiter.reset()
    r = Client(app).post("/auth/login", json={"email": "inconnu@x.fr", "password": "abc"})
    assert r.status_code == 401 and r.json()["detail"] == "E-mail ou mot de passe incorrect."


def test_security_headers_and_error_hiding(env: dict[str, Any]) -> None:
    r = Client(env["app"]).get("/health")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Cache-Control"] == "no-store"
    assert "nosniff" in r.headers["X-Content-Type-Options"]
    r = Client(env["app"]).post("/auth/login", json={"email": "pas-un-mail", "password": "x"})
    assert r.status_code == 422 and "Traceback" not in r.text


def test_roles_and_patient_isolation(env: dict[str, Any]) -> None:
    app, ctx = env["app"], env["ctx"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    kine_a, a = make_user(admin, app, "kine", "a@belkhaan.fr")
    kine_b, b = make_user(admin, app, "kine", "b@belkhaan.fr")
    _, sec = make_user(admin, app, "secretariat", "sec@belkhaan.fr")
    assert a.post("/users", json={"email": "z@z.fr", "first_name": "Z", "last_name": "Z", "role": "kine"}).status_code == 403
    r = a.post("/patients", json={"first_name": "Léa", "last_name": "Martin", "phone": "06 11 22 33 44", "nir": "2 85 05 75 123 456 78",
                                  "contraindications": "Anticoagulants"})
    pid = r.json()["id"]
    # Le NIR est chiffré en base
    raw = sqlite3.connect(ctx.db.path).execute("SELECT nir_enc, phone FROM crm_patients WHERE id = ?", (pid,)).fetchone()
    assert "285057512345678" not in raw[0] and raw[1] == "+33611223344"
    # Le kiné B ne voit pas le patient du kiné A (même réponse que « inexistant »)
    assert b.get(f"/patients/{pid}").status_code == 404
    assert b.patch(f"/patients/{pid}", json={"first_name": "X"}).status_code == 404
    # Le secrétariat voit la fiche mais pas les contre-indications détaillées ni les notes de soin
    fiche = sec.get(f"/patients/{pid}").json()
    assert fiche["contraindications"] == "oui" and "measures" not in fiche
    assert sec.post("/treatments", json={"patient_id": pid, "note": "x"}).status_code == 403
    # Doublon détecté
    r = sec.post("/patients", json={"first_name": "léa", "last_name": "MARTIN", "phone": "0611223344"})
    assert r.status_code == 409
    # Export RGPD réservé au titulaire et tracé dans l'audit
    assert a.get(f"/patients/{pid}/export").status_code == 403
    assert admin.get(f"/patients/{pid}/export").json()["patient"]["nir"] == "285057512345678"
    actions = [x["action"] for x in admin.get("/audit").json()["items"]]
    assert "export_rgpd" in actions and "fiche_consultee" in actions


# --------------------------------------------------------------------------- agenda
def test_agenda_conflicts_series_and_no_show(env: dict[str, Any]) -> None:
    app, ctx = env["app"], env["ctx"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    me = admin.get("/auth/me").json()["user"]["id"]
    week_schedule(admin, me)
    pid = admin.post("/patients", json={"first_name": "Paul", "last_name": "Durand", "phone": "0622334455"}).json()["id"]
    start = (ctx.now() + timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
    body = {"patient_id": pid, "kine_id": me, "start_at": start.isoformat(), "duration_min": 30}
    first = admin.post("/appointments", json=body)
    assert first.status_code == 200, first.text
    assert admin.post("/appointments", json=body).status_code == 409
    series = admin.post("/appointments", json={**body, "start_at": (start + timedelta(hours=2)).isoformat(),
                                               "repeat": {"weekdays": [start.weekday()], "count": 4}}).json()
    assert len(series["ids"]) == 4
    assert admin.post(f"/appointments/{series['ids'][0]}/cancel-series").json()["cancelled"] == 4
    aid = first.json()["ids"][0]
    assert admin.post(f"/appointments/{aid}/status", json={"status": "done"}).status_code == 409  # booked → done interdit
    for st in ("arrived", "in_session", "done"):
        assert admin.post(f"/appointments/{aid}/status", json={"status": st}).status_code == 200
    # 3 absences → réservation en ligne bloquée
    for i in range(3):
        a2 = admin.post("/appointments", json={**body, "start_at": (start + timedelta(days=1, hours=i)).isoformat()}).json()["ids"][0]
        admin.post(f"/appointments/{a2}/status", json={"status": "no_show"})
    assert admin.get(f"/patients/{pid}").json()["booking_blocked"] == 1
    day = admin.get("/today", params={"day": start.date().isoformat()}).json()
    assert day["counts"]["done"] == 1


# --------------------------------------------------------------------------- porte
def test_door_codes_gate_and_lockout(env: dict[str, Any]) -> None:
    app, ctx = env["app"], env["ctx"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    me = admin.get("/auth/me").json()["user"]["id"]
    week_schedule(admin, me)
    pid = admin.post("/patients", json={"first_name": "Inès", "last_name": "Roy", "phone": "0633445566"}).json()["id"]
    start = ctx.now() + timedelta(minutes=20)
    aid = admin.post("/appointments", json={"patient_id": pid, "kine_id": me, "start_at": start.isoformat(), "duration_min": 30, "force": True}).json()["ids"][0]
    sent: list[str] = []
    orig = door.send_patient_message
    door.send_patient_message = lambda ctx, **kw: (sent.append(kw["body"]), {"sent": True, "channel": "whatsapp"})[1]  # type: ignore[assignment]
    try:
        assert door.issue_due_codes(ctx) == 1
        assert door.issue_due_codes(ctx) == 0  # pas de second code
    finally:
        door.send_patient_message = orig  # type: ignore[assignment]
    code = next(w for w in sent[0].split() if w.isdigit() and len(w) == 6)
    gate = TestClient(app)
    h = {"X-Gate-Key": "gate-secret-key-for-tests"}
    assert gate.post("/admin/api/v2/gate/verify", json={"code": code}).status_code == 401  # sans clé
    sync = gate.get("/admin/api/v2/gate/sync", headers=h).json()
    assert code not in str(sync) and len(sync["codes"]) == 1
    assert gate.post("/admin/api/v2/gate/verify", json={"code": code}, headers=h).json()["open"] is True
    assert admin.get(f"/appointments/{aid}").json()["status"] == "arrived"
    assert gate.post("/admin/api/v2/gate/verify", json={"code": code}, headers=h).json()["open"] is False  # usage unique
    notifs = admin.get("/notifications").json()["items"]
    assert any(n["kind"] == "arrivee" for n in notifs)
    for _ in range(5):
        gate.post("/admin/api/v2/gate/verify", json={"code": "123987"}, headers=h)
    assert gate.post("/admin/api/v2/gate/verify", json={"code": "123987"}, headers=h).json()["reason"] == "locked"
    # Ouverture à distance : commande récupérée par le boîtier
    assert admin.post("/door/open").status_code == 200
    cmds = gate.get("/admin/api/v2/gate/commands", headers=h).json()["items"]
    assert len(cmds) == 1
    gate.post(f"/admin/api/v2/gate/commands/{cmds[0]['id']}/done", headers=h)
    status = admin.get("/door/status").json()
    assert status["counts"]["entries"] >= 1


# --------------------------------------------------------------------------- messagerie
def test_messaging_pause_and_escalation(env: dict[str, Any]) -> None:
    app = env["app"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    phone = "+33644556677"
    assert routes_messaging.on_inbound(phone, "Bonjour, j'ai mal au genou depuis hier") is False
    routes_messaging.on_escalation(phone, "question médicale")
    convs = admin.get("/conversations").json()["items"]
    assert convs[0]["phone"] == phone and convs[0]["escalation_level"] == "normal"
    r = admin.post(f"/conversations/{phone}/send", json={"body": "Bonjour, on vous rappelle."})
    assert r.status_code == 200 and r.json()["sent"] is False  # aucun canal configuré en test : message gardé
    assert routes_messaging.on_inbound(phone, "Merci") is True  # l'IA se tait
    thread = admin.get(f"/conversations/{phone}").json()
    assert [m["direction"] for m in thread["messages"]] == ["in", "out", "in"]
    summary = admin.post(f"/conversations/{phone}/summary").json()
    assert summary["points"]
    esc = admin.get("/escalations").json()["items"][0]
    admin.patch(f"/escalations/{esc['id']}", json={"status": "resolue"})
    assert routes_messaging.on_inbound(phone, "Re") is False  # le bot reprend


# --------------------------------------------------------------------------- facturation et compta
def test_billing_flow(env: dict[str, Any]) -> None:
    app, ctx = env["app"], env["ctx"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    me = admin.get("/auth/me").json()["user"]["id"]
    admin.patch(f"/users/{me}", json={"rpps": "10001234567"})
    week_schedule(admin, me)
    assert admin.post("/tariffs", json={"code": "AMK", "label": "AMK", "amount_cents": 250, "valid_from": "2026-01-01"}).status_code == 200
    pid = admin.post("/patients", json={"first_name": "Marc", "last_name": "Petit", "phone": "0655667788", "nir": "185057512345678",
                                        "mutuelle": "Mutuelle test", "tiers_payant": True}).json()["id"]
    start = ctx.now() - timedelta(days=1)
    aids = []
    for i in range(2):
        aid = admin.post("/appointments", json={"patient_id": pid, "kine_id": me, "start_at": (start + timedelta(hours=i)).isoformat(),
                                                "duration_min": 30, "force": True, "notify_patient": False}).json()["ids"][0]
        for st in ("arrived", "in_session", "done"):
            admin.post(f"/appointments/{aid}/status", json={"status": st})
        aids.append(aid)
    assert len(admin.get("/billing/to-bill").json()["items"]) == 2
    inv = admin.post("/invoices/from-appointments", json={"appointment_ids": aids, "code": "AMK", "coef": 7.5})
    assert inv.status_code == 200, inv.text
    inv = inv.json()
    assert inv["total_cents"] == 2 * 1875 and inv["number"].startswith("FS-") and inv["fse_status"] == "simulee"
    assert inv["amo_cents"] + inv["amc_cents"] + inv["patient_cents"] == inv["total_cents"]
    # Pas de double facturation
    assert admin.post("/invoices/from-appointments", json={"appointment_ids": aids[:1]}).status_code == 409
    # Paiement trop élevé refusé, avoir, statut
    assert admin.post(f"/invoices/{inv['id']}/payments", json={"amount_cents": 99999, "method": "carte", "paid_on": "2026-12-20"}).status_code == 422
    admin.post(f"/invoices/{inv['id']}/payments", json={"amount_cents": inv["amo_cents"], "method": "amo", "payer": "amo", "paid_on": "2026-12-20"})
    av = admin.post(f"/invoices/{inv['id']}/credit", json={"reason": "Erreur de cotation"}).json()
    assert av["number"].startswith("AV-")
    assert admin.get(f"/invoices/{inv['id']}").json()["status"] in ("payee", "annulee")
    html = admin.get(f"/invoices/{inv['id']}/print").text
    assert "261-4-1" in html and "SIMULATION" in html
    # Facture HN : numérotation continue par type
    f1 = admin.post("/invoices", json={"kind": "facture", "patient_id": pid, "lines": [{"code": "HN", "unit_cents": 4000}]}).json()
    f2 = admin.post("/invoices", json={"kind": "facture", "patient_id": pid, "lines": [{"code": "HN", "unit_cents": 4000}]}).json()
    assert int(f2["number"][-5:]) == int(f1["number"][-5:]) + 1


def test_accounting_import_and_fec(env: dict[str, Any]) -> None:
    app = env["app"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    acc = admin.post("/accounting/accounts", json={"label": "Compte pro", "iban_last4": "1234"}).json()["id"]
    csv_data = ("Date;Libellé;Montant\n02/12/2026;VIR CPAM 75 REMB;1 250,40\n03/12/2026;PRLV URSSAF;-830,00\n"
                "04/12/2026;CB AMAZON MARKETPLACE;-45,90\n04/12/2026;CB AMAZON MARKETPLACE;-45,90\n")
    r = admin.post(f"/accounting/accounts/{acc}/import", files={"file": ("releve.csv", csv_data.encode("cp1252"), "text/csv")})
    assert r.json()["imported"] == 4  # deux opérations identiques gardées
    r = admin.post(f"/accounting/accounts/{acc}/import", files={"file": ("releve.csv", csv_data.encode("cp1252"), "text/csv")})
    assert r.json()["imported"] == 0  # pas de doublon au réimport
    txs = admin.get("/accounting/transactions").json()["items"]
    cats = {t["label"]: t["category"] for t in txs}
    assert cats["PRLV URSSAF"] == "charges_sociales" and cats["VIR CPAM 75 REMB"] == "honoraires"
    admin.post("/accounting/transactions/validate-all", params={"account_id": acc})
    s = admin.get("/accounting/summary", params={"year": 2026}).json()
    assert s["recettes_cents"] == 125040 and s["by_category"]["charges_sociales"] == -83000
    fec = admin.get("/accounting/fec", params={"year": 2026}).text.strip().split("\r\n")
    assert fec[0].startswith("JournalCode|") and len(fec) == 1 + 2 * 4
    assert admin.post("/accounting/assets", json={"label": "Table électrique", "acquired_on": "2026-07-01", "amount_cents": 300000, "years": 5}).status_code == 200
    assets = admin.get("/accounting/assets", params={"year": 2026}).json()["items"]
    assert sum(x["cents"] for x in assets[0]["schedule"]) == 300000


# --------------------------------------------------------------------------- espace patient
def test_patient_portal(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    app, ctx = env["app"], env["ctx"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    me = admin.get("/auth/me").json()["user"]["id"]
    week_schedule(admin, me)
    pid = admin.post("/patients", json={"first_name": "Nora", "last_name": "Lambert", "phone": "0677889900"}).json()["id"]
    monkeypatch.setattr(portal.secrets, "randbelow", lambda n: 424242)
    pc = TestClient(app)
    base = "/admin/api/v2/portal"
    assert pc.post(base + "/otp", json={"phone": "0600000000"}).json() == {"sent": True}  # numéro inconnu : même réponse
    pc.post(base + "/otp", json={"phone": "06 77 88 99 00"})
    assert pc.post(base + "/login", json={"phone": "0677889900", "code": "111111"}).status_code == 401
    assert pc.post(base + "/login", json={"phone": "0677889900", "code": "424242"}).status_code == 200
    mep = pc.get(base + "/me").json()
    assert mep["patient"]["first_name"] == "Nora" and "nir" not in str(mep)
    motif = pc.get(base + "/motifs").json()["items"][0]
    slots = pc.get(base + "/slots", params={"motif_id": motif["id"]}).json()["items"]
    assert slots
    xr = {"X-Requested-With": "belkhaan"}
    assert pc.post(base + "/book", json={"start_at": slots[0]["start_at"], "kine_id": slots[0]["kine_id"], "motif_id": motif["id"]}).status_code == 403
    booked = pc.post(base + "/book", json={"start_at": slots[0]["start_at"], "kine_id": slots[0]["kine_id"], "motif_id": motif["id"]}, headers=xr)
    assert booked.status_code == 200, booked.text
    # Le même créneau ne peut pas être pris deux fois
    assert pc.post(base + "/book", json={"start_at": slots[0]["start_at"], "kine_id": slots[0]["kine_id"], "motif_id": motif["id"]}, headers=xr).status_code == 409
    up = pc.get(base + "/appointments").json()["upcoming"]
    assert len(up) == 1
    # Un patient ne voit jamais le rendez-vous d'un autre
    other = admin.post("/patients", json={"first_name": "Zoé", "last_name": "Autre", "phone": "0611111111"}).json()["id"]
    oid = admin.post("/appointments", json={"patient_id": other, "kine_id": me, "start_at": (ctx.now() + timedelta(days=3)).isoformat(),
                                            "duration_min": 30, "force": True}).json()["ids"][0]
    assert pc.post(base + f"/appointments/{oid}/cancel", headers=xr).status_code == 404
    assert pc.post(base + f"/appointments/{up[0]['id']}/cancel", headers=xr).status_code == 200
    # Documents déposés par le patient : mutuelle, ordonnance… visibles des deux côtés, jamais d'exécutable
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    assert pc.post(base + "/documents", data={"kind": "mutuelle"}, files={"file": ("carte.png", png, "image/png")}).status_code == 403
    r = pc.post(base + "/documents", data={"kind": "mutuelle"}, files={"file": ("carte.png", png, "image/png")}, headers=xr)
    assert r.status_code == 200, r.text
    mid = r.json()["id"]
    assert pc.post(base + "/documents", data={"kind": "mutuelle"}, files={"file": ("x.html", b"<script>alert(1)</script>", "text/html")}, headers=xr).status_code == 415
    assert pc.post(base + "/documents", data={"kind": "video"}, files={"file": ("a.png", png, "image/png")}, headers=xr).status_code == 422
    # Une ordonnance ajoutée par le cabinet apparaît aussi chez le patient, même sans partage explicite
    admin.post("/documents", data={"patient_id": pid, "kind": "ordonnance"}, files={"file": ("ordo.pdf", b"%PDF-1.4 test", "application/pdf")})
    docs = pc.get(base + "/documents").json()["items"]
    assert {d["kind"] for d in docs} == {"mutuelle", "ordonnance"}
    assert next(d for d in docs if d["id"] == mid)["deletable"] is True
    assert pc.get(base + f"/documents/{mid}/file").status_code == 200
    staff_docs = admin.get("/documents").json()["items"]
    assert any(d["id"] == mid and d["source"] == "patient" for d in staff_docs)
    notes = ctx.db.all("SELECT text FROM crm_notifications WHERE kind = 'document'")
    assert any("Nora Lambert a déposé sa carte de mutuelle" in n["text"] for n in notes)
    # Un autre patient ne voit pas ces documents
    assert pc.delete(base + f"/documents/{mid}", headers=xr).status_code == 200
    assert pc.get(base + f"/documents/{mid}/file").status_code == 404


def test_doctolib_sync(env: dict[str, Any]) -> None:
    from tests.conftest import insert_dossier
    app, ctx, store = env["app"], env["ctx"], env["store"]
    login(app, "titulaire@belkhaan.fr", PWD)
    day = (ctx.today() + timedelta(days=1)).isoformat()
    insert_dossier(store, patient_phone="+33688990011", patient_first_name="Hugo", patient_last_name="Bernard",
                   appointment_id="DOC-77", appointment_date=day, appointment_time="14:30", praticien_name="M. Belkhaan")
    assert jobs.sync_doctolib(ctx) == 1
    assert jobs.sync_doctolib(ctx) == 0
    row = ctx.db.one("SELECT * FROM crm_appointments WHERE external_ref = 'DOC-77'")
    assert row and row["start_at"].startswith(f"{day}T14:30")


def test_display_and_signatures(env: dict[str, Any]) -> None:
    app = env["app"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    tok = admin.post("/display-token").json()["token"]
    assert TestClient(app).get("/admin/api/v2/display/mauvais").status_code == 404
    assert TestClient(app).get(f"/admin/api/v2/display/{tok}").status_code == 200
    pid = admin.post("/patients", json={"first_name": "Eva", "last_name": "Morel"}).json()["id"]
    good = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0L10 10"/></svg>'
    bad = '<svg onload="alert(1)"><path d="M0 0"/></svg>'
    sig = {"patient_id": pid, "subject": "Consentement RGPD", "body": "J'accepte…", "signer_name": "Eva Morel"}
    assert admin.post("/signatures", json={**sig, "signature_svg": bad}).status_code == 422
    assert admin.post("/signatures", json={**sig, "signature_svg": good}).status_code == 200
    assert admin.get(f"/patients/{pid}").json()["data_consent_at"]


def test_upload_rejects_disguised_files(env: dict[str, Any]) -> None:
    app = env["app"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    r = admin.post("/documents", files={"file": ("ordonnance.pdf", b"<html><script>alert(1)</script>", "application/pdf")}, data={"kind": "ordonnance"})
    assert r.status_code == 415
    r = admin.post("/documents", files={"file": ("ordonnance.pdf", b"%PDF-1.4 test", "application/pdf")}, data={"kind": "ordonnance"})
    assert r.status_code == 200
    f = admin.get(f"/documents/{r.json()['id']}/file")
    assert f.status_code == 200 and f.headers["content-type"] == "application/pdf"


def test_cancellation_never_automatic(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Règle du cabinet : aucun message de confirmation d'annulation sans clic humain."""
    from app.crm import routes_agenda
    app, ctx = env["app"], env["ctx"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    me = admin.get("/auth/me").json()["user"]["id"]
    week_schedule(admin, me)
    pid = admin.post("/patients", json={"first_name": "Lina", "last_name": "Faure", "phone": "0699887766"}).json()["id"]
    start = (ctx.now() + timedelta(days=3)).replace(hour=11, minute=0, second=0, microsecond=0)
    sent: list[str] = []
    fake = lambda ctx, **kw: (sent.append(kw["body"]), {"sent": True, "channel": "whatsapp"})[1]
    monkeypatch.setattr(routes_agenda, "send_patient_message", fake)
    aid = admin.post("/appointments", json={"patient_id": pid, "kine_id": me, "start_at": start.isoformat(), "duration_min": 30}).json()["ids"][0]
    appt = admin.get(f"/appointments/{aid}").json()
    assert appt["confirmation_sent_at"] and appt["confirmation_channel"] == "whatsapp"
    sent.clear()
    # Demande d'annulation par WhatsApp : notification, aucun message au patient
    routes_messaging.on_cancel_request("+33699887766", start.date().isoformat(), start.strftime("%H:%M"), "Je dois annuler", True)
    notifs = admin.get("/notifications").json()["items"]
    assert any("veut annuler" in n["text"] and n["link"] == f"/agenda?rdv={aid}" for n in notifs)
    assert admin.get(f"/appointments/{aid}").json()["cancel_requested_at"]
    # Annulation par le cabinet, par le patient ou par Doctolib : toujours zéro message
    admin.post(f"/appointments/{aid}/status", json={"status": "cancelled"})
    routes_messaging.on_cancellation("+33699887766", start.date().isoformat(), start.strftime("%H:%M"))
    assert sent == []
    # Envoi manuel : une seule fois, et tracé sur la fiche
    r = admin.post(f"/appointments/{aid}/send-cancel-confirmation").json()
    assert r["sent"] and r["appointment"]["cancel_confirmation_sent_at"] and len(sent) == 1
    assert admin.post(f"/appointments/{aid}/send-cancel-confirmation").status_code == 409


def test_rooms_and_motifs_crud(env: dict[str, Any]) -> None:
    admin = login(env["app"], "titulaire@belkhaan.fr", PWD)
    rid = admin.post("/rooms", json={"name": "Box 1", "kind": "box"}).json()["id"]
    assert admin.put(f"/rooms/{rid}", json={"name": "Box A", "kind": "box", "equipment": "", "active": True}).status_code == 200
    assert any(r["name"] == "Box A" for r in admin.get("/rooms").json()["items"])
    assert admin.post("/motifs", json={"name": "Balnéo", "duration_min": 40}).status_code == 200


def test_doctolib_sync_links_existing_appointment(env: dict[str, Any]) -> None:
    """Un rdv déjà saisi au cabinet n'est pas dupliqué par la synchro Doctolib."""
    from tests.conftest import insert_dossier
    app, ctx, store = env["app"], env["ctx"], env["store"]
    admin = login(app, "titulaire@belkhaan.fr", PWD)
    me = admin.get("/auth/me").json()["user"]["id"]
    pid = admin.post("/patients", json={"first_name": "Hugo", "last_name": "Bernard", "phone": "0688990012"}).json()["id"]
    day = (ctx.today() + timedelta(days=1)).isoformat()
    admin.post("/appointments", json={"patient_id": pid, "kine_id": me, "start_at": f"{day}T10:00", "duration_min": 30, "force": True, "notify_patient": False})
    insert_dossier(store, patient_id="pid-x", patient_phone="+33688990012", appointment_id="DOC-88", appointment_date=day, appointment_time="10:00")
    jobs.sync_doctolib(ctx)
    assert ctx.db.scalar("SELECT COUNT(*) FROM crm_appointments WHERE patient_id = ?", (pid,)) == 1
    assert ctx.db.scalar("SELECT external_ref FROM crm_appointments WHERE patient_id = ?", (pid,)) == "DOC-88"

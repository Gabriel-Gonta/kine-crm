"""Facturation : tarifs, feuilles de soins (moteur SESAM-Vitale agréé), factures, avoirs, paiements, forfaits,
contrats de remplacement et rétrocessions.

Une facture émise n'est jamais modifiée ni supprimée : on la corrige par un avoir (obligation légale).
La télétransmission passe par un moteur agréé (Intellio Éditeurs, AreaFSE…). Tant qu'aucun contrat n'est signé,
le moteur « sandbox » simule les réponses et les factures portent la mention SIMULATION.
"""

from __future__ import annotations

import html
from datetime import date
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import Field

from .context import CrmContext, euros
from .db import insert, new_id, now_iso, update
from .notify import send_patient_message
from .routes_auth import Strict, cabinet_settings
from .security import Principal, assert_patient_access, require_roles

DEFAULT_TARIFFS = [
    ("AMK", "Acte de kinésithérapie (lettre clé AMK)"),
    ("AMC", "Acte en établissement (lettre clé AMC)"),
    ("AMS", "Rééducation des affections orthopédiques et rhumatismales (AMS)"),
    ("IFD", "Indemnité forfaitaire de déplacement"),
    ("IK", "Indemnité kilométrique (par km)"),
    ("HN", "Séance hors nomenclature (non remboursée)"),
]
PAYMENT_METHODS = ("carte", "especes", "cheque", "virement", "amo", "amc", "forfait")


# ---------------------------------------------------------------------- moteurs FSE
class FseEngine:
    name = "abstract"

    def submit(self, invoice: dict[str, Any], patient: dict[str, Any], kine: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class SandboxEngine(FseEngine):
    """Simulation : accepte la FSE, répartit 60 % AMO / 40 % AMC (si tiers payant et mutuelle)."""
    name = "sandbox"

    def submit(self, invoice: dict[str, Any], patient: dict[str, Any], kine: dict[str, Any]) -> dict[str, Any]:
        if not patient.get("has_nir"):
            return {"status": "rejetee", "reason": "Numéro de sécurité sociale manquant.", "ref": ""}
        total = invoice["total_cents"]
        amo = round(total * 0.6)
        amc = total - amo if patient.get("mutuelle") and patient.get("tiers_payant") else 0
        return {"status": "simulee", "ref": f"SIM-{invoice['number']}", "amo_cents": amo, "amc_cents": amc, "patient_cents": total - amo - amc}


class HttpEngine(FseEngine):
    """Adaptateur générique vers l'API REST du moteur agréé choisi (Intellio, AreaFSE…).
    Le format exact est fixé par le contrat de l'éditeur ; seule cette classe sera à ajuster."""
    name = "http"

    def __init__(self, url: str, key: str) -> None:
        self.url, self.key = url.rstrip("/"), key

    def submit(self, invoice: dict[str, Any], patient: dict[str, Any], kine: dict[str, Any]) -> dict[str, Any]:
        if not self.url or not self.key:
            return {"status": "erreur", "reason": "Moteur de facturation non configuré.", "ref": ""}
        payload = {"invoice": {k: invoice[k] for k in ("number", "issued_on", "lines", "total_cents", "vitale_mode")},
                   "patient": {"nir": patient.get("nir_clear", ""), "birth_date": patient["birth_date"], "last_name": patient["last_name"],
                               "first_name": patient["first_name"], "tiers_payant": patient["tiers_payant"]},
                   "practitioner": {"rpps": kine["rpps"]}}
        try:
            with httpx.Client(timeout=30) as c:
                r = c.post(f"{self.url}/fse", json=payload, headers={"Authorization": f"Bearer {self.key}"})
                r.raise_for_status()
                data = r.json()
            return {"status": data.get("status", "transmise"), "ref": data.get("reference", ""), "reason": data.get("message", ""),
                    "amo_cents": data.get("amo_cents"), "amc_cents": data.get("amc_cents"), "patient_cents": data.get("patient_cents")}
        except Exception as exc:  # noqa: BLE001
            return {"status": "erreur", "reason": f"Moteur injoignable : {type(exc).__name__}", "ref": ""}


def engine(ctx: CrmContext) -> FseEngine:
    if ctx.cfg.billing_engine == "http":
        return HttpEngine(ctx.cfg.billing_engine_url, ctx.cfg.billing_engine_key)
    return SandboxEngine()


# ---------------------------------------------------------------------- modèles
class TariffBody(Strict):
    code: str = Field(min_length=1, max_length=12, pattern=r"^[A-Z0-9]+$")
    label: str = Field(min_length=1, max_length=160)
    amount_cents: int = Field(ge=0, le=1_000_000)
    nomenclature: bool = True
    valid_from: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    source: str = Field(default="manuel", max_length=120)


class Line(Strict):
    code: str = Field(min_length=1, max_length=12)
    label: str = Field(default="", max_length=160)
    coef: float = Field(default=1, ge=0, le=100)
    qty: int = Field(default=1, ge=1, le=100)
    unit_cents: int | None = Field(default=None, ge=0, le=1_000_000)
    date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    appointment_id: str | None = None


class InvoiceBody(Strict):
    kind: Literal["fse", "facture"]
    patient_id: str
    kine_id: str | None = None
    lines: list[Line] = Field(min_length=1, max_length=60)
    vitale_mode: Literal["carte", "degrade", "sans_carte", ""] = ""


class FromAppointmentsBody(Strict):
    appointment_ids: list[str] = Field(min_length=1, max_length=60)
    kind: Literal["fse", "facture"] = "fse"
    code: str = Field(default="AMK", max_length=12)
    coef: float = Field(default=7.5, ge=0, le=100)
    vitale_mode: Literal["carte", "degrade", "sans_carte", ""] = "carte"


class CreditBody(Strict):
    reason: str = Field(min_length=3, max_length=300)
    amount_cents: int | None = Field(default=None, ge=1)


class PaymentBody(Strict):
    amount_cents: int = Field(ge=1, le=10_000_000)
    method: Literal[PAYMENT_METHODS]  # type: ignore[valid-type]
    payer: Literal["amo", "amc", "patient"] = "patient"
    paid_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


class PackageBody(Strict):
    patient_id: str
    label: str = Field(min_length=1, max_length=120)
    total_sessions: int = Field(ge=1, le=100)
    price_cents: int = Field(ge=0, le=10_000_000)
    kine_id: str | None = None


class ContractBody(Strict):
    kind: Literal["remplacement", "collaboration", "assistanat"]
    titulaire_id: str
    other_id: str
    start_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    retro_percent: float = Field(ge=0, le=100)
    document_id: str | None = None


class RetroBody(Strict):
    period_start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    period_end: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


def seed_tariffs(ctx: CrmContext) -> None:
    if ctx.db.scalar("SELECT COUNT(*) FROM crm_tariffs"):
        return
    with ctx.db.tx() as c:
        for code, label in DEFAULT_TARIFFS:
            insert(c, "crm_tariffs", {"id": new_id(), "code": code, "label": label, "amount_cents": 0, "nomenclature": 0 if code == "HN" else 1,
                                      "valid_from": "2026-01-01", "source": "à renseigner (convention en vigueur)"})


def current_tariff(ctx: CrmContext, code: str, on: str) -> dict[str, Any] | None:
    return ctx.db.one("SELECT * FROM crm_tariffs WHERE code = ? AND valid_from <= ? ORDER BY valid_from DESC, rowid DESC LIMIT 1", (code, on))


def next_number(c: Any, kind: str, kine: dict[str, Any], year: int) -> str:
    prefix = {"avoir": "AV", "fse": "FS", "facture": "FA"}[kind]
    initials = (kine["first_name"][:1] + kine["last_name"][:1]).upper()
    base = f"{prefix}-{year}-{initials}-"
    last = c.execute("SELECT number FROM crm_invoices WHERE number LIKE ? ORDER BY number DESC LIMIT 1", (base + "%",)).fetchone()
    n = int(last[0].rsplit("-", 1)[1]) + 1 if last else 1
    return f"{base}{n:05d}"


def refresh_status(ctx: CrmContext, invoice_id: str) -> None:
    inv = ctx.db.one("SELECT * FROM crm_invoices WHERE id = ?", (invoice_id,))
    if not inv or inv["kind"] == "avoir" or inv["status"] == "annulee":
        return
    paid = ctx.db.scalar("SELECT COALESCE(SUM(amount_cents),0) FROM crm_payments WHERE invoice_id = ?", (invoice_id,))
    credited = ctx.db.scalar("SELECT COALESCE(SUM(total_cents),0) FROM crm_invoices WHERE related_invoice_id = ? AND kind = 'avoir'", (invoice_id,))
    due = inv["total_cents"] - credited
    status = "payee" if paid >= due else ("partielle" if paid > 0 else "emise")
    if due <= 0:
        status = "annulee"
    ctx.db.execute("UPDATE crm_invoices SET status = ? WHERE id = ?", (status, invoice_id))


def build_router(ctx: CrmContext) -> APIRouter:
    r = APIRouter()
    db = ctx.db

    def billing_role(p: Principal) -> None:
        require_roles(p, "titulaire", "kine", "remplacant", "secretariat")

    def kine_scope(p: Principal) -> tuple[str, list[Any]]:
        """Chaque kiné libéral ne voit que sa facturation ; titulaire et secrétariat voient tout."""
        if p.role in ("titulaire", "secretariat"):
            return "1=1", []
        return "i.kine_id = ?", [p.id]

    def patient_for_billing(pid: str, p: Principal) -> dict[str, Any]:
        pt = assert_patient_access(db, p, pid)
        nir = ctx.crypto.decrypt(pt["nir_enc"])
        return {**pt, "has_nir": bool(nir), "nir_clear": nir}

    def create_invoice(p: Principal, request: Request, kind: str, patient_id: str, kine_id: str, lines: list[dict[str, Any]],
                       vitale_mode: str = "") -> dict[str, Any]:
        pt = patient_for_billing(patient_id, p)
        kine = db.one("SELECT * FROM crm_users WHERE id = ?", (kine_id,))
        if not kine:
            raise HTTPException(status_code=404, detail="Kiné introuvable.")
        if p.role in ("kine", "remplacant") and kine_id != p.id:
            raise HTTPException(status_code=403, detail="Vous ne pouvez facturer qu'en votre nom.")
        today = ctx.today().isoformat()
        built = []
        for ln in lines:
            tariff = current_tariff(ctx, ln["code"], ln.get("date") or today)
            unit = ln.get("unit_cents")
            if unit is None:
                if not tariff:
                    raise HTTPException(status_code=422, detail=f"Tarif inconnu : {ln['code']}.")
                unit = tariff["amount_cents"]
            if kind == "fse" and tariff and not tariff["nomenclature"]:
                raise HTTPException(status_code=422, detail=f"{ln['code']} est hors nomenclature : faites une facture, pas une FSE.")
            if unit <= 0:
                raise HTTPException(status_code=422, detail=f"Le tarif {ln['code']} n'est pas renseigné (Réglages → Tarifs).")
            amount = round(unit * ln.get("coef", 1)) * ln.get("qty", 1)
            built.append({**ln, "label": ln.get("label") or (tariff["label"] if tariff else ln["code"]), "unit_cents": unit, "amount_cents": amount})
        total = sum(x["amount_cents"] for x in built)
        appt_ids = [x["appointment_id"] for x in built if x.get("appointment_id")]
        if appt_ids:
            marks = ",".join("?" for _ in appt_ids)
            dup = db.scalar(f"SELECT number FROM crm_invoices i, json_each(i.appointment_ids) j WHERE j.value IN ({marks}) "
                            f"AND i.kind != 'avoir' AND i.status != 'annulee' LIMIT 1", appt_ids)
            if dup:
                raise HTTPException(status_code=409, detail=f"Séance déjà facturée ({dup}).")
        iid = new_id()
        with db.tx() as c:
            number = next_number(c, kind, kine, ctx.today().year)
            insert(c, "crm_invoices", {"id": iid, "number": number, "kind": kind, "patient_id": patient_id, "kine_id": kine_id, "issued_on": today,
                                       "lines": built, "total_cents": total, "amo_cents": 0, "amc_cents": 0, "patient_cents": total,
                                       "status": "emise", "fse_status": "a_transmettre" if kind == "fse" else "", "vitale_mode": vitale_mode,
                                       "appointment_ids": appt_ids, "created_by": p.id, "created_at": now_iso()})
        if kind == "fse":
            transmit(iid, pt, kine)
        ctx.audit(request, p, "facture_emise", "invoice", iid, number)
        return get_invoice(iid, p)

    def transmit(iid: str, pt: dict[str, Any], kine: dict[str, Any]) -> None:
        inv = db.one("SELECT * FROM crm_invoices WHERE id = ?", (iid,), ("lines",))
        res = engine(ctx).submit(inv, pt, kine)  # type: ignore[arg-type]
        data: dict[str, Any] = {"fse_status": res["status"], "fse_ref": res.get("ref", ""), "reject_reason": res.get("reason", "") if res["status"] in ("rejetee", "erreur") else ""}
        for k in ("amo_cents", "amc_cents", "patient_cents"):
            if res.get(k) is not None:
                data[k] = res[k]
        with db.tx() as c:
            update(c, "crm_invoices", iid, data)

    @r.get("/tariffs")
    def tariffs(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return {"items": db.all("SELECT * FROM crm_tariffs ORDER BY code, valid_from DESC"), "engine": engine(ctx).name}

    @r.post("/tariffs")
    def add_tariff(body: TariffBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        require_roles(p, "titulaire")
        tid = new_id()
        with db.tx() as c:
            insert(c, "crm_tariffs", {"id": tid, **body.model_dump(), "nomenclature": 1 if body.nomenclature else 0})
        ctx.audit(request, p, "tarif_ajoute", "tariff", tid, f"{body.code}={body.amount_cents}")
        return {"id": tid}

    @r.get("/billing/to-bill")
    def to_bill(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        """Séances faites, pas encore facturées."""
        billing_role(p)
        sql = ("SELECT a.id, a.start_at, a.kine_id, a.patient_id, a.episode_id, p.first_name, p.last_name, p.tiers_payant, m.name AS motif_name, "
               "e.at_home, e.kind AS episode_kind FROM crm_appointments a JOIN crm_patients p ON p.id = a.patient_id "
               "LEFT JOIN crm_motifs m ON m.id = a.motif_id LEFT JOIN crm_episodes e ON e.id = a.episode_id "
               "WHERE a.status = 'done' AND NOT EXISTS (SELECT 1 FROM crm_invoices i, json_each(i.appointment_ids) j "
               "WHERE j.value = a.id AND i.kind != 'avoir' AND i.status != 'annulee')")
        params: list[Any] = []
        if p.role in ("kine", "remplacant"):
            sql += " AND a.kine_id = ?"
            params.append(p.id)
        return {"items": db.all(sql + " ORDER BY a.start_at DESC LIMIT 500", params)}

    @r.post("/invoices")
    def post_invoice(body: InvoiceBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        billing_role(p)
        return create_invoice(p, request, body.kind, body.patient_id, body.kine_id or p.id, [x.model_dump() for x in body.lines], body.vitale_mode)

    @r.post("/invoices/from-appointments")
    def from_appointments(body: FromAppointmentsBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        billing_role(p)
        marks = ",".join("?" for _ in body.appointment_ids)
        appts = db.all(f"SELECT a.*, e.at_home FROM crm_appointments a LEFT JOIN crm_episodes e ON e.id = a.episode_id "
                       f"WHERE a.id IN ({marks}) AND a.status = 'done'", body.appointment_ids)
        if len(appts) != len(set(body.appointment_ids)):
            raise HTTPException(status_code=422, detail="Certaines séances sont introuvables ou pas encore faites.")
        if len({a["patient_id"] for a in appts}) != 1 or len({a["kine_id"] for a in appts}) != 1:
            raise HTTPException(status_code=422, detail="Une facture = un patient et un kiné.")
        lines = []
        for a in sorted(appts, key=lambda x: x["start_at"]):
            day = a["start_at"][:10]
            lines.append({"code": body.code, "coef": body.coef, "qty": 1, "date": day, "appointment_id": a["id"]})
            if a["at_home"] or a["home_address"]:
                lines.append({"code": "IFD", "coef": 1, "qty": 1, "date": day})
        pkg = db.one("SELECT * FROM crm_packages WHERE patient_id = ? AND used_sessions < total_sessions ORDER BY created_at LIMIT 1", (appts[0]["patient_id"],))
        if pkg and body.kind == "facture":
            # Séances couvertes par un forfait déjà payé : on décompte au lieu de refacturer.
            n = min(len(appts), pkg["total_sessions"] - pkg["used_sessions"])
            db.execute("UPDATE crm_packages SET used_sessions = used_sessions + ? WHERE id = ?", (n, pkg["id"]))
            ctx.audit(request, p, "forfait_decompte", "package", pkg["id"], f"n={n}")
            if n == len(appts):
                return {"package_used": n, "invoice": None}
        return create_invoice(p, request, body.kind, appts[0]["patient_id"], appts[0]["kine_id"], lines, body.vitale_mode)

    @r.get("/invoices")
    def list_invoices(status: str = Query(default=""), kind: str = Query(default=""), fse_status: str = Query(default=""),
                      month: str = Query(default="", pattern=r"^(\d{4}-\d{2})?$"), kine_id: str = Query(default=""),
                      p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        billing_role(p)
        clause, params = kine_scope(p)
        sql = (f"SELECT i.id, i.number, i.kind, i.issued_on, i.total_cents, i.amo_cents, i.amc_cents, i.patient_cents, i.status, i.fse_status, "
               f"i.reject_reason, i.kine_id, i.patient_id, p.first_name, p.last_name, u.first_name AS kine_first_name, "
               f"(SELECT COALESCE(SUM(amount_cents),0) FROM crm_payments y WHERE y.invoice_id = i.id) AS paid_cents "
               f"FROM crm_invoices i LEFT JOIN crm_patients p ON p.id = i.patient_id JOIN crm_users u ON u.id = i.kine_id WHERE {clause}")
        for col, val in (("i.status", status), ("i.kind", kind), ("i.fse_status", fse_status), ("i.kine_id", kine_id)):
            if val:
                sql += f" AND {col} = ?"
                params.append(val)
        if month:
            sql += " AND substr(i.issued_on,1,7) = ?"
            params.append(month)
        return {"items": db.all(sql + " ORDER BY i.issued_on DESC, i.number DESC LIMIT 1000", params)}

    @r.get("/invoices/{iid}")
    def get_invoice(iid: str, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        billing_role(p)
        clause, params = kine_scope(p)
        inv = db.one(f"SELECT i.*, p.first_name, p.last_name FROM crm_invoices i LEFT JOIN crm_patients p ON p.id = i.patient_id "
                     f"WHERE i.id = ? AND {clause}", (iid, *params), ("lines", "appointment_ids"))
        if not inv:
            raise HTTPException(status_code=404, detail="Facture introuvable.")
        inv["payments"] = db.all("SELECT * FROM crm_payments WHERE invoice_id = ? ORDER BY paid_on", (iid,))
        inv["credits"] = db.all("SELECT id, number, total_cents, issued_on FROM crm_invoices WHERE related_invoice_id = ?", (iid,))
        inv["simulation"] = engine(ctx).name == "sandbox" and inv["kind"] == "fse"
        return inv

    @r.post("/invoices/{iid}/retransmit")
    def retransmit(iid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        inv = get_invoice(iid, p)
        if inv["kind"] != "fse" or inv["fse_status"] not in ("rejetee", "erreur", "a_transmettre"):
            raise HTTPException(status_code=409, detail="Cette feuille n'est pas à renvoyer.")
        transmit(iid, patient_for_billing(inv["patient_id"], p), db.one("SELECT * FROM crm_users WHERE id = ?", (inv["kine_id"],)))  # type: ignore[arg-type]
        ctx.audit(request, p, "fse_retransmise", "invoice", iid)
        return get_invoice(iid, p)

    @r.post("/invoices/{iid}/credit")
    def credit(iid: str, body: CreditBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        inv = get_invoice(iid, p)
        if inv["kind"] == "avoir":
            raise HTTPException(status_code=409, detail="On ne fait pas d'avoir sur un avoir.")
        already = sum(x["total_cents"] for x in inv["credits"])
        amount = body.amount_cents or (inv["total_cents"] - already)
        if amount <= 0 or amount + already > inv["total_cents"]:
            raise HTTPException(status_code=422, detail="Montant d'avoir invalide.")
        kine = db.one("SELECT * FROM crm_users WHERE id = ?", (inv["kine_id"],))
        aid = new_id()
        with db.tx() as c:
            number = next_number(c, "avoir", kine, ctx.today().year)  # type: ignore[arg-type]
            insert(c, "crm_invoices", {"id": aid, "number": number, "kind": "avoir", "patient_id": inv["patient_id"], "kine_id": inv["kine_id"],
                                       "issued_on": ctx.today().isoformat(), "lines": [{"code": "AVOIR", "label": f"Avoir sur {inv['number']} — {body.reason}",
                                                                                        "coef": 1, "qty": 1, "unit_cents": amount, "amount_cents": amount}],
                                       "total_cents": amount, "patient_cents": amount, "status": "emise", "related_invoice_id": iid,
                                       "appointment_ids": [], "created_by": p.id, "created_at": now_iso()})
        refresh_status(ctx, iid)
        ctx.audit(request, p, "avoir_emis", "invoice", aid, f"sur {inv['number']}: {body.reason}")
        return {"id": aid, "number": number}

    @r.post("/invoices/{iid}/payments")
    def pay(iid: str, body: PaymentBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        inv = get_invoice(iid, p)
        if inv["kind"] == "avoir" or inv["status"] == "annulee":
            raise HTTPException(status_code=409, detail="Facture non encaissable.")
        paid = sum(x["amount_cents"] for x in inv["payments"])
        credited = sum(x["total_cents"] for x in inv["credits"])
        if paid + body.amount_cents > inv["total_cents"] - credited:
            raise HTTPException(status_code=422, detail="Le paiement dépasse le reste dû.")
        yid = new_id()
        with db.tx() as c:
            insert(c, "crm_payments", {"id": yid, "invoice_id": iid, **body.model_dump(), "created_at": now_iso()})
        refresh_status(ctx, iid)
        ctx.audit(request, p, "paiement_enregistre", "invoice", iid, f"{body.amount_cents} {body.method}")
        return get_invoice(iid, p)

    @r.post("/invoices/{iid}/send")
    def send_invoice(iid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        inv = get_invoice(iid, p)
        pt = db.one("SELECT phone, email, first_name FROM crm_patients WHERE id = ?", (inv["patient_id"],))
        if not pt:
            raise HTTPException(status_code=404, detail="Patient introuvable.")
        res = send_patient_message(ctx, phone=pt["phone"], email=pt["email"], author="cabinet", user_id=p.id, subject=f"Facture {inv['number']}",
                                   body=f"Bonjour {pt['first_name']}, votre facture {inv['number']} ({euros(inv['total_cents'])}) est disponible dans votre espace : {ctx.cfg.portal_base_url}",
                                   channels=("email", "whatsapp", "sms"))
        db.execute("UPDATE crm_invoices SET sent_to_patient_at = ? WHERE id = ?", (now_iso(), iid))
        ctx.audit(request, p, "facture_envoyee", "invoice", iid)
        return res

    @r.get("/invoices/{iid}/print", response_class=HTMLResponse)
    def print_invoice(iid: str, p: Principal = Depends(ctx.auth)) -> HTMLResponse:
        inv = get_invoice(iid, p)
        return HTMLResponse(render_invoice_html(ctx, inv), headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})

    @r.get("/billing/unpaid")
    def unpaid(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        billing_role(p)
        clause, params = kine_scope(p)
        rows = db.all(f"SELECT i.id, i.number, i.issued_on, i.total_cents, i.patient_cents, i.amo_cents, i.amc_cents, i.kind, i.fse_status, "
                      f"p.first_name, p.last_name, p.phone, (SELECT COALESCE(SUM(amount_cents),0) FROM crm_payments y WHERE y.invoice_id = i.id) AS paid_cents "
                      f"FROM crm_invoices i LEFT JOIN crm_patients p ON p.id = i.patient_id WHERE {clause} AND i.kind != 'avoir' "
                      f"AND i.status IN ('emise','partielle') ORDER BY i.issued_on", params)
        today = ctx.today()
        for x in rows:
            x["age_days"] = (today - date.fromisoformat(x["issued_on"])).days
            x["due_cents"] = x["total_cents"] - x["paid_cents"]
        return {"items": rows, "total_due_cents": sum(x["due_cents"] for x in rows)}

    @r.get("/billing/rejects")
    def rejects(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        billing_role(p)
        clause, params = kine_scope(p)
        return {"items": db.all(f"SELECT i.id, i.number, i.issued_on, i.total_cents, i.fse_status, i.reject_reason, p.first_name, p.last_name "
                                f"FROM crm_invoices i LEFT JOIN crm_patients p ON p.id = i.patient_id WHERE {clause} AND i.fse_status IN ('rejetee','erreur') "
                                f"ORDER BY i.issued_on", params)}

    # ------------------------------------------------------------------ forfaits
    @r.post("/packages")
    def create_package(body: PackageBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        billing_role(p)
        inv = create_invoice(p, request, "facture", body.patient_id, body.kine_id or p.id,
                             [{"code": "HN", "label": body.label, "coef": 1, "qty": 1, "unit_cents": body.price_cents}])
        pid = new_id()
        with db.tx() as c:
            insert(c, "crm_packages", {"id": pid, "patient_id": body.patient_id, "label": body.label, "total_sessions": body.total_sessions,
                                       "used_sessions": 0, "invoice_id": inv["id"], "created_at": now_iso()})
        return {"id": pid, "invoice": inv}

    # ------------------------------------------------------------------ contrats et rétrocessions
    @r.get("/contracts")
    def contracts(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        sql = ("SELECT c.*, t.first_name AS titulaire_first_name, t.last_name AS titulaire_last_name, o.first_name AS other_first_name, "
               "o.last_name AS other_last_name FROM crm_contracts c JOIN crm_users t ON t.id = c.titulaire_id JOIN crm_users o ON o.id = c.other_id")
        params: list[Any] = []
        if p.role != "titulaire":
            sql += " WHERE c.other_id = ? OR c.titulaire_id = ?"
            params = [p.id, p.id]
        items = db.all(sql + " ORDER BY c.start_on DESC", params)
        for it in items:
            it["retrocessions"] = db.all("SELECT * FROM crm_retrocessions WHERE contract_id = ? ORDER BY period_start", (it["id"],))
        return {"items": items}

    @r.post("/contracts")
    def create_contract(body: ContractBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        require_roles(p, "titulaire")
        if body.end_on < body.start_on:
            raise HTTPException(status_code=422, detail="Dates invalides.")
        cid = new_id()
        with db.tx() as c:
            insert(c, "crm_contracts", {"id": cid, **body.model_dump(), "signed": 0, "created_at": now_iso()})
        if body.kind == "remplacement":
            db.execute("UPDATE crm_users SET access_start = ?, access_end = ?, replaces_user_id = ? WHERE id = ?",
                       (body.start_on, body.end_on, body.titulaire_id, body.other_id))
        ctx.audit(request, p, "contrat_cree", "contract", cid)
        return {"id": cid}

    @r.post("/contracts/{cid}/retrocession")
    def compute_retro(cid: str, body: RetroBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        require_roles(p, "titulaire")
        ct = db.one("SELECT * FROM crm_contracts WHERE id = ?", (cid,))
        if not ct:
            raise HTTPException(status_code=404, detail="Introuvable.")
        collected = db.scalar("SELECT COALESCE(SUM(y.amount_cents),0) FROM crm_payments y JOIN crm_invoices i ON i.id = y.invoice_id "
                              "WHERE i.kine_id = ? AND y.paid_on BETWEEN ? AND ?", (ct["other_id"], body.period_start, body.period_end))
        due = round(collected * ct["retro_percent"] / 100)
        rid = new_id()
        with db.tx() as c:
            insert(c, "crm_retrocessions", {"id": rid, "contract_id": cid, **body.model_dump(), "collected_cents": collected,
                                            "due_cents": due, "status": "a_payer", "created_at": now_iso()})
        ctx.audit(request, p, "retrocession_calculee", "contract", cid, f"{due}")
        return {"id": rid, "collected_cents": collected, "due_cents": due}

    @r.post("/retrocessions/{rid}/paid")
    def retro_paid(rid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        require_roles(p, "titulaire")
        db.execute("UPDATE crm_retrocessions SET status = 'paye' WHERE id = ?", (rid,))
        return {"ok": True}

    return r


def render_invoice_html(ctx: CrmContext, inv: dict[str, Any]) -> str:
    cab = cabinet_settings(ctx)
    kine = ctx.db.one("SELECT first_name, last_name, rpps FROM crm_users WHERE id = ?", (inv["kine_id"],)) or {}
    pt = ctx.db.one("SELECT first_name, last_name, address, birth_date FROM crm_patients WHERE id = ?", (inv["patient_id"],)) or {}
    e = html.escape
    title = {"fse": "Feuille de soins électronique — récapitulatif", "facture": "Facture", "avoir": "Avoir"}[inv["kind"]]
    rows = "".join(
        f"<tr><td>{e(str(ln.get('date') or inv['issued_on']))}</td><td>{e(ln['code'])}</td><td>{e(ln.get('label', ''))}</td>"
        f"<td class=n>{e(str(ln.get('coef', 1)))}</td><td class=n>{euros(ln['amount_cents'])}</td></tr>" for ln in inv["lines"])
    split = ""
    if inv["kind"] == "fse":
        split = (f"<p>Part Assurance maladie : {euros(inv['amo_cents'])} · Part complémentaire : {euros(inv['amc_cents'])} · "
                 f"Reste à charge : {euros(inv['patient_cents'])}</p>")
    sim = "<p class=sim>SIMULATION — moteur de télétransmission non encore raccordé</p>" if inv.get("simulation") else ""
    related = ""
    if inv["kind"] == "avoir" and inv.get("related_invoice_id"):
        num = ctx.db.scalar("SELECT number FROM crm_invoices WHERE id = ?", (inv["related_invoice_id"],))
        related = f"<p>Annule tout ou partie de la facture n° {e(num or '')}.</p>"
    return f"""<!doctype html><html lang=fr><head><meta charset=utf-8><title>{e(inv['number'])}</title><style>
body{{font:14px/1.5 system-ui,sans-serif;color:#1E1B18;max-width:760px;margin:40px auto;padding:0 24px}}
h1{{font-size:22px;margin:0 0 4px}} table{{width:100%;border-collapse:collapse;margin:20px 0}}
th,td{{text-align:left;padding:8px;border-bottom:1px solid #E5DCCD}} .n{{text-align:right;font-variant-numeric:tabular-nums}}
.cols{{display:flex;justify-content:space-between;gap:24px}} .muted{{color:#6B635A}} .total{{font-size:18px;font-weight:700;text-align:right}}
.sim{{border:2px solid #B3261E;color:#B3261E;padding:8px;font-weight:700;text-align:center}} @media print{{body{{margin:0}}}}
</style></head><body>{sim}
<div class=cols><div><h1>{e(title)}</h1><div>N° {e(inv['number'])} — émise le {e(inv['issued_on'])}</div></div>
<div class=muted style="text-align:right">{e(cab['name'])}<br>{e(cab['address'])}<br>SIRET {e(cab['siret'])}</div></div>
<div class=cols style="margin-top:24px"><div><strong>Praticien</strong><br>{e(kine.get('first_name', ''))} {e(kine.get('last_name', ''))}<br>RPPS {e(kine.get('rpps', ''))}</div>
<div style="text-align:right"><strong>Patient</strong><br>{e(pt.get('first_name', ''))} {e(pt.get('last_name', ''))}<br>{e(pt.get('address', ''))}</div></div>
{related}<table><thead><tr><th>Date</th><th>Code</th><th>Acte</th><th class=n>Coef.</th><th class=n>Montant</th></tr></thead><tbody>{rows}</tbody></table>
<p class=total>Total : {euros(inv['total_cents'])}</p>{split}
<p class=muted>TVA non applicable, article 261-4-1° du CGI. Paiement à réception.</p>
</body></html>"""

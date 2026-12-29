"""Patients : fiche 360°, recherche, doublons, fusion, partage, export RGPD, archivage."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import EmailStr, Field

from .context import CrmContext, normalize_phone, paginate
from .db import insert, new_id, now_iso, update
from .routes_agenda import APPT_SELECT
from .routes_auth import Strict
from .security import Principal, accessible_patient_filter, assert_patient_access, require_roles

ORIGINS = ("doctolib", "medecin", "bouche_a_oreille", "google", "site", "reseaux", "autre", "")


class PatientBase(Strict):
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    birth_date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    sex: Literal["F", "M", "X", ""] = ""
    phone: str = Field(default="", max_length=30)
    email: EmailStr | Literal[""] = ""
    address: str = Field(default="", max_length=300)
    nir: str = Field(default="", max_length=21)
    ins: str = Field(default="", max_length=40)
    mutuelle: str = Field(default="", max_length=120)
    mutuelle_number: str = Field(default="", max_length=60)
    tiers_payant: bool = True
    medecin_traitant: str = Field(default="", max_length=120)
    referent_id: str | None = None
    emergency_contact: str = Field(default="", max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=20)
    origin: Literal[ORIGINS] = ""  # type: ignore[valid-type]
    contraindications: str = Field(default="", max_length=1000)
    admin_notes: str = Field(default="", max_length=2000)
    language: str = Field(default="fr", max_length=10)
    whatsapp_opt_in: bool = True
    marketing_opt_in: bool = False
    photo_consent: bool = False
    data_consent: bool = False
    portal_enabled: bool = True
    guardian_patient_id: str | None = None


class PatientCreate(PatientBase):
    force: bool = False


class PatientPatch(Strict):
    first_name: str | None = Field(default=None, min_length=1, max_length=80)
    last_name: str | None = Field(default=None, min_length=1, max_length=80)
    birth_date: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    sex: Literal["F", "M", "X", ""] | None = None
    phone: str | None = Field(default=None, max_length=30)
    email: EmailStr | Literal[""] | None = None
    address: str | None = Field(default=None, max_length=300)
    nir: str | None = Field(default=None, max_length=21)
    ins: str | None = Field(default=None, max_length=40)
    mutuelle: str | None = Field(default=None, max_length=120)
    mutuelle_number: str | None = Field(default=None, max_length=60)
    tiers_payant: bool | None = None
    medecin_traitant: str | None = Field(default=None, max_length=120)
    referent_id: str | None = None
    emergency_contact: str | None = Field(default=None, max_length=200)
    tags: list[str] | None = Field(default=None, max_length=20)
    origin: Literal[ORIGINS] | None = None  # type: ignore[valid-type]
    contraindications: str | None = Field(default=None, max_length=1000)
    admin_notes: str | None = Field(default=None, max_length=2000)
    language: str | None = Field(default=None, max_length=10)
    whatsapp_opt_in: bool | None = None
    marketing_opt_in: bool | None = None
    photo_consent: bool | None = None
    data_consent: bool | None = None
    portal_enabled: bool | None = None
    booking_blocked: bool | None = None
    guardian_patient_id: str | None = None


class MergeBody(Strict):
    other_id: str


class ShareBody(Strict):
    user_id: str


BOOL_FIELDS = {"tiers_payant", "whatsapp_opt_in", "marketing_opt_in", "photo_consent", "portal_enabled", "booking_blocked"}


def clean_nir(value: str) -> str:
    digits = "".join(ch for ch in value.upper() if ch.isdigit() or ch in "AB")
    if digits and len(digits) not in (13, 15):
        raise HTTPException(status_code=422, detail="Numéro de sécurité sociale invalide (13 ou 15 caractères).")
    return digits


def to_row(ctx: CrmContext, data: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = {}
    for k, v in data.items():
        if k == "nir":
            row["nir_enc"] = ctx.crypto.encrypt(clean_nir(v or ""))
        elif k == "mutuelle_number":
            row["mutuelle_number_enc"] = ctx.crypto.encrypt(v or "")
        elif k == "phone":
            row["phone"] = normalize_phone(v) if v else ""
        elif k == "data_consent":
            row["data_consent_at"] = now_iso() if v else ""
        elif k == "tags":
            row["tags"] = json.dumps(sorted({t.strip().lower()[:30] for t in v if t.strip()}), ensure_ascii=False)
        elif k in BOOL_FIELDS:
            row[k] = 1 if v else 0
        elif k in ("force",):
            continue
        else:
            row[k] = v
    return row


def mask(value: str) -> str:
    return (value[:1] + " •• •• •• ••• " + value[-5:]) if len(value) >= 13 else ""


def present(ctx: CrmContext, p: Principal, row: dict[str, Any], *, reveal: bool = False) -> dict[str, Any]:
    out = {k: v for k, v in row.items() if not k.endswith("_enc")}
    nir = ctx.crypto.decrypt(row.get("nir_enc", ""))
    out["nir"] = nir if reveal else mask(nir)
    out["has_nir"] = bool(nir)
    out["mutuelle_number"] = ctx.crypto.decrypt(row.get("mutuelle_number_enc", "")) if reveal else ""
    try:
        out["tags"] = json.loads(row.get("tags") or "[]")
    except json.JSONDecodeError:
        out["tags"] = []
    if not p.is_clinical():
        out["contraindications"] = "oui" if row.get("contraindications") else ""
    return out


def duplicates_for(ctx: CrmContext, first: str, last: str, birth: str, phone: str, exclude: str = "") -> list[dict[str, Any]]:
    cond = ["(lower(first_name) = lower(?) AND lower(last_name) = lower(?) AND (birth_date = ? OR birth_date = '' OR ? = ''))"]
    params: list[Any] = [first, last, birth, birth]
    if phone:
        cond.append("(phone = ? AND lower(first_name) = lower(?))")
        params += [phone, first]
    return ctx.db.all(f"SELECT id, first_name, last_name, birth_date, phone FROM crm_patients WHERE archived = 0 AND id != ? "
                      f"AND ({' OR '.join(cond)}) LIMIT 5", (exclude, *params))


def build_router(ctx: CrmContext) -> APIRouter:
    r = APIRouter()
    db = ctx.db

    @r.get("/patients")
    def list_patients(q: str = Query(default="", max_length=100), tag: str = Query(default="", max_length=30),
                      kine_id: str = Query(default=""), status: Literal["actifs", "tous", "archives", "inactifs"] = "actifs",
                      limit: int = 50, offset: int = 0, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        lim, off = paginate(limit, offset)
        clause, params = accessible_patient_filter(p)
        where = [clause]
        if status == "actifs":
            where.append("p.archived = 0")
        elif status == "archives":
            where.append("p.archived = 1")
        elif status == "inactifs":
            where.append("p.archived = 0 AND NOT EXISTS (SELECT 1 FROM crm_appointments a WHERE a.patient_id = p.id AND a.start_at > date('now','-90 day'))")
        if q:
            like = f"%{q.lower()}%"
            digits = "".join(ch for ch in q if ch.isdigit())
            where.append("(lower(p.first_name || ' ' || p.last_name) LIKE ? OR lower(p.last_name || ' ' || p.first_name) LIKE ? "
                         "OR lower(p.email) LIKE ?" + (" OR replace(p.phone,'+33','0') LIKE ?" if digits else "") + ")")
            params += [like, like, like] + ([f"%{digits}%"] if digits else [])
        if tag:
            where.append("p.tags LIKE ?")
            params.append(f'%"{tag.lower()}"%')
        if kine_id:
            where.append("p.referent_id = ?")
            params.append(kine_id)
        sql_where = " AND ".join(where)
        total = db.scalar(f"SELECT COUNT(*) FROM crm_patients p WHERE {sql_where}", params)
        rows = db.all(
            f"SELECT p.*, (SELECT MAX(start_at) FROM crm_appointments a WHERE a.patient_id = p.id AND a.status = 'done') AS last_visit, "
            f"(SELECT MIN(start_at) FROM crm_appointments a WHERE a.patient_id = p.id AND a.status IN ('booked','confirmed') AND a.start_at > ?) AS next_visit, "
            f"(SELECT title FROM crm_episodes e WHERE e.patient_id = p.id AND e.status = 'ouvert' ORDER BY opened_at DESC LIMIT 1) AS episode_title "
            f"FROM crm_patients p WHERE {sql_where} ORDER BY p.last_name, p.first_name LIMIT ? OFFSET ?",
            [ctx.iso(ctx.now()), *params, lim, off])
        return {"total": total, "items": [present(ctx, p, x) for x in rows]}

    @r.post("/patients")
    def create_patient(body: PatientCreate, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        phone = normalize_phone(body.phone) if body.phone else ""
        dups = duplicates_for(ctx, body.first_name, body.last_name, body.birth_date, phone)
        if dups and not body.force:
            raise HTTPException(status_code=409, detail={"message": "Ce patient existe peut-être déjà.", "duplicates": dups})
        pid = new_id()
        row = to_row(ctx, body.model_dump())
        if not row.get("referent_id") and p.role in ("kine", "remplacant", "titulaire"):
            row["referent_id"] = p.id
        with db.tx() as c:
            insert(c, "crm_patients", {"id": pid, **row, "created_at": now_iso(), "updated_at": now_iso()})
            if phone:
                c.execute("UPDATE crm_conversations SET patient_id = ? WHERE phone = ? AND patient_id IS NULL", (pid, phone))
                c.execute("UPDATE crm_messages SET patient_id = ? WHERE phone = ? AND patient_id IS NULL", (pid, phone))
        ctx.audit(request, p, "patient_cree", "patient", pid)
        return {"id": pid}

    @r.get("/patients/duplicates")
    def find_duplicates(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        require_roles(p, "titulaire", "secretariat")
        rows = db.all("SELECT a.id AS a_id, b.id AS b_id, a.first_name, a.last_name, a.birth_date, a.phone AS a_phone, b.phone AS b_phone "
                      "FROM crm_patients a JOIN crm_patients b ON a.id < b.id AND a.archived = 0 AND b.archived = 0 "
                      "AND ((lower(a.first_name) = lower(b.first_name) AND lower(a.last_name) = lower(b.last_name)) "
                      "OR (a.phone != '' AND a.phone = b.phone AND lower(a.first_name) = lower(b.first_name))) LIMIT 100")
        return {"items": rows}

    @r.get("/patients/{pid}")
    def get_patient(pid: str, request: Request, reveal: bool = False, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        row = assert_patient_access(db, p, pid)
        if reveal:
            ctx.audit(request, p, "donnees_sensibles_affichees", "patient", pid)
        now = ctx.iso(ctx.now())
        out = present(ctx, p, row, reveal=reveal)
        out["episodes"] = db.all(
            "SELECT e.*, pr.name AS prescriber_name, (SELECT COUNT(*) FROM crm_appointments a WHERE a.episode_id = e.id AND a.status = 'done') AS sessions_done, "
            "pt.name AS protocol_name FROM crm_episodes e LEFT JOIN crm_prescribers pr ON pr.id = e.prescriber_id "
            "LEFT JOIN crm_protocols pt ON pt.id = e.protocol_id WHERE e.patient_id = ? ORDER BY e.opened_at DESC", (pid,))
        out["upcoming"] = db.all(APPT_SELECT + "WHERE a.patient_id = ? AND a.start_at >= ? AND a.status IN ('booked','confirmed') ORDER BY a.start_at LIMIT 20", (pid, now))
        out["past"] = db.all(APPT_SELECT + "WHERE a.patient_id = ? AND a.start_at < ? ORDER BY a.start_at DESC LIMIT 30", (pid, now))
        out["stats"] = {
            "sessions_done": db.scalar("SELECT COUNT(*) FROM crm_appointments WHERE patient_id = ? AND status = 'done'", (pid,)),
            "no_shows": db.scalar("SELECT COUNT(*) FROM crm_appointments WHERE patient_id = ? AND status = 'no_show'", (pid,)),
            "late_cancels": db.scalar("SELECT COUNT(*) FROM crm_appointments WHERE patient_id = ? AND cancelled_late = 1", (pid,)),
            "balance_cents": db.scalar("SELECT COALESCE(SUM(i.patient_cents - COALESCE((SELECT SUM(amount_cents) FROM crm_payments y WHERE y.invoice_id = i.id AND y.payer = 'patient'),0)),0) "
                                       "FROM crm_invoices i WHERE i.patient_id = ? AND i.kind != 'avoir' AND i.status != 'annulee'", (pid,)),
            "lifetime_cents": db.scalar("SELECT COALESCE(SUM(CASE WHEN kind = 'avoir' THEN -total_cents ELSE total_cents END),0) FROM crm_invoices WHERE patient_id = ? AND status != 'annulee'", (pid,)),
            "adherence_7d": adherence(pid, 7),
        }
        out["programs"] = db.all("SELECT * FROM crm_programs WHERE patient_id = ? ORDER BY created_at DESC", (pid,))
        out["documents"] = db.all("SELECT id, kind, filename, mime, size, source, validated, shared_with_patient, created_at FROM crm_documents "
                                  "WHERE patient_id = ? ORDER BY created_at DESC", (pid,))
        out["invoices"] = db.all("SELECT id, number, kind, issued_on, total_cents, patient_cents, status, fse_status FROM crm_invoices "
                                 "WHERE patient_id = ? ORDER BY issued_on DESC LIMIT 50", (pid,))
        out["conversation"] = db.one("SELECT * FROM crm_conversations WHERE phone = ?", (row["phone"],)) if row["phone"] else None
        out["shares"] = db.all("SELECT u.id, u.first_name, u.last_name FROM crm_patient_shares s JOIN crm_users u ON u.id = s.user_id WHERE s.patient_id = ?", (pid,))
        out["packages"] = db.all("SELECT * FROM crm_packages WHERE patient_id = ?", (pid,))
        out["signatures"] = db.all("SELECT id, subject, signer_name, signed_at FROM crm_signatures WHERE patient_id = ? ORDER BY signed_at DESC", (pid,))
        if p.is_clinical():
            out["measures"] = db.all("SELECT * FROM crm_measures WHERE patient_id = ? ORDER BY measured_on", (pid,))
            out["pain_series"] = db.all("SELECT performed_on, pain_before, pain_after FROM crm_treatments WHERE patient_id = ? ORDER BY performed_on", (pid,))
        ctx.audit(request, p, "fiche_consultee", "patient", pid)
        return out

    def adherence(pid: str, days: int) -> int | None:
        prog = db.scalar("SELECT COUNT(*) FROM crm_programs WHERE patient_id = ? AND active = 1", (pid,))
        if not prog:
            return None
        since = (ctx.today().toordinal() - days)
        from datetime import date as _d
        n = db.scalar("SELECT COUNT(DISTINCT logged_on) FROM crm_exercise_logs WHERE patient_id = ? AND completed = 1 AND logged_on > ?",
                      (pid, _d.fromordinal(since).isoformat()))
        return round(100 * (n or 0) / days)

    @r.patch("/patients/{pid}")
    def patch_patient(pid: str, body: PatientPatch, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        assert_patient_access(db, p, pid)
        data = body.model_dump(exclude_unset=True)
        if "contraindications" in data and not p.is_clinical():
            data.pop("contraindications")
        row = to_row(ctx, data)
        row["updated_at"] = now_iso()
        with db.tx() as c:
            update(c, "crm_patients", pid, row)
        ctx.audit(request, p, "patient_modifie", "patient", pid, ",".join(k for k in data))
        return present(ctx, p, db.one("SELECT * FROM crm_patients WHERE id = ?", (pid,)))  # type: ignore[arg-type]

    @r.post("/patients/{pid}/merge")
    def merge(pid: str, body: MergeBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        require_roles(p, "titulaire", "secretariat")
        if pid == body.other_id:
            raise HTTPException(status_code=400, detail="Même patient.")
        assert_patient_access(db, p, pid)
        assert_patient_access(db, p, body.other_id)
        tables = ["crm_appointments", "crm_episodes", "crm_treatments", "crm_measures", "crm_documents", "crm_programs",
                  "crm_exercise_logs", "crm_invoices", "crm_access_codes", "crm_waitlist", "crm_messages", "crm_escalations",
                  "crm_packages", "crm_signatures", "crm_tasks", "crm_reviews", "crm_conversations"]
        with db.tx() as c:
            for t in tables:
                c.execute(f"UPDATE {t} SET patient_id = ? WHERE patient_id = ?", (pid, body.other_id))
            c.execute("INSERT OR IGNORE INTO crm_group_participants(appointment_id, patient_id, status) "
                      "SELECT appointment_id, ?, status FROM crm_group_participants WHERE patient_id = ?", (pid, body.other_id))
            c.execute("DELETE FROM crm_group_participants WHERE patient_id = ?", (body.other_id,))
            c.execute("UPDATE crm_patients SET archived = 1, admin_notes = admin_notes || ? WHERE id = ?",
                      (f"\nFusionné dans {pid} le {now_iso()[:10]}", body.other_id))
        ctx.audit(request, p, "patients_fusionnes", "patient", pid, f"absorbe={body.other_id}")
        return {"ok": True}

    @r.post("/patients/{pid}/share")
    def share(pid: str, body: ShareBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        assert_patient_access(db, p, pid)
        with db.tx() as c:
            c.execute("INSERT OR IGNORE INTO crm_patient_shares(patient_id, user_id) VALUES (?, ?)", (pid, body.user_id))
        ctx.audit(request, p, "dossier_partage", "patient", pid, body.user_id)
        return {"ok": True}

    @r.delete("/patients/{pid}/share/{uid}")
    def unshare(pid: str, uid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        assert_patient_access(db, p, pid)
        db.execute("DELETE FROM crm_patient_shares WHERE patient_id = ? AND user_id = ?", (pid, uid))
        ctx.audit(request, p, "partage_retire", "patient", pid, uid)
        return {"ok": True}

    @r.post("/patients/{pid}/archive")
    def archive(pid: str, request: Request, restore: bool = False, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        require_roles(p, "titulaire", "secretariat")
        assert_patient_access(db, p, pid)
        db.execute("UPDATE crm_patients SET archived = ?, updated_at = ? WHERE id = ?", (0 if restore else 1, now_iso(), pid))
        ctx.audit(request, p, "patient_restaure" if restore else "patient_archive", "patient", pid)
        return {"ok": True}

    @r.get("/patients/{pid}/export")
    def export(pid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        """Droit d'accès RGPD : toutes les données du patient, en JSON lisible."""
        require_roles(p, "titulaire")
        row = assert_patient_access(db, p, pid)
        data: dict[str, Any] = {"patient": present(ctx, p, row, reveal=True)}
        for t in ("crm_appointments", "crm_episodes", "crm_treatments", "crm_measures", "crm_programs", "crm_exercise_logs",
                  "crm_invoices", "crm_messages", "crm_signatures", "crm_reviews"):
            data[t.removeprefix("crm_")] = db.all(f"SELECT * FROM {t} WHERE patient_id = ?", (pid,))
        data["documents"] = db.all("SELECT id, kind, filename, created_at FROM crm_documents WHERE patient_id = ?", (pid,))
        ctx.audit(request, p, "export_rgpd", "patient", pid)
        return data

    @r.get("/patients/{pid}/timeline")
    def timeline(pid: str, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        assert_patient_access(db, p, pid)
        items: list[dict[str, Any]] = []
        for a in db.all("SELECT id, start_at, status, title FROM crm_appointments WHERE patient_id = ?", (pid,)):
            items.append({"at": a["start_at"], "kind": "rdv", "text": a["status"], "id": a["id"]})
        for m in db.all("SELECT created_at, direction, body, author FROM crm_messages WHERE patient_id = ? ORDER BY created_at DESC LIMIT 100", (pid,)):
            items.append({"at": m["created_at"], "kind": f"message_{m['direction']}", "text": m["body"][:200], "author": m["author"]})
        for d in db.all("SELECT created_at, kind, filename FROM crm_documents WHERE patient_id = ?", (pid,)):
            items.append({"at": d["created_at"], "kind": "document", "text": f"{d['kind']} — {d['filename']}"})
        for i in db.all("SELECT issued_on, number, total_cents, kind FROM crm_invoices WHERE patient_id = ?", (pid,)):
            items.append({"at": i["issued_on"], "kind": "facture", "text": f"{i['number']} ({i['total_cents'] / 100:.2f} €)"})
        if p.is_clinical():
            for t in db.all("SELECT performed_on, note, pain_before, pain_after FROM crm_treatments WHERE patient_id = ?", (pid,)):
                items.append({"at": t["performed_on"], "kind": "seance", "text": (t["note"] or "")[:200], "pain": [t["pain_before"], t["pain_after"]]})
        for e in db.all("SELECT at, result FROM crm_door_events WHERE patient_id = ?", (pid,)):
            items.append({"at": e["at"], "kind": "porte", "text": e["result"]})
        items.sort(key=lambda x: x["at"], reverse=True)
        return {"items": items[:300]}

    return r

"""Espace patient (connexion par code reçu sur le téléphone) et écran de salle d'attente."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import Field

from .billing import render_invoice_html
from .context import CrmContext, normalize_phone
from .db import insert, new_id, now_iso
from .door import _code_window_ok
from .notify import notify_users, send_patient_message
from .routes_agenda import APPT_SELECT, fr_datetime, free_slots, set_status
from .routes_auth import Strict, cabinet_settings
from .routes_docs import PATIENT_DOC_KINDS, PATIENT_MIME, program_detail, store_upload
from .security import client_ip, rate_limiter, require_roles, Principal

PORTAL_COOKIE = "bk_portal"
PORTAL_PATH = "/admin/api/v2/portal"
OTP_TTL_MIN = 10
SESSION_DAYS = 30


class OtpBody(Strict):
    phone: str = Field(min_length=6, max_length=30)


class LoginBody(Strict):
    phone: str = Field(min_length=6, max_length=30)
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class SwitchBody(Strict):
    patient_id: str


class BookBody(Strict):
    start_at: str = Field(max_length=32)
    kine_id: str
    motif_id: str


class LogBody(Strict):
    completed: bool = True
    pain: int | None = Field(default=None, ge=0, le=10)
    comment: str = Field(default="", max_length=500)


class ReviewBody(Strict):
    score: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=1000)


class MessageBody(Strict):
    body: str = Field(min_length=1, max_length=2000)


def _h(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def build_router(ctx: CrmContext) -> APIRouter:
    r = APIRouter(prefix="/portal")
    db = ctx.db

    def portal_patient(request: Request) -> dict[str, Any]:
        token = request.cookies.get(PORTAL_COOKIE) or ""
        if not token:
            raise HTTPException(status_code=401, detail="Connexion requise.")
        s = db.one("SELECT * FROM crm_portal_sessions WHERE token_hash = ? AND revoked = 0", (_h(token),))
        if not s or datetime.fromisoformat(s["expires_at"]) < datetime.now(timezone.utc):
            raise HTTPException(status_code=401, detail="Session expirée.")
        if request.method not in ("GET", "HEAD") and request.headers.get("X-Requested-With") != "belkhaan":
            raise HTTPException(status_code=403, detail="Requête refusée.")
        pt = db.one("SELECT * FROM crm_patients WHERE id = ? AND archived = 0 AND portal_enabled = 1", (s["patient_id"],))
        if not pt:
            raise HTTPException(status_code=401, detail="Accès fermé.")
        pt["_session_id"] = s["id"]
        return pt

    @r.post("/otp")
    def otp(body: OtpBody, request: Request) -> dict[str, Any]:
        rate_limiter.check(f"otp-ip:{client_ip(request)}", limit=10, per_seconds=3600)
        try:
            phone = normalize_phone(body.phone)
        except HTTPException:
            return {"sent": True}
        rate_limiter.check(f"otp-phone:{phone}", limit=3, per_seconds=900)
        pt = db.one("SELECT * FROM crm_patients WHERE phone = ? AND archived = 0 AND portal_enabled = 1 LIMIT 1", (phone,))
        if pt:
            from .demo import fixed_otp

            code = fixed_otp() or f"{secrets.randbelow(1_000_000):06d}"
            with db.tx() as c:
                c.execute("DELETE FROM crm_portal_otps WHERE phone = ?", (phone,))
                insert(c, "crm_portal_otps", {"id": new_id(), "phone": phone, "code_hash": ctx.crypto.fingerprint(code), "attempts": 0,
                                              "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=OTP_TTL_MIN)).isoformat(), "created_at": now_iso()})
            send_patient_message(ctx, phone=phone, author="systeme", channels=("whatsapp", "sms"),
                                 body=f"{code} est votre code de connexion à l'espace patient {cabinet_settings(ctx)['name']}. "
                                      f"Il expire dans {OTP_TTL_MIN} minutes. Ne le donnez à personne.")
        # Même réponse que le numéro soit connu ou non (aucune fuite d'information).
        return {"sent": True}

    @r.post("/login")
    def login(body: LoginBody, request: Request, response: Response) -> dict[str, Any]:
        rate_limiter.check(f"portal-login:{client_ip(request)}", limit=20, per_seconds=900)
        phone = normalize_phone(body.phone)
        row = db.one("SELECT * FROM crm_portal_otps WHERE phone = ?", (phone,))
        if not row or datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc) or row["attempts"] >= 5:
            raise HTTPException(status_code=401, detail="Code expiré. Demandez-en un nouveau.")
        if not hmac.compare_digest(row["code_hash"].encode(), ctx.crypto.fingerprint(body.code).encode()):
            db.execute("UPDATE crm_portal_otps SET attempts = attempts + 1 WHERE id = ?", (row["id"],))
            raise HTTPException(status_code=401, detail="Code incorrect.")
        db.execute("DELETE FROM crm_portal_otps WHERE id = ?", (row["id"],))
        pt = db.one("SELECT id FROM crm_patients WHERE phone = ? AND archived = 0 AND portal_enabled = 1 ORDER BY created_at LIMIT 1", (phone,))
        if not pt:
            raise HTTPException(status_code=401, detail="Accès fermé.")
        token = secrets.token_urlsafe(32)
        with db.tx() as c:
            insert(c, "crm_portal_sessions", {"id": new_id(), "token_hash": _h(token), "patient_id": pt["id"], "created_at": now_iso(),
                                              "expires_at": (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).isoformat()})
        response.set_cookie(PORTAL_COOKIE, token, httponly=True, secure=ctx.cfg.cookie_secure, samesite="strict", path=PORTAL_PATH,
                            max_age=SESSION_DAYS * 86400)
        ctx.audit(request, None, "portail_connexion", "patient", pt["id"], actor="patient")
        return {"ok": True}

    @r.post("/logout")
    def logout(response: Response, pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, bool]:
        db.execute("UPDATE crm_portal_sessions SET revoked = 1 WHERE id = ?", (pt["_session_id"],))
        response.delete_cookie(PORTAL_COOKIE, path=PORTAL_PATH)
        return {"ok": True}

    def profiles(pt: dict[str, Any]) -> list[dict[str, Any]]:
        return db.all("SELECT id, first_name, last_name FROM crm_patients WHERE archived = 0 AND portal_enabled = 1 AND "
                      "((phone = ? AND phone != '') OR guardian_patient_id = ? OR id = ?) ORDER BY created_at", (pt["phone"], pt["id"], pt["id"]))

    @r.post("/switch")
    def switch(body: SwitchBody, pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, bool]:
        if body.patient_id not in {x["id"] for x in profiles(pt)}:
            raise HTTPException(status_code=404, detail="Profil introuvable.")
        db.execute("UPDATE crm_portal_sessions SET patient_id = ? WHERE id = ?", (body.patient_id, pt["_session_id"]))
        return {"ok": True}

    @r.get("/me")
    def me(pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, Any]:
        cab = cabinet_settings(ctx)
        now = ctx.iso(ctx.now())
        nxt = db.one(APPT_SELECT + "WHERE a.patient_id = ? AND a.start_at > ? AND a.status IN ('booked','confirmed','arrived') ORDER BY a.start_at LIMIT 1",
                     (pt["id"], ctx.iso(ctx.now() - timedelta(minutes=30))))
        prog = db.one("SELECT id FROM crm_programs WHERE patient_id = ? AND active = 1 ORDER BY created_at DESC LIMIT 1", (pt["id"],))
        return {
            "patient": {"id": pt["id"], "first_name": pt["first_name"], "last_name": pt["last_name"]},
            "profiles": profiles(pt),
            "cabinet": {"name": cab["name"], "address": cab["address"], "phone": cab["phone"], "access_instructions": cab["access_instructions"],
                        "late_cancel_hours": cab["late_cancel_hours"], "opening_hours": cab["opening_hours"]},
            "next_appointment": public_appt(nxt) if nxt else None,
            "program_id": prog["id"] if prog else None,
            "pending_review": bool(db.scalar("SELECT 1 FROM crm_episodes e WHERE e.patient_id = ? AND e.status = 'clos' AND NOT EXISTS "
                                             "(SELECT 1 FROM crm_reviews r WHERE r.episode_id = e.id)", (pt["id"],))),
            "booking_blocked": bool(pt["booking_blocked"]),
            "now": now,
        }

    def public_appt(a: dict[str, Any]) -> dict[str, Any]:
        return {"id": a["id"], "start_at": a["start_at"], "end_at": a["end_at"], "status": a["status"], "motif_name": a["motif_name"],
                "kine": f"{a['kine_first_name']} {a['kine_last_name']}", "room_name": a["room_name"], "home_address": a["home_address"],
                "label": fr_datetime(ctx, a["start_at"])}

    @r.get("/appointments")
    def appointments(pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, Any]:
        now = ctx.iso(ctx.now())
        up = db.all(APPT_SELECT + "WHERE a.patient_id = ? AND a.start_at >= ? AND a.status IN ('booked','confirmed') ORDER BY a.start_at", (pt["id"], now))
        past = db.all(APPT_SELECT + "WHERE a.patient_id = ? AND a.start_at < ? AND a.status = 'done' ORDER BY a.start_at DESC LIMIT 30", (pt["id"], now))
        return {"upcoming": [public_appt(a) for a in up], "past": [public_appt(a) for a in past]}

    @r.post("/appointments/{aid}/cancel")
    def cancel(aid: str, request: Request, pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, Any]:
        a = db.one(APPT_SELECT + "WHERE a.id = ? AND a.patient_id = ?", (aid, pt["id"]))
        if not a or a["status"] not in ("booked", "confirmed"):
            raise HTTPException(status_code=404, detail="Rendez-vous introuvable.")
        cab = cabinet_settings(ctx)
        late = ctx.parse_local(a["start_at"]) - ctx.now() < timedelta(hours=cab["late_cancel_hours"])
        set_status(ctx, a, "cancelled", reason="Annulé depuis l'espace patient", by_patient=True, notify_patient=False)
        ctx.audit(request, None, "rdv_annule_patient", "appointment", aid, actor="patient")
        return {"ok": True, "late": late}

    @r.post("/appointments/{aid}/confirm")
    def confirm(aid: str, pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, bool]:
        n = db.execute("UPDATE crm_appointments SET status = 'confirmed', confirmed_by_patient = 1 WHERE id = ? AND patient_id = ? AND status = 'booked'",
                       (aid, pt["id"]))
        return {"ok": bool(n)}

    @r.get("/slots")
    def slots(motif_id: str = Query(...), kine_id: str = Query(default=""), day: str = Query(default="", max_length=10),
              pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, Any]:
        m = db.one("SELECT * FROM crm_motifs WHERE id = ? AND online_bookable = 1 AND active = 1", (motif_id,))
        if not m:
            raise HTTPException(status_code=404, detail="Motif non réservable en ligne.")
        d0 = max(date.fromisoformat(day) if day else ctx.today(), ctx.today())
        kines = [kine_id] if kine_id else [u["id"] for u in db.all("SELECT id FROM crm_users WHERE active = 1 AND role IN ('titulaire','kine','remplacant')")]
        out = []
        for k in kines:
            out += free_slots(ctx, k, m["duration_min"], d0, 14, step=m["duration_min"] if m["duration_min"] >= 30 else 15)
        names = {u["id"]: f"{u['first_name']} {u['last_name'][:1]}." for u in db.all("SELECT id, first_name, last_name FROM crm_users")}
        out.sort(key=lambda x: x["start_at"])
        return {"items": [{**s, "kine": names.get(s["kine_id"], "")} for s in out[:120]]}

    @r.get("/motifs")
    def motifs(pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, Any]:
        known = db.scalar("SELECT COUNT(*) FROM crm_appointments WHERE patient_id = ? AND status = 'done'", (pt["id"],))
        rows = db.all("SELECT id, name, duration_min, kind, new_patients_only FROM crm_motifs WHERE online_bookable = 1 AND active = 1 ORDER BY name")
        kines = db.all("SELECT id, first_name, last_name, specialties FROM crm_users WHERE active = 1 AND role IN ('titulaire','kine','remplacant')")
        return {"items": [x for x in rows if not (x["new_patients_only"] and known)], "kines": kines}

    @r.post("/book")
    def book(body: BookBody, request: Request, pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, Any]:
        rate_limiter.check(f"book:{pt['id']}", limit=5, per_seconds=3600)
        if pt["booking_blocked"]:
            raise HTTPException(status_code=403, detail="La réservation en ligne est suspendue. Appelez le cabinet.")
        m = db.one("SELECT * FROM crm_motifs WHERE id = ? AND online_bookable = 1 AND active = 1", (body.motif_id,))
        if not m:
            raise HTTPException(status_code=404, detail="Motif non réservable.")
        start = ctx.parse_local(body.start_at)
        avail = free_slots(ctx, body.kine_id, m["duration_min"], start.date(), 1, step=5)
        if not any(s["start_at"] == ctx.iso(start) for s in avail):
            raise HTTPException(status_code=409, detail="Ce créneau vient d'être pris. Choisissez-en un autre.")
        upcoming = db.scalar("SELECT COUNT(*) FROM crm_appointments WHERE patient_id = ? AND start_at > ? AND status IN ('booked','confirmed')",
                             (pt["id"], ctx.iso(ctx.now())))
        if upcoming >= 10:
            raise HTTPException(status_code=409, detail="Vous avez déjà 10 rendez-vous à venir.")
        episode = db.scalar("SELECT id FROM crm_episodes WHERE patient_id = ? AND status = 'ouvert' ORDER BY opened_at DESC LIMIT 1", (pt["id"],))
        aid = new_id()
        with db.tx() as c:
            insert(c, "crm_appointments", {"id": aid, "patient_id": pt["id"], "kine_id": body.kine_id, "motif_id": m["id"], "episode_id": episode,
                                           "start_at": ctx.iso(start), "end_at": ctx.iso(start + timedelta(minutes=m["duration_min"])),
                                           "status": "booked", "source": "portail", "created_at": now_iso(), "updated_at": now_iso()})
        db.execute("UPDATE crm_waitlist SET status = 'place' WHERE patient_id = ? AND status IN ('attente','propose')", (pt["id"],))
        notify_users(ctx, [body.kine_id], "reservation", f"Nouvelle réservation en ligne : {pt['first_name']} {pt['last_name']} — {fr_datetime(ctx, ctx.iso(start))}", "/agenda")
        ctx.audit(request, None, "rdv_reserve_patient", "appointment", aid, actor="patient")
        return {"id": aid, "label": fr_datetime(ctx, ctx.iso(start))}

    @r.get("/code")
    def code(pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, Any]:
        """Code d'entrée visible seulement pendant sa fenêtre de validité."""
        now = ctx.now()
        rows = db.all("SELECT * FROM crm_access_codes WHERE patient_id = ? AND status = 'actif' ORDER BY valid_from", (pt["id"],))
        for row in rows:
            if _code_window_ok(ctx, row, now):
                return {"code": ctx.crypto.decrypt(row["code_enc"]), "valid_to": row["valid_to"], "valid_from": row["valid_from"]}
        nxt = db.one("SELECT start_at FROM crm_appointments WHERE patient_id = ? AND start_at > ? AND status IN ('booked','confirmed') ORDER BY start_at LIMIT 1",
                     (pt["id"], ctx.iso(now)))
        return {"code": None, "next_start_at": nxt["start_at"] if nxt else None, "lead_minutes": cabinet_settings(ctx)["code_lead_minutes"]}

    @r.get("/programs/{pid}")
    def program(pid: str, pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, Any]:
        prog = program_detail(ctx, pid)
        if not prog or prog["patient_id"] != pt["id"] or not prog["active"]:
            raise HTTPException(status_code=404, detail="Programme introuvable.")
        return prog

    @r.post("/programs/{pid}/log")
    def log(pid: str, body: LogBody, pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, bool]:
        prog = db.one("SELECT * FROM crm_programs WHERE id = ? AND patient_id = ? AND active = 1", (pid, pt["id"]))
        if not prog:
            raise HTTPException(status_code=404, detail="Programme introuvable.")
        today = ctx.today().isoformat()
        with db.tx() as c:
            c.execute("DELETE FROM crm_exercise_logs WHERE program_id = ? AND logged_on = ?", (pid, today))
            insert(c, "crm_exercise_logs", {"id": new_id(), "program_id": pid, "patient_id": pt["id"], "logged_on": today, "completed": 1 if body.completed else 0,
                                            "pain": body.pain, "comment": body.comment, "created_at": now_iso()})
        if body.pain is not None and body.pain >= prog["pain_alert_threshold"]:
            notify_users(ctx, [prog["created_by"]], "douleur", f"{pt['first_name']} {pt['last_name']} signale une douleur de {body.pain}/10 pendant ses exercices.",
                         f"/patients/{pt['id']}")
        return {"ok": True}

    # Le patient voit : ce que le cabinet a partagé, ce qu'il a déposé lui-même, et toutes ses ordonnances.
    VISIBLE = "(d.shared_with_patient = 1 OR d.source = 'patient' OR d.kind = 'ordonnance')"

    @r.get("/documents")
    def documents(pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, Any]:
        items = db.all(f"SELECT d.id, d.kind, d.filename, d.mime, d.size, d.source, d.validated, d.created_at FROM crm_documents d "
                       f"WHERE d.patient_id = ? AND {VISIBLE} ORDER BY d.created_at DESC", (pt["id"],))
        for it in items:
            it["mine"] = it.pop("source") == "patient"
            it["deletable"] = it["mine"] and not it["validated"]
        episodes = db.all("SELECT e.id, e.title, e.kind, e.prescription_date, e.sessions_prescribed, e.status, pr.name AS prescriber, "
                          "(SELECT COUNT(*) FROM crm_appointments a WHERE a.episode_id = e.id AND a.status = 'done') AS sessions_done "
                          "FROM crm_episodes e LEFT JOIN crm_prescribers pr ON pr.id = e.prescriber_id "
                          "WHERE e.patient_id = ? AND e.kind = 'prescription' ORDER BY e.opened_at DESC", (pt["id"],))
        return {"items": items, "prescriptions": episodes, "kinds": list(PATIENT_DOC_KINDS)}

    @r.post("/documents")
    async def upload_document(request: Request, file: UploadFile = File(...), kind: str = Form(default="autre"),
                              pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, Any]:
        if kind not in PATIENT_DOC_KINDS:
            raise HTTPException(status_code=422, detail="Type de document inconnu.")
        rate_limiter.check(f"portal-doc:{pt['id']}", limit=20, per_seconds=3600)
        info = await store_upload(ctx, file)
        if info["mime"] not in PATIENT_MIME:
            (ctx.cfg.upload_dir / info["stored_name"]).unlink(missing_ok=True)
            raise HTTPException(status_code=415, detail="Envoyez un PDF ou une photo (JPEG, PNG, WebP).")
        did = new_id()
        with db.tx() as c:
            insert(c, "crm_documents", {"id": did, "patient_id": pt["id"], "kind": kind, **info, "source": "patient",
                                        "validated": 0, "shared_with_patient": 1, "uploaded_by": None, "created_at": now_iso()})
        label = {"ordonnance": "une ordonnance", "mutuelle": "sa carte de mutuelle", "attestation_droits": "son attestation de droits",
                 "imagerie": "une imagerie", "compte_rendu": "un compte rendu"}.get(kind, "un document")
        notify_users(ctx, [pt["referent_id"]] if pt["referent_id"] else None, "document",
                     f"{pt['first_name']} {pt['last_name']} a déposé {label} depuis son espace patient (à vérifier).", f"/patients/{pt['id']}")
        if pt["referent_id"]:
            notify_users(ctx, None, "document", f"{pt['first_name']} {pt['last_name']} a déposé {label} (à vérifier).", f"/patients/{pt['id']}")
        ctx.audit(request, None, "document_depose_patient", "document", did, kind, actor=f"patient:{pt['id']}")
        return {"id": did, "filename": info["filename"], "kind": kind}

    @r.delete("/documents/{did}")
    def delete_document(did: str, pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, bool]:
        d = db.one("SELECT * FROM crm_documents WHERE id = ? AND patient_id = ? AND source = 'patient'", (did, pt["id"]))
        if not d:
            raise HTTPException(status_code=404, detail="Document introuvable.")
        if d["validated"]:
            raise HTTPException(status_code=409, detail="Ce document a déjà été vérifié par le cabinet : demandez-lui de le retirer.")
        with db.tx() as c:
            c.execute("DELETE FROM crm_documents WHERE id = ?", (did,))
        (ctx.cfg.upload_dir / d["stored_name"]).unlink(missing_ok=True)
        return {"ok": True}

    @r.get("/documents/{did}/file")
    def document_file(did: str, pt: dict[str, Any] = Depends(portal_patient)) -> FileResponse:
        d = db.one(f"SELECT d.* FROM crm_documents d WHERE d.id = ? AND d.patient_id = ? AND {VISIBLE}", (did, pt["id"]))
        if not d:
            raise HTTPException(status_code=404, detail="Document introuvable.")
        path = ctx.cfg.upload_dir / d["stored_name"]
        if not path.exists():
            raise HTTPException(status_code=404, detail="Fichier absent du serveur.")
        inline = d["mime"].startswith("image/") or d["mime"] == "application/pdf"
        return FileResponse(path, media_type=d["mime"], filename=d["filename"], content_disposition_type="inline" if inline else "attachment",
                            headers={"Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"})

    @r.get("/exercise-video/{did}")
    def exercise_video(did: str, pt: dict[str, Any] = Depends(portal_patient)) -> FileResponse:
        ok = db.scalar("SELECT 1 FROM crm_program_items i JOIN crm_programs g ON g.id = i.program_id JOIN crm_exercises e ON e.id = i.exercise_id "
                       "WHERE g.patient_id = ? AND e.video_doc_id = ? LIMIT 1", (pt["id"], did))
        d = db.one("SELECT * FROM crm_documents WHERE id = ?", (did,)) if ok else None
        if not d:
            raise HTTPException(status_code=404, detail="Vidéo introuvable.")
        return FileResponse(ctx.cfg.upload_dir / d["stored_name"], media_type=d["mime"])

    @r.get("/invoices")
    def invoices(pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, Any]:
        return {"items": db.all("SELECT id, number, kind, issued_on, total_cents, patient_cents, status FROM crm_invoices WHERE patient_id = ? "
                                "ORDER BY issued_on DESC", (pt["id"],))}

    @r.get("/invoices/{iid}/print", response_class=HTMLResponse)
    def invoice_print(iid: str, pt: dict[str, Any] = Depends(portal_patient)) -> HTMLResponse:
        inv = db.one("SELECT * FROM crm_invoices WHERE id = ? AND patient_id = ?", (iid, pt["id"]), ("lines",))
        if not inv:
            raise HTTPException(status_code=404, detail="Facture introuvable.")
        inv["simulation"] = ctx.cfg.billing_engine == "sandbox" and inv["kind"] == "fse"
        return HTMLResponse(render_invoice_html(ctx, inv), headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})

    @r.post("/review")
    def review(body: ReviewBody, pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, Any]:
        ep = db.scalar("SELECT e.id FROM crm_episodes e WHERE e.patient_id = ? AND e.status = 'clos' AND NOT EXISTS "
                       "(SELECT 1 FROM crm_reviews r WHERE r.episode_id = e.id) ORDER BY closed_at DESC LIMIT 1", (pt["id"],))
        with db.tx() as c:
            insert(c, "crm_reviews", {"id": new_id(), "patient_id": pt["id"], "episode_id": ep, "score": body.score, "comment": body.comment,
                                      "google_link_sent": 0, "created_at": now_iso()})
        if body.score <= 3:
            notify_users(ctx, None, "avis", f"Avis {body.score}/5 de {pt['first_name']} {pt['last_name']} : {body.comment[:150]}", f"/patients/{pt['id']}")
        link = cabinet_settings(ctx).get("google_review_url") or ctx.cfg.google_review_url
        return {"ok": True, "google_review_url": link if body.score >= 4 and link else None}

    @r.post("/message")
    def message(body: MessageBody, pt: dict[str, Any] = Depends(portal_patient)) -> dict[str, bool]:
        rate_limiter.check(f"portal-msg:{pt['id']}", limit=10, per_seconds=3600)
        from .notify import record_message
        record_message(ctx, phone=pt["phone"] or f"portail:{pt['id']}", patient_id=pt["id"], direction="in", body=body.body, author="patient", channel="portail")
        notify_users(ctx, [pt["referent_id"]] if pt["referent_id"] else None, "message", f"Message de {pt['first_name']} {pt['last_name']} (espace patient)",
                     f"/messagerie?phone={pt['phone']}")
        return {"ok": True}

    return r


def build_display_router(ctx: CrmContext) -> APIRouter:
    """Écran de la salle d'attente : aucune donnée de santé, prénom + initiale seulement quand le kiné appelle."""
    r = APIRouter()
    db = ctx.db

    @r.get("/display/{token}")
    def display(token: str, request: Request) -> dict[str, Any]:
        rate_limiter.check(f"display:{client_ip(request)}", limit=60, per_seconds=60)
        expected = db.get_setting("display_token", "")
        if not expected or not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
            raise HTTPException(status_code=404, detail="not found")
        cab = cabinet_settings(ctx)
        since = ctx.iso(ctx.now() - timedelta(minutes=3))
        called = db.all("SELECT p.first_name, substr(p.last_name,1,1) AS initial, u.first_name AS kine, r.name AS room, a.started_at "
                        "FROM crm_appointments a JOIN crm_patients p ON p.id = a.patient_id JOIN crm_users u ON u.id = a.kine_id "
                        "LEFT JOIN crm_rooms r ON r.id = a.room_id WHERE a.status = 'in_session' AND a.started_at >= ? ORDER BY a.started_at DESC LIMIT 3", (since,))
        s, e = ctx.day_bounds(ctx.today())
        delays = db.all("SELECT u.first_name AS kine, MAX(0, CAST((julianday(a.started_at) - julianday(a.start_at)) * 1440 AS INTEGER)) AS minutes "
                        "FROM crm_appointments a JOIN crm_users u ON u.id = a.kine_id WHERE a.started_at != '' AND a.start_at >= ? AND a.start_at < ? "
                        "GROUP BY a.kine_id HAVING a.started_at = MAX(a.started_at)", (s, e))
        return {"cabinet": cab["name"], "wifi": cab["wifi_info"], "called": called, "delays": delays, "now": ctx.iso(ctx.now())}

    @r.post("/display-token")
    def regenerate(request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        require_roles(p, "titulaire")
        tok = secrets.token_urlsafe(24)
        db.set_setting("display_token", tok)
        ctx.audit(request, p, "ecran_salle_lien_regenere", "settings", "display")
        return {"token": tok}

    @r.get("/display-token")
    def get_token(p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        require_roles(p, "titulaire")
        return {"token": db.get_setting("display_token", "")}

    return r

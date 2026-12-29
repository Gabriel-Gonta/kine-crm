"""Documents, signatures électroniques simples, bibliothèque d'exercices et programmes."""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import Field

from .context import CrmContext
from .db import insert, new_id, now_iso, update
from .notify import send_patient_message
from .routes_auth import Strict
from .security import Principal, assert_patient_access

DOC_KINDS = ("ordonnance", "mutuelle", "attestation_droits", "imagerie", "compte_rendu", "bilan", "consentement", "contrat", "facture_fournisseur", "video", "autre")
# Ce qu'un patient peut déposer lui-même depuis son espace (jamais de vidéo ni de relevé bancaire).
PATIENT_DOC_KINDS = ("ordonnance", "mutuelle", "attestation_droits", "imagerie", "compte_rendu", "autre")
PATIENT_MIME = {"application/pdf", "image/png", "image/jpeg", "image/webp"}
UNSAFE_SVG = re.compile(r"(<script|\son[a-z]+\s*=|javascript:|href|<foreignobject|<!entity|<!doctype)")
ALLOWED_MIME = {"application/pdf", "image/png", "image/jpeg", "image/webp", "video/mp4", "video/webm", "text/csv", "application/x-ofx"}


def sniff(head: bytes, filename: str) -> str:
    if head.startswith(b"%PDF"):
        return "application/pdf"
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[4:8] == b"ftyp":
        return "video/mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    lower = filename.lower()
    if lower.endswith(".csv") and b"\x00" not in head:
        return "text/csv"
    if (lower.endswith(".ofx") or lower.endswith(".qfx")) and b"\x00" not in head:
        return "application/x-ofx"
    return "application/octet-stream"


async def store_upload(ctx: CrmContext, upload: UploadFile) -> dict[str, Any]:
    limit = ctx.cfg.max_upload_mb * 1024 * 1024
    folder = ctx.cfg.upload_dir
    folder.mkdir(parents=True, exist_ok=True)
    stored = new_id()
    path = folder / stored
    digest = hashlib.sha256()
    size = 0
    head = b""
    with path.open("wb") as fh:
        while chunk := await upload.read(1024 * 256):
            if not head:
                head = chunk[:16]
            size += len(chunk)
            if size > limit:
                fh.close()
                path.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail=f"Fichier trop lourd ({ctx.cfg.max_upload_mb} Mo maximum).")
            digest.update(chunk)
            fh.write(chunk)
    name = Path(upload.filename or "document").name[:150]
    mime = sniff(head, name)
    if mime not in ALLOWED_MIME:
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=415, detail="Format non accepté (PDF, PNG, JPEG, WebP, MP4, WebM, CSV, OFX).")
    path.chmod(0o600)
    return {"stored_name": stored, "filename": name, "mime": mime, "size": size, "sha256": digest.hexdigest()}


class DocPatch(Strict):
    kind: Literal[DOC_KINDS] | None = None  # type: ignore[valid-type]
    validated: bool | None = None
    shared_with_patient: bool | None = None
    extracted: dict[str, Any] | None = None
    episode_id: str | None = None


class SignatureBody(Strict):
    patient_id: str
    subject: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=20000)
    signer_name: str = Field(min_length=1, max_length=120)
    signature_svg: str = Field(min_length=20, max_length=60000)


class ExerciseBody(Strict):
    title: str = Field(min_length=1, max_length=120)
    region: str = Field(default="", max_length=40)
    goal: str = Field(default="", max_length=60)
    level: int = Field(default=1, ge=1, le=5)
    duration_s: int = Field(default=30, ge=5, le=1800)
    equipment: str = Field(default="", max_length=120)
    instructions: str = Field(default="", max_length=4000)
    tags: list[str] = Field(default_factory=list, max_length=20)
    contraindications: list[str] = Field(default_factory=list, max_length=20)
    video_doc_id: str | None = None
    pose: dict[str, Any] = Field(default_factory=dict)


class ProgramItem(Strict):
    exercise_id: str
    sets: int = Field(default=3, ge=1, le=20)
    reps: str = Field(default="10", max_length=20)
    note: str = Field(default="", max_length=300)


class ProgramBody(Strict):
    patient_id: str
    episode_id: str | None = None
    name: str = Field(min_length=1, max_length=120)
    mode: Literal["maison", "salle"] = "maison"
    level: int = Field(default=1, ge=1, le=5)
    reminder_time: str = Field(default="19:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    pain_alert_threshold: int = Field(default=7, ge=1, le=10)
    items: list[ProgramItem] = Field(min_length=1, max_length=30)


class ProgramPatch(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    level: int | None = Field(default=None, ge=1, le=5)
    reminder_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    pain_alert_threshold: int | None = Field(default=None, ge=1, le=10)
    active: bool | None = None
    items: list[ProgramItem] | None = Field(default=None, max_length=30)


def program_detail(ctx: CrmContext, prog_id: str) -> dict[str, Any] | None:
    prog = ctx.db.one("SELECT * FROM crm_programs WHERE id = ?", (prog_id,))
    if not prog:
        return None
    prog["items"] = ctx.db.all(
        "SELECT i.*, e.title, e.region, e.instructions, e.duration_s, e.video_doc_id, e.pose, e.equipment FROM crm_program_items i "
        "JOIN crm_exercises e ON e.id = i.exercise_id WHERE i.program_id = ? ORDER BY i.position", (prog_id,), ("pose",))
    since = (ctx.today() - timedelta(days=13)).isoformat()
    prog["logs"] = ctx.db.all("SELECT logged_on, completed, pain, comment FROM crm_exercise_logs WHERE program_id = ? AND logged_on >= ? "
                              "ORDER BY logged_on", (prog_id, since))
    return prog


def build_router(ctx: CrmContext) -> APIRouter:
    r = APIRouter()
    db = ctx.db

    # ------------------------------------------------------------------ documents
    @r.post("/documents")
    async def upload_doc(request: Request, file: UploadFile = File(...), patient_id: str = Form(default=""),
                         kind: str = Form(default="autre"), episode_id: str = Form(default=""),
                         p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        if kind not in DOC_KINDS:
            raise HTTPException(status_code=422, detail="Type de document inconnu.")
        if patient_id:
            assert_patient_access(db, p, patient_id)
        info = await store_upload(ctx, file)
        did = new_id()
        with db.tx() as c:
            insert(c, "crm_documents", {"id": did, "patient_id": patient_id or None, "episode_id": episode_id or None, "kind": kind,
                                        **info, "source": "cabinet", "uploaded_by": p.id, "created_at": now_iso()})
        ctx.audit(request, p, "document_ajoute", "document", did, kind)
        return {"id": did, **{k: info[k] for k in ("filename", "mime", "size")}}

    def doc_or_404(did: str, p: Principal) -> dict[str, Any]:
        d = db.one("SELECT * FROM crm_documents WHERE id = ?", (did,))
        if not d:
            raise HTTPException(status_code=404, detail="Document introuvable.")
        if d["patient_id"]:
            assert_patient_access(db, p, d["patient_id"], clinical=d["kind"] in ("imagerie", "compte_rendu", "bilan"))
        return d

    @r.get("/documents/{did}/file")
    def download(did: str, request: Request, p: Principal = Depends(ctx.auth)) -> FileResponse:
        d = doc_or_404(did, p)
        path = ctx.cfg.upload_dir / d["stored_name"]
        if not path.exists():
            raise HTTPException(status_code=404, detail="Fichier absent du serveur.")
        ctx.audit(request, p, "document_ouvert", "document", did)
        inline = d["mime"].startswith(("image/", "video/")) or d["mime"] == "application/pdf"
        return FileResponse(path, media_type=d["mime"], filename=d["filename"],
                            content_disposition_type="inline" if inline else "attachment",
                            headers={"Content-Security-Policy": "default-src 'none'; img-src 'self'; media-src 'self'; style-src 'unsafe-inline'"})

    @r.patch("/documents/{did}")
    def patch_doc(did: str, body: DocPatch, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        doc_or_404(did, p)
        data = body.model_dump(exclude_unset=True)
        for k in ("validated", "shared_with_patient"):
            if k in data:
                data[k] = 1 if data[k] else 0
        with db.tx() as c:
            update(c, "crm_documents", did, data)
        ctx.audit(request, p, "document_modifie", "document", did)
        return {"ok": True}

    @r.get("/documents")
    def list_docs(kind: str = Query(default=""), unvalidated: bool = False, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        """Boîte de réception documents (ex. ordonnances reçues par WhatsApp à vérifier)."""
        sql = ("SELECT d.id, d.kind, d.filename, d.mime, d.size, d.source, d.validated, d.created_at, d.patient_id, "
               "p.first_name, p.last_name FROM crm_documents d LEFT JOIN crm_patients p ON p.id = d.patient_id WHERE 1=1")
        params: list[Any] = []
        if kind:
            sql += " AND d.kind = ?"
            params.append(kind)
        if unvalidated:
            sql += " AND d.validated = 0"
        rows = db.all(sql + " ORDER BY d.created_at DESC LIMIT 200", params)
        if p.role in ("kine", "remplacant"):
            from .security import accessible_patient_filter
            clause, cp = accessible_patient_filter(p)
            ok = {x["id"] for x in db.all(f"SELECT p.id FROM crm_patients p WHERE {clause}", cp)}
            rows = [x for x in rows if not x["patient_id"] or x["patient_id"] in ok]
        return {"items": rows}

    # ------------------------------------------------------------------ signatures
    @r.post("/signatures")
    def sign(body: SignatureBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        assert_patient_access(db, p, body.patient_id)
        svg = body.signature_svg.lower()
        if (not svg.lstrip().startswith("<svg") or UNSAFE_SVG.search(svg)
                or set(re.findall(r"<\s*([a-z]+)", svg)) - {"svg", "path", "polyline", "g"}):
            raise HTTPException(status_code=422, detail="Signature invalide.")
        sid = new_id()
        with db.tx() as c:
            insert(c, "crm_signatures", {"id": sid, "patient_id": body.patient_id, "user_id": p.id, "subject": body.subject,
                                         "body": body.body, "signer_name": body.signer_name, "signature_svg": body.signature_svg,
                                         "signed_at": now_iso(), "ip": request.headers.get("X-Real-IP", "")})
            if "consentement" in body.subject.lower() or "rgpd" in body.subject.lower():
                c.execute("UPDATE crm_patients SET data_consent_at = ? WHERE id = ? AND data_consent_at = ''", (now_iso(), body.patient_id))
        ctx.audit(request, p, "document_signe", "signature", sid, body.subject)
        return {"id": sid}

    @r.get("/signatures/{sid}")
    def get_signature(sid: str, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        s = db.one("SELECT * FROM crm_signatures WHERE id = ?", (sid,))
        if not s:
            raise HTTPException(status_code=404, detail="Introuvable.")
        assert_patient_access(db, p, s["patient_id"])
        return s

    # ------------------------------------------------------------------ exercices
    @r.get("/exercises")
    def list_exercises(q: str = Query(default="", max_length=80), region: str = Query(default=""),
                       p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        sql = "SELECT e.*, u.first_name AS validated_by_name FROM crm_exercises e LEFT JOIN crm_users u ON u.id = e.validated_by WHERE 1=1"
        params: list[Any] = []
        if q:
            sql += " AND (lower(e.title) LIKE ? OR lower(e.tags) LIKE ?)"
            params += [f"%{q.lower()}%"] * 2
        if region:
            sql += " AND e.region = ?"
            params.append(region)
        return {"items": db.all(sql + " ORDER BY e.region, e.title", params, ("tags", "contraindications", "pose"))}

    @r.post("/exercises")
    def create_exercise(body: ExerciseBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        if not p.is_clinical():
            raise HTTPException(status_code=403, detail="Réservé aux kinés.")
        eid = new_id()
        with db.tx() as c:
            insert(c, "crm_exercises", {"id": eid, **body.model_dump(), "created_by": p.id, "created_at": now_iso()})
        ctx.audit(request, p, "exercice_cree", "exercise", eid)
        return {"id": eid}

    @r.put("/exercises/{eid}")
    def update_exercise(eid: str, body: ExerciseBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        if not p.is_clinical():
            raise HTTPException(status_code=403, detail="Réservé aux kinés.")
        with db.tx() as c:
            if not update(c, "crm_exercises", eid, {**body.model_dump(), "validated_by": None}):
                raise HTTPException(status_code=404, detail="Introuvable.")
        return {"ok": True}

    @r.post("/exercises/{eid}/validate")
    def validate_exercise(eid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        if not p.is_clinical():
            raise HTTPException(status_code=403, detail="Réservé aux kinés.")
        db.execute("UPDATE crm_exercises SET validated_by = ? WHERE id = ?", (p.id, eid))
        ctx.audit(request, p, "exercice_valide", "exercise", eid)
        return {"ok": True}

    # ------------------------------------------------------------------ programmes
    def save_items(c: Any, prog_id: str, items: list[ProgramItem]) -> None:
        c.execute("DELETE FROM crm_program_items WHERE program_id = ?", (prog_id,))
        for i, it in enumerate(items):
            if not c.execute("SELECT 1 FROM crm_exercises WHERE id = ?", (it.exercise_id,)).fetchone():
                raise HTTPException(status_code=404, detail="Exercice introuvable.")
            insert(c, "crm_program_items", {"id": new_id(), "program_id": prog_id, "position": i, **it.model_dump()})

    @r.post("/programs")
    def create_program(body: ProgramBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        if not p.is_clinical():
            raise HTTPException(status_code=403, detail="Réservé aux kinés.")
        assert_patient_access(db, p, body.patient_id)
        unvalidated = [it.exercise_id for it in body.items if not db.scalar("SELECT validated_by FROM crm_exercises WHERE id = ?", (it.exercise_id,))]
        if unvalidated:
            raise HTTPException(status_code=409, detail="Un exercice doit être validé par un kiné avant d'être prescrit.")
        pid = new_id()
        with db.tx() as c:
            insert(c, "crm_programs", {"id": pid, "patient_id": body.patient_id, "episode_id": body.episode_id, "name": body.name,
                                       "mode": body.mode, "level": body.level, "reminder_time": body.reminder_time,
                                       "pain_alert_threshold": body.pain_alert_threshold, "active": 1, "created_by": p.id, "created_at": now_iso()})
            save_items(c, pid, body.items)
        ctx.audit(request, p, "programme_cree", "program", pid)
        return {"id": pid}

    @r.get("/programs/{pid}")
    def get_program(pid: str, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        prog = program_detail(ctx, pid)
        if not prog:
            raise HTTPException(status_code=404, detail="Introuvable.")
        assert_patient_access(db, p, prog["patient_id"])
        return prog

    @r.patch("/programs/{pid}")
    def patch_program(pid: str, body: ProgramPatch, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        prog = db.one("SELECT * FROM crm_programs WHERE id = ?", (pid,))
        if not prog or not p.is_clinical():
            raise HTTPException(status_code=404, detail="Introuvable.")
        assert_patient_access(db, p, prog["patient_id"])
        data = body.model_dump(exclude_unset=True, exclude={"items"})
        if "active" in data:
            data["active"] = 1 if data["active"] else 0
        with db.tx() as c:
            update(c, "crm_programs", pid, data)
            if body.items is not None:
                save_items(c, pid, body.items)
        ctx.audit(request, p, "programme_modifie", "program", pid)
        return {"ok": True}

    @r.post("/programs/{pid}/send")
    def send_program(pid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        prog = db.one("SELECT g.*, pt.phone, pt.first_name, pt.email FROM crm_programs g JOIN crm_patients pt ON pt.id = g.patient_id WHERE g.id = ?", (pid,))
        if not prog:
            raise HTTPException(status_code=404, detail="Introuvable.")
        assert_patient_access(db, p, prog["patient_id"])
        res = send_patient_message(ctx, phone=prog["phone"], email=prog["email"], author="cabinet", user_id=p.id,
                                   subject="Vos exercices",
                                   body=f"Bonjour {prog['first_name']}, votre programme « {prog['name']} » est prêt. "
                                        f"Ouvrez-le ici pour voir les vidéos et cocher vos séances : {ctx.cfg.portal_base_url}")
        db.execute("UPDATE crm_programs SET sent_at = ? WHERE id = ?", (now_iso(), pid))
        ctx.audit(request, p, "programme_envoye", "program", pid)
        return res

    return r

"""Soins : prescripteurs, épisodes, séances, mesures, bilans, courriers, protocoles, brief IA."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field

from . import ai
from .context import CrmContext
from .db import insert, new_id, now_iso, update
from .routes_auth import Strict
from .security import Principal, assert_patient_access


class PrescriberBody(Strict):
    name: str = Field(min_length=1, max_length=120)
    rpps: str = Field(default="", max_length=11, pattern=r"^\d{0,11}$")
    specialty: str = Field(default="", max_length=80)
    phone: str = Field(default="", max_length=30)
    email: str = Field(default="", max_length=120)
    mssante: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=1000)


class EpisodeCreate(Strict):
    patient_id: str
    kine_id: str | None = None
    title: str = Field(min_length=1, max_length=160)
    region: str = Field(default="", max_length=60)
    kind: Literal["prescription", "acces_direct", "hors_nomenclature"] = "prescription"
    prescriber_id: str | None = None
    prescription_date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    sessions_prescribed: int = Field(default=0, ge=0, le=200)
    at_home: bool = False
    protocol_id: str | None = None
    protocol_start: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    surgery_date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")


class EpisodePatch(Strict):
    kine_id: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=160)
    region: str | None = Field(default=None, max_length=60)
    prescriber_id: str | None = None
    prescription_date: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    sessions_prescribed: int | None = Field(default=None, ge=0, le=200)
    at_home: bool | None = None
    status: Literal["ouvert", "clos", "abandonne"] | None = None
    protocol_id: str | None = None
    protocol_start: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    surgery_date: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")


class TreatmentBody(Strict):
    appointment_id: str | None = None
    episode_id: str | None = None
    patient_id: str
    pain_before: int | None = Field(default=None, ge=0, le=10)
    pain_after: int | None = Field(default=None, ge=0, le=10)
    techniques: list[str] = Field(default_factory=list, max_length=30)
    note: str = Field(default="", max_length=20000)
    measures: dict[str, float] = Field(default_factory=dict, max_length=30)
    validate_now: bool = False


class TreatmentPatch(Strict):
    pain_before: int | None = Field(default=None, ge=0, le=10)
    pain_after: int | None = Field(default=None, ge=0, le=10)
    techniques: list[str] | None = Field(default=None, max_length=30)
    note: str | None = Field(default=None, max_length=20000)
    measures: dict[str, float] | None = Field(default=None, max_length=30)


class AddendumBody(Strict):
    text: str = Field(min_length=1, max_length=5000)


class MeasureBody(Strict):
    patient_id: str
    episode_id: str | None = None
    measured_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    kind: str = Field(min_length=1, max_length=60)
    value: float
    unit: str = Field(default="", max_length=15)


class BilanBody(Strict):
    episode_id: str
    kind: Literal["initial", "intermediaire", "final"]
    template: str = Field(default="general", max_length=40)
    content: dict[str, Any] = Field(default_factory=dict)


class BilanPatch(Strict):
    content: dict[str, Any] | None = None
    validate_now: bool = False


class ReportPatch(Strict):
    body: str | None = Field(default=None, max_length=20000)
    recipient: str | None = Field(default=None, max_length=200)
    status: Literal["brouillon", "valide"] | None = None


class ProtocolBody(Strict):
    name: str = Field(min_length=1, max_length=120)
    region: str = Field(default="", max_length=60)
    weeks: int = Field(default=12, ge=1, le=104)
    milestones: list[dict[str, Any]] = Field(default_factory=list, max_length=60)


class DictationBody(Strict):
    text: str = Field(min_length=1, max_length=10000)


class PrescriptionTextBody(Strict):
    text: str = Field(min_length=1, max_length=20000)


BILAN_TEMPLATES = {
    "general": ["motif", "antecedents", "douleur", "examen", "tests", "objectifs", "plan"],
    "lombalgie": ["motif", "drapeaux_rouges", "douleur", "schober", "distance_doigts_sol", "lasegue", "oswestry", "objectifs", "plan"],
    "genou_lca": ["motif", "date_chirurgie", "douleur", "flexion", "extension", "epanchement", "quadriceps", "ikdc", "objectifs", "plan"],
    "epaule": ["motif", "douleur", "elevation", "rotation_externe", "rotation_interne", "tests_conflit", "dash", "objectifs", "plan"],
    "cheville": ["motif", "douleur", "flexion_dorsale", "appui_unipodal", "faam", "objectifs", "plan"],
    "cervicalgie": ["motif", "drapeaux_rouges", "douleur", "rotations", "ndi", "objectifs", "plan"],
    "neuro": ["motif", "autonomie", "equilibre_berg", "marche", "objectifs", "plan"],
    "perinee": ["motif", "antecedents", "testing", "questionnaire", "objectifs", "plan"],
}


def build_router(ctx: CrmContext) -> APIRouter:
    r = APIRouter()
    db = ctx.db

    def clinical(p: Principal) -> None:
        if not p.is_clinical():
            raise HTTPException(status_code=403, detail="Les données de soin sont réservées aux kinés.")

    def episode_or_404(eid: str, p: Principal) -> dict[str, Any]:
        ep = db.one("SELECT * FROM crm_episodes WHERE id = ?", (eid,))
        if not ep:
            raise HTTPException(status_code=404, detail="Prise en charge introuvable.")
        assert_patient_access(db, p, ep["patient_id"])
        return ep

    # ------------------------------------------------------------------ prescripteurs
    @r.get("/prescribers")
    def list_prescribers(q: str = Query(default="", max_length=80), p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        like = f"%{q.lower()}%"
        return {"items": db.all("SELECT pr.*, (SELECT COUNT(*) FROM crm_episodes e WHERE e.prescriber_id = pr.id) AS episodes, "
                                "(SELECT MAX(opened_at) FROM crm_episodes e WHERE e.prescriber_id = pr.id) AS last_episode "
                                "FROM crm_prescribers pr WHERE lower(pr.name) LIKE ? OR pr.rpps LIKE ? ORDER BY episodes DESC, name LIMIT 200",
                                (like, like))}

    @r.post("/prescribers")
    def create_prescriber(body: PrescriberBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        if body.rpps:
            existing = db.scalar("SELECT id FROM crm_prescribers WHERE rpps = ?", (body.rpps,))
            if existing:
                return {"id": existing}
        pid = new_id()
        with db.tx() as c:
            insert(c, "crm_prescribers", {"id": pid, **body.model_dump(), "created_at": now_iso()})
        ctx.audit(request, p, "prescripteur_cree", "prescriber", pid)
        return {"id": pid}

    @r.put("/prescribers/{pid}")
    def update_prescriber(pid: str, body: PrescriberBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        with db.tx() as c:
            if not update(c, "crm_prescribers", pid, body.model_dump()):
                raise HTTPException(status_code=404, detail="Introuvable.")
        return {"ok": True}

    # ------------------------------------------------------------------ épisodes
    @r.post("/episodes")
    def create_episode(body: EpisodeCreate, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        assert_patient_access(db, p, body.patient_id)
        if body.kind == "acces_direct" and body.sessions_prescribed > 8:
            raise HTTPException(status_code=422, detail="En accès direct, 8 séances maximum sans diagnostic médical.")
        eid = new_id()
        data = body.model_dump()
        data["at_home"] = 1 if data["at_home"] else 0
        data["kine_id"] = data["kine_id"] or (p.id if p.is_clinical() else None)
        with db.tx() as c:
            insert(c, "crm_episodes", {"id": eid, **data, "status": "ouvert", "opened_at": now_iso()})
        ctx.audit(request, p, "episode_cree", "episode", eid)
        return {"id": eid}

    @r.get("/episodes/{eid}")
    def get_episode(eid: str, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        ep = episode_or_404(eid, p)
        ep["sessions_done"] = db.scalar("SELECT COUNT(*) FROM crm_appointments WHERE episode_id = ? AND status = 'done'", (eid,))
        ep["sessions_planned"] = db.scalar("SELECT COUNT(*) FROM crm_appointments WHERE episode_id = ? AND status IN ('booked','confirmed')", (eid,))
        ep["prescriber"] = db.one("SELECT * FROM crm_prescribers WHERE id = ?", (ep["prescriber_id"],)) if ep["prescriber_id"] else None
        ep["protocol"] = db.one("SELECT * FROM crm_protocols WHERE id = ?", (ep["protocol_id"],), ("milestones",)) if ep["protocol_id"] else None
        if ep["protocol"] and ep["protocol_start"]:
            ep["protocol_week"] = max(0, (ctx.today() - date.fromisoformat(ep["protocol_start"])).days // 7 + 1)
        if p.is_clinical():
            ep["treatments"] = db.all("SELECT t.*, u.first_name AS kine_first_name FROM crm_treatments t JOIN crm_users u ON u.id = t.kine_id "
                                      "WHERE t.episode_id = ? ORDER BY performed_on DESC", (eid,), ("techniques", "measures"))
            ep["bilans"] = db.all("SELECT * FROM crm_bilans WHERE episode_id = ? ORDER BY created_at", (eid,), ("content",))
            ep["reports"] = db.all("SELECT * FROM crm_reports WHERE episode_id = ? ORDER BY created_at DESC", (eid,))
            ep["measures"] = db.all("SELECT * FROM crm_measures WHERE episode_id = ? ORDER BY measured_on", (eid,))
        return ep

    @r.patch("/episodes/{eid}")
    def patch_episode(eid: str, body: EpisodePatch, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        ep = episode_or_404(eid, p)
        data = body.model_dump(exclude_unset=True)
        if ep["kind"] == "acces_direct" and (data.get("sessions_prescribed") or 0) > 8:
            raise HTTPException(status_code=422, detail="En accès direct, 8 séances maximum sans diagnostic médical.")
        if "at_home" in data:
            data["at_home"] = 1 if data["at_home"] else 0
        if data.get("status") in ("clos", "abandonne") and ep["status"] == "ouvert":
            data["closed_at"] = now_iso()
        with db.tx() as c:
            update(c, "crm_episodes", eid, data)
        ctx.audit(request, p, "episode_modifie", "episode", eid, ",".join(data))
        if data.get("status") == "clos":
            pt = db.one("SELECT phone, first_name FROM crm_patients WHERE id = ?", (ep["patient_id"],))
            if pt and pt["phone"]:
                from .notify import send_patient_message
                send_patient_message(ctx, phone=pt["phone"], author="cabinet",
                                     body=f"Bonjour {pt['first_name']}, votre prise en charge est terminée. Pouvez-vous noter votre expérience de 1 à 5 ? "
                                          f"Ça prend 10 secondes : {ctx.cfg.portal_base_url}")
        return get_episode(eid, p)

    # ------------------------------------------------------------------ séances (comptes rendus)
    @r.post("/treatments")
    def create_treatment(body: TreatmentBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        clinical(p)
        assert_patient_access(db, p, body.patient_id)
        performed = ctx.iso(ctx.now())
        episode_id = body.episode_id
        if body.appointment_id:
            a = db.one("SELECT * FROM crm_appointments WHERE id = ? AND patient_id = ?", (body.appointment_id, body.patient_id))
            if not a:
                raise HTTPException(status_code=404, detail="Rendez-vous introuvable.")
            performed = a["start_at"]
            episode_id = episode_id or a["episode_id"]
            existing = db.scalar("SELECT id FROM crm_treatments WHERE appointment_id = ?", (body.appointment_id,))
            if existing:
                raise HTTPException(status_code=409, detail={"message": "Un compte rendu existe déjà pour cette séance.", "id": existing})
        tid = new_id()
        with db.tx() as c:
            insert(c, "crm_treatments", {
                "id": tid, "appointment_id": body.appointment_id, "episode_id": episode_id, "patient_id": body.patient_id,
                "kine_id": p.id, "performed_on": performed, "pain_before": body.pain_before, "pain_after": body.pain_after,
                "techniques": body.techniques, "note": body.note, "measures": body.measures,
                "note_status": "valide" if body.validate_now else "brouillon", "created_at": now_iso(), "updated_at": now_iso(),
            })
            for k, v in body.measures.items():
                insert(c, "crm_measures", {"id": new_id(), "patient_id": body.patient_id, "episode_id": episode_id,
                                           "measured_on": performed[:10], "kind": k[:60], "value": v, "unit": ""})
        ctx.audit(request, p, "seance_note_creee", "treatment", tid)
        return {"id": tid}

    @r.patch("/treatments/{tid}")
    def patch_treatment(tid: str, body: TreatmentPatch, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        clinical(p)
        t = db.one("SELECT * FROM crm_treatments WHERE id = ?", (tid,))
        if not t:
            raise HTTPException(status_code=404, detail="Introuvable.")
        assert_patient_access(db, p, t["patient_id"])
        if t["note_status"] == "valide":
            raise HTTPException(status_code=409, detail="Note validée : ajoutez un complément daté au lieu de la modifier.")
        if t["kine_id"] != p.id and p.role != "titulaire":
            raise HTTPException(status_code=403, detail="Seul l'auteur peut modifier ce brouillon.")
        data = body.model_dump(exclude_unset=True)
        data["updated_at"] = now_iso()
        with db.tx() as c:
            update(c, "crm_treatments", tid, data)
        ctx.audit(request, p, "seance_note_modifiee", "treatment", tid)
        return {"ok": True}

    @r.post("/treatments/{tid}/validate")
    def validate_treatment(tid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        clinical(p)
        t = db.one("SELECT * FROM crm_treatments WHERE id = ?", (tid,))
        if not t or (t["kine_id"] != p.id and p.role != "titulaire"):
            raise HTTPException(status_code=404, detail="Introuvable.")
        db.execute("UPDATE crm_treatments SET note_status = 'valide', updated_at = ? WHERE id = ?", (now_iso(), tid))
        ctx.audit(request, p, "seance_note_validee", "treatment", tid)
        return {"ok": True}

    @r.post("/treatments/{tid}/addendum")
    def addendum(tid: str, body: AddendumBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        clinical(p)
        t = db.one("SELECT * FROM crm_treatments WHERE id = ?", (tid,))
        if not t:
            raise HTTPException(status_code=404, detail="Introuvable.")
        assert_patient_access(db, p, t["patient_id"])
        stamp = f"\n\n— Complément du {ctx.now().strftime('%d/%m/%Y %H:%M')} par {p.name} :\n{body.text}"
        db.execute("UPDATE crm_treatments SET note = note || ?, updated_at = ? WHERE id = ?", (stamp, now_iso(), tid))
        ctx.audit(request, p, "seance_complement", "treatment", tid)
        return {"ok": True}

    @r.get("/treatments/drafts")
    def my_drafts(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        clinical(p)
        return {"items": db.all("SELECT t.id, t.performed_on, t.patient_id, p.first_name, p.last_name FROM crm_treatments t "
                                "JOIN crm_patients p ON p.id = t.patient_id WHERE t.kine_id = ? AND t.note_status = 'brouillon' "
                                "ORDER BY performed_on", (p.id,))}

    @r.post("/ai/structure-note")
    def structure(body: DictationBody, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        clinical(p)
        return ai.structure_note(ctx, body.text)

    # ------------------------------------------------------------------ brief avant séance
    @r.get("/appointments/{aid}/brief")
    def brief(aid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        clinical(p)
        a = db.one("SELECT * FROM crm_appointments WHERE id = ?", (aid,))
        if not a or not a["patient_id"]:
            raise HTTPException(status_code=404, detail="Rendez-vous introuvable.")
        pt = assert_patient_access(db, p, a["patient_id"])
        ep = db.one("SELECT * FROM crm_episodes WHERE id = ?", (a["episode_id"],)) if a["episode_id"] else \
            db.one("SELECT * FROM crm_episodes WHERE patient_id = ? AND status = 'ouvert' ORDER BY opened_at DESC LIMIT 1", (a["patient_id"],))
        last = db.one("SELECT performed_on, pain_before, pain_after, techniques, note FROM crm_treatments WHERE patient_id = ? "
                      "ORDER BY performed_on DESC LIMIT 1", (a["patient_id"],))
        since = (ctx.today() - timedelta(days=7)).isoformat()
        logs = db.all("SELECT logged_on, completed, pain, comment FROM crm_exercise_logs WHERE patient_id = ? AND logged_on > ?", (a["patient_id"], since))
        n_done = db.scalar("SELECT COUNT(*) FROM crm_appointments WHERE episode_id = ? AND status = 'done'", (ep["id"],)) if ep else 0
        adherence_v = round(100 * len({x["logged_on"] for x in logs if x["completed"]}) / 7) if logs else None
        messages = db.all("SELECT body FROM crm_messages WHERE patient_id = ? AND direction = 'in' ORDER BY created_at DESC LIMIT 5", (a["patient_id"],))
        data = {"episode": ep["title"] if ep else "", "session_index": n_done + 1, "sessions_prescribed": ep["sessions_prescribed"] if ep else None,
                "last_treatment": last, "adherence": adherence_v, "exercise_comments": [x["comment"] for x in logs if x["comment"]][:5],
                "max_pain_home": max([x["pain"] or 0 for x in logs], default=None), "contraindications": pt["contraindications"],
                "recent_messages": [m["body"][:200] for m in messages]}
        out = ai.patient_brief(ctx, data)
        ctx.audit(request, p, "brief_genere", "appointment", aid)
        return {**out, "data": data}

    # ------------------------------------------------------------------ mesures
    @r.post("/measures")
    def add_measure(body: MeasureBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        clinical(p)
        assert_patient_access(db, p, body.patient_id)
        mid = new_id()
        with db.tx() as c:
            insert(c, "crm_measures", {"id": mid, **body.model_dump()})
        return {"id": mid}

    # ------------------------------------------------------------------ bilans
    @r.get("/bilan-templates")
    def templates(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return {"items": BILAN_TEMPLATES}

    @r.post("/bilans")
    def create_bilan(body: BilanBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        clinical(p)
        episode_or_404(body.episode_id, p)
        bid = new_id()
        content = body.content or {k: "" for k in BILAN_TEMPLATES.get(body.template, BILAN_TEMPLATES["general"])}
        with db.tx() as c:
            insert(c, "crm_bilans", {"id": bid, "episode_id": body.episode_id, "kind": body.kind, "template": body.template,
                                     "content": content, "status": "brouillon", "author_id": p.id, "created_at": now_iso(), "updated_at": now_iso()})
        ctx.audit(request, p, "bilan_cree", "bilan", bid)
        return {"id": bid}

    @r.patch("/bilans/{bid}")
    def patch_bilan(bid: str, body: BilanPatch, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        clinical(p)
        b = db.one("SELECT * FROM crm_bilans WHERE id = ?", (bid,))
        if not b:
            raise HTTPException(status_code=404, detail="Introuvable.")
        episode_or_404(b["episode_id"], p)
        if b["status"] == "valide":
            raise HTTPException(status_code=409, detail="Bilan validé, non modifiable.")
        data: dict[str, Any] = {"updated_at": now_iso()}
        if body.content is not None:
            data["content"] = body.content
        if body.validate_now:
            data["status"] = "valide"
        with db.tx() as c:
            update(c, "crm_bilans", bid, data)
        ctx.audit(request, p, "bilan_valide" if body.validate_now else "bilan_modifie", "bilan", bid)
        return {"ok": True}

    # ------------------------------------------------------------------ courriers au prescripteur
    @r.post("/episodes/{eid}/report")
    def draft_report(eid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        clinical(p)
        ep = episode_or_404(eid, p)
        pt = db.one("SELECT first_name, last_name, birth_date FROM crm_patients WHERE id = ?", (ep["patient_id"],))
        tr = db.all("SELECT performed_on, pain_before, pain_after, techniques FROM crm_treatments WHERE episode_id = ? ORDER BY performed_on", (eid,))
        pr = db.one("SELECT name FROM crm_prescribers WHERE id = ?", (ep["prescriber_id"],)) if ep["prescriber_id"] else None
        data = {"patient": f"{pt['first_name']} {pt['last_name']}", "title": ep["title"], "region": ep["region"],
                "sessions_done": len(tr), "pain_first": tr[0]["pain_before"] if tr else None, "pain_last": tr[-1]["pain_after"] if tr else None,
                "measures": db.all("SELECT measured_on, kind, value, unit FROM crm_measures WHERE episode_id = ? ORDER BY measured_on", (eid,)),
                "prescriber": pr["name"] if pr else ""}
        body = ai.draft_report(ctx, data)
        rid = new_id()
        with db.tx() as c:
            insert(c, "crm_reports", {"id": rid, "episode_id": eid, "recipient": pr["name"] if pr else "", "body": body,
                                      "status": "brouillon", "ai_draft": 1 if ai.ai_available(ctx) else 0, "author_id": p.id, "created_at": now_iso()})
        ctx.audit(request, p, "courrier_brouillon", "report", rid)
        return {"id": rid, "body": body}

    @r.patch("/reports/{rid}")
    def patch_report(rid: str, body: ReportPatch, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        clinical(p)
        rep = db.one("SELECT * FROM crm_reports WHERE id = ?", (rid,))
        if not rep:
            raise HTTPException(status_code=404, detail="Introuvable.")
        episode_or_404(rep["episode_id"], p)
        if rep["status"] == "envoye":
            raise HTTPException(status_code=409, detail="Courrier déjà envoyé.")
        with db.tx() as c:
            update(c, "crm_reports", rid, body.model_dump(exclude_unset=True))
        ctx.audit(request, p, "courrier_modifie", "report", rid)
        return {"ok": True}

    @r.post("/reports/{rid}/send")
    def send_report(rid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        """Envoi par e-mail Brevo au prescripteur. MSSanté nécessite un raccordement à part (adaptateur prévu)."""
        clinical(p)
        rep = db.one("SELECT * FROM crm_reports WHERE id = ?", (rid,))
        if not rep:
            raise HTTPException(status_code=404, detail="Introuvable.")
        ep = episode_or_404(rep["episode_id"], p)
        if rep["status"] != "valide":
            raise HTTPException(status_code=409, detail="Validez le courrier avant de l'envoyer.")
        pr = db.one("SELECT * FROM crm_prescribers WHERE id = ?", (ep["prescriber_id"],)) if ep["prescriber_id"] else None
        if not pr or not (pr["mssante"] or pr["email"]):
            raise HTTPException(status_code=400, detail="Le prescripteur n'a ni adresse MSSanté ni e-mail.")
        from .. import brevo
        from .routes_auth import cabinet_settings
        cab = cabinet_settings(ctx)
        if pr["mssante"]:
            raise HTTPException(status_code=501, detail="Envoi MSSanté : raccordement à un opérateur MSSanté requis. "
                                                        "Retirez l'adresse MSSanté pour envoyer par e-mail ou imprimez le courrier.")
        if not ctx.legacy.brevo_api_key or not cab["email_from"]:
            raise HTTPException(status_code=400, detail="E-mail non configuré (clé Brevo et expéditeur).")
        brevo.send_transactional_email(api_key=ctx.legacy.brevo_api_key, sender_email=cab["email_from"], sender_name=cab["name"],
                                       to_email=pr["email"], subject=f"Compte rendu de kinésithérapie — {ep['title']}", text_content=rep["body"])
        db.execute("UPDATE crm_reports SET status = 'envoye', sent_at = ? WHERE id = ?", (now_iso(), rid))
        ctx.audit(request, p, "courrier_envoye", "report", rid, pr["email"])
        return {"sent": True}

    # ------------------------------------------------------------------ protocoles
    @r.get("/protocols")
    def list_protocols(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return {"items": db.all("SELECT * FROM crm_protocols ORDER BY name", (), ("milestones",))}

    @r.post("/protocols")
    def create_protocol(body: ProtocolBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        clinical(p)
        pid = new_id()
        with db.tx() as c:
            insert(c, "crm_protocols", {"id": pid, **body.model_dump(), "created_by": p.id, "created_at": now_iso()})
        ctx.audit(request, p, "protocole_cree", "protocol", pid)
        return {"id": pid}

    @r.put("/protocols/{pid}")
    def update_protocol(pid: str, body: ProtocolBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        clinical(p)
        with db.tx() as c:
            if not update(c, "crm_protocols", pid, body.model_dump()):
                raise HTTPException(status_code=404, detail="Introuvable.")
        return {"ok": True}

    # ------------------------------------------------------------------ ordonnance (lecture IA)
    @r.post("/ai/read-prescription")
    def read_prescription(body: PrescriptionTextBody, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return ai.read_prescription(ctx, body.text)

    return r

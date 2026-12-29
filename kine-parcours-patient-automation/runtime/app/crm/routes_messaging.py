"""Messagerie unifiée : conversations WhatsApp, envoi manuel, résumé IA, escalades, réponses types, campagnes."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field

from . import ai
from .context import CrmContext, normalize_phone
from .db import insert, new_id, now_iso, update
from .notify import notify_users, record_message, send_patient_message
from .routes_auth import Strict, cabinet_settings
from .security import Principal, accessible_patient_filter, rate_limiter, require_roles

ESCALATION_SLA_HOURS = {"urgent": 1, "normal": 4, "info": 24}


class SendBody(Strict):
    body: str = Field(min_length=1, max_length=4000)
    channel: Literal["whatsapp", "sms", "email"] = "whatsapp"
    translate: bool = False


class NoteBody(Strict):
    body: str = Field(min_length=1, max_length=4000)


class ConvPatch(Strict):
    ai_paused: bool | None = None
    assigned_to: str | None = None
    mark_read: bool | None = None


class EscalationBody(Strict):
    phone: str = Field(max_length=30)
    level: Literal["urgent", "normal", "info"] = "normal"
    reason: str = Field(default="", max_length=500)
    assigned_to: str | None = None


class EscalationPatch(Strict):
    status: Literal["ouverte", "en_cours", "attente_patient", "resolue"] | None = None
    assigned_to: str | None = None
    level: Literal["urgent", "normal", "info"] | None = None


class QuickReplyBody(Strict):
    label: str = Field(min_length=1, max_length=60)
    body: str = Field(min_length=1, max_length=2000)
    position: int = Field(default=0, ge=0, le=999)


class CampaignBody(Strict):
    name: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=1500)
    audience: dict[str, Any] = Field(default_factory=dict)


def ensure_escalation(ctx: CrmContext, phone: str, level: str, reason: str) -> str:
    existing = ctx.db.scalar("SELECT id FROM crm_escalations WHERE phone = ? AND status != 'resolue'", (phone,))
    if existing:
        return existing
    eid = new_id()
    patient_id = ctx.db.scalar("SELECT id FROM crm_patients WHERE phone = ? AND archived = 0 LIMIT 1", (phone,))
    referent = ctx.db.scalar("SELECT referent_id FROM crm_patients WHERE id = ?", (patient_id,)) if patient_id else None
    due = ctx.now() + timedelta(hours=ESCALATION_SLA_HOURS[level])
    with ctx.db.tx() as c:
        insert(c, "crm_escalations", {"id": eid, "phone": phone, "patient_id": patient_id, "level": level, "reason": reason[:500],
                                      "status": "ouverte", "assigned_to": referent, "due_at": ctx.iso(due), "opened_at": now_iso()})
    notify_users(ctx, [referent] if referent else None, "escalade", f"Escalade {level} : {reason[:120]}", f"/messagerie?phone={phone}")
    return eid


def build_router(ctx: CrmContext) -> APIRouter:
    r = APIRouter()
    db = ctx.db

    def can_see_phone(p: Principal, phone: str) -> dict[str, Any] | None:
        """Le secrétariat et le titulaire voient tout ; un kiné voit les conversations de ses patients et les inconnus."""
        pt = db.one("SELECT * FROM crm_patients WHERE phone = ? AND archived = 0 LIMIT 1", (phone,))
        if p.role in ("titulaire", "secretariat") or not pt:
            return pt
        clause, params = accessible_patient_filter(p)
        if not db.scalar(f"SELECT 1 FROM crm_patients p WHERE p.id = ? AND {clause}", (pt["id"], *params)):
            raise HTTPException(status_code=404, detail="Conversation introuvable.")
        return pt

    def thread(phone: str, limit: int = 300) -> list[dict[str, Any]]:
        rows = db.all("SELECT m.*, u.first_name AS user_first_name FROM crm_messages m LEFT JOIN crm_users u ON u.id = m.user_id "
                      "WHERE m.phone = ? ORDER BY m.created_at DESC LIMIT ?", (phone, limit))
        return list(reversed(rows))

    @r.get("/conversations")
    def conversations(filter: Literal["toutes", "non_lues", "escalades", "ia_en_pause", "a_moi"] = "toutes",
                      q: str = Query(default="", max_length=80), p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        rows = db.all(
            "SELECT c.*, p.first_name, p.last_name, p.id AS pid, "
            "(SELECT body FROM crm_messages m WHERE m.phone = c.phone ORDER BY created_at DESC LIMIT 1) AS last_body, "
            "(SELECT direction FROM crm_messages m WHERE m.phone = c.phone ORDER BY created_at DESC LIMIT 1) AS last_direction, "
            "(SELECT MAX(created_at) FROM crm_messages m WHERE m.phone = c.phone) AS last_at, "
            "(SELECT COUNT(*) FROM crm_messages m WHERE m.phone = c.phone AND m.direction = 'in' AND m.created_at > c.last_read_at) AS unread, "
            "(SELECT level FROM crm_escalations e WHERE e.phone = c.phone AND e.status != 'resolue' LIMIT 1) AS escalation_level, "
            "(SELECT id FROM crm_escalations e WHERE e.phone = c.phone AND e.status != 'resolue' LIMIT 1) AS escalation_id "
            "FROM crm_conversations c LEFT JOIN crm_patients p ON p.id = c.patient_id ORDER BY last_at DESC LIMIT 500")
        if p.role in ("kine", "remplacant"):
            clause, params = accessible_patient_filter(p)
            ok = {x["id"] for x in db.all(f"SELECT p.id FROM crm_patients p WHERE {clause}", params)}
            rows = [x for x in rows if not x["pid"] or x["pid"] in ok]
        if filter == "non_lues":
            rows = [x for x in rows if x["unread"]]
        elif filter == "escalades":
            rows = [x for x in rows if x["escalation_level"]]
        elif filter == "ia_en_pause":
            rows = [x for x in rows if x["ai_paused"]]
        elif filter == "a_moi":
            rows = [x for x in rows if x["assigned_to"] == p.id]
        if q:
            ql = q.lower()
            rows = [x for x in rows if ql in f"{x['first_name'] or ''} {x['last_name'] or ''} {x['phone']}".lower()]
        return {"items": rows[:300]}

    @r.get("/conversations/{phone}")
    def get_conversation(phone: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        phone = normalize_phone(phone)
        pt = can_see_phone(p, phone)
        conv = db.one("SELECT * FROM crm_conversations WHERE phone = ?", (phone,)) or {"phone": phone, "ai_paused": 0, "summary": "", "assigned_to": None}
        msgs = thread(phone)
        next_appt = db.one("SELECT start_at, kine_id FROM crm_appointments WHERE patient_id = ? AND start_at > ? AND status IN ('booked','confirmed') "
                           "ORDER BY start_at LIMIT 1", (pt["id"], ctx.iso(ctx.now()))) if pt else None
        esc = db.one("SELECT * FROM crm_escalations WHERE phone = ? AND status != 'resolue'", (phone,))
        if conv.get("summary"):
            try:
                conv["summary"] = json.loads(conv["summary"])
            except json.JSONDecodeError:
                pass
        ctx.audit(request, p, "conversation_ouverte", "conversation", phone)
        return {"conversation": conv, "messages": msgs,
                "patient": {k: pt[k] for k in ("id", "first_name", "last_name", "phone", "email", "language")} if pt else None,
                "next_appointment": next_appt, "escalation": esc}

    @r.post("/conversations/{phone}/send")
    def send(phone: str, body: SendBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        rate_limiter.check(f"send:{p.id}", limit=60, per_seconds=60)
        phone = normalize_phone(phone)
        pt = can_see_phone(p, phone)
        text = body.body
        if body.translate and pt and pt["language"] not in ("", "fr"):
            text = ai.translate(ctx, text, pt["language"])
        channels = {"whatsapp": ("whatsapp", "sms"), "sms": ("sms",), "email": ("email",)}[body.channel]
        res = send_patient_message(ctx, phone=phone, email=pt["email"] if pt else "", body=text, author="cabinet", user_id=p.id,
                                   channels=channels, subject=cabinet_settings(ctx)["name"])
        # Un humain répond : l'IA se met en pause sur cette conversation.
        db.execute("INSERT INTO crm_conversations(phone, ai_paused, last_read_at) VALUES (?, 1, ?) "
                   "ON CONFLICT(phone) DO UPDATE SET ai_paused = 1, last_read_at = excluded.last_read_at", (phone, now_iso()))
        db.execute("UPDATE crm_escalations SET status = 'attente_patient' WHERE phone = ? AND status IN ('ouverte','en_cours')", (phone,))
        ctx.audit(request, p, "message_envoye", "conversation", phone, res.get("channel", ""))
        return res

    @r.post("/conversations/{phone}/note")
    def note(phone: str, body: NoteBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        phone = normalize_phone(phone)
        can_see_phone(p, phone)
        mid = record_message(ctx, phone=phone, direction="note", body=body.body, author="note", user_id=p.id, channel="interne")
        return {"id": mid}

    @r.patch("/conversations/{phone}")
    def patch_conv(phone: str, body: ConvPatch, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        phone = normalize_phone(phone)
        can_see_phone(p, phone)
        db.execute("INSERT OR IGNORE INTO crm_conversations(phone) VALUES (?)", (phone,))
        data: dict[str, Any] = {}
        if body.ai_paused is not None:
            data["ai_paused"] = 1 if body.ai_paused else 0
        if "assigned_to" in body.model_fields_set:
            data["assigned_to"] = body.assigned_to
        if body.mark_read:
            data["last_read_at"] = now_iso()
        with db.tx() as c:
            update(c, "crm_conversations", phone, data, id_col="phone")
        if data:
            ctx.audit(request, p, "conversation_modifiee", "conversation", phone, ",".join(data))
        return {"ok": True}

    @r.post("/conversations/{phone}/summary")
    def summary(phone: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        phone = normalize_phone(phone)
        can_see_phone(p, phone)
        msgs = [m for m in thread(phone, 120) if m["direction"] != "note"]
        out = ai.summarize_conversation(ctx, msgs)
        db.execute("INSERT INTO crm_conversations(phone, summary, summary_at) VALUES (?, ?, ?) "
                   "ON CONFLICT(phone) DO UPDATE SET summary = excluded.summary, summary_at = excluded.summary_at",
                   (phone, json.dumps(out, ensure_ascii=False), now_iso()))
        return out

    @r.post("/conversations/{phone}/draft")
    def draft(phone: str, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        phone = normalize_phone(phone)
        pt = can_see_phone(p, phone)
        msgs = [m for m in thread(phone, 40) if m["direction"] != "note"]
        note_ctx = ""
        if pt:
            nxt = db.scalar("SELECT start_at FROM crm_appointments WHERE patient_id = ? AND start_at > ? AND status IN ('booked','confirmed') ORDER BY start_at LIMIT 1",
                            (pt["id"], ctx.iso(ctx.now())))
            note_ctx = f"Patient {pt['first_name']}. Prochain rendez-vous : {nxt or 'aucun'}."
        return {"body": ai.draft_reply(ctx, msgs, note_ctx), "ai": ai.ai_available(ctx)}

    # ------------------------------------------------------------------ escalades
    @r.get("/escalations")
    def escalations(status: Literal["ouvertes", "toutes"] = "ouvertes", p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        sql = ("SELECT e.*, p.first_name, p.last_name, u.first_name AS assignee_first_name FROM crm_escalations e "
               "LEFT JOIN crm_patients p ON p.id = e.patient_id LEFT JOIN crm_users u ON u.id = e.assigned_to")
        if status == "ouvertes":
            sql += " WHERE e.status != 'resolue'"
        rows = db.all(sql + " ORDER BY CASE e.level WHEN 'urgent' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, e.opened_at LIMIT 300")
        now = ctx.iso(ctx.now())
        for x in rows:
            x["overdue"] = x["status"] != "resolue" and bool(x["due_at"]) and x["due_at"] < now
        return {"items": rows}

    @r.post("/escalations")
    def create_escalation(body: EscalationBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        phone = normalize_phone(body.phone)
        eid = ensure_escalation(ctx, phone, body.level, body.reason)
        if body.assigned_to:
            db.execute("UPDATE crm_escalations SET assigned_to = ? WHERE id = ?", (body.assigned_to, eid))
        ctx.audit(request, p, "escalade_creee", "escalation", eid)
        return {"id": eid}

    @r.patch("/escalations/{eid}")
    def patch_escalation(eid: str, body: EscalationPatch, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        esc = db.one("SELECT * FROM crm_escalations WHERE id = ?", (eid,))
        if not esc:
            raise HTTPException(status_code=404, detail="Introuvable.")
        data = body.model_dump(exclude_unset=True)
        if data.get("status") == "resolue":
            data["resolved_at"] = now_iso()
            # Escalade résolue : le bot reprend la main et l'ancien drapeau du serveur WhatsApp est levé.
            db.execute("UPDATE crm_conversations SET ai_paused = 0 WHERE phone = ?", (esc["phone"],))
            try:
                ctx.get_store().set_escalade_active(esc["phone"], False)
            except Exception:  # noqa: BLE001
                pass
        with db.tx() as c:
            update(c, "crm_escalations", eid, data)
        if data.get("assigned_to"):
            notify_users(ctx, [data["assigned_to"]], "escalade", "Une escalade vous est confiée.", f"/messagerie?phone={esc['phone']}")
        ctx.audit(request, p, "escalade_modifiee", "escalation", eid, json.dumps(data, ensure_ascii=False)[:200])
        return {"ok": True}

    # ------------------------------------------------------------------ réponses types
    @r.get("/quick-replies")
    def quick_replies(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return {"items": db.all("SELECT * FROM crm_quick_replies ORDER BY position, label")}

    @r.post("/quick-replies")
    def add_quick_reply(body: QuickReplyBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        qid = new_id()
        with db.tx() as c:
            insert(c, "crm_quick_replies", {"id": qid, **body.model_dump()})
        return {"id": qid}

    @r.put("/quick-replies/{qid}")
    def update_quick_reply(qid: str, body: QuickReplyBody, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        with db.tx() as c:
            update(c, "crm_quick_replies", qid, body.model_dump())
        return {"ok": True}

    @r.delete("/quick-replies/{qid}")
    def del_quick_reply(qid: str, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        db.execute("DELETE FROM crm_quick_replies WHERE id = ?", (qid,))
        return {"ok": True}

    # ------------------------------------------------------------------ campagnes (patients ayant accepté)
    def audience_rows(aud: dict[str, Any]) -> list[dict[str, Any]]:
        sql = "SELECT p.* FROM crm_patients p WHERE p.archived = 0 AND p.marketing_opt_in = 1 AND p.phone != ''"
        params: list[Any] = []
        if aud.get("tag"):
            sql += " AND p.tags LIKE ?"
            params.append(f'%"{str(aud["tag"]).lower()}"%')
        if aud.get("inactive_days"):
            sql += " AND NOT EXISTS (SELECT 1 FROM crm_appointments a WHERE a.patient_id = p.id AND a.start_at > ?)"
            params.append(ctx.iso(ctx.now() - timedelta(days=int(aud["inactive_days"]))))
        if aud.get("kine_id"):
            sql += " AND p.referent_id = ?"
            params.append(aud["kine_id"])
        return db.all(sql, params)

    @r.get("/campaigns")
    def campaigns(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        require_roles(p, "titulaire", "secretariat")
        return {"items": db.all("SELECT * FROM crm_campaigns ORDER BY created_at DESC", (), ("audience",))}

    @r.post("/campaigns/preview")
    def preview(body: CampaignBody, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        require_roles(p, "titulaire", "secretariat")
        rows = audience_rows(body.audience)
        return {"count": len(rows), "sample": [f"{x['first_name']} {x['last_name'][:1]}." for x in rows[:10]]}

    @r.post("/campaigns")
    def create_campaign(body: CampaignBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        require_roles(p, "titulaire", "secretariat")
        cid = new_id()
        with db.tx() as c:
            insert(c, "crm_campaigns", {"id": cid, **body.model_dump(), "status": "brouillon", "created_by": p.id, "created_at": now_iso()})
        return {"id": cid}

    @r.post("/campaigns/{cid}/send")
    def send_campaign(cid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        require_roles(p, "titulaire")
        camp = db.one("SELECT * FROM crm_campaigns WHERE id = ?", (cid,), ("audience",))
        if not camp or camp["status"] != "brouillon":
            raise HTTPException(status_code=409, detail="Campagne introuvable ou déjà envoyée.")
        rows = audience_rows(camp["audience"] or {})
        sent = 0
        for x in rows:
            text = camp["body"].replace("[PRENOM]", x["first_name"]) + "\n\nRépondez STOP pour ne plus recevoir ces messages."
            if send_patient_message(ctx, phone=x["phone"], body=text, author="campagne", user_id=p.id, channels=("whatsapp", "sms")).get("sent"):
                sent += 1
        db.execute("UPDATE crm_campaigns SET status = 'envoyee', recipients = ?, sent_at = ? WHERE id = ?", (sent, now_iso(), cid))
        ctx.audit(request, p, "campagne_envoyee", "campaign", cid, f"n={sent}")
        return {"sent": sent, "audience": len(rows)}

    return r


# ---------------------------------------------------------------------- crochets du serveur WhatsApp
_ctx: CrmContext | None = None


def install_hooks(ctx: CrmContext) -> None:
    global _ctx
    _ctx = ctx


def on_inbound(phone: str, body: str, external_id: str = "") -> bool:
    """Appelé par le dispatcher à chaque message patient. Retourne True si l'IA doit se taire."""
    if _ctx is None:
        return False
    try:
        record_message(_ctx, phone=phone, direction="in", body=body, author="patient", external_id=external_id)
        lower = body.strip().lower()
        if lower in ("stop", "stop pub", "désabonner", "desabonner"):
            _ctx.db.execute("UPDATE crm_patients SET marketing_opt_in = 0 WHERE phone = ?", (phone,))
        paused = _ctx.db.scalar("SELECT ai_paused FROM crm_conversations WHERE phone = ?", (phone,))
        if paused:
            pt = _ctx.db.one("SELECT referent_id FROM crm_patients WHERE phone = ? LIMIT 1", (phone,))
            notify_users(_ctx, [pt["referent_id"]] if pt and pt["referent_id"] else None, "message", f"Nouveau message : {body[:120]}",
                         f"/messagerie?phone={phone}")
        return bool(paused)
    except Exception:  # noqa: BLE001
        return False


def on_outbound(phone: str, body: str) -> None:
    if _ctx is None:
        return
    try:
        record_message(_ctx, phone=phone, direction="out", body=body, author="bot")
    except Exception:  # noqa: BLE001
        pass


def on_escalation(phone: str, reason: str) -> None:
    if _ctx is None:
        return
    try:
        ensure_escalation(_ctx, phone, "normal", reason)
    except Exception:  # noqa: BLE001
        pass


def on_document(phone: str, kind: str, stored_path: str = "") -> None:
    if _ctx is None:
        return
    try:
        notify_users(_ctx, None, "document", f"Document reçu par WhatsApp ({kind}) à vérifier.", "/documents")
    except Exception:  # noqa: BLE001
        pass


def _find_appointment(ctx: CrmContext, phone: str, day: str, hm: str) -> dict | None:
    if not day:
        return ctx.db.one("SELECT a.*, p.first_name, p.last_name FROM crm_appointments a JOIN crm_patients p ON p.id = a.patient_id "
                          "WHERE p.phone = ? AND a.start_at > ? AND a.status IN ('booked','confirmed') ORDER BY a.start_at LIMIT 1",
                          (phone, ctx.iso(ctx.now())))
    try:
        start = ctx.parse_local(f"{day[:10]}T{(hm or '00:00')[:5]}")
    except Exception:  # noqa: BLE001
        return None
    q = ("SELECT a.*, p.first_name, p.last_name FROM crm_appointments a JOIN crm_patients p ON p.id = a.patient_id "
         "WHERE p.phone = ? AND substr(a.start_at,1,10) = ?")
    rows = ctx.db.all(q, (phone, day[:10]))
    exact = [r for r in rows if r["start_at"][:16] == ctx.iso(start)[:16]]
    return (exact or rows or [None])[0]


def on_cancel_request(phone: str, day: str, hm: str, message: str, emailed: bool) -> None:
    """Le patient demande par WhatsApp à annuler : notification au kiné (en plus de l'e-mail). Aucun message auto au patient."""
    if _ctx is None:
        return
    ctx = _ctx
    try:
        from .routes_agenda import fr_datetime

        a = _find_appointment(ctx, phone, day, hm)
        when = fr_datetime(ctx, a["start_at"]) if a else (f"{day} à {hm}" if day else "(date inconnue)")
        pt = ctx.db.one("SELECT id, first_name, last_name, referent_id FROM crm_patients WHERE phone = ? LIMIT 1", (phone,))
        name = f"{pt['first_name']} {pt['last_name']}" if pt else phone
        if a:
            ctx.db.execute("UPDATE crm_appointments SET cancel_requested_at = ?, cancel_request_message = ?, cancel_request_email_sent = ? WHERE id = ?",
                           (now_iso(), message[:1000], 1 if emailed else 0, a["id"]))
        ids = {u["id"] for u in ctx.db.all("SELECT id FROM crm_users WHERE active = 1 AND role IN ('titulaire','secretariat')")}
        if a:
            ids.add(a["kine_id"])
        elif pt and pt["referent_id"]:
            ids.add(pt["referent_id"])
        mail = " E-mail envoyé au cabinet." if emailed else ""
        notify_users(ctx, list(ids), "annulation_demande",
                     f"{name} veut annuler son rendez-vous du {when}. Message : « {message[:140]} ».{mail} "
                     "Annulez puis envoyez la confirmation d'annulation depuis la fiche du rendez-vous (jamais automatique).",
                     f"/agenda?rdv={a['id']}" if a else f"/messagerie?phone={phone}")
    except Exception:  # noqa: BLE001
        pass


def on_cancellation(phone: str, day: str, hm: str, source: str = "doctolib") -> None:
    """Annulation constatée (mail Doctolib) : le rendez-vous passe en « Annulé », l'équipe est prévenue. Aucun message au patient."""
    if _ctx is None:
        return
    ctx = _ctx
    try:
        from .routes_agenda import fr_datetime

        a = _find_appointment(ctx, phone, day, hm)
        if not a:
            return
        if a["status"] in ("booked", "confirmed"):
            ctx.db.execute("UPDATE crm_appointments SET status = 'cancelled', cancelled_at = ?, cancelled_source = ?, "
                           "cancelled_reason = 'Annulé sur Doctolib', updated_at = ? WHERE id = ?", (now_iso(), source, now_iso(), a["id"]))
            ctx.db.execute("UPDATE crm_access_codes SET status = 'revoque' WHERE appointment_id = ? AND status = 'actif'", (a["id"],))
        notify_users(ctx, [a["kine_id"]], "annulation",
                     f"{a['first_name']} {a['last_name']} : rendez-vous du {fr_datetime(ctx, a['start_at'])} annulé sur Doctolib. "
                     "Confirmation d'annulation non envoyée — à envoyer depuis la fiche si besoin.", f"/agenda?rdv={a['id']}")
    except Exception:  # noqa: BLE001
        pass

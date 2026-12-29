"""Envoi des messages patients (WhatsApp → SMS → e-mail) et notifications internes."""

from __future__ import annotations

import logging
from typing import Any

from .. import brevo, d360
from .context import CrmContext
from .db import insert, new_id, now_iso

log = logging.getLogger("crm.notify")


def _cabinet_sender(ctx: CrmContext) -> tuple[str, str, str]:
    """(e-mail expéditeur, nom, expéditeur SMS) depuis les réglages du CRM."""
    s = ctx.db.get_setting("cabinet", {}) or {}
    return s.get("email_from", ""), s.get("name") or ctx.cfg.cabinet_name, (s.get("sms_sender") or "Belkhaan")[:11]


def record_message(ctx: CrmContext, *, phone: str, direction: str, body: str, author: str,
                   user_id: str | None = None, channel: str = "whatsapp", status: str = "envoye",
                   patient_id: str | None = None, external_id: str = "") -> str:
    if patient_id is None and phone:
        patient_id = ctx.db.scalar("SELECT id FROM crm_patients WHERE phone = ? AND archived = 0 LIMIT 1", (phone,))
    mid = new_id()
    with ctx.db.tx() as c:
        insert(c, "crm_messages", {
            "id": mid, "phone": phone, "patient_id": patient_id, "direction": direction, "author": author,
            "user_id": user_id, "channel": channel, "body": body[:8000], "status": status,
            "external_id": external_id, "created_at": now_iso(),
        })
        c.execute(
            "INSERT INTO crm_conversations(phone, patient_id) VALUES (?, ?) "
            "ON CONFLICT(phone) DO UPDATE SET patient_id = COALESCE(crm_conversations.patient_id, excluded.patient_id)",
            (phone, patient_id),
        )
    return mid


def send_patient_message(ctx: CrmContext, *, phone: str, body: str, author: str = "cabinet",
                         user_id: str | None = None, email: str = "", subject: str = "",
                         channels: tuple[str, ...] = ("whatsapp", "sms", "email")) -> dict[str, Any]:
    """Essaie chaque canal dans l'ordre ; enregistre le message dans la conversation."""
    legacy = ctx.legacy
    errors: list[str] = []
    for ch in channels:
        try:
            if ch == "whatsapp" and legacy.d360_api_key and phone:
                resp = d360.send_text_message(api_key=legacy.d360_api_key, url=legacy.d360_messages_url,
                                              to_digits=phone.lstrip("+"), body=body)
                ext = d360.message_id_from_response(resp) if isinstance(resp, dict) else ""
                record_message(ctx, phone=phone, direction="out", body=body, author=author, user_id=user_id,
                               channel="whatsapp", external_id=ext)
                return {"sent": True, "channel": "whatsapp"}
            if ch == "sms" and legacy.brevo_api_key and phone:
                _, _, sender = _cabinet_sender(ctx)
                brevo.send_transactional_sms(api_key=legacy.brevo_api_key, sender=sender,
                                             recipient_e164=phone, content=body[:900])
                record_message(ctx, phone=phone, direction="out", body=body, author=author, user_id=user_id, channel="sms")
                return {"sent": True, "channel": "sms"}
            if ch == "email" and legacy.brevo_api_key and email:
                from_email, name, _ = _cabinet_sender(ctx)
                if not from_email:
                    errors.append("email: expéditeur non configuré")
                    continue
                brevo.send_transactional_email(api_key=legacy.brevo_api_key, sender_email=from_email, sender_name=name,
                                               to_email=email, subject=subject or name, text_content=body)
                record_message(ctx, phone=phone or email, direction="out", body=body, author=author,
                               user_id=user_id, channel="email")
                return {"sent": True, "channel": "email"}
        except Exception as exc:  # noqa: BLE001
            log.warning("envoi %s échoué: %s", ch, exc)
            errors.append(f"{ch}: échec")
    # Aucun canal disponible : on garde une trace pour renvoi manuel.
    if phone:
        record_message(ctx, phone=phone, direction="out", body=body, author=author, user_id=user_id,
                       channel=channels[0] if channels else "whatsapp", status="non_envoye")
    return {"sent": False, "channel": "", "errors": errors or ["aucun canal configuré"]}


def notify_users(ctx: CrmContext, user_ids: list[str] | None, kind: str, text: str, link: str = "") -> None:
    """Notification dans l'appli. user_ids=None → tous les titulaires et le secrétariat."""
    if user_ids is None:
        user_ids = [r["id"] for r in ctx.db.all(
            "SELECT id FROM crm_users WHERE active = 1 AND role IN ('titulaire','secretariat')")]
    with ctx.db.tx() as c:
        for uid in {u for u in user_ids if u}:
            insert(c, "crm_notifications", {"id": new_id(), "user_id": uid, "kind": kind, "text": text[:500],
                                            "link": link, "read": 0, "created_at": now_iso()})

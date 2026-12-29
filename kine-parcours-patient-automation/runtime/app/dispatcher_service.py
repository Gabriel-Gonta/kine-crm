from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import httpx

from . import brevo, claude, d360, wa_parser
from .document_service import handle_inbound_document
from .settings import Settings
from .store import DossierRow, Store
from .synthesis import send_dossier_synthesis_email

_log = logging.getLogger("cabinet_runtime")


def _cabinet_config(config_dir: Path) -> dict:
    cab = config_dir / "cabinet-config.json"
    if not cab.exists():
        return {}
    return json.loads(cab.read_text(encoding="utf-8"))


def _cabinet_alert_addresses(config_dir: Path) -> tuple[str, str, str]:
    data = _cabinet_config(config_dir)
    internal = str(data.get("internal_alert_email") or "").strip()
    from_e = str(data.get("from_email_address") or internal).strip()
    name = str(data.get("cabinet_name") or "Cabinet").strip()
    return internal, from_e, name


def _cabinet_whatsapp_digits(config_dir: Path) -> str:
    raw = str(_cabinet_config(config_dir).get("cabinet_whatsapp_phone") or "").strip()
    return raw.lstrip("+")


def _maybe_send_escalade_whatsapp_cabinet(
    settings: Settings,
    store: Store,
    *,
    patient_phone: str,
    message_body: str,
) -> None:
    """Devis P3 : notification cabinet WhatsApp en plus de l'e-mail."""
    digits = _cabinet_whatsapp_digits(settings.config_dir)
    if not digits or not settings.d360_api_key:
        return
    row = store.get_dossier_row(patient_phone)
    name = (row or {}).get("patient_name") or patient_phone
    body = (
        f"[Escalade] Patient {name} ({patient_phone}) necessite une reprise humaine.\n\n"
        f"Dernier message:\n{message_body[:1500]}"
    )
    try:
        d360.send_text_message(
            api_key=settings.d360_api_key,
            url=settings.d360_messages_url,
            to_digits=digits,
            body=body,
        )
        store.add_log(patient_phone, "escalade_wa_cabinet_sent", digits, "whatsapp")
    except Exception as exc:  # noqa: BLE001
        store.add_log(patient_phone, "escalade_wa_cabinet_failed", str(exc)[:400], "whatsapp")


def _maybe_send_annulation_request(
    settings: Settings,
    store: Store,
    *,
    patient_phone: str,
    message_body: str,
) -> bool:
    """Transmet la demande d'annulation au cabinet (e-mail + WA). Retourne True si notifié."""
    if store.has_recent_log(patient_phone, "annulation_request_email_sent", within_hours=24.0):
        store.add_log(patient_phone, "annulation_request_deduped", "already_sent_24h", "system")
        return True

    row = store.get_dossier_row(patient_phone) or {}
    name = str(row.get("patient_name") or patient_phone).strip() or patient_phone
    email = str(row.get("patient_email") or "").strip()
    date_fr = _format_date_fr(str(row.get("appointment_date") or ""))
    heure = str(row.get("appointment_time") or "—").strip() or "—"
    email_suffix = f", {email}" if email else ""

    tpl_path = settings.config_dir / "email-cabinet-demande-annulation.txt"
    if tpl_path.exists():
        raw = tpl_path.read_text(encoding="utf-8")
        lines = raw.splitlines()
        subject = "Demande d'annulation RDV"
        body_lines = lines
        if lines and lines[0].lower().startswith("objet:"):
            subject = lines[0].split(":", 1)[1].strip()
            body_lines = lines[1:]
        text = "\n".join(body_lines).strip()
    else:
        subject = "Demande d'annulation RDV - [NOM PATIENT] - [DATE RDV] [HEURE]"
        text = (
            "Le patient [NOM PATIENT] ([TELEPHONE][EMAIL_SUFFIX]) demande l'annulation "
            "de son rendez-vous du [DATE RDV] à [HEURE].\n\n"
            "Message WhatsApp du patient :\n[MESSAGE]"
        )

    repl = {
        "[NOM PATIENT]": name,
        "[TELEPHONE]": patient_phone,
        "[EMAIL_SUFFIX]": email_suffix,
        "[DATE RDV]": date_fr,
        "[HEURE]": heure,
        "[MESSAGE]": message_body[:4000],
    }
    for k, v in repl.items():
        subject = subject.replace(k, v)
        text = text.replace(k, v)

    emailed = False
    if settings.brevo_api_key:
        to_email, from_email, cab_name = _cabinet_alert_addresses(settings.config_dir)
        if to_email and from_email:
            try:
                brevo.send_transactional_email(
                    api_key=settings.brevo_api_key,
                    sender_email=from_email,
                    sender_name=cab_name,
                    to_email=to_email,
                    subject=subject,
                    text_content=text,
                )
                emailed = True
                store.add_log(
                    patient_phone,
                    "annulation_request_email_sent",
                    f"to={to_email} date={date_fr} time={heure}",
                    "email",
                )
            except Exception as exc:  # noqa: BLE001
                store.add_log(patient_phone, "annulation_request_email_failed", str(exc)[:500], "email")

    # WA cabinet (même canal que les escalades)
    digits = _cabinet_whatsapp_digits(settings.config_dir)
    if digits and settings.d360_api_key:
        wa_body = (
            f"[Annulation] {name} ({patient_phone}) demande l'annulation "
            f"du RDV du {date_fr} à {heure}.\n\n"
            f"Message:\n{message_body[:1200]}\n\n"
            "Merci d'annuler sur Doctolib puis d'envoyer la confirmation depuis le CRM (jamais automatique)."
        )
        try:
            d360.send_text_message(
                api_key=settings.d360_api_key,
                url=settings.d360_messages_url,
                to_digits=digits,
                body=wa_body,
            )
            store.add_log(patient_phone, "annulation_request_wa_cabinet_sent", digits, "whatsapp")
        except Exception as exc:  # noqa: BLE001
            store.add_log(patient_phone, "annulation_request_wa_cabinet_failed", str(exc)[:400], "whatsapp")

    # Visible dans l'inbox admin même si Brevo n'est pas configuré
    store.set_escalade_active(patient_phone, True)
    store.add_log(patient_phone, "annulation_request", f"date={date_fr} time={heure}", "system")
    try:
        from .crm import routes_messaging as crm_messaging

        crm_messaging.on_cancel_request(
            patient_phone, str(row.get("appointment_date") or ""), str(row.get("appointment_time") or ""), message_body, emailed
        )
    except Exception:  # noqa: BLE001
        _log.exception("crm on_cancel_request")

    # Empêche mon_rdv de continuer à citer le créneau (le patient a demandé l'annulation)
    ad = str(row.get("appointment_date") or "").strip()
    at = str(row.get("appointment_time") or "").strip()
    if ad:
        for key in store.list_seen_keys_for_slot(
            patient_phone=patient_phone, appointment_date=ad, appointment_time=at or ""
        ):
            store.mark_appointment_cancelled(key, cancel_whatsapp_sent=False)
        store.clear_dossier_appointment_if_matches(
            patient_phone, appointment_date=ad, appointment_time=at
        )
        store.add_log(
            patient_phone,
            "wa_resend_done",
            f"cleared_on_annulation_request date={ad} time={at}",
            "whatsapp",
        )

    return emailed


def _maybe_send_escalade_email(
    settings: Settings,
    store: Store,
    *,
    patient_phone: str,
    intent: str,
    message_body: str,
) -> bool:
    """Retourne True si une escalade a été déclenchée."""
    if not settings.brevo_api_key:
        return False
    to_email, from_email, cab_name = _cabinet_alert_addresses(settings.config_dir)
    if not to_email or not from_email:
        return False
    dossier = store.get_dossier_by_phone(patient_phone)
    if dossier is None:
        return False
    if dossier.escalade_active and intent != "besoin_humain":
        return False
    if intent != "besoin_humain" and dossier.nb_messages_sans_resolution < 3:
        return False

    row = store.get_dossier_row(patient_phone) or {}
    subject = f"Escalade humaine requise - {row.get('patient_name', patient_phone)} - {row.get('appointment_date', '[DATE RDV]')}"
    text = (
        f"Message original:\n{message_body[:4000]}\n\n"
        f"Intent: {intent}\n"
        f"Messages sans resolution: {dossier.nb_messages_sans_resolution}\n"
    )
    try:
        brevo.send_transactional_email(
            api_key=settings.brevo_api_key,
            sender_email=from_email,
            sender_name=cab_name,
            to_email=to_email,
            subject=subject,
            text_content=text,
        )
    except Exception as exc:  # noqa: BLE001
        store.add_log(patient_phone, "escalade_email_failed", str(exc)[:500], "system")
        return False

    store.set_escalade_active(patient_phone, True)
    store.add_log(patient_phone, "escalade_humaine", f"intent={intent}", "email")
    _maybe_send_escalade_whatsapp_cabinet(settings, store, patient_phone=patient_phone, message_body=message_body)
    send_dossier_synthesis_email(settings, store, patient_phone=patient_phone, last_message_summary=message_body)
    return True


def _read_text(config_dir: Path, name: str) -> str:
    path = config_dir / name
    return path.read_text(encoding="utf-8").strip()


def _load_doctolib_link(config_dir: Path) -> str:
    data = _cabinet_config(config_dir)
    return str(
        data.get("doctolib_link")
        or "https://www.doctolib.fr/masseur-kinesitherapeute/argenteuil/sarah-tayach"
    )


def _format_date_fr(value: str | None) -> str:
    raw = (value or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", raw)
    if m:
        return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
    return raw or "—"


def _apply_placeholders(
    tpl: str,
    *,
    config_dir: Path,
    dossier: DossierRow | None = None,
    appointment_date: str | None = None,
    appointment_time: str | None = None,
) -> str:
    date_raw = appointment_date if appointment_date is not None else (dossier.appointment_date if dossier else None)
    time_raw = appointment_time if appointment_time is not None else (dossier.appointment_time if dossier else None)
    date = _format_date_fr(date_raw)
    heure = (time_raw or "—").strip() or "—"
    link = _load_doctolib_link(config_dir)
    return (
        tpl.replace("[DATE]", date)
        .replace("[HEURE]", heure)
        .replace("[LIEN]", link)
        .replace("[appointment_date]", date)
        .replace("[appointment_time]", heure)
    )


def resolve_reply_body(
    *,
    intent: str,
    config_dir: Path,
    dossier: DossierRow,
    store: Store | None = None,
    patient_phone: str = "",
) -> str:
    from . import use_cases

    if intent == "mon_rdv":
        active = None
        if store is not None and patient_phone:
            active = store.get_active_upcoming_appointment(patient_phone)
        has_active = bool(active and (active.get("appointment_date") or "").strip())
        if has_active:
            tpl = (
                use_cases.pick_reply_text(config_dir, "mon_rdv")
                or _read_text(config_dir, "wa-mon-rdv-message.txt")
            )
            return _apply_placeholders(
                tpl,
                config_dir=config_dir,
                appointment_date=str(active.get("appointment_date") or ""),
                appointment_time=str(active.get("appointment_time") or ""),
            )
        tpl = _read_text(config_dir, "wa-mon-rdv-absent-message.txt")
        return _apply_placeholders(tpl, config_dir=config_dir, dossier=dossier)

    picked = use_cases.pick_reply_text(config_dir, intent)
    if picked:
        return _apply_placeholders(picked, config_dir=config_dir, dossier=dossier)

    # Fallback fichiers .txt (avant seed use-cases)
    if intent == "rdv":
        return _read_text(config_dir, "doctolib-orientation-message.txt")
    if intent == "faq_paiement":
        return _read_text(config_dir, "faq-paiement-message.txt")
    if intent == "faq_stationnement":
        return _read_text(config_dir, "faq-stationnement-message.txt")
    if intent == "faq_documents":
        return _read_text(config_dir, "faq-documents-message.txt")
    if intent == "faq_acces":
        return _read_text(config_dir, "faq-acces-message.txt")
    if intent == "faq_tenue":
        return _read_text(config_dir, "faq-tenue-message.txt")
    if intent == "faq_regles":
        return _read_text(config_dir, "wa-regles-cabinet-message.txt")
    if intent == "retard":
        return _read_text(config_dir, "wa-retard-message.txt")
    if intent == "annulation":
        tpl = _read_text(config_dir, "wa-annulation-message.txt")
        return _apply_placeholders(tpl, config_dir=config_dir, dossier=dossier)
    if intent == "besoin_humain":
        return _read_text(config_dir, "wa-escalade-message.txt")
    if intent in {"salutation", "wa_accueil"}:
        return _read_text(config_dir, "wa-salutation-message.txt")
    return _read_text(config_dir, "wa-salutation-message.txt")


def _send_wa_quiet(
    *,
    settings: Settings,
    store: Store,
    patient_phone: str,
    to_digits: str,
    body: str,
) -> bool:
    try:
        d360.send_text_message(
            api_key=settings.d360_api_key,
            url=settings.d360_messages_url,
            to_digits=to_digits,
            body=body,
        )
        store.touch_last_outbound(patient_phone)
        try:
            from .crm import routes_messaging as crm_messaging

            crm_messaging.on_outbound(patient_phone, body)
        except Exception:  # noqa: BLE001
            _log.exception("crm on_outbound")
        return True
    except httpx.HTTPStatusError as exc:
        detail = (exc.response.text if exc.response is not None else str(exc))[:1200]
        _log.error("dispatcher d360 HTTPStatusError: %s", detail)
        store.add_log(patient_phone, "d360_send_failed", detail[:450], "whatsapp")
        return False


def _process_wa_status_updates(store: Store, payload: dict[str, Any]) -> dict[str, Any] | None:
    events = wa_parser.iter_status_events(payload)
    if not events:
        return None
    matched = 0
    for recipient_digits, status, message_id, err_detail in events:
        phone = wa_parser.to_e164_fr(recipient_digits)
        detail = f"status={status} wa_msg_id={message_id}"
        if err_detail:
            detail = f"{detail} err={err_detail[:300]}"
        store.add_log(phone or "+000000000", "wa_status_update", detail, "whatsapp")
        _log.info("wa_status phone=%s status=%s mid=%s err=%s", phone, status, message_id, err_detail[:120])
        if status == "failed":
            store.add_log(phone or "+000000000", "wa_delivery_failed", detail[:450], "whatsapp")
            if err_detail and "131047" in err_detail:
                # Hors fenêtre 24h — requeue pour envoi auto au prochain message patient
                store.add_log(
                    phone or "+000000000",
                    "wa_resend_needed",
                    f"reason=meta_131047 {detail[:350]}",
                    "whatsapp",
                )
        if not wa_parser.is_j1_delivery_status(status):
            continue
        if store.mark_wa_j1_delivered_for_message(phone, message_id):
            matched += 1
            store.add_log(phone, "wa_j1_delivered", f"status={status} wa_msg_id={message_id}", "whatsapp")
    return {"status": "status_processed", "status_events": len(events), "j1_delivery_matched": matched}


def _ensure_dossier(
    settings: Settings, store: Store, phone_e164: str
) -> DossierRow | None:
    dossier = store.get_dossier_by_phone(phone_e164)
    if dossier is not None:
        return dossier
    if not settings.auto_create_dossier:
        return None
    store.upsert_minimal_dossier(phone_e164, whatsapp_opt_in=True)
    return store.get_dossier_by_phone(phone_e164)


def handle_webhook_payload(settings: Settings, store: Store, payload: dict[str, Any]) -> dict[str, Any]:
    status_result = _process_wa_status_updates(store, payload)

    media = wa_parser.extract_media_message(payload)
    if media:
        from_digits, mtype, media_id, message_id = media
        phone_e164 = wa_parser.to_e164_fr(from_digits)
        dossier = _ensure_dossier(settings, store, phone_e164)
        if dossier is None:
            store.add_log(phone_e164, "unknown_inbound_media", f"wa_msg_id={message_id}", "system")
            return {"status": "no_dossier", "patient_phone": phone_e164}
        if not dossier.whatsapp_opt_in:
            return {"status": "blocked_opt_in", "patient_phone": phone_e164}
        store.touch_last_inbound(phone_e164)
        doc_result = handle_inbound_document(
            settings,
            store,
            patient_phone=phone_e164,
            to_digits=from_digits,
            media_id=media_id,
            message_type=mtype,
        )
        try:
            from .crm import routes_messaging as crm_messaging

            crm_messaging.on_document(phone_e164, mtype)
        except Exception:  # noqa: BLE001
            _log.exception("crm on_document")
        return {**doc_result, "patient_phone": phone_e164}

    parsed = wa_parser.extract_text_message(payload)
    if not parsed:
        if status_result is not None:
            return status_result
        _log.info("webhook ignored detail: %s", wa_parser.describe_webhook_skip(payload))
        return {"status": "ignored", "reason": "no_inbound_message"}

    from_digits, body, message_id = parsed
    phone_e164 = wa_parser.to_e164_fr(from_digits)

    dossier = _ensure_dossier(settings, store, phone_e164)
    if dossier is None:
        store.add_log(phone_e164, "unknown_inbound", f"no dossier wa_msg_id={message_id}", "system")
        return {"status": "no_dossier", "patient_phone": phone_e164}

    if not dossier.whatsapp_opt_in:
        store.add_log(phone_e164, "blocked_no_whatsapp_optin", "RGPD", "system")
        return {"status": "blocked_opt_in", "patient_phone": phone_e164}

    store.touch_last_inbound(phone_e164)
    store.add_log(phone_e164, "patient_inbound", body[:4000], "whatsapp")

    # CRM : message enregistré dans la messagerie ; si un humain a repris la conversation, le bot se tait.
    from .crm import routes_messaging as crm_messaging

    if crm_messaging.on_inbound(phone_e164, body, message_id):
        store.add_log(phone_e164, "ia_en_pause", "réponse laissée à l'équipe", "system")
        return {"status": "ai_paused", "patient_phone": phone_e164}

    # Fenêtre 24h rouverte → renvoyer conf/annul bloquée par Meta 131047
    try:
        from .doctolib_service import flush_pending_wa_resend

        flush_pending_wa_resend(store, settings, phone_e164)
    except Exception:  # noqa: BLE001
        _log.exception("flush_pending_wa_resend failed phone=%s", phone_e164)

    if not dossier.welcome_sent:
        from . import use_cases

        welcome = use_cases.pick_reply_text(settings.config_dir, "wa_accueil") or _read_text(
            settings.config_dir, "wa-accueil-message.txt"
        )
        if not _send_wa_quiet(
            settings=settings, store=store, patient_phone=phone_e164, to_digits=from_digits, body=welcome
        ):
            return {"status": "error", "reason": "d360_send_failed", "patient_phone": phone_e164, "phase": "welcome"}
        store.set_welcome_sent(phone_e164)
        store.add_log(phone_e164, "wa_accueil_sent", "pdf=12.1", "whatsapp")
        return {"status": "welcome_sent", "patient_phone": phone_e164}

    if settings.intent_classifier == "claude" and settings.anthropic_api_key:
        intent = claude.classify_intent_claude(body, settings.anthropic_api_key)
    else:
        intent = claude.classify_intent_heuristic(body, settings.config_dir)

    # Priorité : question sur le RDV du patient (ne jamais renvoyer l'orientation Doctolib)
    # sauf si le message est clairement une demande d'annulation / retard
    if intent not in {"annulation", "retard"} and claude.asks_about_own_appointment(body):
        intent = "mon_rdv"

    if intent not in {"besoin_humain", "retard", "annulation"} and claude.looks_medical(body):
        intent = "besoin_humain"

    reply = resolve_reply_body(
        intent=intent,
        config_dir=settings.config_dir,
        dossier=dossier,
        store=store,
        patient_phone=phone_e164,
    )
    _log.info("webhook classified intent=%s patient_phone=%s", intent, phone_e164)

    if intent == "annulation":
        _maybe_send_annulation_request(
            settings, store, patient_phone=phone_e164, message_body=body
        )

    escalated = False
    if intent != "annulation":
        escalated = _maybe_send_escalade_email(
            settings, store, patient_phone=phone_e164, intent=intent, message_body=body
        )
        if escalated and intent != "besoin_humain":
            intent = "besoin_humain"
            reply = resolve_reply_body(
                intent=intent,
                config_dir=settings.config_dir,
                dossier=dossier,
                store=store,
                patient_phone=phone_e164,
            )

    # Inbox admin : marquer l'escalade même si l'e-mail Brevo échoue / n'est pas configuré.
    if intent == "besoin_humain" or escalated:
        store.set_escalade_active(phone_e164, True)
        crm_messaging.on_escalation(phone_e164, body[:300])
        if not escalated:
            store.add_log(
                phone_e164,
                "escalade_humaine",
                f"intent={intent} body={body[:500]}",
                "system",
            )

    wa_ok = _send_wa_quiet(
        settings=settings, store=store, patient_phone=phone_e164, to_digits=from_digits, body=reply
    )
    if not wa_ok:
        if intent == "besoin_humain":
            store.add_log(
                phone_e164,
                "escalade_wa_ack_failed",
                "Meta/360dialog a refuse l'envoi ; e-mail cabinet si configure",
                "whatsapp",
            )
        return {
            "status": "error",
            "reason": "d360_send_failed",
            "patient_phone": phone_e164,
            "intent": intent,
            "phase": "reply",
        }

    if intent in {"faq_acces", "faq_paiement", "faq_documents", "faq_stationnement", "faq_tenue", "rdv"}:
        store.reset_unresolved_on_resolution(phone_e164)
    else:
        store.increment_unresolved(phone_e164)

    if intent == "faq_regles":
        store.add_log(phone_e164, "regles_cabinet_sent", "pdf=12.14", "whatsapp")

    store.add_log(phone_e164, "whatsapp_reply_sent", f"intent={intent} wa_msg_id={message_id}", "whatsapp")
    return {"status": "replied", "patient_phone": phone_e164, "intent": intent}

"""
Doctolib email -> SQLite dossiers + envoi confirmation WhatsApp (360dialog).
Remplace le scénario Make « Doctolib-RDV-Detection » pour la branche confirmation.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx

from . import d360
from .settings import Settings
from .store import Store

log = logging.getLogger(__name__)


def now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def extract_with_regex(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, flags=re.IGNORECASE)
    return match.group(1).strip() if match else None


def normalize_e164_phone(raw: str) -> str:
    p = re.sub(r"[^\d+]", "", raw.strip())
    if p.startswith("00"):
        p = "+" + p[2:]
    if p.startswith("0") and len(p) == 10:
        p = "+33" + p[1:]
    if not p.startswith("+"):
        p = "+" + p.lstrip("+")
    return p


def make_appointment_id(*, patient_phone: str, appointment_date: str, appointment_time: str, hint: str = "") -> str:
    """Identifiant stable phone|date|time (hint ignoré — évite double WA email vs agenda)."""
    import hashlib

    _ = hint  # conservé pour compat signature
    raw = f"{normalize_e164_phone(patient_phone)}|{appointment_date.strip()}|{appointment_time.strip()}"
    return "EXT-" + hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def parse_email_heuristic(body: str) -> dict[str, str | None]:
    patient_name = extract_with_regex(r"patient:\s*([^.]+)", body)
    patient_phone = extract_with_regex(r"(?:telephone|t[ée]l[ée]phone):\s*([+0-9 ]+)", body)
    patient_email = extract_with_regex(
        r"email:\s*([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})", body
    )
    appointment_date = extract_with_regex(r"date:\s*(\d{4}-\d{2}-\d{2})", body)
    appointment_time = extract_with_regex(r"(?:heure|time):\s*(\d{2}:\d{2})", body)
    appointment_id = extract_with_regex(r"(?:reference|id):\s*([A-Za-z0-9\-]+)", body)
    phone = patient_phone.replace(" ", "") if patient_phone else None
    return {
        "patient_name": patient_name,
        "patient_phone": phone,
        "patient_email": patient_email,
        "appointment_date": appointment_date,
        "appointment_time": appointment_time,
        "appointment_id": appointment_id,
    }


FR_MONTHS = {
    "janvier": "01",
    "fevrier": "02",
    "février": "02",
    "mars": "03",
    "avril": "04",
    "mai": "05",
    "juin": "06",
    "juillet": "07",
    "aout": "08",
    "août": "08",
    "septembre": "09",
    "octobre": "10",
    "novembre": "11",
    "decembre": "12",
    "décembre": "12",
}


def parse_subject_datetime(subject: str) -> tuple[str, str]:
    """Ex. '[Nouveau rendez-vous] - jeudi 20 août 2026 à 09h00' → ('2026-08-20', '09:00')."""
    m = re.search(
        r"(\d{1,2})\s+(janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|novembre|d[ée]cembre)\s+(\d{4}).*?(\d{1,2})\s*[h:]\s*(\d{2})",
        subject,
        flags=re.IGNORECASE,
    )
    if not m:
        return "", ""
    day = m.group(1).zfill(2)
    month = FR_MONTHS.get(m.group(2).lower(), "")
    if not month:
        return "", ""
    hour = m.group(4).zfill(2)
    minute = m.group(5)
    return f"{m.group(3)}-{month}-{day}", f"{hour}:{minute}"


def extract_doctolib_urls(text: str) -> list[str]:
    found = re.findall(r"https://pro\.doctolib\.fr/[^\s)\]>\"']+", text or "")
    out: list[str] = []
    for u in found:
        u = u.rstrip(".,;>")
        if u not in out:
            out.append(u)
    return out


def enrich_parsed_from_doctolib(settings: Settings, body: str, parsed: dict[str, str | None]) -> dict[str, str | None]:
    if (parsed.get("patient_phone") or "").strip():
        return parsed
    urls = extract_doctolib_urls(body)
    if not urls:
        return parsed
    from .doctolib_secrets import is_doctolib_pro_configured

    if not is_doctolib_pro_configured(settings):
        log.warning("Doctolib Pro non configuré — impossible d'ouvrir la fiche RDV automatiquement")
        return parsed
    try:
        from .doctolib_browser import fetch_appointment_details, session_is_logged_in

        # Sans session déjà ouverte : on n'essaie PAS le login (évite spam 2FA).
        if not session_is_logged_in(settings):
            log.info("Doctolib Pro: session absente — enrichissement téléphone reporté")
            return parsed
        extra = fetch_appointment_details(settings, urls[0])
    except Exception:
        log.exception("ouverture fiche Doctolib Pro échouée")
        return parsed
    merged = dict(parsed)
    for key in ("patient_phone", "patient_name", "patient_email"):
        if extra.get(key) and not merged.get(key):
            merged[key] = extra[key]
    return merged


def is_relevant_subject(subject: str) -> bool:
    s = subject.lower()
    return ("rendez-vous" in s) or ("confirmation" in s)


_DOCTOLIB_CANCEL_SUBJECT_RE = re.compile(
    r"("
    r"rendez[- ]?vous\s+annul"  # [Rendez-vous annulé] / rendez-vous annulé
    r"|rdv\s+annul"
    r"|annulation\s+de\s+(votre\s+)?rendez[- ]?vous"
    r"|votre\s+rendez[- ]?vous\s+a\s+(été|ete)\s+annul"
    r")",
    re.IGNORECASE,
)


def is_doctolib_cancellation_subject(subject: str) -> bool:
    """True uniquement pour un mail Doctolib d'annulation réelle de RDV.

    Pas de match large sur « annul » (politique d'annulation, newsletter, etc.).
    """
    s = (subject or "").strip()
    if not s:
        return False
    return bool(_DOCTOLIB_CANCEL_SUBJECT_RE.search(s))


def classify_subject(subject: str) -> Literal["annulation", "modification", "documents", "confirmation", "ignore"]:
    s = subject.lower()
    if is_doctolib_cancellation_subject(subject):
        return "annulation"
    if "annul" in s and ("rendez-vous" in s or "rdv" in s):
        # Filet : sujet RDV + annul* non couvert par le regex → ignore (pas de WA auto)
        return "ignore"
    if "modif" in s or "déplac" in s or "deplac" in s:
        return "modification"
    if "document" in s or "pièce" in s or "piece" in s:
        return "documents"
    if is_relevant_subject(subject):
        return "confirmation"
    return "ignore"


def _read_confirmation_template(config_dir: Path) -> str:
    return (config_dir / "wa-confirmation-rdv-message.txt").read_text(encoding="utf-8").strip()


def _read_cancellation_detected_template(config_dir: Path) -> str:
    path = config_dir / "wa-annulation-rdv-detectee-message.txt"
    if path.is_file():
        return path.read_text(encoding="utf-8").strip()
    return (
        "Bonjour,\n\n"
        "Nous avons bien pris en compte l'annulation de votre rendez-vous "
        "du [appointment_date] à [appointment_time].\n\n"
        "À bientôt,\nL'équipe Belkhaan Kine"
    )


def _format_date_fr(value: str) -> str:
    """YYYY-MM-DD → DD/MM/YYYY si possible."""
    raw = (value or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", raw)
    if m:
        return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
    return raw


def _slot_label_from_key(appointment_key: str) -> str:
    parts = (appointment_key or "").split("|")
    if len(parts) >= 3 and not parts[2].startswith("+"):
        return parts[2]
    return ""


def send_confirmation_whatsapp(
    settings: Settings,
    *,
    patient_phone: str,
    appointment_date: str,
    appointment_time: str,
    store: Store | None = None,
) -> str:
    """Envoie la confirmation WA. Retourne le wa_msg_id (peut être vide).

    Hors fenêtre 24h Meta exige un template approuvé (D360_TEMPLATE_CONFIRMATION).
    Sans template : on tente le texte session ; si hors 24h on marque wa_resend_needed
    pour renvoyer auto au prochain message patient.
    """
    digits = patient_phone.lstrip("+")
    date_fr = _format_date_fr(appointment_date)
    tpl_name = (settings.d360_template_confirmation or "").strip()
    mid = ""
    if tpl_name:
        resp = d360.send_template_message(
            api_key=settings.d360_api_key,
            url=settings.d360_messages_url,
            to_digits=digits,
            template_name=tpl_name,
            language_code=settings.d360_template_lang or "fr",
            body_parameters=[date_fr, appointment_time],
        )
        mid = d360.message_id_from_response(resp)
        return mid

    body = (
        _read_confirmation_template(settings.config_dir)
        .replace("[appointment_date]", date_fr)
        .replace("[appointment_time]", appointment_time)
    )
    resp = d360.send_text_message(
        api_key=settings.d360_api_key,
        url=settings.d360_messages_url,
        to_digits=digits,
        body=body,
    )
    mid = d360.message_id_from_response(resp)
    if store is not None and _hours_since_inbound(store, patient_phone) > 24:
        store.add_log(
            patient_phone,
            "wa_resend_needed",
            f"reason=outside_24h_no_template mid={mid} date={appointment_date} time={appointment_time}",
            "whatsapp",
        )
        log.warning(
            "confirmation likely undeliverable (24h window) phone=%s — will retry on next inbound",
            patient_phone,
        )
    return mid


def send_cancellation_whatsapp(
    settings: Settings,
    *,
    patient_phone: str,
    appointment_date: str,
    appointment_time: str,
    store: Store | None = None,
    source: str = "",
) -> str:
    """Envoie l'accusé d'annulation patient.

    ``source`` OBLIGATOIRE :
    - ``doctolib_email`` : mail Doctolib [Rendez-vous annulé]
    - ``manuel_crm`` : clic d'un membre de l'équipe dans le CRM (seul déclencheur d'envoi)
    - ``wa_resend_after_email`` : renvoi après fenêtre Meta 24h d'un envoi manuel

    Toute autre source (agenda scan, script, etc.) est refusée — zéro faux positif.
    """
    allowed = {"doctolib_email", "manuel_crm", "wa_resend_after_email"}
    if source not in allowed:
        raise RuntimeError(
            f"send_cancellation_whatsapp refusé : source={source!r} "
            f"(autorisé={sorted(allowed)}) — pas d'annulation WA hors mail Doctolib"
        )
    digits = patient_phone.lstrip("+")
    date_fr = _format_date_fr(appointment_date)
    tpl_name = (settings.d360_template_cancellation or "").strip()
    if tpl_name:
        resp = d360.send_template_message(
            api_key=settings.d360_api_key,
            url=settings.d360_messages_url,
            to_digits=digits,
            template_name=tpl_name,
            language_code=settings.d360_template_lang or "fr",
            body_parameters=[date_fr, appointment_time],
        )
        return d360.message_id_from_response(resp)

    body = (
        _read_cancellation_detected_template(settings.config_dir)
        .replace("[appointment_date]", date_fr)
        .replace("[appointment_time]", appointment_time)
    )
    resp = d360.send_text_message(
        api_key=settings.d360_api_key,
        url=settings.d360_messages_url,
        to_digits=digits,
        body=body,
    )
    mid = d360.message_id_from_response(resp)
    if store is not None and _hours_since_inbound(store, patient_phone) > 24:
        store.add_log(
            patient_phone,
            "wa_resend_needed",
            f"reason=outside_24h_no_template kind=cancel source={source} mid={mid} "
            f"date={appointment_date} time={appointment_time}",
            "whatsapp",
        )
    return mid


def _hours_since_inbound(store: Store, patient_phone: str) -> float:
    from datetime import datetime, timezone

    with store._conn() as c:
        row = c.execute(
            "SELECT last_inbound_at FROM dossiers WHERE patient_phone = ?",
            (patient_phone,),
        ).fetchone()
    raw = (row["last_inbound_at"] if row else "") or ""
    if not raw:
        return 999.0
    try:
        li = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if li.tzinfo is None:
            li = li.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - li).total_seconds() / 3600.0
    except ValueError:
        return 999.0


def flush_pending_wa_resend(store: Store, settings: Settings, patient_phone: str) -> bool:
    """Si une conf/annul a échoué (hors 24h), renvoie dès que le patient écrit (fenêtre rouverte)."""
    if not store.phone_needs_wa_resend(patient_phone):
        return False
    # Ne jamais renvoyer une conf pour un créneau déjà annulé / dossier vide
    active = store.get_active_upcoming_appointment(patient_phone)
    if not active:
        store.add_log(patient_phone, "wa_resend_done", "cleared_no_active_appointment", "whatsapp")
        return False
    detail = store.latest_wa_resend_detail(patient_phone) or ""
    date = ""
    time_s = ""
    m_date = re.search(r"date=([0-9]{4}-[0-9]{2}-[0-9]{2})", detail)
    m_time = re.search(r"time=([0-9]{1,2}:[0-9]{2})", detail)
    if m_date:
        date = m_date.group(1)
    if m_time:
        time_s = m_time.group(1)
    if not date or not time_s:
        date = str(active.get("appointment_date") or "").strip()
        time_s = str(active.get("appointment_time") or "").strip()
    if not date or not time_s:
        store.add_log(patient_phone, "wa_resend_skipped", "missing_slot", "whatsapp")
        return False
    kind_cancel = "kind=cancel" in detail
    try:
        if kind_cancel:
            # Renvoi annul uniquement si le créneau est déjà marqué annulé (preuve email)
            with store._conn() as c:
                cancelled_row = c.execute(
                    """
                    SELECT 1 FROM seen_appointments
                    WHERE patient_phone = ? AND appointment_date = ? AND appointment_time = ?
                      AND COALESCE(cancelled, 0) = 1
                    LIMIT 1
                    """,
                    (patient_phone, date, time_s),
                ).fetchone()
            if not cancelled_row:
                store.add_log(
                    patient_phone,
                    "wa_resend_skipped",
                    f"cancel_without_cancelled_flag date={date} time={time_s}",
                    "whatsapp",
                )
                return False
            mid = send_cancellation_whatsapp(
                settings,
                patient_phone=patient_phone,
                appointment_date=date,
                appointment_time=time_s,
                store=None,
                source="wa_resend_after_email",
            )
            store.add_log(
                patient_phone,
                "annulation_rdv_sent",
                f"key=auto_window_reopen mid={mid} date={date} time={time_s}",
                "whatsapp",
            )
        else:
            mid = send_confirmation_whatsapp(
                settings,
                patient_phone=patient_phone,
                appointment_date=date,
                appointment_time=time_s,
                store=None,
            )
            store.add_log(
                patient_phone,
                "confirmation_rdv_sent",
                f"appointment_id=auto_window_reopen mid={mid} date={date} time={time_s}",
                "whatsapp",
            )
        store.add_log(patient_phone, "wa_resend_done", f"mid={mid} date={date} time={time_s}", "whatsapp")
        return True
    except Exception as exc:  # noqa: BLE001
        log.exception("flush pending wa resend failed phone=%s", patient_phone)
        store.add_log(patient_phone, "wa_resend_failed", str(exc)[:200], "whatsapp")
        return False


def parse_with_claude_if_configured(settings: Settings, email_body: str) -> dict[str, str | None]:
    if not settings.anthropic_api_key:
        return parse_email_heuristic(email_body)
    prompt_path = settings.config_dir / "doctolib-email-parser-prompt.txt"
    template = prompt_path.read_text(encoding="utf-8")
    user_content = template.replace("[BODY EMAIL]", email_body)
    payload = {
        "model": "claude-haiku-4-5",
        "max_tokens": 400,
        "messages": [{"role": "user", "content": user_content}],
    }
    headers = {
        "Content-Type": "application/json",
        "x-api-key": settings.anthropic_api_key,
        "anthropic-version": "2023-06-01",
    }
    with httpx.Client(timeout=30.0) as client:
        r = client.post("https://api.anthropic.com/v1/messages", headers=headers, json=payload)
        r.raise_for_status()
        data = r.json()
    text = data["content"][0]["text"]
    return json.loads(text)


@dataclass
class DoctolibProcessResult:
    processed: bool
    reason: str
    action: str | None = None
    appointment_id: str | None = None


def process_incoming_email(
    store: Store,
    settings: Settings,
    *,
    subject: str,
    body: str,
) -> DoctolibProcessResult:
    kind = classify_subject(subject)
    if kind == "ignore":
        return DoctolibProcessResult(False, "subject_not_relevant")
    if kind == "annulation":
        return process_cancellation_email(store, settings, subject=subject, body=body)
    if kind in ("modification", "documents"):
        # Branches dédiées : à étendre. Pour l’instant on trace seulement.
        store.add_log(
            "+000000000",
            "doctolib_email_routed",
            f"kind={kind} subject={subject[:120]}",
            "email",
        )
        return DoctolibProcessResult(True, "routed_non_confirmation", action=kind)

    if not is_relevant_subject(subject):
        return DoctolibProcessResult(False, "confirmation_filter_failed")

    try:
        parsed = parse_with_claude_if_configured(settings, body)
    except Exception:  # noqa: BLE001
        parsed = parse_email_heuristic(body)

    subj_date, subj_time = parse_subject_datetime(subject)
    if not parsed.get("appointment_date") and subj_date:
        parsed["appointment_date"] = subj_date
    if not parsed.get("appointment_time") and subj_time:
        parsed["appointment_time"] = subj_time

    parsed = enrich_parsed_from_doctolib(settings, body, parsed)

    # Filet : si le mail / la fiche n'ont pas le tél, reprendre un historique connu (même patient)
    if not (parsed.get("patient_phone") or "").strip():
        hint = (parsed.get("patient_name") or "").strip()
        recovered = store.find_phone_by_patient_label(hint) if hint else ""
        if recovered:
            parsed["patient_phone"] = recovered
            store.add_log(
                recovered,
                "doctolib_phone_recovered",
                f"from_history name={hint[:80]} source=email",
                "email",
            )

    return process_rdv_payload(
        store,
        settings,
        patient_phone=parsed.get("patient_phone"),
        patient_name=parsed.get("patient_name"),
        patient_email=parsed.get("patient_email"),
        appointment_date=parsed.get("appointment_date"),
        appointment_time=parsed.get("appointment_time"),
        appointment_id=parsed.get("appointment_id"),
        source="email",
    )


def _find_phone_for_cancelled_slot(
    store: Store,
    *,
    appointment_date: str,
    appointment_time: str,
    patient_name: str = "",
) -> str:
    """Retrouve le téléphone d'un créneau déjà confirmé (agenda) si le mail n'en a pas."""
    if not appointment_date or not appointment_time:
        return ""
    name_tokens = [
        t.lower()
        for t in re.findall(r"[a-zA-ZàâäéèêëïîôùûüçÀÂÄÉÈÊËÏÎÔÙÛÜÇ'-]{3,}", patient_name or "")
    ]
    with store._conn() as c:
        rows = c.execute(
            """
            SELECT appointment_key, patient_phone, whatsapp_sent, cancelled, cancel_whatsapp_sent
            FROM seen_appointments
            WHERE appointment_date = ? AND appointment_time = ?
              AND patient_phone != ''
            ORDER BY COALESCE(whatsapp_sent,0) DESC, first_seen_at DESC
            """,
            (appointment_date, appointment_time),
        ).fetchall()
    if not rows:
        return ""
    # Préférer une ligne non encore cancel-WA
    scored: list[tuple[int, str]] = []
    for row in rows:
        phone = str(row["patient_phone"] or "").strip()
        if not phone:
            continue
        key = str(row["appointment_key"] or "").lower()
        score = 0
        if int(row["whatsapp_sent"] or 0) == 1:
            score += 2
        if int(row["cancel_whatsapp_sent"] or 0) == 0:
            score += 1
        if name_tokens and any(t in key for t in name_tokens):
            score += 5
        scored.append((score, phone))
    if not scored:
        return ""
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[0][1]


def process_cancellation_email(
    store: Store,
    settings: Settings,
    *,
    subject: str,
    body: str,
) -> DoctolibProcessResult:
    """Mail Doctolib [Rendez-vous annulé] → créneau marqué annulé + notification de l'équipe.

    Aucun WhatsApp d'annulation n'est envoyé automatiquement : l'équipe l'envoie à la main depuis le CRM.
    """
    if not is_doctolib_cancellation_subject(subject):
        store.add_log(
            "+000000000",
            "doctolib_email_routed",
            f"kind=annulation_rejected subject={subject[:120]}",
            "email",
        )
        return DoctolibProcessResult(False, "cancel_subject_not_doctolib", action="annulation")

    try:
        parsed = parse_with_claude_if_configured(settings, body)
    except Exception:  # noqa: BLE001
        parsed = parse_email_heuristic(body)

    subj_date, subj_time = parse_subject_datetime(subject)
    date = (parsed.get("appointment_date") or subj_date or "").strip()
    time = (parsed.get("appointment_time") or subj_time or "").strip()
    name = (parsed.get("patient_name") or "").strip()
    phone_raw = (parsed.get("patient_phone") or "").strip()

    if not phone_raw:
        parsed = enrich_parsed_from_doctolib(settings, body, parsed)
        phone_raw = (parsed.get("patient_phone") or "").strip()
        name = name or (parsed.get("patient_name") or "").strip()

    if not phone_raw:
        phone_raw = _find_phone_for_cancelled_slot(
            store, appointment_date=date, appointment_time=time, patient_name=name
        )

    store.add_log(
        "+000000000",
        "doctolib_email_routed",
        f"kind=annulation subject={subject[:120]} date={date} time={time} phone={phone_raw or '-'}",
        "email",
    )

    if not date or not time:
        return DoctolibProcessResult(True, "cancel_missing_datetime", action="annulation")
    if not phone_raw:
        return DoctolibProcessResult(True, "cancel_missing_phone", action="annulation")

    phone = normalize_e164_phone(phone_raw)
    phone_key = f"{date}|{time}|{phone}"

    # Déjà notifié ?
    with store._conn() as c:
        already = c.execute(
            """
            SELECT 1 FROM seen_appointments
            WHERE (
                appointment_key = ?
                OR (patient_phone = ? AND appointment_date = ? AND appointment_time = ?)
            ) AND COALESCE(cancel_whatsapp_sent, 0) = 1
            LIMIT 1
            """,
            (phone_key, phone, date, time),
        ).fetchone()
    if already:
        store.clear_dossier_appointment_if_matches(phone, appointment_date=date, appointment_time=time)
        return DoctolibProcessResult(True, "cancel_already_sent", action="annulation", appointment_id=phone_key)

    # Règle du cabinet : JAMAIS de message d'annulation automatique au patient.
    # On marque le créneau annulé, on prévient l'équipe ; la confirmation part seulement à la main (CRM).
    store.mark_appointment_seen(
        phone_key,
        patient_phone=phone,
        appointment_date=date,
        appointment_time=time,
        whatsapp_sent=True,
    )
    store.mark_appointment_cancelled(phone_key, cancel_whatsapp_sent=False)
    with store._conn() as c:
        rows = c.execute(
            """
            SELECT appointment_key FROM seen_appointments
            WHERE patient_phone = ? AND appointment_date = ? AND appointment_time = ?
            """,
            (phone, date, time),
        ).fetchall()
    for row in rows:
        store.mark_appointment_cancelled(str(row["appointment_key"]), cancel_whatsapp_sent=False)
    store.clear_dossier_appointment_if_matches(phone, appointment_date=date, appointment_time=time)
    store.add_log(
        phone,
        "annulation_detectee",
        f"source=email date={date} time={time} subject={subject[:80]} confirmation=manuelle",
        "system",
    )
    try:
        from .crm import routes_messaging as crm_messaging

        crm_messaging.on_cancellation(phone, date, time, source="doctolib")
    except Exception:  # noqa: BLE001
        log.exception("crm on_cancellation")
    log.info("email cancel detected phone=%s date=%s time=%s (confirmation manuelle)", phone, date, time)
    return DoctolibProcessResult(True, "cancel_detected_manual", action="annulation", appointment_id=phone_key)


def process_rdv_payload(
    store: Store,
    settings: Settings,
    *,
    patient_phone: str | None,
    patient_name: str | None = None,
    patient_email: str | None = None,
    appointment_date: str | None = None,
    appointment_time: str | None = None,
    appointment_id: str | None = None,
    source: str = "manual",
    send_whatsapp: bool = True,
) -> DoctolibProcessResult:
    """Crée/maj le dossier et envoie la confirmation WhatsApp si besoin."""
    if not (patient_phone or "").strip():
        store.add_log(
            "+000000000",
            "doctolib_parse_incomplete",
            json.dumps({"source": source, "reason": "missing_phone"}, ensure_ascii=False),
            source,
        )
        return DoctolibProcessResult(True, "missing_phone")

    phone = normalize_e164_phone(patient_phone or "")
    date = (appointment_date or "").strip()
    time = (appointment_time or "").strip()
    name = (patient_name or "").strip()
    email = (patient_email or "").strip()
    appt_id = (appointment_id or "").strip() or make_appointment_id(
        patient_phone=phone, appointment_date=date, appointment_time=time
    )
    parsed = {
        "patient_phone": phone,
        "patient_name": name,
        "patient_email": email,
        "appointment_date": date,
        "appointment_time": time,
        "appointment_id": appt_id,
    }

    phone_key = f"{date}|{time}|{phone}" if date and time else ""

    # Déjà confirmé (autre source / retry) → pas de double WA
    if date and time and store.confirmation_already_sent(phone, date, time):
        store.create_or_update_dossier_from_doctolib(parsed)
        if phone_key:
            store.mark_appointment_seen(
                phone_key,
                patient_phone=phone,
                appointment_date=date,
                appointment_time=time,
                whatsapp_sent=True,
            )
        store.add_log(
            phone,
            "doctolib_rdv_detected",
            f"appointment_id={appt_id} action=skip_already_confirmed source={source}",
            source,
        )
        return DoctolibProcessResult(
            True, "already_confirmed", action="update_existing", appointment_id=appt_id
        )

    already = store.appointment_id_exists(appt_id)
    if already:
        store.update_dossier_by_appointment_id(
            appt_id,
            appointment_date=date,
            appointment_time=time,
            patient_name=name,
            patient_email=email,
        )
        # Si l'ID existe mais pas de confirmation WA (échec passé) → on retente plus bas
        if store.confirmation_already_sent(phone, date, time):
            if phone_key:
                store.mark_appointment_seen(
                    phone_key,
                    patient_phone=phone,
                    appointment_date=date,
                    appointment_time=time,
                    whatsapp_sent=True,
                )
            store.add_log(
                phone,
                "doctolib_rdv_detected",
                f"appointment_id={appt_id} action=skip_duplicate source={source}",
                source,
            )
            return DoctolibProcessResult(
                True, "duplicate_appointment_id", action="update_existing", appointment_id=appt_id
            )

    action = store.create_or_update_dossier_from_doctolib(parsed)
    store.add_log(
        phone,
        "doctolib_rdv_detected",
        f"appointment_id={appt_id} action={action} source={source}",
        source,
    )

    should_send = send_whatsapp and bool(settings.d360_api_key)
    if should_send:
        try:
            send_confirmation_whatsapp(
                settings,
                patient_phone=phone,
                appointment_date=date,
                appointment_time=time,
                store=store,
            )
        except Exception as exc:  # noqa: BLE001
            store.add_log(
                phone,
                "confirmation_rdv_failed",
                f"appointment_id={appt_id} err={str(exc)[:200]}",
                "whatsapp",
            )
            return DoctolibProcessResult(
                True, "whatsapp_send_failed", action=action, appointment_id=appt_id
            )
        store.set_confirmation_sent(phone, appt_id)
        if phone_key:
            store.mark_appointment_seen(
                phone_key,
                patient_phone=phone,
                appointment_date=date,
                appointment_time=time,
                whatsapp_sent=True,
            )
        store.add_log(
            phone,
            "confirmation_rdv_sent",
            f"appointment_id={appt_id} source={source}",
            "whatsapp",
        )

    return DoctolibProcessResult(True, "ok", action=action, appointment_id=appt_id)


def _agenda_baseline_path(settings: Settings) -> Path:
    return Path(settings.sqlite_path).resolve().parent / "agenda-baseline-done"


def _label_still_on_day(current_events: list[dict[str, Any]], date: str, label: str) -> bool:
    """True si un événement du jour partage un token significatif avec le label suivi."""
    tokens = [
        t.lower()
        for t in re.findall(r"[a-zA-ZàâäéèêëïîôùûüçÀÂÄÉÈÊËÏÎÔÙÛÜÇ'-]{3,}", label or "")
        if t.lower() not in {"les", "des", "une", "pour", "avec", "chez", "rdv"}
    ]
    if not tokens:
        return False
    strong = [t for t in tokens if len(t) >= 4]
    for ev in current_events:
        if str(ev.get("appointment_date") or "") != date:
            continue
        hay = str(ev.get("label") or "").lower()
        if strong and any(t in hay for t in strong):
            return True
        if not strong and all(t in hay for t in tokens[:2]):
            return True
    return False


def detect_and_notify_cancellations(
    store: Store,
    settings: Settings,
    current_events: list[dict[str, Any]],
    *,
    weeks: int = 2,
) -> dict[str, int]:
    """Comparaison agenda ↔ seen : WA patient DÉFINITIVEMENT DÉSACTIVÉ.

    Les faux positifs venaient d'extract flaky / jour vide / Connect.
    Les WA d'annulation partent UNIQUEMENT via mail Doctolib
    ``process_cancellation_email`` → ``send_cancellation_whatsapp(source=doctolib_email)``.
    """
    _ = (store, settings, current_events, weeks)
    return {
        "disabled": 1,
        "reason": "email_only_cancel_wa",
        "checked": 0,
        "candidates": 0,
        "cancelled_sent": 0,
        "still_present": 0,
        "skipped_empty_day": 0,
        "skipped_grace": 0,
        "skipped_outside_scan": 0,
        "errors": 0,
    }


def _detect_and_notify_cancellations_DISABLED(*_a: Any, **_k: Any) -> dict[str, int]:
    """Ancien chemin agenda — ne plus jamais appeler."""
    raise RuntimeError(
        "Agenda cancel WA is permanently disabled. "
        "Use process_cancellation_email (Doctolib mail) only."
    )


def reactivate_false_cancellations(
    store: Store,
    settings: Settings,
    current_events: list[dict[str, Any]],
) -> dict[str, int]:
    """Si un créneau marqué annulé est ENCORE sur l'agenda → réactivation + re-confirmation auto."""
    stats = {"checked": 0, "reactivated": 0, "reconfirmed": 0, "errors": 0}
    if not current_events:
        return stats

    from datetime import date as date_cls

    today = date_cls.today().isoformat()
    for ev in current_events:
        slot_key = str(ev.get("slot_key") or "")
        date = str(ev.get("appointment_date") or "")
        time = str(ev.get("appointment_time") or "")
        label = str(ev.get("label") or "")
        if not slot_key or not date or date < today:
            continue
        stats["checked"] += 1
        with store._conn() as c:
            row = c.execute(
                "SELECT * FROM seen_appointments WHERE appointment_key = ? LIMIT 1",
                (slot_key,),
            ).fetchone()
        if not row or int(row["cancelled"] or 0) != 1:
            continue
        phone = str(row["patient_phone"] or "").strip()
        # Réactiver
        with store._conn() as c:
            c.execute(
                "UPDATE seen_appointments SET cancelled = 0 WHERE appointment_key = ?",
                (slot_key,),
            )
            phone_key = f"{date}|{time}|{phone}" if phone else ""
            if phone_key and phone_key != slot_key:
                c.execute(
                    "UPDATE seen_appointments SET cancelled = 0 WHERE appointment_key = ?",
                    (phone_key,),
                )
        stats["reactivated"] += 1
        store.add_log(
            phone or "+000000000",
            "agenda_slot_reactivated",
            f"key={slot_key} (present_after_false_cancel)",
            "doctolib",
        )
        if not phone or not settings.d360_api_key:
            continue
        # Re-confirmation automatique (corrige le faux cancel WA)
        try:
            send_confirmation_whatsapp(
                settings,
                patient_phone=phone,
                appointment_date=date,
                appointment_time=time,
                store=store,
            )
            store.set_confirmation_sent(
                phone,
                make_appointment_id(
                    patient_phone=phone, appointment_date=date, appointment_time=time
                ),
            )
            # Remettre le dossier actif sur ce créneau
            store.create_or_update_dossier_from_doctolib(
                {
                    "patient_phone": phone,
                    "patient_name": label,
                    "patient_email": "",
                    "appointment_date": date,
                    "appointment_time": time,
                    "appointment_id": make_appointment_id(
                        patient_phone=phone, appointment_date=date, appointment_time=time
                    ),
                }
            )
            with store._conn() as c:
                c.execute(
                    "UPDATE dossiers SET statut = 'actif', updated_at = ? WHERE patient_phone = ?",
                    (now_iso(), phone),
                )
                c.execute(
                    "UPDATE seen_appointments SET cancel_whatsapp_sent = 0, whatsapp_sent = 1, cancelled = 0 "
                    "WHERE appointment_key IN (?, ?)",
                    (slot_key, f"{date}|{time}|{normalize_e164_phone(phone)}"),
                )
            store.add_log(
                phone,
                "confirmation_rdv_sent",
                f"appointment_id=reactivate key={slot_key} source=agenda_reactivate",
                "whatsapp",
            )
            stats["reconfirmed"] += 1
            log.info("agenda reconfirmed after false cancel phone=%s key=%s", phone, slot_key)
        except Exception as exc:  # noqa: BLE001
            log.exception("reactivate reconfirm failed key=%s", slot_key)
            store.add_log(phone, "agenda_reactivate_failed", str(exc)[:200], "doctolib")
            stats["errors"] += 1
    return stats


def sync_agenda_new_appointments(store: Store, settings: Settings, *, weeks: int = 2) -> dict[str, Any]:
    """Scan agenda Doctolib Pro → nouveaux RDV → confirmation WhatsApp.

    Premier run (baseline) : enregistre tous les créneaux sans envoyer de WA.
    """
    from .doctolib_browser import enrich_calendar_appointment, list_calendar_appointments

    baseline_path = _agenda_baseline_path(settings)
    is_baseline = not baseline_path.is_file()

    stats: dict[str, Any] = {
        "baseline": is_baseline,
        "listed": 0,
        "new": 0,
        "skipped_seen": 0,
        "missing_phone": 0,
        "processed": 0,
        "whatsapp_sent": 0,
        "cancellations": {},
        "errors": 0,
    }

    try:
        events = list_calendar_appointments(settings, weeks=weeks)
    except Exception as exc:  # noqa: BLE001
        log.exception("agenda scan list failed")
        store.add_log("+000000000", "agenda_scan_failed", str(exc)[:300], "doctolib")
        stats["errors"] = 1
        stats["error"] = str(exc)[:200]
        return stats

    stats["listed"] = len(events)
    log.info("agenda scan listed=%s baseline=%s", len(events), is_baseline)

    try:
        from .agenda_cache import write_cache

        write_cache(settings, events=events, weeks=weeks, connected=True)
    except Exception:  # noqa: BLE001
        log.exception("agenda cache write failed")

    if not is_baseline:
        try:
            n_norm = store.normalize_seen_appointment_keys()
            if n_norm:
                log.info("normalized %s seen appointment keys", n_norm)
        except Exception:  # noqa: BLE001
            log.exception("normalize seen keys failed")

    for ev in events:
        slot_key = str(ev.get("slot_key") or "")
        if not slot_key:
            continue
        date = str(ev.get("appointment_date") or "")
        time = str(ev.get("appointment_time") or "")
        label = str(ev.get("label") or "")

        if store.is_appointment_seen(slot_key):
            stats["skipped_seen"] += 1
            continue

        # Même date+heure+label uniquement (jamais cross-day : sinon cancel→rebook sans WA)
        legacy_key = store.find_seen_by_time_and_label(
            appointment_time=time, label=label, appointment_date=date
        )
        if legacy_key and legacy_key != slot_key:
            store.remapat_seen_appointment_key(
                legacy_key,
                slot_key,
                appointment_date=date,
                appointment_time=time,
            )
            stats["skipped_seen"] += 1
            continue

        stats["new"] += 1

        # Baseline : mémoriser le créneau sans ouvrir la fiche ni WhatsApp
        if is_baseline:
            store.mark_appointment_seen(slot_key, appointment_date=date, appointment_time=time)
            continue

        # Ne pas spammer pour des créneaux déjà passés (rattrapage après panne scan)
        from datetime import date as date_cls

        try:
            if date and date_cls.fromisoformat(date) < date_cls.today():
                store.mark_appointment_seen(slot_key, appointment_date=date, appointment_time=time)
                stats["skipped_seen"] += 1
                stats["new"] -= 1
                continue
        except ValueError:
            pass

        try:
            extra = enrich_calendar_appointment(settings, ev)
        except Exception as exc:  # noqa: BLE001
            log.exception("agenda enrich failed slot=%s", slot_key)
            store.add_log(
                "+000000000",
                "agenda_enrich_failed",
                f"slot={slot_key} err={str(exc)[:200]}",
                "doctolib",
            )
            # Ne pas marquer "vu" pour réessayer (session / clic)
            stats["errors"] += 1
            continue

        phone = (extra.get("patient_phone") or "").strip()
        name = (extra.get("patient_name") or label).strip()
        email = (extra.get("patient_email") or "").strip()

        if not phone:
            stats["missing_phone"] += 1
            store.add_log(
                "+000000000",
                "agenda_missing_phone",
                f"slot={slot_key} label={label[:60]}",
                "doctolib",
            )
            # Ne pas marquer "vu" : on réessaiera au prochain scan
            continue

        phone_key = f"{date}|{time}|{normalize_e164_phone(phone)}"
        result = process_rdv_payload(
            store,
            settings,
            patient_phone=phone,
            patient_name=name or None,
            patient_email=email or None,
            appointment_date=date or None,
            appointment_time=time or None,
            appointment_id=None,
            source="agenda_scan",
            send_whatsapp=True,
        )
        # ok / already_confirmed / duplicate → succès (pas de double WA)
        # whatsapp_send_failed → NE PAS marquer vu, pour retenter au prochain cron
        wa_ok = result.reason in {"ok", "already_confirmed", "duplicate_appointment_id"}
        if result.reason == "whatsapp_send_failed":
            stats["errors"] = int(stats.get("errors") or 0) + 1
            log.warning("agenda WA failed slot=%s will_retry", slot_key)
            continue

        store.mark_appointment_seen(
            slot_key,
            patient_phone=normalize_e164_phone(phone),
            appointment_date=date,
            appointment_time=time,
            whatsapp_sent=wa_ok,
        )
        if phone_key != slot_key:
            store.mark_appointment_seen(
                phone_key,
                patient_phone=normalize_e164_phone(phone),
                appointment_date=date,
                appointment_time=time,
                whatsapp_sent=wa_ok,
            )
        stats["processed"] += 1
        if result.reason == "ok":
            stats["whatsapp_sent"] += 1
        log.info(
            "agenda slot=%s phone=%s reason=%s wa=%s",
            slot_key,
            phone,
            result.reason,
            wa_ok,
        )

    # Retry créneaux bloqués (vu mais WA jamais parti)
    if not is_baseline:
        from datetime import date as date_cls, timedelta as td

        today = date_cls.today()
        pending = store.list_pending_confirmation_retries(
            date_from=today.isoformat(),
            date_to=(today + td(days=7 * max(weeks, 1))).isoformat(),
        )
        for row in pending[:15]:
            pphone = str(row.get("patient_phone") or "").strip()
            pdate = str(row.get("appointment_date") or "").strip()
            ptime = str(row.get("appointment_time") or "").strip()
            pkey = str(row.get("appointment_key") or "")
            if not pphone or not pdate:
                continue
            if store.confirmation_already_sent(pphone, pdate, ptime):
                store.mark_appointment_seen(
                    pkey,
                    patient_phone=pphone,
                    appointment_date=pdate,
                    appointment_time=ptime,
                    whatsapp_sent=True,
                )
                continue
            try:
                result = process_rdv_payload(
                    store,
                    settings,
                    patient_phone=pphone,
                    appointment_date=pdate,
                    appointment_time=ptime,
                    source="agenda_retry",
                    send_whatsapp=True,
                )
            except Exception as exc:  # noqa: BLE001
                log.exception("agenda retry failed key=%s", pkey)
                store.add_log(pphone, "agenda_retry_failed", str(exc)[:200], "doctolib")
                stats["errors"] = int(stats.get("errors") or 0) + 1
                continue
            if result.reason in {"ok", "already_confirmed", "duplicate_appointment_id"}:
                store.mark_appointment_seen(
                    pkey,
                    patient_phone=pphone,
                    appointment_date=pdate,
                    appointment_time=ptime,
                    whatsapp_sent=True,
                )
                phone_key = f"{pdate}|{ptime}|{normalize_e164_phone(pphone)}"
                if phone_key != pkey:
                    store.mark_appointment_seen(
                        phone_key,
                        patient_phone=pphone,
                        appointment_date=pdate,
                        appointment_time=ptime,
                        whatsapp_sent=True,
                    )
                if result.reason == "ok":
                    stats["whatsapp_sent"] = int(stats.get("whatsapp_sent") or 0) + 1
                stats["processed"] = int(stats.get("processed") or 0) + 1
                log.info("agenda retry ok key=%s reason=%s", pkey, result.reason)

    if is_baseline:
        baseline_path.write_text(now_iso() + "\n", encoding="utf-8")
        store.add_log(
            "+000000000",
            "agenda_baseline_done",
            f"listed={stats['listed']} marked_new={stats['new']}",
            "doctolib",
        )
        log.info("agenda baseline completed listed=%s", stats["listed"])
    else:
        # Réparer les faux cancels : créneau encore sur l'agenda mais marqué annulé
        try:
            stats["reactivations"] = reactivate_false_cancellations(store, settings, events)
        except Exception as exc:  # noqa: BLE001
            log.exception("agenda reactivate failed")
            store.add_log("+000000000", "agenda_reactivate_scan_failed", str(exc)[:300], "doctolib")

        # Ne jamais traiter les annulations si le scan est vide / anormal
        # (sinon on croirait à tort que tous les RDV ont disparu).
        median_hint = 40  # cabinet typique ~100+/semaine ; seuil bas de sécurité
        if len(events) < 5 or (len(events) < median_hint and weeks >= 2 and len(events) < 20):
            stats["cancellations"] = {"skipped": "empty_or_suspicious_scan", "listed": len(events)}
            store.add_log(
                "+000000000",
                "agenda_cancel_skipped",
                f"listed={len(events)} reason=suspicious_empty_scan",
                "doctolib",
            )
        else:
            try:
                stats["cancellations"] = detect_and_notify_cancellations(
                    store, settings, events, weeks=weeks
                )
            except Exception as exc:  # noqa: BLE001
                log.exception("agenda cancel detection failed")
                store.add_log("+000000000", "agenda_cancel_scan_failed", str(exc)[:300], "doctolib")
                stats["errors"] = int(stats.get("errors") or 0) + 1

    store.add_log(
        "+000000000",
        "agenda_scan_done",
        json.dumps(stats, ensure_ascii=False),
        "doctolib",
    )
    return stats


from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import httpx

from . import brevo, d360
from .settings import Settings
from .store import Store
from .synthesis import send_dossier_synthesis_email

_log = logging.getLogger("cabinet_runtime")

SONNET_MODEL = "claude-sonnet-4-5"
ANALYSIS_PROMPT = (
    "Analyse ce document médical. Retourne UNIQUEMENT un JSON valide sans markdown: "
    "{doc_type: (ordonnance|mutuelle|attestation_droits|document_AT|inconnu), "
    "lisible: (true|false), raison_illisible: (null|flou|tronque|vide|corrompu), "
    "complet: (true|false)}"
)


def _read_text(config_dir: Path, name: str) -> str:
    return (config_dir / name).read_text(encoding="utf-8").strip()


def _cabinet_emails(config_dir: Path) -> tuple[str, str, str]:
    cab = config_dir / "cabinet-config.json"
    if not cab.exists():
        return "", "", "Cabinet"
    data = json.loads(cab.read_text(encoding="utf-8"))
    internal = str(data.get("internal_alert_email") or "").strip()
    from_e = str(data.get("from_email_address") or internal).strip()
    name = str(data.get("cabinet_name") or "Cabinet").strip()
    return internal, from_e, name


def _parse_analysis_json(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


def classify_doc_status(analysis: dict[str, Any], *, patient_phone: str, patient_email: str) -> str:
    lisible = analysis.get("lisible") is True
    if not lisible:
        return "illisible"
    doc_type = str(analysis.get("doc_type") or "inconnu")
    if doc_type == "ordonnance" and lisible:
        if patient_phone and patient_email:
            return "complet"
        return "incomplet_prioritaire"
    if doc_type != "ordonnance" and analysis.get("complet") is False:
        return "incomplet_non_bloquant"
    return "incomplet_prioritaire"


def analyze_document_sonnet(*, api_key: str, media_url: str, timeout: float = 60.0) -> dict[str, Any]:
    body = {
        "model": SONNET_MODEL,
        "max_tokens": 200,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "url", "url": media_url}},
                    {"type": "text", "text": ANALYSIS_PROMPT},
                ],
            }
        ],
    }
    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    with httpx.Client(timeout=timeout) as client:
        r = client.post("https://api.anthropic.com/v1/messages", headers=headers, json=body)
        r.raise_for_status()
        data = r.json()
    chunks = data.get("content") or []
    if not chunks or chunks[0].get("type") != "text":
        raise RuntimeError("Unexpected Sonnet response")
    return _parse_analysis_json(str(chunks[0].get("text", "")))


def handle_inbound_document(
    settings: Settings,
    store: Store,
    *,
    patient_phone: str,
    to_digits: str,
    media_id: str,
    message_type: str,
) -> dict[str, Any]:
    if not settings.d360_api_key:
        return {"status": "error", "reason": "missing_d360_api_key"}
    if not settings.anthropic_api_key:
        store.add_log(patient_phone, "document_control_skipped", "no ANTHROPIC_API_KEY", "system")
        return {"status": "skipped", "reason": "no_anthropic_key"}

    row = store.get_dossier_row(patient_phone)
    patient_email = str(row.get("patient_email") or "") if row else ""

    try:
        media_url = d360.fetch_media_download_url(api_key=settings.d360_api_key, media_id=media_id)
        analysis = analyze_document_sonnet(api_key=settings.anthropic_api_key, media_url=media_url)
    except Exception as exc:  # noqa: BLE001
        _log.exception("document analysis failed")
        store.add_log(patient_phone, "document_analysis_failed", str(exc)[:500], "system")
        return {"status": "error", "reason": str(exc)}

    doc_status = classify_doc_status(
        analysis,
        patient_phone=patient_phone,
        patient_email=patient_email,
    )
    missing = str(analysis.get("raison_illisible") or analysis.get("doc_type") or "")
    store.update_doc_status(patient_phone, doc_status, missing_docs=missing)

    actions: list[str] = []
    wa_body: str | None = None

    if doc_status == "illisible":
        wa_body = _read_text(settings.config_dir, "wa-relance-doc-illisible-message.txt").replace(
            "{{ doc_type }}", str(analysis.get("doc_type", "document"))
        )
        actions.extend(["wa_12.5", "email_cabinet_12.20", "email_patient_12.18"])
    elif doc_status == "complet":
        actions.append("mark_complet")
    elif doc_status == "incomplet_non_bloquant":
        wa_body = _read_text(settings.config_dir, "wa-relance-doc-manquant-message.txt").replace(
            "[DOCUMENT MANQUANT]", "document complementaire"
        )
        actions.extend(["wa_12.4", "email_patient_12.18"])
    else:
        wa_body = _read_text(settings.config_dir, "wa-relance-doc-manquant-message.txt").replace(
            "[DOCUMENT MANQUANT]", "ordonnance medicale"
        )
        actions.extend(["wa_12.4", "email_cabinet_12.19", "email_patient_12.18"])

    if wa_body:
        try:
            d360.send_text_message(
                api_key=settings.d360_api_key,
                url=settings.d360_messages_url,
                to_digits=to_digits,
                body=wa_body,
            )
            store.touch_last_outbound(patient_phone)
            store.add_log(
                patient_phone,
                "document_relance_wa_sent",
                f"status={doc_status} type={message_type}",
                "whatsapp",
            )
        except Exception as exc:  # noqa: BLE001
            store.add_log(patient_phone, "document_relance_wa_failed", str(exc)[:400], "whatsapp")

    if settings.brevo_api_key:
        to_email, from_email, cab_name = _cabinet_emails(settings.config_dir)
        if doc_status in {"illisible", "incomplet_prioritaire"} and to_email and from_email:
            if doc_status == "illisible":
                subj = f"Document illisible - {row.get('patient_name', patient_phone)} - {row.get('appointment_date', '')}"
                body = _read_text(settings.config_dir, "email-cabinet-document-illisible.txt")
            else:
                subj = f"Dossier prioritaire - {row.get('patient_name', patient_phone)} - {row.get('appointment_date', '')}"
                body = _read_text(settings.config_dir, "email-cabinet-dossier-prioritaire.txt")
            try:
                brevo.send_transactional_email(
                    api_key=settings.brevo_api_key,
                    sender_email=from_email,
                    sender_name=cab_name,
                    to_email=to_email,
                    subject=subj,
                    text_content=body,
                )
                store.add_log(patient_phone, "document_alert_cabinet_email", doc_status, "email")
            except Exception as exc:  # noqa: BLE001
                store.add_log(patient_phone, "document_alert_cabinet_failed", str(exc)[:400], "email")

        patient_mail = patient_email
        if doc_status != "complet" and patient_mail and from_email:
            try:
                brevo.send_transactional_email(
                    api_key=settings.brevo_api_key,
                    sender_email=from_email,
                    sender_name=cab_name,
                    to_email=patient_mail,
                    subject="Votre dossier - document(s) manquant(s)",
                    text_content=_read_text(settings.config_dir, "email-patient-dossier-incomplet.txt"),
                )
                store.mark_email_patient_incomplet_sent(patient_phone)
            except Exception as exc:  # noqa: BLE001
                store.add_log(patient_phone, "email_patient_incomplet_failed", str(exc)[:400], "email")

    if doc_status in {"illisible", "incomplet_prioritaire", "complet"}:
        send_dossier_synthesis_email(settings, store, patient_phone=patient_phone)

    store.add_log(
        patient_phone,
        "document_status_changed",
        f"type={message_type} analysis={analysis} status={doc_status}",
        "whatsapp",
    )
    return {
        "status": "document_processed",
        "doc_status": doc_status,
        "analysis": analysis,
        "actions": actions,
    }

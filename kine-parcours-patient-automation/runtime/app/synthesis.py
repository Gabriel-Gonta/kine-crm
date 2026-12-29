from __future__ import annotations

import json
import logging
from pathlib import Path

from . import brevo
from .settings import Settings
from .store import Store

_log = logging.getLogger("cabinet_runtime")


def _read_template(config_dir: Path) -> str:
    return (config_dir / "email-cabinet-dossier-synthese.txt").read_text(encoding="utf-8").strip()


def _cabinet_emails(config_dir: Path) -> tuple[str, str, str]:
    cab = config_dir / "cabinet-config.json"
    data = json.loads(cab.read_text(encoding="utf-8"))
    internal = str(data.get("internal_alert_email") or "").strip()
    from_e = str(data.get("from_email_address") or internal).strip()
    name = str(data.get("cabinet_name") or "Cabinet").strip()
    return internal, from_e, name


def build_synthesis_text(row: dict, *, last_message_summary: str = "") -> str:
    name = str(row.get("patient_name") or "Patient")
    return (
        f"Patient {name}, tel {row.get('patient_phone', '')}, "
        f"RDV {row.get('appointment_date', '—')} {row.get('appointment_time', '')}, "
        f"statut doc {row.get('doc_status', 'en_attente')}, "
        f"manquants: {row.get('missing_docs') or '—'}. "
        f"Dernier message: {last_message_summary[:500] or '—'}."
    )


def send_dossier_synthesis_email(
    settings: Settings,
    store: Store,
    *,
    patient_phone: str,
    last_message_summary: str = "",
) -> bool:
    """PDF : synthese dossier pour le cabinet (email interne)."""
    if not settings.brevo_api_key:
        return False
    to_email, from_email, cab_name = _cabinet_emails(settings.config_dir)
    if not to_email or not from_email:
        return False
    row = store.get_dossier_row(patient_phone)
    if not row:
        return False

    tpl = _read_template(settings.config_dir)
    name = str(row.get("patient_name") or "Patient")
    body = (
        tpl.replace("[PRENOM NOM]", name)
        .replace("[NOM PATIENT]", name)
        .replace("[TELEPHONE]", str(row.get("patient_phone") or ""))
        .replace("[EMAIL]", str(row.get("patient_email") or "—"))
        .replace("[DATE]", str(row.get("appointment_date") or "—"))
        .replace("[HEURE]", str(row.get("appointment_time") or "—"))
        .replace("[STATUT RDV]", str(row.get("statut") or "actif"))
        .replace("[DOC_STATUS]", str(row.get("doc_status") or "en_attente"))
        .replace("[MISSING_DOCS]", str(row.get("missing_docs") or "—"))
        .replace("[DERNIER_MESSAGE_RESUME]", last_message_summary[:800] or "—")
        .replace("[ESCALADE_ACTIVE]", "oui" if row.get("escalade_active") else "non")
    )
    subject = f"Synthese dossier - {name} - {row.get('appointment_date', '')}"
    try:
        brevo.send_transactional_email(
            api_key=settings.brevo_api_key,
            sender_email=from_email,
            sender_name=cab_name,
            to_email=to_email,
            subject=subject,
            text_content=body,
        )
        store.mark_synthese_sent(patient_phone)
        store.add_log(patient_phone, "dossier_synthese_cabinet_sent", "email", "email")
        return True
    except Exception as exc:  # noqa: BLE001
        _log.warning("synthesis email failed: %s", exc)
        store.add_log(patient_phone, "dossier_synthese_failed", str(exc)[:400], "email")
        return False

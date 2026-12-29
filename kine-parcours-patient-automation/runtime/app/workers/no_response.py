"""
Cas d'usage PDF : patient sans reponse apres message cabinet → SMS fallback + alerte e-mail.

Lancer depuis runtime/ :
  python3 -m app.workers.no_response
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .. import brevo
from ._common import load_settings_and_store

log = logging.getLogger(__name__)
TZ = ZoneInfo("Europe/Paris")


def _read_tpl(config_dir: Path, name: str) -> str:
    return (config_dir / name).read_text(encoding="utf-8").strip()


def _load_policy(config_dir: Path) -> dict:
    p = config_dir / "no-response-policy.json"
    return json.loads(p.read_text(encoding="utf-8"))


def _appt_dt(row: dict) -> datetime | None:
    d = (row.get("appointment_date") or "").strip()
    t = (row.get("appointment_time") or "09:00").strip()
    if not d:
        return None
    try:
        return datetime.fromisoformat(f"{d[:10]}T{t[:5]}:00").replace(tzinfo=TZ)
    except ValueError:
        return None


def _parse_iso(s: str) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(TZ)
    except ValueError:
        return None


def run(*, now: datetime | None = None) -> int:
    settings, store = load_settings_and_store()
    policy = _load_policy(settings.config_dir)
    idle_h = int(policy.get("idle_hours_after_last_outbound", 48))
    min_before = int(policy.get("min_hours_before_appointment", 6))

    if now is None:
        now = datetime.now(TZ)

    cab_path = settings.config_dir / "cabinet-config.json"
    cab = json.loads(cab_path.read_text(encoding="utf-8"))
    sender_sms = str(cab.get("sms_sender_id") or "KineCabinet")
    internal_email = str(cab.get("internal_alert_email") or "").strip()
    _from_email = str(cab.get("from_email_address") or internal_email).strip()
    _cab_name = str(cab.get("cabinet_name") or "Cabinet")

    sms_tpl = _read_tpl(settings.config_dir, str(policy.get("sms_template_file", "sms-no-response-message.txt")))
    _email_tpl = _read_tpl(
        settings.config_dir, str(policy.get("cabinet_email_body_template_file", "email-cabinet-patient-sans-reponse.txt"))
    )

    n = 0
    for row in store.list_no_response_candidates():
        r = dict(row)
        outbound = _parse_iso(str(r.get("last_outbound_at") or ""))
        if not outbound or now - outbound < timedelta(hours=idle_h):
            continue
        appt = _appt_dt(r)
        if appt is None:
            continue
        if appt <= now:
            continue
        if appt - now < timedelta(hours=min_before):
            continue

        phone = r["patient_phone"]
        pid = r["patient_id"]
        date_s = r.get("appointment_date") or ""
        time_s = r.get("appointment_time") or ""

        if settings.brevo_api_key and int(r.get("sms_opt_in") or 0) and settings.d360_api_key is not None:
            sms_body = sms_tpl.replace("[DATE]", date_s).replace("[HEURE]", time_s)
            try:
                brevo.send_transactional_sms(
                    api_key=settings.brevo_api_key,
                    sender=sender_sms,
                    recipient_e164=phone,
                    content=sms_body,
                )
                store.add_log(phone, "patient_sans_reponse_sms", "pdf=cas_usage", "sms")
            except Exception as exc:  # noqa: BLE001
                log.warning("SMS no-response failed %s: %s", phone, exc)
                store.add_log(phone, "patient_sans_reponse_sms_failed", str(exc)[:400], "sms")

        # Plus d'e-mail cabinet « patient sans réponse » (bruit inutile).
        store.mark_no_response_handled(pid)
        n += 1

    log.info("no_response worker processed %s dossiers", n)
    return n


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    run()


if __name__ == "__main__":
    main()

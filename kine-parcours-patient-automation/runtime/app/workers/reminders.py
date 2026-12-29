"""
Rappels J-1 / H-2 WhatsApp + SMS fallback Brevo (cron, ex. toutes les 10 min).

Lancer depuis le dossier runtime/ :
  python3 -m app.workers.reminders
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .. import brevo, d360
from ._common import load_settings_and_store

log = logging.getLogger(__name__)
TZ = ZoneInfo("Europe/Paris")


def _read_tpl(config_dir: Path, name: str) -> str:
    return (config_dir / name).read_text(encoding="utf-8").strip()


def _appt_paris(row: dict) -> datetime | None:
    d = (row.get("appointment_date") or "").strip()
    t = (row.get("appointment_time") or "09:00").strip()
    if not d or len(d) < 10:
        return None
    try:
        return datetime.fromisoformat(f"{d[:10]}T{t[:5]}:00").replace(tzinfo=TZ)
    except ValueError:
        return None


def _j1_run(settings, store, *, now: datetime | None = None) -> int:
    if not settings.d360_api_key:
        log.warning("D360_API_KEY vide, rappels J1 ignorés.")
        return 0
    if now is None:
        now = datetime.now(TZ)
    tomorrow = (now + timedelta(days=1)).date().isoformat()
    tpl = _read_tpl(settings.config_dir, "rappel-j1-message.txt")
    n = 0
    for row in store.list_reminder_j1_targets(tomorrow):
        r = dict(row)
        pid = r["patient_id"]
        phone = r["patient_phone"]
        date_s = r["appointment_date"] or ""
        time_s = r["appointment_time"] or ""
        body = tpl.replace("[DATE]", date_s).replace("[HEURE]", time_s)
        digits = phone.lstrip("+")
        try:
            resp = d360.send_text_message(
                api_key=settings.d360_api_key,
                url=settings.d360_messages_url,
                to_digits=digits,
                body=body,
            )
            wa_mid = ""
            for msg in resp.get("messages") or []:
                if isinstance(msg, dict) and msg.get("id"):
                    wa_mid = str(msg["id"])
                    break
            store.mark_reminder_j1_sent(pid, wa_message_id=wa_mid)
            store.add_log(
                phone,
                "rappel_j1_sent",
                f"patient_id={pid} wa_msg_id={wa_mid or 'unknown'}",
                "whatsapp",
            )
            n += 1
        except Exception as exc:  # noqa: BLE001
            log.exception("J1 fail %s", phone)
            store.add_log(phone, "rappel_j1_failed", str(exc)[:300], "whatsapp")
    return n


def _h2_run(settings, store, *, now: datetime | None = None) -> int:
    if not settings.d360_api_key:
        return 0
    if now is None:
        now = datetime.now(TZ)
    tpl = _read_tpl(settings.config_dir, "rappel-h2-message.txt")
    n = 0
    for row in store.list_reminder_h2_candidates():
        r = dict(row)
        appt = _appt_paris(r)
        if appt is None:
            continue
        minutes_to = (appt - now).total_seconds() / 60.0
        # Fenêtre ~2h avant le RDV (tolérance cron)
        if not (105 <= minutes_to <= 135):
            continue
        pid = r["patient_id"]
        phone = r["patient_phone"]
        time_s = r["appointment_time"] or ""
        body = tpl.replace("[HEURE]", time_s)
        digits = phone.lstrip("+")
        try:
            d360.send_text_message(
                api_key=settings.d360_api_key,
                url=settings.d360_messages_url,
                to_digits=digits,
                body=body,
            )
            store.mark_reminder_h2_sent(pid)
            store.add_log(phone, "rappel_h2_sent", f"patient_id={pid}", "whatsapp")
            n += 1
        except Exception as exc:  # noqa: BLE001
            log.exception("H2 fail %s", phone)
            store.add_log(phone, "rappel_h2_failed", str(exc)[:300], "whatsapp")
    return n


def _parse_iso_dt(s: str) -> datetime | None:
    s = s.strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ)
        return dt.astimezone(TZ)
    except ValueError:
        return None


def _sms_fallback_run(settings, store, *, now: datetime | None = None) -> int:
    if not settings.sms_fallback_enabled or not settings.brevo_api_key:
        return 0
    tpl = _read_tpl(settings.config_dir, "sms-fallback-j1-message.txt")
    delay = max(5, int(settings.sms_fallback_delay_minutes))
    if now is None:
        now = datetime.now(TZ)
    n = 0
    for row in store.list_sms_fallback_candidates():
        r = dict(row)
        sent_at = _parse_iso_dt(str(r.get("reminder_j1_sent_at") or ""))
        if sent_at is None:
            continue
        if (now - sent_at).total_seconds() < delay * 60:
            continue
        pid = r["patient_id"]
        phone = r["patient_phone"]
        date_s = r["appointment_date"] or ""
        time_s = r["appointment_time"] or ""
        body = tpl.replace("[DATE]", date_s).replace("[HEURE]", time_s)
        sender = "Cabinet"
        cab = settings.config_dir / "cabinet-config.json"
        if cab.exists():
            import json

            data = json.loads(cab.read_text(encoding="utf-8"))
            sender = str(data.get("sms_sender_id") or sender)[:11]
        try:
            brevo.send_transactional_sms(
                api_key=settings.brevo_api_key,
                sender=sender,
                recipient_e164=phone if phone.startswith("+") else f"+{phone}",
                content=body,
            )
            store.mark_sms_j1_sent(pid)
            store.add_log(phone, "sms_fallback_j1_sent", f"patient_id={pid}", "sms")
            n += 1
        except Exception as exc:  # noqa: BLE001
            log.exception("SMS fallback %s", phone)
            store.add_log(phone, "sms_fallback_failed", str(exc)[:300], "sms")
    return n


def run_reminders(settings, store, *, now: datetime | None = None) -> tuple[int, int, int]:
    """Retourne (j1, h2, sms). Pour les tests, passer `now` en Europe/Paris."""
    if now is None:
        now = datetime.now(TZ)
    j1 = _j1_run(settings, store, now=now)
    h2 = _h2_run(settings, store, now=now)
    sms = _sms_fallback_run(settings, store, now=now)
    return j1, h2, sms


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings, store = load_settings_and_store()
    j1, h2, sms = run_reminders(settings, store)
    log.info("reminders done j1=%s h2=%s sms=%s", j1, h2, sms)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

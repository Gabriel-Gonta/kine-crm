"""
Message post-consultation (après RDV + 60 min), avec garde horaires calmes.

  python3 -m app.workers.post_consult
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .. import d360
from ._common import load_settings_and_store

log = logging.getLogger(__name__)
TZ = ZoneInfo("Europe/Paris")


def _load_quiet_policy(config_dir: Path) -> dict:
    p = config_dir / "quiet-hours-policy.json"
    if not p.exists():
        return {
            "timezone": "Europe/Paris",
            "allowed_hours_start": "09:00",
            "allowed_hours_end": "19:00",
            "allowed_weekdays": ["monday", "tuesday", "wednesday", "thursday", "friday"],
        }
    return json.loads(p.read_text(encoding="utf-8"))


def _non_urgent_send_allowed(now: datetime, policy: dict) -> bool:
    tz = ZoneInfo(policy.get("timezone") or "Europe/Paris")
    local = now.astimezone(tz)
    wd = local.strftime("%A").lower()
    allowed_days = [str(x).lower() for x in policy.get("allowed_weekdays", [])]
    if wd not in allowed_days:
        return False
    start_s = policy.get("allowed_hours_start", "09:00")
    end_s = policy.get("allowed_hours_end", "19:00")
    sh, sm = int(start_s.split(":")[0]), int(start_s.split(":")[1])
    eh, em = int(end_s.split(":")[0]), int(end_s.split(":")[1])
    cur = local.hour * 60 + local.minute
    return sh * 60 + sm <= cur <= eh * 60 + em


def _doctolib_link(config_dir: Path) -> str:
    cab = config_dir / "cabinet-config.json"
    if not cab.exists():
        return "https://www.doctolib.fr/"
    data = json.loads(cab.read_text(encoding="utf-8"))
    return str(data.get("doctolib_link") or "https://www.doctolib.fr/")


def _parse_appt_dt(s: str) -> datetime | None:
    s = (s or "").strip()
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


def run_post_consult(settings, store, *, now: datetime | None = None) -> int:
    """Retourne le nombre de messages envoyés (tests : passer `now` en Europe/Paris)."""
    if not settings.d360_api_key:
        log.warning("D360_API_KEY vide, post-consult ignoré.")
        return 0
    policy = _load_quiet_policy(settings.config_dir)
    tpl = (settings.config_dir / "post-consultation-message.txt").read_text(encoding="utf-8").strip()
    link = _doctolib_link(settings.config_dir)
    body_tpl = tpl.replace("[LIEN]", link) if "[LIEN]" in tpl else tpl
    if now is None:
        now = datetime.now(TZ)
    n = 0
    for row in store.list_post_consult_candidates():
        r = dict(row)
        appt = _parse_appt_dt(str(r.get("appointment_datetime") or ""))
        if appt is None:
            continue
        if appt > now - timedelta(minutes=60):
            continue
        phone = r["patient_phone"]
        if not _non_urgent_send_allowed(now, policy):
            store.add_log(phone, "postconsult_differe_quiet_hours", "quiet-hours-policy", "system")
            continue
        body = body_tpl
        digits = phone.lstrip("+")
        try:
            d360.send_text_message(
                api_key=settings.d360_api_key,
                url=settings.d360_messages_url,
                to_digits=digits,
                body=body,
            )
            store.mark_post_consult_sent(r["patient_id"])
            store.add_log(phone, "postconsult_sent", f"patient_id={r['patient_id']}", "whatsapp")
            n += 1
        except Exception as exc:  # noqa: BLE001
            log.exception("postconsult %s", phone)
            store.add_log(phone, "postconsult_failed", str(exc)[:300], "whatsapp")
    return n


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings, store = load_settings_and_store()
    n = run_post_consult(settings, store)
    log.info("post_consult done sent=%s", n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

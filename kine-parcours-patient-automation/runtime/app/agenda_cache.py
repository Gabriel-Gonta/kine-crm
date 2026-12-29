"""Cache agenda Doctolib pour l'admin (évite un Playwright à chaque ouverture)."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .doctolib_browser import list_calendar_appointments
from .settings import Settings
from .store import Store

log = logging.getLogger("cabinet_runtime.agenda_cache")

# ~5 semaines ≈ mois à venir (plafond navigateur)
PRELOAD_WEEKS = 5


def _cache_path(settings: Settings) -> Path:
    return Path(settings.sqlite_path).resolve().parent / "agenda-live-cache.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_cache(settings: Settings) -> dict[str, Any] | None:
    path = _cache_path(settings)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def write_cache(
    settings: Settings,
    *,
    events: list[dict[str, Any]],
    weeks: int,
    error: str = "",
    connected: bool | None = None,
) -> dict[str, Any]:
    prev = read_cache(settings) or {}
    if connected is None:
        connected = bool(prev.get("connected")) if error else True
        if error:
            connected = False
    payload = {
        "updated_at": _now_iso(),
        "weeks": weeks,
        "error": error,
        "connected": bool(connected),
        "events": [
            {
                "appointment_date": str(e.get("appointment_date") or ""),
                "appointment_time": str(e.get("appointment_time") or ""),
                "label": str(e.get("label") or ""),
                "slot_key": str(e.get("slot_key") or ""),
            }
            for e in events
        ],
    }
    path = _cache_path(settings)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return payload


def refresh_live_cache(settings: Settings, *, weeks: int = PRELOAD_WEEKS) -> dict[str, Any]:
    """Scrape agenda Pro et persiste le cache (mois à venir). Lève RuntimeError si KO."""
    events = list_calendar_appointments(settings, weeks=weeks)
    return write_cache(settings, events=events, weeks=weeks, connected=True)


def session_status(settings: Settings, *, live_check: bool = False) -> dict[str, Any]:
    """Statut session pour l'admin.

    Par défaut : lecture cache uniquement (rapide).
    live_check=True : ping Playwright (lent, réservé au keepalive / refresh).
    """
    cache = read_cache(settings)
    cache_err = str((cache or {}).get("error") or "")
    events_n = len((cache or {}).get("events") or [])
    updated = (cache or {}).get("updated_at") or ""

    if not live_check:
        connected = bool((cache or {}).get("connected"))
        low = cache_err.lower()
        if any(x in low for x in ("connect", "0 créneau", "capacité", "capacite", "diverted")):
            connected = False
        elif events_n == 0 and cache_err:
            connected = False
        return {
            "connected": connected,
            "cache_updated_at": updated,
            "cache_error": cache_err,
            "cache_events": events_n,
        }

    # Check live (worker / refresh manuel uniquement)
    from .doctolib_browser import session_is_logged_in

    try:
        ok = bool(session_is_logged_in(settings))
    except Exception as exc:  # noqa: BLE001
        log.warning("session_status live failed: %s", exc)
        return {
            "connected": False,
            "error": str(exc)[:200],
            "cache_updated_at": updated,
            "cache_error": cache_err,
            "cache_events": events_n,
        }
    low = cache_err.lower()
    if any(x in low for x in ("connect", "0 créneau", "capacité", "capacite", "diverted")):
        ok = False
    elif events_n == 0 and cache_err:
        ok = False
    return {
        "connected": ok,
        "cache_updated_at": updated,
        "cache_error": cache_err,
        "cache_events": events_n,
    }


def merge_admin_agenda(
    store: Store,
    settings: Settings,
    *,
    date_from: str,
    date_to: str,
) -> dict[str, Any]:
    """Fusionne cache live + seen_appointments (pastilles WA) — sans Playwright."""
    db_rows = store.list_agenda_for_admin(date_from=date_from, date_to=date_to)
    by_slot: dict[str, dict[str, Any]] = {}

    def _slot_id(date: str, time: str, label: str, phone: str) -> str:
        if phone.startswith("+"):
            return f"{date}|{time}|{phone}"
        return f"{date}|{time}|{(label or '').lower()}"

    for r in db_rows:
        date = str(r.get("appointment_date") or "")
        time = str(r.get("appointment_time") or "")
        if not date or date < date_from or date > date_to:
            continue
        phone = str(r.get("patient_phone") or "").strip()
        label = str(r.get("label") or "")
        sid = _slot_id(date, time, label, phone)
        by_slot[sid] = {
            "appointment_date": date,
            "appointment_time": time,
            "label": label,
            "patient_phone": phone,
            "whatsapp_sent": bool(int(r.get("whatsapp_sent") or 0)),
            "cancelled": bool(int(r.get("cancelled") or 0)),
            "cancel_whatsapp_sent": bool(int(r.get("cancel_whatsapp_sent") or 0)),
            "first_seen_at": str(r.get("first_seen_at") or ""),
            "source": "db",
        }

    cache = read_cache(settings) or {}
    live_events = cache.get("events") or []
    for e in live_events:
        date = str(e.get("appointment_date") or "")
        time = str(e.get("appointment_time") or "")
        label = str(e.get("label") or "")
        if not date or date < date_from or date > date_to:
            continue
        matched = None
        for _sid, row in by_slot.items():
            if row["appointment_date"] != date or row["appointment_time"] != time:
                continue
            rl = (row.get("label") or "").lower()
            if not label or not rl or any(t in rl for t in label.lower().split() if len(t) >= 3):
                matched = row
                break
        if matched is not None:
            if label and not matched.get("label"):
                matched["label"] = label
            matched["source"] = "db+live"
            continue
        sid = _slot_id(date, time, label, "")
        by_slot[sid] = {
            "appointment_date": date,
            "appointment_time": time,
            "label": label,
            "patient_phone": "",
            "whatsapp_sent": False,
            "cancelled": False,
            "cancel_whatsapp_sent": False,
            "first_seen_at": "",
            "source": "live",
        }

    slots = list(by_slot.values())
    slots.sort(key=lambda x: (x["appointment_date"], x["appointment_time"], x.get("label") or ""))
    sess = session_status(settings, live_check=False)
    return {
        "date_from": date_from,
        "date_to": date_to,
        "slots": slots,
        "session": sess,
        "cache_updated_at": cache.get("updated_at") or "",
        "live_error": cache.get("error") or "",
    }

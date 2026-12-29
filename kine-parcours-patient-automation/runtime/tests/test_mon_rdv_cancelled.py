"""Tests mon_rdv / annulation : un créneau annulé ne doit plus jamais être cité."""

from __future__ import annotations

from datetime import date as _date, timedelta
from pathlib import Path

from app.store import Store


def test_mon_rdv_ignores_cancelled_even_if_dossier_stale(tmp_path: Path) -> None:
    db = tmp_path / "t.db"
    store = Store(db)
    store.init()
    phone = "+33600000001"
    date, time = (_date.today() + timedelta(days=20)).isoformat(), "09:00"  # toujours dans le futur

    store.create_or_update_dossier_from_doctolib(
        {
            "patient_phone": phone,
            "patient_name": "DURAND",
            "patient_email": "",
            "appointment_date": date,
            "appointment_time": time,
            "appointment_id": "EXT-1",
        }
    )
    store.mark_appointment_seen(
        f"{date}|{time}|durand camille",
        patient_phone=phone,
        appointment_date=date,
        appointment_time=time,
        whatsapp_sent=True,
    )
    store.mark_appointment_seen(
        f"{date}|{time}|{phone}",
        patient_phone=phone,
        appointment_date=date,
        appointment_time=time,
        whatsapp_sent=True,
    )

    assert store.get_active_upcoming_appointment(phone) is not None

    # Annule une seule clé → toutes les clés + dossier doivent suivre
    store.mark_appointment_cancelled(f"{date}|{time}|durand camille", cancel_whatsapp_sent=True)

    active = store.get_active_upcoming_appointment(phone)
    assert active is None

    d = store.get_dossier_by_phone(phone)
    assert d is not None
    assert not (d.appointment_date or "").strip()


def test_mon_rdv_self_heals_stale_dossier(tmp_path: Path) -> None:
    db = tmp_path / "t2.db"
    store = Store(db)
    store.init()
    phone = "+33600000001"
    date, time = (_date.today() + timedelta(days=30)).isoformat(), "10:00"

    store.mark_appointment_seen(
        f"{date}|{time}|{phone}",
        patient_phone=phone,
        appointment_date=date,
        appointment_time=time,
        whatsapp_sent=True,
    )
    store.mark_appointment_cancelled(f"{date}|{time}|{phone}", cancel_whatsapp_sent=True)

    store.upsert_minimal_dossier(phone)
    with store._conn() as c:
        c.execute(
            "UPDATE dossiers SET appointment_date=?, appointment_time=?, statut='actif' WHERE patient_phone=?",
            (date, time, phone),
        )

    assert store.get_active_upcoming_appointment(phone) is None
    d = store.get_dossier_by_phone(phone)
    assert d is not None
    assert not (d.appointment_date or "").strip()

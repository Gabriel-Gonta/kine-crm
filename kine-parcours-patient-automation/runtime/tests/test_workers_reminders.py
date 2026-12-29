from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.settings import Settings
from app.store import Store
from app.workers.reminders import run_reminders

from tests.conftest import insert_dossier

TZ = ZoneInfo("Europe/Paris")


def test_j1_sends_for_tomorrow_appointment(
    test_settings: Settings, store: Store, monkeypatch: pytest.MonkeyPatch
):
    sent: list[str] = []

    def fake_send(**kw: object) -> dict:
        sent.append(str(kw.get("to_digits")))
        return {"messages": [{"id": "wamid.j1-test-worker"}]}

    monkeypatch.setattr("app.workers.reminders.d360.send_text_message", fake_send)

    now = datetime(2026, 5, 13, 14, 0, tzinfo=TZ)
    tomorrow = (now + timedelta(days=1)).date().isoformat()
    insert_dossier(
        store,
        patient_id="j1-1",
        patient_phone="+33611112222",
        appointment_date=tomorrow,
        appointment_time="10:00",
        statut="actif",
        reminder_j1_sent=0,
        welcome_sent=1,
        whatsapp_opt_in=1,
    )

    j1, h2, sms = run_reminders(test_settings, store, now=now)
    assert j1 == 1
    assert h2 == 0
    assert sms == 0
    assert sent == ["33611112222"]


def test_h2_window_after_j1(
    test_settings: Settings, store: Store, monkeypatch: pytest.MonkeyPatch
):
    sent: list[str] = []

    def fake_send(**kw: object) -> None:
        sent.append(str(kw.get("to_digits")))

    monkeypatch.setattr("app.workers.reminders.d360.send_text_message", fake_send)

    # RDV le même jour à 14:00, maintenant 12:00 → 120 min avant (dans [105, 135])
    d = datetime(2026, 5, 14, 12, 0, tzinfo=TZ).date().isoformat()
    insert_dossier(
        store,
        patient_id="h2-1",
        patient_phone="+33633334444",
        appointment_date=d,
        appointment_time="14:00",
        statut="actif",
        reminder_j1_sent=1,
        reminder_h2_sent=0,
        welcome_sent=1,
        whatsapp_opt_in=1,
    )

    now = datetime(2026, 5, 14, 12, 0, tzinfo=TZ)
    j1, h2, sms = run_reminders(test_settings, store, now=now)
    assert j1 == 0
    assert h2 == 1
    assert sent == ["33633334444"]

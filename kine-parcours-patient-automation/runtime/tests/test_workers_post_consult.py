from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.settings import Settings
from app.store import Store
from app.workers.post_consult import run_post_consult

from tests.conftest import insert_dossier

TZ = ZoneInfo("Europe/Paris")


def test_post_consult_sends_after_grace(
    test_settings: Settings, store: Store, monkeypatch: pytest.MonkeyPatch
):
    sent: list[str] = []

    def fake_send(**kw: object) -> None:
        sent.append(str(kw.get("to_digits")))

    monkeypatch.setattr("app.workers.post_consult.d360.send_text_message", fake_send)

    insert_dossier(
        store,
        patient_id="pc-1",
        patient_phone="+33655556666",
        appointment_datetime="2026-05-14T11:00:00",
        statut="actif",
        postconsult_sent=0,
        welcome_sent=1,
        whatsapp_opt_in=1,
    )

    # Mercredi 14 mai 2026 14:00 Paris → RDV 11:00 + 60 min = 12:00, donc > 60 min après RDV
    now = datetime(2026, 5, 14, 14, 0, tzinfo=TZ)
    n = run_post_consult(test_settings, store, now=now)
    assert n == 1
    assert sent == ["33655556666"]


def test_post_consult_defers_outside_quiet_hours(
    test_settings: Settings, store: Store, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("app.workers.post_consult.d360.send_text_message", lambda **kw: None)

    insert_dossier(
        store,
        patient_id="pc-2",
        patient_phone="+33677778888",
        appointment_datetime="2026-05-16T11:00:00",
        statut="actif",
        postconsult_sent=0,
        welcome_sent=1,
        whatsapp_opt_in=1,
    )

    # Samedi 16 mai 2026 14:00 → hors jours ouvrés si policy défaut lun–ven
    now = datetime(2026, 5, 16, 14, 0, tzinfo=TZ)
    n = run_post_consult(test_settings, store, now=now)
    assert n == 0
    with store._conn() as c:
        row = c.execute(
            "SELECT event_type FROM logs WHERE patient_phone = ? ORDER BY id DESC LIMIT 1",
            ("+33677778888",),
        ).fetchone()
    assert row and row[0] == "postconsult_differe_quiet_hours"

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.dispatcher_service import handle_webhook_payload
from app.settings import Settings
from app.store import Store

from tests.conftest import CONFIG_DIR, insert_dossier


def _sample_text_payload(*, from_digits: str = "33612345678", body: str = "où est le cabinet") -> dict[str, Any]:
    path = Path(__file__).resolve().parents[1] / "examples" / "meta_webhook_inbound_text.sample.json"
    import json

    p = json.loads(path.read_text(encoding="utf-8"))
    p["entry"][0]["changes"][0]["value"]["messages"][0]["from"] = from_digits
    p["entry"][0]["changes"][0]["value"]["messages"][0]["text"]["body"] = body
    return p


def test_webhook_status_delivered_marks_j1(test_settings: Settings, store: Store):
    insert_dossier(
        store,
        patient_id="pid-j1-status",
        patient_phone="+33600000001",
        reminder_j1_sent=1,
        reminder_j1_wa_message_id="wamid.j1-test-001",
        wa_j1_delivered=0,
        sms_j1_sent=0,
        whatsapp_opt_in=1,
        sms_opt_in=1,
    )
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "statuses": [
                                {
                                    "id": "wamid.j1-test-001",
                                    "status": "delivered",
                                    "timestamp": "1715689300",
                                    "recipient_id": "33600000001",
                                }
                            ]
                        },
                    }
                ]
            }
        ],
    }
    r = handle_webhook_payload(test_settings, store, payload)
    assert r["status"] == "status_processed"
    assert r["j1_delivery_matched"] == 1
    with store._conn() as c:
        row = c.execute(
            "SELECT wa_j1_delivered FROM dossiers WHERE patient_phone = ?",
            ("+33600000001",),
        ).fetchone()
    assert row and int(row[0]) == 1


def test_webhook_ignored_status_only(test_settings: Settings, store: Store, monkeypatch: pytest.MonkeyPatch):
    calls: list[dict[str, Any]] = []

    def cap(**kw: Any) -> None:
        calls.append(kw)

    monkeypatch.setattr("app.dispatcher_service.d360.send_text_message", cap)
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"field": "messages", "value": {"statuses": [{"id": "s1"}]}}]}],
    }
    r = handle_webhook_payload(test_settings, store, payload)
    assert r == {"status": "ignored", "reason": "no_inbound_message"}
    assert calls == []


def test_webhook_welcome_then_reply(
    test_settings: Settings, store: Store, monkeypatch: pytest.MonkeyPatch
):
    calls: list[dict[str, Any]] = []

    def cap(**kw: Any) -> None:
        calls.append(kw)

    monkeypatch.setattr("app.dispatcher_service.d360.send_text_message", cap)
    phone = "+33699887766"
    insert_dossier(
        store,
        patient_id="pid-welcome",
        patient_phone=phone,
        welcome_sent=0,
        whatsapp_opt_in=1,
    )

    p = _sample_text_payload(from_digits="33699887766", body="accès")
    r1 = handle_webhook_payload(test_settings, store, p)
    assert r1["status"] == "welcome_sent"
    assert len(calls) == 1
    assert len(calls[0].get("body", "")) > 10

    r2 = handle_webhook_payload(test_settings, store, p)
    assert r2["status"] == "replied"
    assert r2.get("intent") == "faq_acces"
    assert len(calls) == 2


def test_annulation_sends_cabinet_email(
    test_settings: Settings, store: Store, monkeypatch: pytest.MonkeyPatch
):
    wa_calls: list[dict[str, Any]] = []
    mail_calls: list[dict[str, Any]] = []

    def cap_wa(**kw: Any) -> None:
        wa_calls.append(kw)

    def cap_mail(**kw: Any) -> None:
        mail_calls.append(kw)

    monkeypatch.setattr("app.dispatcher_service.d360.send_text_message", cap_wa)
    monkeypatch.setattr("app.dispatcher_service.brevo.send_transactional_email", cap_mail)
    monkeypatch.setattr(test_settings, "brevo_api_key", "test-brevo-key")
    monkeypatch.setattr(test_settings, "d360_api_key", "test-d360")
    monkeypatch.setattr(test_settings, "intent_classifier", "heuristic")

    phone = "+33611223344"
    insert_dossier(
        store,
        patient_id="pid-annul",
        patient_phone=phone,
        welcome_sent=1,
        whatsapp_opt_in=1,
        appointment_date="2026-09-20",
        appointment_time="10:00",
        patient_name="Test Patient",
    )

    p = _sample_text_payload(from_digits="33611223344", body="Je voudrais annuler mon rendez-vous")
    r = handle_webhook_payload(test_settings, store, p)
    assert r["status"] == "replied"
    assert r.get("intent") == "annulation"
    assert mail_calls, "cabinet email should be sent"
    assert "annulation" in mail_calls[0]["subject"].lower() or "Annulation" in mail_calls[0]["subject"]
    assert any("transmis" in (c.get("body") or "").lower() for c in wa_calls)
    row = store.get_dossier_by_phone(phone)
    assert row is not None and row.escalade_active == 1


def test_config_templates_exist():
    """Évite les déploiements sans fichiers message (noms kebab-case)."""
    required = [
        "wa-accueil-message.txt",
        "faq-acces-message.txt",
        "rappel-j1-message.txt",
        "rappel-h2-message.txt",
        "post-consultation-message.txt",
        "wa-confirmation-rdv-message.txt",
        "wa-annulation-message.txt",
        "email-cabinet-demande-annulation.txt",
        "wa-annulation-rdv-detectee-message.txt",
    ]
    for name in required:
        p = CONFIG_DIR / name
        assert p.is_file() and p.read_text(encoding="utf-8").strip(), f"missing or empty: {p}"

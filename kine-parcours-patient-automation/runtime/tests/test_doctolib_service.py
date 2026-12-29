from __future__ import annotations

from app import doctolib_service


def test_parse_email_heuristic():
    body = """Patient: Dupont Jean.
Telephone: +33 6 12 34 56 78
Email: jean@example.com
Date: 2026-06-21
Heure: 10:30
Reference: RDV-ABC-99"""
    p = doctolib_service.parse_email_heuristic(body)
    assert p["patient_phone"] == "+33612345678"
    assert p["appointment_date"] == "2026-06-21"
    assert p["appointment_time"] == "10:30"
    assert p["appointment_id"] == "RDV-ABC-99"


def test_classify_subject_confirmation():
    assert doctolib_service.classify_subject("Confirmation de rendez-vous") == "confirmation"


def test_classify_subject_ignore():
    assert doctolib_service.classify_subject("Newsletter") == "ignore"


def test_parse_subject_datetime():
    date, time = doctolib_service.parse_subject_datetime(
        "[Nouveau rendez-vous] - jeudi 20 août 2026 à 09h00"
    )
    assert date == "2026-08-20"
    assert time == "09:00"


def test_classify_subject_annulation():
    assert doctolib_service.classify_subject("[Rendez-vous annulé] - mardi 15 septembre 2026 à 16h00") == "annulation"


def test_classify_subject_rejects_loose_annul():
    assert doctolib_service.classify_subject("Politique d'annulation du cabinet") == "ignore"
    assert doctolib_service.classify_subject("Rappel : conditions d'annulation") == "ignore"
    assert doctolib_service.is_doctolib_cancellation_subject("Newsletter annulation") is False


def test_send_cancellation_whatsapp_requires_email_source():
    import pytest

    class _S:
        d360_template_cancellation = ""
        d360_api_key = "x"
        d360_messages_url = "https://example.invalid"
        d360_template_lang = "fr"
        config_dir = __import__("pathlib").Path(".")

    with pytest.raises(RuntimeError, match="refusé"):
        doctolib_service.send_cancellation_whatsapp(
            _S(),  # type: ignore[arg-type]
            patient_phone="+33600000000",
            appointment_date="2026-09-24",
            appointment_time="10:00",
            source="agenda_scan",
        )


def test_detect_and_notify_cancellations_never_sends():
    stats = doctolib_service.detect_and_notify_cancellations(
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        [{"slot_key": "x"}],
        weeks=2,
    )
    assert stats["disabled"] == 1
    assert stats["cancelled_sent"] == 0


def test_parse_subject_datetime_annulation():
    date, time = doctolib_service.parse_subject_datetime(
        "[Rendez-vous annulé] - mercredi 16 septembre 2026 à 16h00"
    )
    assert date == "2026-09-16"
    assert time == "16:00"


def test_make_appointment_id_stable_across_sources():
    a = doctolib_service.make_appointment_id(
        patient_phone="+33612345678",
        appointment_date="2026-09-22",
        appointment_time="09:00",
        hint="email",
    )
    b = doctolib_service.make_appointment_id(
        patient_phone="+33612345678",
        appointment_date="2026-09-22",
        appointment_time="09:00",
        hint="agenda_scan",
    )
    assert a == b
    assert a.startswith("EXT-")


def test_extract_doctolib_urls():
    body = "Accédez à votre agenda ( https://pro.doctolib.fr/pages/appointments/abc123 )"
    urls = doctolib_service.extract_doctolib_urls(body)
    assert urls[0].startswith("https://pro.doctolib.fr/pages/appointments/")

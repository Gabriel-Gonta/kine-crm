from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.settings import Settings
from app.store import Store

# runtime/tests -> runtime -> kine-parcours-patient-automation
_AUTOMATION_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = _AUTOMATION_ROOT / "automation-core" / "config"


@pytest.fixture
def config_dir() -> Path:
    assert CONFIG_DIR.is_dir(), f"Missing config dir: {CONFIG_DIR}"
    return CONFIG_DIR


@pytest.fixture
def test_settings(tmp_path: Path, config_dir: Path) -> Settings:
    # BaseSettings : utiliser les clés d’alias (ex. D360_API_KEY), pas les kwargs Python
    # (sinon pydantic-settings les ignore). model_validate priorise ce dict sur le .env.
    return Settings.model_validate(
        {
            "D360_API_KEY": "test-d360-key",
            "D360_MESSAGES_URL": "https://example.invalid/waba",
            "SQLITE_PATH": str((tmp_path / "cabinet_test.db").resolve()),
            "CONFIG_DIR": str(config_dir.resolve()),
            "WEBHOOK_SECRET": "unit-test-secret",
            "ANTHROPIC_API_KEY": "",
            "SMS_FALLBACK_ENABLED": False,
        }
    )


@pytest.fixture
def store(test_settings: Settings) -> Store:
    s = Store(test_settings.sqlite_path)
    s.init()
    return s


def insert_dossier(store: Store, **fields: str | int) -> None:
    """Insert one dossiers row (defaults + overrides)."""
    store.init()
    defaults: dict[str, str | int] = {
        "patient_id": "pid-test-1",
        "patient_phone": "+33601020304",
        "patient_first_name": "",
        "patient_last_name": "",
        "patient_name": "",
        "patient_email": "",
        "whatsapp_opt_in": 1,
        "sms_opt_in": 0,
        "preferred_channel": "whatsapp",
        "appointment_id": "APT-1",
        "appointment_date": "",
        "appointment_time": "",
        "appointment_type": "",
        "praticien_name": "",
        "statut": "actif",
        "doc_status": "en_attente",
        "confirmation_sent": 0,
        "welcome_sent": 1,
        "reminder_j1_sent": 0,
        "reminder_h2_sent": 0,
        "nb_messages_sans_resolution": 0,
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    defaults.update(fields)
    cols = ", ".join(defaults.keys())
    placeholders = ", ".join(["?"] * len(defaults))
    with sqlite3.connect(store.db_path) as conn:
        conn.execute(f"INSERT INTO dossiers ({cols}) VALUES ({placeholders})", tuple(defaults.values()))
        conn.commit()

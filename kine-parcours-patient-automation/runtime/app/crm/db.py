"""Base de données du CRM (SQLite, WAL, clés étrangères actives).

Toutes les tables du CRM sont préfixées pour cohabiter avec les tables historiques
(`dossiers`, `logs`, `seen_appointments`) du serveur WhatsApp, qui restent intactes.
Le SQL reste standard pour permettre un passage à PostgreSQL plus tard.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS crm_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS crm_users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    first_name TEXT NOT NULL,
    last_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('titulaire','kine','remplacant','secretariat')),
    color TEXT NOT NULL DEFAULT '#2E5A4C',
    rpps TEXT NOT NULL DEFAULT '',
    specialties TEXT NOT NULL DEFAULT '',
    default_room_id TEXT,
    password_hash TEXT NOT NULL,
    totp_secret_enc TEXT NOT NULL DEFAULT '',
    totp_enabled INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    failed_logins INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT NOT NULL DEFAULT '',
    access_start TEXT NOT NULL DEFAULT '',
    access_end TEXT NOT NULL DEFAULT '',
    replaces_user_id TEXT,
    must_change_password INTEGER NOT NULL DEFAULT 0,
    last_login_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_sessions (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL REFERENCES crm_users(id) ON DELETE CASCADE,
    csrf_token TEXT NOT NULL,
    mfa_pending INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    ip TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    revoked INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS crm_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    user_id TEXT,
    actor TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    entity TEXT NOT NULL DEFAULT '',
    entity_id TEXT NOT NULL DEFAULT '',
    ip TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_audit_at ON crm_audit(at);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON crm_audit(entity, entity_id);

CREATE TABLE IF NOT EXISTS crm_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS crm_rooms (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'box',
    equipment TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS crm_motifs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'seance' CHECK (kind IN ('seance','bilan','postop','atelier','domicile','telesoin')),
    duration_min INTEGER NOT NULL DEFAULT 30,
    color TEXT NOT NULL DEFAULT '#FFFDF9',
    capacity INTEGER NOT NULL DEFAULT 1,
    online_bookable INTEGER NOT NULL DEFAULT 1,
    new_patients_only INTEGER NOT NULL DEFAULT 0,
    room_kind TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS crm_schedules (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES crm_users(id) ON DELETE CASCADE,
    weekday INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_absences (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES crm_users(id) ON DELETE CASCADE,
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS crm_prescribers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    rpps TEXT NOT NULL DEFAULT '',
    specialty TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    mssante TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_patients (
    id TEXT PRIMARY KEY,
    first_name TEXT NOT NULL,
    last_name TEXT NOT NULL,
    birth_date TEXT NOT NULL DEFAULT '',
    sex TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    nir_enc TEXT NOT NULL DEFAULT '',
    ins TEXT NOT NULL DEFAULT '',
    mutuelle TEXT NOT NULL DEFAULT '',
    mutuelle_number_enc TEXT NOT NULL DEFAULT '',
    tiers_payant INTEGER NOT NULL DEFAULT 1,
    medecin_traitant TEXT NOT NULL DEFAULT '',
    referent_id TEXT REFERENCES crm_users(id),
    emergency_contact TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    origin TEXT NOT NULL DEFAULT '',
    contraindications TEXT NOT NULL DEFAULT '',
    admin_notes TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'fr',
    whatsapp_opt_in INTEGER NOT NULL DEFAULT 1,
    marketing_opt_in INTEGER NOT NULL DEFAULT 0,
    photo_consent INTEGER NOT NULL DEFAULT 0,
    data_consent_at TEXT NOT NULL DEFAULT '',
    portal_enabled INTEGER NOT NULL DEFAULT 1,
    booking_blocked INTEGER NOT NULL DEFAULT 0,
    guardian_patient_id TEXT REFERENCES crm_patients(id),
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_patients_phone ON crm_patients(phone);
CREATE INDEX IF NOT EXISTS idx_patients_name ON crm_patients(last_name, first_name);

CREATE TABLE IF NOT EXISTS crm_patient_shares (
    patient_id TEXT NOT NULL REFERENCES crm_patients(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES crm_users(id) ON DELETE CASCADE,
    PRIMARY KEY (patient_id, user_id)
);

CREATE TABLE IF NOT EXISTS crm_protocols (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT '',
    weeks INTEGER NOT NULL DEFAULT 12,
    milestones TEXT NOT NULL DEFAULT '[]',
    created_by TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_episodes (
    id TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL REFERENCES crm_patients(id) ON DELETE CASCADE,
    kine_id TEXT REFERENCES crm_users(id),
    title TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'prescription' CHECK (kind IN ('prescription','acces_direct','hors_nomenclature')),
    prescriber_id TEXT REFERENCES crm_prescribers(id),
    prescription_date TEXT NOT NULL DEFAULT '',
    sessions_prescribed INTEGER NOT NULL DEFAULT 0,
    at_home INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ouvert' CHECK (status IN ('ouvert','clos','abandonne')),
    protocol_id TEXT REFERENCES crm_protocols(id),
    protocol_start TEXT NOT NULL DEFAULT '',
    surgery_date TEXT NOT NULL DEFAULT '',
    opened_at TEXT NOT NULL,
    closed_at TEXT NOT NULL DEFAULT '',
    renewal_alert_sent INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_episodes_patient ON crm_episodes(patient_id);

CREATE TABLE IF NOT EXISTS crm_appointments (
    id TEXT PRIMARY KEY,
    patient_id TEXT REFERENCES crm_patients(id) ON DELETE SET NULL,
    kine_id TEXT NOT NULL REFERENCES crm_users(id),
    room_id TEXT REFERENCES crm_rooms(id),
    motif_id TEXT REFERENCES crm_motifs(id),
    episode_id TEXT REFERENCES crm_episodes(id) ON DELETE SET NULL,
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'booked'
        CHECK (status IN ('booked','confirmed','arrived','in_session','done','no_show','cancelled')),
    source TEXT NOT NULL DEFAULT 'crm',
    external_ref TEXT NOT NULL DEFAULT '',
    series_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    home_address TEXT NOT NULL DEFAULT '',
    arrived_at TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT '',
    cancelled_reason TEXT NOT NULL DEFAULT '',
    cancelled_late INTEGER NOT NULL DEFAULT 0,
    reminder_sent INTEGER NOT NULL DEFAULT 0,
    confirmed_by_patient INTEGER NOT NULL DEFAULT 0,
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_appt_start ON crm_appointments(start_at);
CREATE INDEX IF NOT EXISTS idx_appt_kine ON crm_appointments(kine_id, start_at);
CREATE INDEX IF NOT EXISTS idx_appt_patient ON crm_appointments(patient_id);

CREATE TABLE IF NOT EXISTS crm_group_participants (
    appointment_id TEXT NOT NULL REFERENCES crm_appointments(id) ON DELETE CASCADE,
    patient_id TEXT NOT NULL REFERENCES crm_patients(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'inscrit',
    PRIMARY KEY (appointment_id, patient_id)
);

CREATE TABLE IF NOT EXISTS crm_waitlist (
    id TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL REFERENCES crm_patients(id) ON DELETE CASCADE,
    kine_id TEXT REFERENCES crm_users(id),
    motif_id TEXT REFERENCES crm_motifs(id),
    preferences TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'attente' CHECK (status IN ('attente','propose','place','annule')),
    offered_slot TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_treatments (
    id TEXT PRIMARY KEY,
    appointment_id TEXT REFERENCES crm_appointments(id) ON DELETE SET NULL,
    episode_id TEXT REFERENCES crm_episodes(id) ON DELETE SET NULL,
    patient_id TEXT NOT NULL REFERENCES crm_patients(id) ON DELETE CASCADE,
    kine_id TEXT NOT NULL REFERENCES crm_users(id),
    performed_on TEXT NOT NULL,
    pain_before INTEGER,
    pain_after INTEGER,
    techniques TEXT NOT NULL DEFAULT '[]',
    note TEXT NOT NULL DEFAULT '',
    note_status TEXT NOT NULL DEFAULT 'brouillon' CHECK (note_status IN ('brouillon','valide')),
    measures TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_treat_patient ON crm_treatments(patient_id, performed_on);

CREATE TABLE IF NOT EXISTS crm_measures (
    id TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL REFERENCES crm_patients(id) ON DELETE CASCADE,
    episode_id TEXT REFERENCES crm_episodes(id) ON DELETE SET NULL,
    measured_on TEXT NOT NULL,
    kind TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS crm_bilans (
    id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL REFERENCES crm_episodes(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('initial','intermediaire','final')),
    template TEXT NOT NULL DEFAULT 'general',
    content TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'brouillon' CHECK (status IN ('brouillon','valide')),
    author_id TEXT REFERENCES crm_users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_reports (
    id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL REFERENCES crm_episodes(id) ON DELETE CASCADE,
    recipient TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'brouillon' CHECK (status IN ('brouillon','valide','envoye')),
    ai_draft INTEGER NOT NULL DEFAULT 0,
    author_id TEXT REFERENCES crm_users(id),
    sent_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_documents (
    id TEXT PRIMARY KEY,
    patient_id TEXT REFERENCES crm_patients(id) ON DELETE CASCADE,
    episode_id TEXT REFERENCES crm_episodes(id) ON DELETE SET NULL,
    kind TEXT NOT NULL DEFAULT 'autre',
    filename TEXT NOT NULL,
    stored_name TEXT NOT NULL UNIQUE,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'cabinet',
    extracted TEXT NOT NULL DEFAULT '{}',
    validated INTEGER NOT NULL DEFAULT 0,
    shared_with_patient INTEGER NOT NULL DEFAULT 0,
    uploaded_by TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_signatures (
    id TEXT PRIMARY KEY,
    patient_id TEXT REFERENCES crm_patients(id) ON DELETE CASCADE,
    user_id TEXT REFERENCES crm_users(id),
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    signer_name TEXT NOT NULL,
    signature_svg TEXT NOT NULL,
    signed_at TEXT NOT NULL,
    ip TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS crm_access_codes (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('patient','staff','temp')),
    appointment_id TEXT REFERENCES crm_appointments(id) ON DELETE CASCADE,
    patient_id TEXT REFERENCES crm_patients(id) ON DELETE CASCADE,
    user_id TEXT REFERENCES crm_users(id) ON DELETE CASCADE,
    label TEXT NOT NULL DEFAULT '',
    code_hash TEXT NOT NULL,
    code_enc TEXT NOT NULL DEFAULT '',
    valid_from TEXT NOT NULL,
    valid_to TEXT NOT NULL,
    weekdays TEXT NOT NULL DEFAULT '',
    daily_from TEXT NOT NULL DEFAULT '',
    daily_to TEXT NOT NULL DEFAULT '',
    single_use INTEGER NOT NULL DEFAULT 1,
    used_at TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'actif' CHECK (status IN ('actif','utilise','expire','revoque')),
    sent_at TEXT NOT NULL DEFAULT '',
    sent_channel TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_codes_window ON crm_access_codes(status, valid_from, valid_to);

CREATE TABLE IF NOT EXISTS crm_door_devices (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'inconnu',
    last_seen_at TEXT NOT NULL DEFAULT '',
    locked_until TEXT NOT NULL DEFAULT '',
    failed_streak INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_door_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    device_id TEXT,
    result TEXT NOT NULL,
    code_id TEXT,
    appointment_id TEXT,
    patient_id TEXT,
    user_id TEXT,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_door_events_at ON crm_door_events(at);

CREATE TABLE IF NOT EXISTS crm_door_commands (
    id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    command TEXT NOT NULL DEFAULT 'open',
    status TEXT NOT NULL DEFAULT 'en_attente' CHECK (status IN ('en_attente','execute','expire')),
    requested_by TEXT,
    created_at TEXT NOT NULL,
    executed_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS crm_exercises (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT '',
    goal TEXT NOT NULL DEFAULT '',
    level INTEGER NOT NULL DEFAULT 1,
    duration_s INTEGER NOT NULL DEFAULT 30,
    equipment TEXT NOT NULL DEFAULT '',
    instructions TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    contraindications TEXT NOT NULL DEFAULT '[]',
    video_doc_id TEXT REFERENCES crm_documents(id) ON DELETE SET NULL,
    pose TEXT NOT NULL DEFAULT '{}',
    validated_by TEXT REFERENCES crm_users(id),
    created_by TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_programs (
    id TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL REFERENCES crm_patients(id) ON DELETE CASCADE,
    episode_id TEXT REFERENCES crm_episodes(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'maison' CHECK (mode IN ('maison','salle')),
    level INTEGER NOT NULL DEFAULT 1,
    reminder_time TEXT NOT NULL DEFAULT '19:00',
    pain_alert_threshold INTEGER NOT NULL DEFAULT 7,
    active INTEGER NOT NULL DEFAULT 1,
    created_by TEXT REFERENCES crm_users(id),
    sent_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_program_items (
    id TEXT PRIMARY KEY,
    program_id TEXT NOT NULL REFERENCES crm_programs(id) ON DELETE CASCADE,
    exercise_id TEXT NOT NULL REFERENCES crm_exercises(id),
    position INTEGER NOT NULL,
    sets INTEGER NOT NULL DEFAULT 3,
    reps TEXT NOT NULL DEFAULT '10',
    note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS crm_exercise_logs (
    id TEXT PRIMARY KEY,
    program_id TEXT NOT NULL REFERENCES crm_programs(id) ON DELETE CASCADE,
    patient_id TEXT NOT NULL REFERENCES crm_patients(id) ON DELETE CASCADE,
    logged_on TEXT NOT NULL,
    completed INTEGER NOT NULL DEFAULT 1,
    pain INTEGER,
    comment TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_conversations (
    phone TEXT PRIMARY KEY,
    patient_id TEXT REFERENCES crm_patients(id) ON DELETE SET NULL,
    assigned_to TEXT REFERENCES crm_users(id),
    ai_paused INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '',
    summary_at TEXT NOT NULL DEFAULT '',
    last_read_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS crm_messages (
    id TEXT PRIMARY KEY,
    phone TEXT NOT NULL,
    patient_id TEXT REFERENCES crm_patients(id) ON DELETE SET NULL,
    direction TEXT NOT NULL CHECK (direction IN ('in','out','note')),
    author TEXT NOT NULL DEFAULT 'patient',
    user_id TEXT REFERENCES crm_users(id),
    channel TEXT NOT NULL DEFAULT 'whatsapp',
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'envoye',
    external_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_phone ON crm_messages(phone, created_at);

CREATE TABLE IF NOT EXISTS crm_escalations (
    id TEXT PRIMARY KEY,
    phone TEXT NOT NULL,
    patient_id TEXT REFERENCES crm_patients(id) ON DELETE SET NULL,
    level TEXT NOT NULL DEFAULT 'normal' CHECK (level IN ('urgent','normal','info')),
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ouverte' CHECK (status IN ('ouverte','en_cours','attente_patient','resolue')),
    assigned_to TEXT REFERENCES crm_users(id),
    due_at TEXT NOT NULL DEFAULT '',
    opened_at TEXT NOT NULL,
    resolved_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS crm_quick_replies (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    body TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS crm_campaigns (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    body TEXT NOT NULL,
    audience TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'brouillon' CHECK (status IN ('brouillon','envoyee')),
    recipients INTEGER NOT NULL DEFAULT 0,
    created_by TEXT,
    created_at TEXT NOT NULL,
    sent_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS crm_tariffs (
    id TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    label TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    nomenclature INTEGER NOT NULL DEFAULT 1,
    valid_from TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manuel'
);

CREATE TABLE IF NOT EXISTS crm_invoices (
    id TEXT PRIMARY KEY,
    number TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN ('fse','facture','avoir')),
    patient_id TEXT REFERENCES crm_patients(id),
    kine_id TEXT NOT NULL REFERENCES crm_users(id),
    issued_on TEXT NOT NULL,
    lines TEXT NOT NULL DEFAULT '[]',
    total_cents INTEGER NOT NULL,
    amo_cents INTEGER NOT NULL DEFAULT 0,
    amc_cents INTEGER NOT NULL DEFAULT 0,
    patient_cents INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'emise' CHECK (status IN ('emise','payee','partielle','annulee')),
    fse_status TEXT NOT NULL DEFAULT '' ,
    fse_ref TEXT NOT NULL DEFAULT '',
    vitale_mode TEXT NOT NULL DEFAULT '',
    reject_reason TEXT NOT NULL DEFAULT '',
    related_invoice_id TEXT REFERENCES crm_invoices(id),
    appointment_ids TEXT NOT NULL DEFAULT '[]',
    sent_to_patient_at TEXT NOT NULL DEFAULT '',
    created_by TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_invoices_kine ON crm_invoices(kine_id, issued_on);

CREATE TABLE IF NOT EXISTS crm_payments (
    id TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL REFERENCES crm_invoices(id) ON DELETE CASCADE,
    amount_cents INTEGER NOT NULL,
    method TEXT NOT NULL,
    payer TEXT NOT NULL CHECK (payer IN ('amo','amc','patient')),
    paid_on TEXT NOT NULL,
    bank_tx_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_packages (
    id TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL REFERENCES crm_patients(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    total_sessions INTEGER NOT NULL,
    used_sessions INTEGER NOT NULL DEFAULT 0,
    invoice_id TEXT REFERENCES crm_invoices(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_contracts (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('remplacement','collaboration','assistanat')),
    titulaire_id TEXT NOT NULL REFERENCES crm_users(id),
    other_id TEXT NOT NULL REFERENCES crm_users(id),
    start_on TEXT NOT NULL,
    end_on TEXT NOT NULL,
    retro_percent REAL NOT NULL,
    document_id TEXT REFERENCES crm_documents(id),
    signed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_retrocessions (
    id TEXT PRIMARY KEY,
    contract_id TEXT NOT NULL REFERENCES crm_contracts(id) ON DELETE CASCADE,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    collected_cents INTEGER NOT NULL,
    due_cents INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'a_payer' CHECK (status IN ('a_payer','paye')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_bank_accounts (
    id TEXT PRIMARY KEY,
    owner_user_id TEXT REFERENCES crm_users(id),
    is_shared INTEGER NOT NULL DEFAULT 0,
    label TEXT NOT NULL,
    iban_last4 TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_bank_tx (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES crm_bank_accounts(id) ON DELETE CASCADE,
    booked_on TEXT NOT NULL,
    label TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    category_source TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'a_verifier' CHECK (status IN ('a_verifier','valide')),
    receipt_doc_id TEXT REFERENCES crm_documents(id),
    matched_invoice_ids TEXT NOT NULL DEFAULT '[]',
    import_ref TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(account_id, import_ref)
);

CREATE TABLE IF NOT EXISTS crm_category_rules (
    id TEXT PRIMARY KEY,
    owner_user_id TEXT,
    pattern TEXT NOT NULL,
    category TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_assets (
    id TEXT PRIMARY KEY,
    owner_user_id TEXT REFERENCES crm_users(id),
    is_shared INTEGER NOT NULL DEFAULT 0,
    label TEXT NOT NULL,
    acquired_on TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    years INTEGER NOT NULL DEFAULT 5,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_shared_costs (
    id TEXT PRIMARY KEY,
    month TEXT NOT NULL,
    label TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    assignee_id TEXT REFERENCES crm_users(id),
    patient_id TEXT REFERENCES crm_patients(id) ON DELETE SET NULL,
    due_on TEXT NOT NULL DEFAULT '',
    done INTEGER NOT NULL DEFAULT 0,
    created_by TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_stock (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 0,
    threshold INTEGER NOT NULL DEFAULT 0,
    unit TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS crm_equipment (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    room_id TEXT REFERENCES crm_rooms(id),
    bookable INTEGER NOT NULL DEFAULT 0,
    next_check_on TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS crm_notifications (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES crm_users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    link TEXT NOT NULL DEFAULT '',
    read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notif_user ON crm_notifications(user_id, read, created_at);

CREATE TABLE IF NOT EXISTS crm_portal_otps (
    id TEXT PRIMARY KEY,
    phone TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_portal_sessions (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    patient_id TEXT NOT NULL REFERENCES crm_patients(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS crm_reviews (
    id TEXT PRIMARY KEY,
    patient_id TEXT REFERENCES crm_patients(id) ON DELETE SET NULL,
    episode_id TEXT REFERENCES crm_episodes(id) ON DELETE SET NULL,
    score INTEGER NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    google_link_sent INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_jobs (
    key TEXT PRIMARY KEY,
    last_run_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_id() -> str:
    return uuid.uuid4().hex


def row_to_dict(row: sqlite3.Row | None, json_fields: tuple[str, ...] = ()) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    for f in json_fields:
        if f in d and isinstance(d[f], str):
            try:
                d[f] = json.loads(d[f] or "null")
            except json.JSONDecodeError:
                pass
    return d


def rows_to_list(rows: list[sqlite3.Row], json_fields: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    return [row_to_dict(r, json_fields) for r in rows]  # type: ignore[misc]


class Database:
    """Petite surcouche sqlite3 : une connexion par opération, transactions explicites."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 15000")
        return conn

    def init(self) -> None:
        with self._lock:
            conn = self.connect()
            try:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.executescript(SCHEMA)
                self._migrate(conn)
                conn.execute(
                    "INSERT OR IGNORE INTO crm_meta(key, value) VALUES ('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
            finally:
                conn.close()

    MIGRATIONS = {
        "crm_appointments": [
            ("confirmation_sent_at", "TEXT NOT NULL DEFAULT ''"),
            ("confirmation_channel", "TEXT NOT NULL DEFAULT ''"),
            ("cancel_requested_at", "TEXT NOT NULL DEFAULT ''"),
            ("cancel_request_message", "TEXT NOT NULL DEFAULT ''"),
            ("cancel_request_email_sent", "INTEGER NOT NULL DEFAULT 0"),
            ("cancel_confirmation_sent_at", "TEXT NOT NULL DEFAULT ''"),
            ("cancel_confirmation_by", "TEXT NOT NULL DEFAULT ''"),
            ("cancelled_at", "TEXT NOT NULL DEFAULT ''"),
            ("cancelled_source", "TEXT NOT NULL DEFAULT ''"),
        ],
    }

    def _migrate(self, conn: sqlite3.Connection) -> None:
        for table, cols in self.MIGRATIONS.items():
            existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            for name, decl in cols:
                if name not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    # Raccourcis ---------------------------------------------------------
    def one(self, sql: str, params: tuple | list = (), json_fields: tuple[str, ...] = ()) -> dict[str, Any] | None:
        with self.read() as c:
            return row_to_dict(c.execute(sql, params).fetchone(), json_fields)

    def all(self, sql: str, params: tuple | list = (), json_fields: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        with self.read() as c:
            return rows_to_list(c.execute(sql, params).fetchall(), json_fields)

    def scalar(self, sql: str, params: tuple | list = ()) -> Any:
        with self.read() as c:
            row = c.execute(sql, params).fetchone()
            return None if row is None else row[0]

    def execute(self, sql: str, params: tuple | list = ()) -> int:
        with self.tx() as c:
            cur = c.execute(sql, params)
            return cur.rowcount

    def get_setting(self, key: str, default: Any = None) -> Any:
        raw = self.scalar("SELECT value FROM crm_settings WHERE key = ?", (key,))
        if raw is None:
            return default
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO crm_settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )


_COLS: dict[str, set[str]] = {}


def _check(conn: sqlite3.Connection, table: str, cols: list[str]) -> None:
    """Défense en profondeur : table et colonnes doivent exister dans le schéma (aucun nom venant de l'extérieur ne passe)."""
    if not table.replace("_", "").isalnum():
        raise ValueError(f"table invalide: {table}")
    known = _COLS.get(table)
    if known is None or not set(cols) <= known:
        known = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}  # nosec B608
        if not known:
            raise ValueError(f"table inconnue: {table}")
        _COLS[table] = known
    bad = [c for c in cols if c not in known]
    if bad:
        raise ValueError(f"colonne inconnue: {bad[0]}")


def insert(conn: sqlite3.Connection, table: str, data: dict[str, Any]) -> None:
    """INSERT paramétré ; les noms de colonnes viennent du code, jamais de l'utilisateur."""
    cols = list(data.keys())
    _check(conn, table, cols)
    placeholders = ", ".join("?" for _ in cols)
    values = [json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for v in data.values()]
    conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders})", values)


def update(conn: sqlite3.Connection, table: str, row_id: str, data: dict[str, Any], *, id_col: str = "id") -> int:
    if not data:
        return 0
    _check(conn, table, [*data.keys(), id_col])
    sets = ", ".join(f"{c} = ?" for c in data)
    values = [json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for v in data.values()]
    cur = conn.execute(f"UPDATE {table} SET {sets} WHERE {id_col} = ?", [*values, row_id])
    return cur.rowcount

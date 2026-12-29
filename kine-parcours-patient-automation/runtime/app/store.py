from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class DossierRow:
    patient_phone: str
    whatsapp_opt_in: int
    welcome_sent: int
    appointment_id: str | None
    appointment_date: str | None
    appointment_time: str | None
    nb_messages_sans_resolution: int
    escalade_active: int


class Store:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _migrate(self, c: sqlite3.Cursor) -> None:
        cols = {row[1] for row in c.execute("PRAGMA table_info(dossiers)")}
        alters: list[tuple[str, str]] = [
            ("appointment_datetime", "ALTER TABLE dossiers ADD COLUMN appointment_datetime TEXT DEFAULT '';"),
            ("missing_docs", "ALTER TABLE dossiers ADD COLUMN missing_docs TEXT DEFAULT '';"),
            ("sms_j1_sent", "ALTER TABLE dossiers ADD COLUMN sms_j1_sent INTEGER NOT NULL DEFAULT 0;"),
            ("wa_j1_delivered", "ALTER TABLE dossiers ADD COLUMN wa_j1_delivered INTEGER NOT NULL DEFAULT 0;"),
            ("postconsult_sent", "ALTER TABLE dossiers ADD COLUMN postconsult_sent INTEGER NOT NULL DEFAULT 0;"),
            (
                "email_patient_incomplet_sent",
                "ALTER TABLE dossiers ADD COLUMN email_patient_incomplet_sent INTEGER NOT NULL DEFAULT 0;",
            ),
            ("escalade_active", "ALTER TABLE dossiers ADD COLUMN escalade_active INTEGER NOT NULL DEFAULT 0;"),
            ("reminder_j1_sent_at", "ALTER TABLE dossiers ADD COLUMN reminder_j1_sent_at TEXT DEFAULT '';"),
            (
                "reminder_j1_wa_message_id",
                "ALTER TABLE dossiers ADD COLUMN reminder_j1_wa_message_id TEXT DEFAULT '';",
            ),
            ("last_inbound_at", "ALTER TABLE dossiers ADD COLUMN last_inbound_at TEXT DEFAULT '';"),
            ("last_outbound_at", "ALTER TABLE dossiers ADD COLUMN last_outbound_at TEXT DEFAULT '';"),
            ("no_response_alert_sent", "ALTER TABLE dossiers ADD COLUMN no_response_alert_sent INTEGER NOT NULL DEFAULT 0;"),
            ("synthese_sent_at", "ALTER TABLE dossiers ADD COLUMN synthese_sent_at TEXT DEFAULT '';"),
        ]
        for name, sql in alters:
            if name not in cols:
                c.execute(sql)
        c.execute("CREATE INDEX IF NOT EXISTS idx_dossiers_appointment_id ON dossiers(appointment_id);")
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS seen_appointments (
                appointment_key TEXT PRIMARY KEY,
                patient_phone TEXT DEFAULT '',
                appointment_date TEXT DEFAULT '',
                appointment_time TEXT DEFAULT '',
                first_seen_at TEXT NOT NULL,
                whatsapp_sent INTEGER NOT NULL DEFAULT 0,
                cancelled INTEGER NOT NULL DEFAULT 0,
                cancel_whatsapp_sent INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        seen_cols = {row[1] for row in c.execute("PRAGMA table_info(seen_appointments)")}
        if "cancelled" not in seen_cols:
            c.execute("ALTER TABLE seen_appointments ADD COLUMN cancelled INTEGER NOT NULL DEFAULT 0;")
        if "cancel_whatsapp_sent" not in seen_cols:
            c.execute(
                "ALTER TABLE seen_appointments ADD COLUMN cancel_whatsapp_sent INTEGER NOT NULL DEFAULT 0;"
            )

    def init(self) -> None:
        with self._conn() as conn:
            c = conn.cursor()
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS dossiers (
                    patient_id TEXT PRIMARY KEY,
                    patient_phone TEXT NOT NULL UNIQUE,
                    patient_first_name TEXT DEFAULT '',
                    patient_last_name TEXT DEFAULT '',
                    patient_name TEXT DEFAULT '',
                    patient_email TEXT DEFAULT '',
                    whatsapp_opt_in INTEGER NOT NULL DEFAULT 0,
                    sms_opt_in INTEGER NOT NULL DEFAULT 0,
                    preferred_channel TEXT DEFAULT 'whatsapp',
                    appointment_id TEXT DEFAULT '',
                    appointment_date TEXT DEFAULT '',
                    appointment_time TEXT DEFAULT '',
                    appointment_type TEXT DEFAULT '',
                    praticien_name TEXT DEFAULT '',
                    statut TEXT DEFAULT 'actif',
                    doc_status TEXT DEFAULT 'en_attente',
                    confirmation_sent INTEGER NOT NULL DEFAULT 0,
                    welcome_sent INTEGER NOT NULL DEFAULT 0,
                    reminder_j1_sent INTEGER NOT NULL DEFAULT 0,
                    reminder_h2_sent INTEGER NOT NULL DEFAULT 0,
                    nb_messages_sans_resolution INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    patient_phone TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    channel TEXT NOT NULL DEFAULT 'whatsapp'
                );

                CREATE INDEX IF NOT EXISTS idx_dossiers_phone ON dossiers(patient_phone);

                CREATE TABLE IF NOT EXISTS seen_appointments (
                    appointment_key TEXT PRIMARY KEY,
                    patient_phone TEXT DEFAULT '',
                    appointment_date TEXT DEFAULT '',
                    appointment_time TEXT DEFAULT '',
                    first_seen_at TEXT NOT NULL,
                    whatsapp_sent INTEGER NOT NULL DEFAULT 0,
                    cancelled INTEGER NOT NULL DEFAULT 0,
                    cancel_whatsapp_sent INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            self._migrate(c)
            conn.commit()

    def get_dossier_by_phone(self, patient_phone: str) -> DossierRow | None:
        with self._conn() as c:
            row = c.execute(
                "SELECT patient_phone, whatsapp_opt_in, welcome_sent, appointment_id, "
                "appointment_date, appointment_time, nb_messages_sans_resolution, escalade_active "
                "FROM dossiers WHERE patient_phone = ?",
                (patient_phone,),
            ).fetchone()
        if not row:
            return None
        return DossierRow(
            patient_phone=str(row["patient_phone"]),
            whatsapp_opt_in=int(row["whatsapp_opt_in"]),
            welcome_sent=int(row["welcome_sent"]),
            appointment_id=(row["appointment_id"] or None) or None,
            appointment_date=(row["appointment_date"] or None) or None,
            appointment_time=(row["appointment_time"] or None) or None,
            nb_messages_sans_resolution=int(row["nb_messages_sans_resolution"]),
            escalade_active=int(row["escalade_active"] if row["escalade_active"] is not None else 0),
        )

    def appointment_id_exists(self, appointment_id: str) -> bool:
        if not appointment_id:
            return False
        with self._conn() as c:
            row = c.execute(
                "SELECT 1 FROM dossiers WHERE appointment_id = ? LIMIT 1",
                (appointment_id,),
            ).fetchone()
        return row is not None

    def confirmation_already_sent(
        self,
        patient_phone: str,
        appointment_date: str,
        appointment_time: str,
    ) -> bool:
        """True si une confirmation WA a déjà été envoyée pour ce créneau (toute source)."""
        phone = (patient_phone or "").strip()
        date = (appointment_date or "").strip()
        time = (appointment_time or "").strip()
        if not phone or not date or not time:
            return False
        phone_key = f"{date}|{time}|{phone}"
        with self._conn() as c:
            row = c.execute(
                "SELECT 1 FROM seen_appointments WHERE appointment_key = ? "
                "AND COALESCE(whatsapp_sent, 0) = 1 LIMIT 1",
                (phone_key,),
            ).fetchone()
            if row:
                return True
            # Variantes label-key avec même phone/date/time
            row = c.execute(
                """
                SELECT 1 FROM seen_appointments
                WHERE patient_phone = ?
                  AND appointment_date = ?
                  AND appointment_time = ?
                  AND COALESCE(whatsapp_sent, 0) = 1
                LIMIT 1
                """,
                (phone, date, time),
            ).fetchone()
            if row:
                return True
            # Log explicite
            row = c.execute(
                """
                SELECT 1 FROM logs
                WHERE patient_phone = ?
                  AND event_type = 'confirmation_rdv_sent'
                  AND detail LIKE ?
                LIMIT 1
                """,
                (phone, f"%{date}%{time}%"),
            ).fetchone()
            return row is not None

    def list_pending_confirmation_retries(self, *, date_from: str, date_to: str) -> list[dict]:
        """Créneaux déjà vus avec téléphone mais WA non envoyé (échec passé)."""
        with self._conn() as c:
            rows = c.execute(
                """
                SELECT appointment_key, patient_phone, appointment_date, appointment_time
                FROM seen_appointments
                WHERE COALESCE(whatsapp_sent, 0) = 0
                  AND COALESCE(cancelled, 0) = 0
                  AND patient_phone != ''
                  AND appointment_date >= ?
                  AND appointment_date <= ?
                ORDER BY appointment_date, appointment_time
                """,
                (date_from, date_to),
            ).fetchall()
        return [dict(r) for r in rows]

    def is_appointment_seen(self, appointment_key: str) -> bool:
        if not appointment_key:
            return False
        keys = self._slot_key_variants(appointment_key)
        with self._conn() as c:
            placeholders = ",".join("?" * len(keys))
            row = c.execute(
                f"SELECT 1 FROM seen_appointments WHERE appointment_key IN ({placeholders}) LIMIT 1",
                keys,
            ).fetchone()
        return row is not None

    @staticmethod
    def _slot_key_variants(appointment_key: str) -> list[str]:
        """Normalise le label (ex. trailing '@') pour éviter les faux nouveaux RDV."""
        key = (appointment_key or "").strip()
        if not key:
            return []
        variants = {key}
        parts = key.split("|")
        if len(parts) >= 3:
            date, time, label = parts[0], parts[1], "|".join(parts[2:])
            cleaned = " ".join(label.replace("@", " ").split()).strip().lower()
            variants.add(f"{date}|{time}|{cleaned}")
            if label.strip().lower() != cleaned:
                variants.add(f"{date}|{time}|{label.strip().lower()}")
        return list(variants)

    def mark_appointment_seen(
        self,
        appointment_key: str,
        *,
        patient_phone: str = "",
        appointment_date: str = "",
        appointment_time: str = "",
        whatsapp_sent: bool = False,
    ) -> None:
        if not appointment_key:
            return
        # Toujours stocker la forme normalisée (sans @ parasite Doctolib)
        variants = self._slot_key_variants(appointment_key)
        appointment_key = variants[0]
        for v in variants:
            if v.count("|") >= 2:
                label = v.split("|", 2)[2]
                if "@" not in label and label == label.lower():
                    appointment_key = v
                    break
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                """
                INSERT INTO seen_appointments (
                    appointment_key, patient_phone, appointment_date, appointment_time,
                    first_seen_at, whatsapp_sent
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(appointment_key) DO UPDATE SET
                    patient_phone = COALESCE(NULLIF(excluded.patient_phone, ''), seen_appointments.patient_phone),
                    appointment_date = COALESCE(NULLIF(excluded.appointment_date, ''), seen_appointments.appointment_date),
                    appointment_time = COALESCE(NULLIF(excluded.appointment_time, ''), seen_appointments.appointment_time),
                    whatsapp_sent = CASE
                        WHEN excluded.whatsapp_sent > seen_appointments.whatsapp_sent
                        THEN excluded.whatsapp_sent ELSE seen_appointments.whatsapp_sent END
                """,
                (
                    appointment_key,
                    patient_phone or "",
                    appointment_date or "",
                    appointment_time or "",
                    now,
                    1 if whatsapp_sent else 0,
                ),
            )

    def normalize_seen_appointment_keys(self) -> int:
        """Réécrit les clés avec label nettoyé (trailing @, espaces). Retourne le nb de lignes touchées."""
        changed = 0
        with self._conn() as c:
            rows = c.execute(
                "SELECT appointment_key, patient_phone, appointment_date, appointment_time, "
                "first_seen_at, whatsapp_sent, cancelled, cancel_whatsapp_sent FROM seen_appointments"
            ).fetchall()
            for row in rows:
                old = row["appointment_key"]
                variants = self._slot_key_variants(old)
                new = old
                for v in variants:
                    if v.count("|") >= 2:
                        label = v.split("|", 2)[2]
                        if "@" not in label:
                            new = v
                            break
                if new == old:
                    continue
                exists = c.execute(
                    "SELECT 1 FROM seen_appointments WHERE appointment_key = ? LIMIT 1", (new,)
                ).fetchone()
                if exists:
                    # Fusionner puis supprimer l'ancienne clé
                    c.execute(
                        """
                        UPDATE seen_appointments SET
                          patient_phone = COALESCE(NULLIF(patient_phone, ''), ?),
                          whatsapp_sent = MAX(whatsapp_sent, ?),
                          cancelled = MAX(COALESCE(cancelled,0), ?),
                          cancel_whatsapp_sent = MAX(COALESCE(cancel_whatsapp_sent,0), ?)
                        WHERE appointment_key = ?
                        """,
                        (
                            row["patient_phone"] or "",
                            int(row["whatsapp_sent"] or 0),
                            int(row["cancelled"] or 0) if "cancelled" in row.keys() else 0,
                            int(row["cancel_whatsapp_sent"] or 0)
                            if "cancel_whatsapp_sent" in row.keys()
                            else 0,
                            new,
                        ),
                    )
                    c.execute("DELETE FROM seen_appointments WHERE appointment_key = ?", (old,))
                else:
                    c.execute(
                        "UPDATE seen_appointments SET appointment_key = ? WHERE appointment_key = ?",
                        (new, old),
                    )
                changed += 1
        return changed

    def find_seen_by_time_and_label(
        self,
        *,
        appointment_time: str,
        label: str,
        appointment_date: str = "",
    ) -> str | None:
        """Retrouve une clé déjà vue (même date+heure+nom) — jamais cross-day.

        Un rapprochement multi-jours masquait cancel→rebook (pas de WA annul / conf).
        """
        time = (appointment_time or "").strip()
        date = (appointment_date or "").strip()[:10]
        toks = {
            t
            for t in (label or "").lower().replace("@", " ").replace("-", " ").split()
            if len(t) >= 3
        }
        if not time or not toks or not date:
            return None

        with self._conn() as c:
            rows = c.execute(
                """
                SELECT appointment_key, appointment_date, appointment_time, cancelled
                FROM seen_appointments
                WHERE appointment_date = ? AND appointment_time = ?
                """,
                (date, time),
            ).fetchall()

        for row in rows:
            # Ne jamais « recycler » un créneau déjà annulé
            if int(row["cancelled"] or 0) == 1:
                continue
            key = row["appointment_key"] or ""
            label_part = key.split("|", 2)[2] if key.count("|") >= 2 else key
            stoks = {
                t
                for t in label_part.lower().replace("@", " ").replace("-", " ").split()
                if len(t) >= 3
            }
            if toks & stoks:
                return key
        return None

    def remapat_seen_appointment_key(
        self,
        old_key: str,
        new_key: str,
        *,
        appointment_date: str = "",
        appointment_time: str = "",
    ) -> None:
        """Réécrit une clé vue vers la forme/date courante (fusion si collision)."""
        if not old_key or not new_key or old_key == new_key:
            return
        with self._conn() as c:
            old = c.execute(
                "SELECT * FROM seen_appointments WHERE appointment_key = ?", (old_key,)
            ).fetchone()
            if not old:
                return
            exists = c.execute(
                "SELECT 1 FROM seen_appointments WHERE appointment_key = ? LIMIT 1",
                (new_key,),
            ).fetchone()
            if exists:
                c.execute(
                    """
                    UPDATE seen_appointments SET
                      patient_phone = COALESCE(NULLIF(patient_phone, ''), ?),
                      appointment_date = COALESCE(NULLIF(?, ''), appointment_date),
                      appointment_time = COALESCE(NULLIF(?, ''), appointment_time),
                      whatsapp_sent = MAX(whatsapp_sent, ?),
                      cancelled = MAX(COALESCE(cancelled,0), ?),
                      cancel_whatsapp_sent = MAX(COALESCE(cancel_whatsapp_sent,0), ?)
                    WHERE appointment_key = ?
                    """,
                    (
                        old["patient_phone"] or "",
                        appointment_date or old["appointment_date"] or "",
                        appointment_time or old["appointment_time"] or "",
                        int(old["whatsapp_sent"] or 0),
                        int(old["cancelled"] or 0) if "cancelled" in old.keys() else 0,
                        int(old["cancel_whatsapp_sent"] or 0)
                        if "cancel_whatsapp_sent" in old.keys()
                        else 0,
                        new_key,
                    ),
                )
                c.execute("DELETE FROM seen_appointments WHERE appointment_key = ?", (old_key,))
            else:
                c.execute(
                    """
                    UPDATE seen_appointments
                    SET appointment_key = ?,
                        appointment_date = COALESCE(NULLIF(?, ''), appointment_date),
                        appointment_time = COALESCE(NULLIF(?, ''), appointment_time)
                    WHERE appointment_key = ?
                    """,
                    (
                        new_key,
                        appointment_date or "",
                        appointment_time or "",
                        old_key,
                    ),
                )

    def find_phone_by_patient_label(self, label: str) -> str:
        """Retrouve un téléphone déjà connu pour ce nom (historique seen / dossiers).

        Matching strict : au moins 2 tokens en commun, ou 1 token long (≥6)
        si le label n'a qu'un seul token significatif. Évite « sarah » / « mohamed ».
        """
        stop = {
            "mme",
            "mme.",
            "mr",
            "m.",
            "dr",
            "docteur",
            "patient",
            "rdv",
        }
        toks = {
            t
            for t in (label or "").lower().replace("@", " ").replace("-", " ").split()
            if len(t) >= 3 and not t.isdigit() and t not in stop
        }
        if not toks:
            return ""

        def _ok(other: set[str]) -> bool:
            inter = toks & other
            if len(inter) >= 2:
                return True
            # Label entièrement contenu dans le nom historique (≥2 tokens)
            if len(toks) >= 2 and toks <= other:
                return True
            return False

        with self._conn() as c:
            rows = c.execute(
                """
                SELECT appointment_key, patient_phone FROM seen_appointments
                WHERE patient_phone != '' AND patient_phone LIKE '+%'
                  AND COALESCE(whatsapp_sent,0)=1
                ORDER BY first_seen_at DESC
                LIMIT 1000
                """
            ).fetchall()
            for row in rows:
                key = (row["appointment_key"] or "").lower()
                phone = (row["patient_phone"] or "").strip()
                if not phone:
                    continue
                label_part = key.split("|", 2)[2] if key.count("|") >= 2 else key
                if label_part.startswith("+"):
                    continue
                stoks = {
                    t
                    for t in label_part.replace("@", " ").replace("-", " ").split()
                    if len(t) >= 3 and t not in stop
                }
                if _ok(stoks):
                    return phone
            for row in c.execute(
                """
                SELECT patient_phone, patient_name FROM dossiers
                WHERE patient_phone LIKE '+%' AND COALESCE(patient_name,'') != ''
                ORDER BY updated_at DESC LIMIT 400
                """
            ).fetchall():
                phone = (row["patient_phone"] or "").strip()
                name = (row["patient_name"] or "").lower()
                ntoks = {
                    t
                    for t in name.replace("-", " ").split()
                    if len(t) >= 3 and t not in stop
                }
                if _ok(ntoks):
                    return phone
        return ""

    def list_agenda_for_admin(
        self,
        *,
        date_from: str,
        date_to: str,
    ) -> list[dict[str, Any]]:
        """Créneaux agenda pour l'admin — 1 carte / date|heure|nom (pas de fantômes baseline)."""
        with self._conn() as c:
            rows = c.execute(
                """
                SELECT appointment_key, patient_phone, appointment_date, appointment_time,
                       first_seen_at, whatsapp_sent, cancelled, cancel_whatsapp_sent
                FROM seen_appointments
                WHERE appointment_date >= ?
                  AND appointment_date <= ?
                ORDER BY appointment_date, appointment_time, appointment_key
                """,
                (date_from, date_to),
            ).fetchall()

        def _label_from_key(key: str, phone: str) -> str:
            if key.count("|") >= 2:
                part = key.split("|", 2)[2]
                if part.startswith("+") or part == phone:
                    return ""
                return part
            return ""

        def _norm_label(label: str) -> str:
            return " ".join(
                t for t in (label or "").lower().replace("@", " ").replace("-", " ").split() if len(t) >= 2
            )

        def _score(r: dict[str, Any]) -> tuple[int, int, int, int]:
            # Prefer: has WA, has phone, not cancelled, newer
            return (
                int(r.get("whatsapp_sent") or 0),
                1 if str(r.get("patient_phone") or "").startswith("+") else 0,
                0 if int(r.get("cancelled") or 0) else 1,
                1 if r.get("label") else 0,
            )

        # Dédup stricte par date|time|nom normalisé
        best: dict[str, dict[str, Any]] = {}
        for row in rows:
            r = dict(row)
            date = str(r.get("appointment_date") or "")
            time = str(r.get("appointment_time") or "")
            phone = str(r.get("patient_phone") or "").strip()
            key = str(r.get("appointment_key") or "")
            label = _label_from_key(key, phone)
            # Si clé téléphone seule, chercher un label frère
            if not label and phone:
                # ne pas créer d'identité téléphone seule si on a un label ailleurs
                identity_phone = f"{date}|{time}|phone:{phone}"
            else:
                identity_phone = ""
            nlabel = _norm_label(label)
            if nlabel:
                identity = f"{date}|{time}|{nlabel}"
            elif phone.startswith("+"):
                identity = f"{date}|{time}|phone:{phone}"
            else:
                # Fantôme sans nom ni téléphone → ignorer
                continue

            cand = {
                **r,
                "label": label or (phone if phone.startswith("+") else ""),
                "patient_phone": phone,
                "whatsapp_sent": int(r.get("whatsapp_sent") or 0),
                "cancelled": int(r.get("cancelled") or 0),
                "cancel_whatsapp_sent": int(r.get("cancel_whatsapp_sent") or 0),
            }
            prev = best.get(identity)
            if prev is None:
                best[identity] = cand
            elif _score(cand) > _score(prev):
                # garder le meilleur, fusionner phone/label
                if not cand.get("patient_phone") and prev.get("patient_phone"):
                    cand["patient_phone"] = prev["patient_phone"]
                if not cand.get("label") and prev.get("label"):
                    cand["label"] = prev["label"]
                cand["whatsapp_sent"] = max(int(cand["whatsapp_sent"]), int(prev.get("whatsapp_sent") or 0))
                # Si une variante active avec WA existe, ne pas garder cancelled
                if int(cand["whatsapp_sent"]) and not int(cand["cancelled"]):
                    pass
                elif int(prev.get("whatsapp_sent") or 0) and not int(prev.get("cancelled") or 0):
                    cand["cancelled"] = 0
                    cand["whatsapp_sent"] = 1
                    cand["patient_phone"] = cand.get("patient_phone") or prev.get("patient_phone")
                    cand["label"] = cand.get("label") or prev.get("label")
                best[identity] = cand
            else:
                if phone and not prev.get("patient_phone"):
                    prev["patient_phone"] = phone
                if label and not prev.get("label"):
                    prev["label"] = label
                prev["whatsapp_sent"] = max(int(prev.get("whatsapp_sent") or 0), int(cand["whatsapp_sent"]))
                # si on a une version confirmée non annulée, effacer cancelled fantôme
                if int(prev["whatsapp_sent"]) and int(cand.get("cancelled") or 0) and not int(cand.get("whatsapp_sent") or 0):
                    pass  # ne pas propager cancel d'un fantôme
                elif int(prev["whatsapp_sent"]) and not int(prev.get("cancelled") or 0):
                    prev["cancelled"] = 0

            # Fusionner aussi identity téléphone → label si les deux existent
            if identity_phone and nlabel and identity_phone in best and identity in best:
                a, b = best[identity], best[identity_phone]
                winner = a if _score(a) >= _score(b) else b
                winner["patient_phone"] = a.get("patient_phone") or b.get("patient_phone")
                winner["label"] = a.get("label") or b.get("label")
                winner["whatsapp_sent"] = max(int(a.get("whatsapp_sent") or 0), int(b.get("whatsapp_sent") or 0))
                if int(winner["whatsapp_sent"]):
                    winner["cancelled"] = 0 if (not a.get("cancelled") or not b.get("cancelled")) else int(winner.get("cancelled") or 0)
                    if int(a.get("whatsapp_sent") or 0) and not int(a.get("cancelled") or 0):
                        winner["cancelled"] = 0
                    if int(b.get("whatsapp_sent") or 0) and not int(b.get("cancelled") or 0):
                        winner["cancelled"] = 0
                best[identity] = winner
                best.pop(identity_phone, None)

        out = list(best.values())
        # Masquer les fantômes baseline : pas de tél, pas de WA, pas annulé (= jamais traités)
        # → ils faussaient l'UI « plein de RDV sans WhatsApp »
        cleaned: list[dict[str, Any]] = []
        for r in out:
            phone = str(r.get("patient_phone") or "")
            wa = int(r.get("whatsapp_sent") or 0)
            cancelled = int(r.get("cancelled") or 0)
            if not phone.startswith("+") and not wa and not cancelled:
                continue
            cleaned.append(r)
        cleaned.sort(key=lambda x: (x.get("appointment_date") or "", x.get("appointment_time") or ""))
        return cleaned

    def list_confirmed_active_appointments(
        self,
        *,
        date_from: str,
        date_to: str,
    ) -> list[dict[str, Any]]:
        """RDV déjà confirmés WA, non annulés, dans la fenêtre de dates."""
        with self._conn() as c:
            rows = c.execute(
                """
                SELECT appointment_key, patient_phone, appointment_date, appointment_time,
                       first_seen_at, whatsapp_sent, cancelled, cancel_whatsapp_sent
                FROM seen_appointments
                WHERE whatsapp_sent = 1
                  AND COALESCE(cancelled, 0) = 0
                  AND COALESCE(cancel_whatsapp_sent, 0) = 0
                  AND appointment_date >= ?
                  AND appointment_date <= ?
                  AND patient_phone != ''
                ORDER BY appointment_date, appointment_time
                """,
                (date_from, date_to),
            ).fetchall()
        return [dict(r) for r in rows]
    def list_seen_keys_for_slot(
        self,
        *,
        patient_phone: str,
        appointment_date: str,
        appointment_time: str,
    ) -> list[str]:
        """Toutes les clés seen (label + phone) pour un même créneau patient."""
        if not patient_phone or not appointment_date or not appointment_time:
            return []
        with self._conn() as c:
            rows = c.execute(
                """
                SELECT appointment_key FROM seen_appointments
                WHERE patient_phone = ?
                  AND appointment_date = ?
                  AND appointment_time = ?
                """,
                (patient_phone, appointment_date, appointment_time),
            ).fetchall()
        return [str(r["appointment_key"]) for r in rows if r["appointment_key"]]

    def mark_appointment_cancelled(
        self,
        appointment_key: str,
        *,
        cancel_whatsapp_sent: bool = False,
    ) -> None:
        """Marque le créneau annulé (toutes les clés label/phone) + vide le dossier si besoin."""
        if not appointment_key:
            return
        sent = 1 if cancel_whatsapp_sent else 0
        with self._conn() as c:
            row = c.execute(
                "SELECT patient_phone, appointment_date, appointment_time FROM seen_appointments "
                "WHERE appointment_key = ?",
                (appointment_key,),
            ).fetchone()
            c.execute(
                """
                UPDATE seen_appointments
                SET cancelled = 1,
                    cancel_whatsapp_sent = CASE
                        WHEN ? > cancel_whatsapp_sent THEN ?
                        ELSE cancel_whatsapp_sent END
                WHERE appointment_key = ?
                """,
                (sent, sent, appointment_key),
            )
            phone = (row["patient_phone"] if row else "") or ""
            date = (row["appointment_date"] if row else "") or ""
            time_s = (row["appointment_time"] if row else "") or ""
            if not phone or not date:
                # Essayer de parser la clé date|time|…
                parts = appointment_key.split("|")
                if len(parts) >= 2:
                    date = date or parts[0]
                    time_s = time_s or parts[1]
            if phone and date:
                c.execute(
                    """
                    UPDATE seen_appointments
                    SET cancelled = 1,
                        cancel_whatsapp_sent = CASE
                            WHEN ? > cancel_whatsapp_sent THEN ?
                            ELSE cancel_whatsapp_sent END
                    WHERE patient_phone = ?
                      AND appointment_date = ?
                      AND (appointment_time = ? OR ? = '')
                    """,
                    (sent, sent, phone, date, time_s, time_s),
                )
        if phone and date:
            self.clear_dossier_appointment_if_matches(
                phone, appointment_date=date, appointment_time=time_s
            )

    def clear_dossier_appointment_if_matches(
        self,
        patient_phone: str,
        *,
        appointment_date: str,
        appointment_time: str = "",
    ) -> None:
        """Si le dossier pointe encore sur ce créneau annulé, le vider (mon_rdv ne doit plus le citer)."""
        if not patient_phone or not appointment_date:
            return
        now = utc_now_iso()
        with self._conn() as c:
            row = c.execute(
                "SELECT appointment_date, appointment_time FROM dossiers WHERE patient_phone = ?",
                (patient_phone,),
            ).fetchone()
            if not row:
                return
            same_date = (row["appointment_date"] or "") == appointment_date
            same_time = not appointment_time or (row["appointment_time"] or "") == appointment_time
            if not (same_date and same_time):
                return
            c.execute(
                """
                UPDATE dossiers SET
                  appointment_date = '',
                  appointment_time = '',
                  appointment_datetime = '',
                  appointment_id = '',
                  statut = 'annule',
                  updated_at = ?
                WHERE patient_phone = ?
                """,
                (now, patient_phone),
            )

    def get_active_upcoming_appointment(self, patient_phone: str) -> dict | None:
        """Prochain créneau non annulé. Jamais un slot dont une clé sœur est cancelled."""
        if not patient_phone:
            return None
        today = datetime.now(timezone.utc).date().isoformat()
        with self._conn() as c:
            row = c.execute(
                """
                SELECT appointment_key, appointment_date, appointment_time, patient_phone
                FROM seen_appointments s
                WHERE s.patient_phone = ?
                  AND COALESCE(s.cancelled, 0) = 0
                  AND s.appointment_date >= ?
                  AND NOT EXISTS (
                    SELECT 1 FROM seen_appointments x
                    WHERE x.patient_phone = s.patient_phone
                      AND x.appointment_date = s.appointment_date
                      AND x.appointment_time = s.appointment_time
                      AND COALESCE(x.cancelled, 0) = 1
                  )
                ORDER BY s.appointment_date, s.appointment_time
                LIMIT 1
                """,
                (patient_phone, today),
            ).fetchone()
            if row:
                return dict(row)

            d = c.execute(
                "SELECT appointment_date, appointment_time, statut FROM dossiers WHERE patient_phone = ?",
                (patient_phone,),
            ).fetchone()
            if not d:
                return None
            ad = (d["appointment_date"] or "").strip()
            at = (d["appointment_time"] or "").strip()
            statut = (d["statut"] or "").strip().lower()
            if not ad:
                return None

            cancelled = c.execute(
                """
                SELECT 1 FROM seen_appointments
                WHERE patient_phone = ? AND appointment_date = ?
                  AND (appointment_time = ? OR ? = '')
                  AND COALESCE(cancelled, 0) = 1
                LIMIT 1
                """,
                (patient_phone, ad, at, at),
            ).fetchone()
            any_seen = c.execute(
                """
                SELECT 1 FROM seen_appointments
                WHERE patient_phone = ? AND appointment_date = ?
                  AND (appointment_time = ? OR ? = '')
                LIMIT 1
                """,
                (patient_phone, ad, at, at),
            ).fetchone()

        # Annulé / incohérent → self-heal dossier + absent
        if cancelled or statut in {"annule", "consultation_effectuee"} or any_seen:
            self.clear_dossier_appointment_if_matches(
                patient_phone, appointment_date=ad, appointment_time=at
            )
            return None
        if ad < today:
            return None
        # Fallback dossier uniquement si aucune trace seen (conf e-mail avant 1er scan)
        return {
            "appointment_date": ad,
            "appointment_time": at,
            "patient_phone": patient_phone,
        }

    def update_dossier_by_appointment_id(
        self,
        appointment_id: str,
        *,
        appointment_date: str,
        appointment_time: str,
        patient_name: str,
        patient_email: str,
    ) -> None:
        now = utc_now_iso()
        adt = f"{appointment_date}T{appointment_time}:00" if appointment_date and appointment_time else ""
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET appointment_date = ?, appointment_time = ?, appointment_datetime = ?, "
                "patient_name = COALESCE(NULLIF(?, ''), patient_name), "
                "patient_email = COALESCE(NULLIF(?, ''), patient_email), updated_at = ? "
                "WHERE appointment_id = ?",
                (appointment_date, appointment_time, adt, patient_name, patient_email, now, appointment_id),
            )

    def create_or_update_dossier_from_doctolib(self, parsed: dict[str, str | None]) -> str:
        """Returns create_new | update_existing."""
        phone = (parsed.get("patient_phone") or "").strip()
        if not phone:
            return "update_existing"
        if not phone.startswith("+"):
            phone = "+" + phone.lstrip("+")
        now = utc_now_iso()
        with self._conn() as c:
            row = c.execute("SELECT patient_id FROM dossiers WHERE patient_phone = ?", (phone,)).fetchone()
            ad = parsed.get("appointment_date") or ""
            at = parsed.get("appointment_time") or ""
            adt = f"{ad}T{at}:00" if ad and at else ""
            name = parsed.get("patient_name") or ""
            email = parsed.get("patient_email") or ""
            appt_id = parsed.get("appointment_id") or ""

            if row:
                c.execute(
                    "UPDATE dossiers SET appointment_id = ?, appointment_date = ?, appointment_time = ?, "
                    "appointment_datetime = ?, patient_name = ?, patient_email = ?, "
                    "statut = 'actif', updated_at = ? "
                    "WHERE patient_phone = ?",
                    (appt_id, ad, at, adt, name, email, now, phone),
                )
                return "update_existing"

            pid = str(uuid.uuid4())
            c.execute(
                """
                INSERT INTO dossiers (
                    patient_id, patient_phone, patient_name, patient_email,
                    whatsapp_opt_in, sms_opt_in, welcome_sent, appointment_id, appointment_date, appointment_time,
                    appointment_datetime, doc_status, confirmation_sent,
                    reminder_j1_sent, reminder_h2_sent, nb_messages_sans_resolution,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, 1, 1, 0, ?, ?, ?, ?, 'en_attente', 0, 0, 0, 0, ?, ?)
                """,
                (pid, phone, name, email, appt_id, ad, at, adt, now, now),
            )
            return "create_new"

    def set_confirmation_sent(self, patient_phone: str, appointment_id: str) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET confirmation_sent = 1, updated_at = ? "
                "WHERE patient_phone = ? AND appointment_id = ?",
                (now, patient_phone, appointment_id),
            )

    def upsert_minimal_dossier(
        self,
        patient_phone: str,
        *,
        whatsapp_opt_in: bool = True,
    ) -> None:
        now = utc_now_iso()
        pid = str(uuid.uuid4())
        with self._conn() as c:
            c.execute(
                """
                INSERT INTO dossiers (
                    patient_id, patient_phone, whatsapp_opt_in, welcome_sent,
                    created_at, updated_at
                ) VALUES (?, ?, ?, 0, ?, ?)
                ON CONFLICT(patient_phone) DO NOTHING
                """,
                (pid, patient_phone, 1 if whatsapp_opt_in else 0, now, now),
            )

    def set_welcome_sent(self, patient_phone: str) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET welcome_sent = 1, updated_at = ? WHERE patient_phone = ?",
                (now, patient_phone),
            )

    def increment_unresolved(self, patient_phone: str) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET nb_messages_sans_resolution = nb_messages_sans_resolution + 1, "
                "updated_at = ? WHERE patient_phone = ?",
                (now, patient_phone),
            )

    def add_log(self, patient_phone: str, event_type: str, detail: str, channel: str) -> None:
        with self._conn() as c:
            c.execute(
                "INSERT INTO logs (timestamp, patient_phone, event_type, detail, channel) "
                "VALUES (?, ?, ?, ?, ?)",
                (utc_now_iso(), patient_phone, event_type, detail, channel),
            )

    def phone_needs_wa_resend(self, patient_phone: str) -> bool:
        """True si un wa_resend_needed est en attente (pas encore wa_resend_done après)."""
        if not patient_phone:
            return False
        with self._conn() as c:
            row = c.execute(
                """
                SELECT event_type FROM logs
                WHERE patient_phone = ?
                  AND event_type IN ('wa_resend_needed', 'wa_resend_done')
                ORDER BY timestamp DESC LIMIT 1
                """,
                (patient_phone,),
            ).fetchone()
        return bool(row) and str(row["event_type"]) == "wa_resend_needed"

    def latest_wa_resend_detail(self, patient_phone: str) -> str:
        if not patient_phone:
            return ""
        with self._conn() as c:
            row = c.execute(
                """
                SELECT detail FROM logs
                WHERE patient_phone = ? AND event_type = 'wa_resend_needed'
                ORDER BY timestamp DESC LIMIT 1
                """,
                (patient_phone,),
            ).fetchone()
        return str(row["detail"] or "") if row else ""

    def has_recent_log(
        self,
        patient_phone: str,
        event_type: str,
        *,
        within_hours: float = 24.0,
    ) -> bool:
        """True if a matching log exists within the last N hours (UTC ISO timestamps)."""
        if not patient_phone or not event_type:
            return False
        cutoff = datetime.now(timezone.utc) - timedelta(hours=max(0.0, within_hours))
        cutoff_iso = cutoff.isoformat()
        with self._conn() as c:
            row = c.execute(
                "SELECT 1 FROM logs WHERE patient_phone = ? AND event_type = ? "
                "AND timestamp >= ? LIMIT 1",
                (patient_phone, event_type, cutoff_iso),
            ).fetchone()
        return row is not None

    def list_active_escalations(self) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT patient_phone, patient_name, patient_email, appointment_date, appointment_time, "
                "nb_messages_sans_resolution, last_inbound_at, updated_at "
                "FROM dossiers WHERE escalade_active = 1 ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def list_conversation_logs(self, patient_phone: str, *, limit: int = 80) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT id, timestamp, event_type, detail, channel FROM logs "
                "WHERE patient_phone = ? AND event_type IN ("
                "'patient_inbound','admin_reply_sent','whatsapp_reply_sent',"
                "'escalade_humaine','wa_accueil_sent','escalade_wa_cabinet_sent',"
                "'annulation_request','annulation_request_email_sent'"
                ") ORDER BY id DESC LIMIT ?",
                (patient_phone, max(1, min(200, limit))),
            ).fetchall()
        out = [dict(r) for r in rows]
        out.reverse()
        return out

    def list_reminder_j1_targets(self, appointment_date: str) -> list[sqlite3.Row]:
        """appointment_date format YYYY-MM-DD (e.g. tomorrow in Europe/Paris computed by caller)."""
        with self._conn() as c:
            return list(
                c.execute(
                    "SELECT * FROM dossiers WHERE appointment_date = ? AND statut = 'actif' "
                    "AND reminder_j1_sent = 0 AND whatsapp_opt_in = 1",
                    (appointment_date,),
                ).fetchall()
            )

    def mark_reminder_j1_sent(self, patient_id: str, *, wa_message_id: str = "") -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET reminder_j1_sent = 1, reminder_j1_sent_at = ?, "
                "reminder_j1_wa_message_id = ?, wa_j1_delivered = 0, updated_at = ? WHERE patient_id = ?",
                (now, wa_message_id, now, patient_id),
            )

    def mark_wa_j1_delivered_for_message(self, patient_phone: str, wa_message_id: str) -> bool:
        """True si un dossier J-1 correspondant a été mis à jour (message_id + téléphone)."""
        if not wa_message_id:
            return False
        now = utc_now_iso()
        with self._conn() as c:
            cur = c.execute(
                "UPDATE dossiers SET wa_j1_delivered = 1, updated_at = ? "
                "WHERE patient_phone = ? AND reminder_j1_wa_message_id = ? AND reminder_j1_sent = 1",
                (now, patient_phone, wa_message_id),
            )
            return cur.rowcount > 0

    def mark_reminder_h2_sent(self, patient_id: str) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET reminder_h2_sent = 1, updated_at = ? WHERE patient_id = ?",
                (now, patient_id),
            )

    def list_reminder_h2_candidates(self) -> list[sqlite3.Row]:
        with self._conn() as c:
            return list(
                c.execute(
                    "SELECT * FROM dossiers WHERE statut = 'actif' AND reminder_h2_sent = 0 "
                    "AND reminder_j1_sent = 1 AND whatsapp_opt_in = 1 "
                    "AND appointment_date != '' AND appointment_time != ''"
                ).fetchall()
            )

    def list_sms_fallback_candidates(self) -> list[sqlite3.Row]:
        with self._conn() as c:
            return list(
                c.execute(
                    "SELECT * FROM dossiers WHERE statut = 'actif' AND reminder_j1_sent = 1 "
                    "AND sms_j1_sent = 0 AND wa_j1_delivered = 0 "
                    "AND reminder_j1_sent_at != '' AND whatsapp_opt_in = 1 AND sms_opt_in = 1"
                ).fetchall()
            )

    def mark_sms_j1_sent(self, patient_id: str) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET sms_j1_sent = 1, updated_at = ? WHERE patient_id = ?",
                (now, patient_id),
            )

    def list_post_consult_candidates(self) -> list[sqlite3.Row]:
        with self._conn() as c:
            return list(
                c.execute(
                    "SELECT * FROM dossiers WHERE postconsult_sent = 0 AND statut = 'actif' "
                    "AND appointment_datetime != '' AND whatsapp_opt_in = 1"
                ).fetchall()
            )

    def mark_post_consult_sent(self, patient_id: str) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET postconsult_sent = 1, statut = 'consultation_effectuee', "
                "updated_at = ? WHERE patient_id = ?",
                (now, patient_id),
            )

    def set_escalade_active(self, patient_phone: str, active: bool) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET escalade_active = ?, updated_at = ? WHERE patient_phone = ?",
                (1 if active else 0, now, patient_phone),
            )

    def set_wa_j1_delivered(self, patient_phone: str, delivered: bool) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET wa_j1_delivered = ?, updated_at = ? WHERE patient_phone = ?",
                (1 if delivered else 0, now, patient_phone),
            )

    def get_dossier_row(self, patient_phone: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM dossiers WHERE patient_phone = ?", (patient_phone,)).fetchone()
        return dict(row) if row else None

    def touch_last_inbound(self, patient_phone: str) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET last_inbound_at = ?, updated_at = ? WHERE patient_phone = ?",
                (now, now, patient_phone),
            )

    def touch_last_outbound(self, patient_phone: str) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET last_outbound_at = ?, updated_at = ? WHERE patient_phone = ?",
                (now, now, patient_phone),
            )

    def update_doc_status(self, patient_phone: str, doc_status: str, *, missing_docs: str = "") -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET doc_status = ?, missing_docs = ?, updated_at = ? WHERE patient_phone = ?",
                (doc_status, missing_docs, now, patient_phone),
            )

    def mark_email_patient_incomplet_sent(self, patient_phone: str) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET email_patient_incomplet_sent = 1, updated_at = ? WHERE patient_phone = ?",
                (now, patient_phone),
            )

    def mark_synthese_sent(self, patient_phone: str) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET synthese_sent_at = ?, updated_at = ? WHERE patient_phone = ?",
                (now, now, patient_phone),
            )

    def reset_unresolved_on_resolution(self, patient_phone: str) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET nb_messages_sans_resolution = 0, updated_at = ? WHERE patient_phone = ?",
                (now, patient_phone),
            )

    def list_no_response_candidates(self) -> list[sqlite3.Row]:
        with self._conn() as c:
            return list(
                c.execute(
                    "SELECT * FROM dossiers WHERE statut = 'actif' AND no_response_alert_sent = 0 "
                    "AND whatsapp_opt_in = 1 AND last_outbound_at != '' "
                    "AND (last_inbound_at = '' OR last_inbound_at < last_outbound_at) "
                    "AND appointment_date != '' AND appointment_time != ''"
                ).fetchall()
            )

    def mark_no_response_handled(self, patient_id: str) -> None:
        now = utc_now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE dossiers SET no_response_alert_sent = 1, updated_at = ? WHERE patient_id = ?",
                (now, patient_id),
            )

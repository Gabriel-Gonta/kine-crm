"""Tâches planifiées du CRM. Lancées par un fil de fond au démarrage (un seul processus uvicorn),
ou à la main : python -m app.crm.jobs [nom]"""

from __future__ import annotations

import logging
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .context import CrmContext, normalize_phone
from .db import insert, new_id, now_iso
from .door import issue_due_codes
from .notify import notify_users, send_patient_message
from .routes_agenda import fr_datetime
from .routes_auth import cabinet_settings

log = logging.getLogger("crm.jobs")


def _due(ctx: CrmContext, key: str, every_s: int) -> bool:
    last = ctx.db.scalar("SELECT last_run_at FROM crm_jobs WHERE key = ?", (key,))
    now = datetime.now(timezone.utc)
    if last and now - datetime.fromisoformat(last) < timedelta(seconds=every_s):
        return False
    ctx.db.execute("INSERT INTO crm_jobs(key, last_run_at) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET last_run_at = excluded.last_run_at",
                   (key, now.isoformat()))
    return True


def _once(ctx: CrmContext, key: str) -> bool:
    if ctx.db.scalar("SELECT 1 FROM crm_jobs WHERE key = ?", (key,)):
        return False
    ctx.db.execute("INSERT INTO crm_jobs(key, last_run_at) VALUES (?, ?)", (key, now_iso()))
    return True


def appointment_reminders(ctx: CrmContext) -> int:
    """Rappels des rendez-vous pris dans le CRM ou l'espace patient (ceux de Doctolib sont déjà rappelés par le serveur WhatsApp)."""
    cab = cabinet_settings(ctx)
    now = ctx.now()
    rows = ctx.db.all("SELECT a.id, a.start_at, p.phone, p.email, p.first_name, u.first_name AS kine FROM crm_appointments a "
                      "JOIN crm_patients p ON p.id = a.patient_id JOIN crm_users u ON u.id = a.kine_id WHERE a.reminder_sent = 0 "
                      "AND a.status = 'booked' AND a.source IN ('crm','portail') AND a.start_at > ? AND a.start_at <= ?",
                      (ctx.iso(now + timedelta(hours=2)), ctx.iso(now + timedelta(hours=cab["reminder_hours"]))))
    for a in rows:
        send_patient_message(ctx, phone=a["phone"], email=a["email"], author="systeme", subject="Rappel de rendez-vous",
                             body=f"Bonjour {a['first_name']}, rappel : rendez-vous {fr_datetime(ctx, a['start_at'])} avec {a['kine']}. "
                                  f"Confirmez ou annulez ici : {ctx.cfg.portal_base_url}. Annulation gratuite jusqu'à {cab['late_cancel_hours']} h avant.")
        ctx.db.execute("UPDATE crm_appointments SET reminder_sent = 1 WHERE id = ?", (a["id"],))
    return len(rows)


def exercise_reminders(ctx: CrmContext) -> int:
    now = ctx.now()
    hm = now.strftime("%H:%M")
    today = now.date().isoformat()
    n = 0
    for g in ctx.db.all("SELECT g.id, g.reminder_time, g.patient_id, p.phone, p.first_name FROM crm_programs g JOIN crm_patients p ON p.id = g.patient_id "
                        "WHERE g.active = 1 AND g.mode = 'maison' AND g.sent_at != '' AND p.whatsapp_opt_in = 1"):
        if hm < g["reminder_time"] or ctx.db.scalar("SELECT 1 FROM crm_exercise_logs WHERE program_id = ? AND logged_on = ?", (g["id"], today)):
            continue
        if not _once(ctx, f"exo:{g['id']}:{today}"):
            continue
        send_patient_message(ctx, phone=g["phone"], author="systeme", channels=("whatsapp",),
                             body=f"{g['first_name']}, vos exercices du jour vous attendent (10 minutes) : {ctx.cfg.portal_base_url}")
        n += 1
    return n


def clinical_alerts(ctx: CrmContext) -> int:
    n = 0
    for e in ctx.db.all("SELECT e.*, p.first_name, p.last_name, (SELECT COUNT(*) FROM crm_appointments a WHERE a.episode_id = e.id AND a.status = 'done') AS done "
                        "FROM crm_episodes e JOIN crm_patients p ON p.id = e.patient_id WHERE e.status = 'ouvert' AND e.renewal_alert_sent = 0"):
        limit = 8 if e["kind"] == "acces_direct" else e["sessions_prescribed"]
        if limit and e["done"] >= limit - 2:
            what = "l'accès direct arrive à 8 séances : un diagnostic médical sera nécessaire" if e["kind"] == "acces_direct" else \
                f"l'ordonnance arrive à son terme ({e['done']}/{limit} séances)"
            notify_users(ctx, [e["kine_id"]], "ordonnance", f"{e['first_name']} {e['last_name']} : {what}.", f"/patients/{e['patient_id']}")
            with ctx.db.tx() as c:
                insert(c, "crm_tasks", {"id": new_id(), "title": f"Renouvellement ou bilan de fin — {e['first_name']} {e['last_name']}", "detail": what,
                                        "assignee_id": e["kine_id"], "patient_id": e["patient_id"], "due_on": ctx.today().isoformat(), "done": 0,
                                        "created_by": None, "created_at": now_iso()})
                c.execute("UPDATE crm_episodes SET renewal_alert_sent = 1 WHERE id = ?", (e["id"],))
            n += 1
    return n


def escalation_overdue(ctx: CrmContext) -> int:
    n = 0
    for e in ctx.db.all("SELECT * FROM crm_escalations WHERE status IN ('ouverte','en_cours') AND due_at != '' AND due_at < ?", (ctx.iso(ctx.now()),)):
        if _once(ctx, f"esc-late:{e['id']}"):
            notify_users(ctx, None, "escalade", f"Escalade en retard ({e['level']}) : {e['reason'][:100]}", f"/messagerie?phone={e['phone']}")
            n += 1
    return n


def daily_checks(ctx: CrmContext) -> None:
    low = ctx.db.all("SELECT name, quantity, unit FROM crm_stock WHERE quantity <= threshold AND threshold > 0")
    if low:
        notify_users(ctx, None, "stock", "Stock bas : " + ", ".join(f"{x['name']} ({x['quantity']} {x['unit']})" for x in low[:6]), "/reglages")
    due = ctx.db.all("SELECT name, next_check_on FROM crm_equipment WHERE next_check_on != '' AND next_check_on <= ?", ((ctx.today() + timedelta(days=7)).isoformat(),))
    if due:
        notify_users(ctx, None, "materiel", "Contrôle de matériel à prévoir : " + ", ".join(x["name"] for x in due[:6]), "/reglages")
    ctx.db.execute("DELETE FROM crm_portal_otps WHERE expires_at < ?", (datetime.now(timezone.utc).isoformat(),))
    ctx.db.execute("DELETE FROM crm_sessions WHERE expires_at < ?", ((datetime.now(timezone.utc) - timedelta(days=30)).isoformat(),))
    ctx.db.execute("DELETE FROM crm_portal_sessions WHERE expires_at < ?", (datetime.now(timezone.utc).isoformat(),))


def backup(ctx: CrmContext, keep: int = 14) -> Path:
    folder = Path(ctx.cfg.data_dir) / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"cabinet-{ctx.today().isoformat()}.db"
    src = ctx.db.connect()
    try:
        dst = sqlite3.connect(target)
        with dst:
            src.backup(dst)
        dst.close()
    finally:
        src.close()
    target.chmod(0o600)
    for old in sorted(folder.glob("cabinet-*.db"))[:-keep]:
        old.unlink(missing_ok=True)
    return target


def sync_doctolib(ctx: CrmContext) -> int:
    """Copie les rendez-vous Doctolib récupérés par le serveur existant dans l'agenda du CRM."""
    try:
        store = ctx.get_store()
    except Exception:  # noqa: BLE001
        return 0
    since = (ctx.today() - timedelta(days=1)).isoformat()
    conn = sqlite3.connect(store.db_path if hasattr(store, "db_path") else ctx.legacy.sqlite_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT patient_phone, patient_first_name, patient_last_name, patient_name, patient_email, appointment_id, appointment_date, "
            "appointment_time, praticien_name, statut, confirmation_sent FROM dossiers WHERE appointment_date >= ? AND appointment_date != ''", (since,))]
        seen = {(r[0], r[1], (r[2] or "")[:5]): (r[3], r[4]) for r in conn.execute(
            "SELECT patient_phone, appointment_date, appointment_time, COALESCE(whatsapp_sent,0), COALESCE(cancel_whatsapp_sent,0) "
            "FROM seen_appointments WHERE appointment_date >= ?", (since,))}
        cancelled = {r[0] for r in conn.execute("SELECT appointment_key FROM seen_appointments WHERE cancelled = 1 AND appointment_date >= ?", (since,))}
    except sqlite3.Error:
        return 0
    finally:
        conn.close()
    users = ctx.db.all("SELECT id, first_name, last_name, role FROM crm_users WHERE active = 1 AND role != 'secretariat'")
    if not users:
        return 0
    default_kine = next((u["id"] for u in users if u["role"] == "titulaire"), users[0]["id"])
    changed = 0
    for d in rows:
        try:
            phone = normalize_phone(d["patient_phone"])
        except Exception:  # noqa: BLE001
            continue
        ext = d["appointment_id"] or f"{d['appointment_date']}T{d['appointment_time']}|{phone}"
        prat = (d["praticien_name"] or "").lower()
        kine = next((u["id"] for u in users if u["last_name"].lower() in prat and u["last_name"]), default_kine)
        pid = ctx.db.scalar("SELECT id FROM crm_patients WHERE phone = ? AND archived = 0 LIMIT 1", (phone,))
        if not pid:
            first = d["patient_first_name"] or (d["patient_name"] or "").split(" ")[0] or "Patient"
            last = d["patient_last_name"] or " ".join((d["patient_name"] or "").split(" ")[1:]) or "Doctolib"
            pid = new_id()
            with ctx.db.tx() as c:
                insert(c, "crm_patients", {"id": pid, "first_name": first[:80], "last_name": last[:80], "phone": phone, "email": (d["patient_email"] or "")[:120],
                                           "origin": "doctolib", "referent_id": kine, "tags": "[]", "created_at": now_iso(), "updated_at": now_iso()})
        try:
            start = ctx.parse_local(f"{d['appointment_date'][:10]}T{(d['appointment_time'] or '09:00')[:5]}")
        except Exception:  # noqa: BLE001
            continue
        existing = ctx.db.one("SELECT id, start_at, status, confirmation_sent_at FROM crm_appointments WHERE external_ref = ?", (ext,))
        wa_sent = bool(d.get("confirmation_sent")) or bool(seen.get((phone, d["appointment_date"][:10], (d["appointment_time"] or "")[:5]), (0, 0))[0])
        if existing and wa_sent and not existing["confirmation_sent_at"]:
            ctx.db.execute("UPDATE crm_appointments SET confirmation_sent_at = ?, confirmation_channel = 'whatsapp' WHERE id = ?", (now_iso(), existing["id"]))
        is_cancelled = (d["statut"] or "").startswith("annul") or ext in cancelled
        if existing:
            if is_cancelled and existing["status"] in ("booked", "confirmed"):
                ctx.db.execute("UPDATE crm_appointments SET status = 'cancelled', cancelled_reason = 'Annulé sur Doctolib', cancelled_at = ?, "
                               "cancelled_source = 'doctolib', updated_at = ? WHERE id = ?", (now_iso(), now_iso(), existing["id"]))
                changed += 1
            elif existing["start_at"] != ctx.iso(start) and existing["status"] in ("booked", "confirmed"):
                ctx.db.execute("UPDATE crm_appointments SET start_at = ?, end_at = ?, updated_at = ? WHERE id = ?",
                               (ctx.iso(start), ctx.iso(start + timedelta(minutes=30)), now_iso(), existing["id"]))
                changed += 1
            continue
        if is_cancelled:
            continue
        # Même patient, même heure déjà dans l'agenda (saisi au cabinet) : on relie au lieu de dupliquer.
        same = ctx.db.one("SELECT id, external_ref FROM crm_appointments WHERE patient_id = ? AND start_at = ? AND status != 'cancelled' LIMIT 1",
                          (pid, ctx.iso(start)))
        if same:
            if not same["external_ref"]:
                ctx.db.execute("UPDATE crm_appointments SET external_ref = ? WHERE id = ?", (ext, same["id"]))
            continue
        episode = ctx.db.scalar("SELECT id FROM crm_episodes WHERE patient_id = ? AND status = 'ouvert' ORDER BY opened_at DESC LIMIT 1", (pid,))
        with ctx.db.tx() as c:
            insert(c, "crm_appointments", {"id": new_id(), "patient_id": pid, "kine_id": kine, "episode_id": episode, "start_at": ctx.iso(start),
                                           "end_at": ctx.iso(start + timedelta(minutes=30)), "status": "booked", "source": "doctolib",
                                           "external_ref": ext, "confirmation_sent_at": now_iso() if wa_sent else "",
                                           "confirmation_channel": "whatsapp" if wa_sent else "", "created_at": now_iso(), "updated_at": now_iso()})
        changed += 1
    return changed


def backfill_legacy_messages(ctx: CrmContext) -> int:
    """Une fois : reprend l'historique des messages entrants du serveur WhatsApp dans la messagerie."""
    if not _once(ctx, "backfill:legacy_logs"):
        return 0
    try:
        conn = sqlite3.connect(ctx.legacy.sqlite_path)
        rows = conn.execute("SELECT timestamp, patient_phone, detail FROM logs WHERE event_type = 'patient_inbound' ORDER BY id").fetchall()
        conn.close()
    except sqlite3.Error:
        return 0
    with ctx.db.tx() as c:
        for ts, phone, body in rows:
            insert(c, "crm_messages", {"id": new_id(), "phone": phone, "direction": "in", "author": "patient", "channel": "whatsapp",
                                       "body": body or "", "status": "recu", "created_at": ts})
            c.execute("INSERT OR IGNORE INTO crm_conversations(phone) VALUES (?)", (phone,))
        c.execute("UPDATE crm_messages SET patient_id = (SELECT id FROM crm_patients p WHERE p.phone = crm_messages.phone LIMIT 1) WHERE patient_id IS NULL")
        c.execute("UPDATE crm_conversations SET patient_id = (SELECT id FROM crm_patients p WHERE p.phone = crm_conversations.phone LIMIT 1) WHERE patient_id IS NULL")
    return len(rows)


SCHEDULE: list[tuple[str, int, Callable[[CrmContext], Any]]] = [
    ("door_codes", 60, issue_due_codes),
    ("doctolib_sync", 300, sync_doctolib),
    ("reminders", 300, appointment_reminders),
    ("exercise_reminders", 300, exercise_reminders),
    ("clinical_alerts", 3600, clinical_alerts),
    ("escalation_overdue", 600, escalation_overdue),
    ("daily_checks", 86400, daily_checks),
    ("backup", 86400, backup),
    ("backfill", 86400, backfill_legacy_messages),
]


def tick(ctx: CrmContext) -> None:
    for name, every, fn in SCHEDULE:
        if _due(ctx, f"job:{name}", every):
            try:
                fn(ctx)
            except Exception:  # noqa: BLE001
                log.exception("tâche %s en échec", name)


def start_background(ctx: CrmContext) -> threading.Thread:
    stop = threading.Event()

    def loop() -> None:
        time.sleep(5)
        while not stop.is_set():
            tick(ctx)
            stop.wait(30)

    t = threading.Thread(target=loop, name="crm-jobs", daemon=True)
    t.stop_event = stop  # type: ignore[attr-defined]
    t.start()
    return t


if __name__ == "__main__":  # pragma: no cover
    logging.basicConfig(level=logging.INFO)
    from . import build_context

    c = build_context()
    names = sys.argv[1:] or [n for n, _, _ in SCHEDULE]
    for n, _, fn in SCHEDULE:
        if n in names:
            print(n, fn(c))

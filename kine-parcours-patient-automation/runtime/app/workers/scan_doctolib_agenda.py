"""
Scan agenda Doctolib Pro → nouveaux RDV → confirmation WhatsApp.

Lancer depuis runtime/ :
  python3 -m app.workers.scan_doctolib_agenda

Premier run = baseline (enregistre les créneaux existants SANS WhatsApp).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from ..doctolib_service import sync_agenda_new_appointments
from ._common import load_settings_and_store

log = logging.getLogger(__name__)


def _acquire_lock(lock_path: Path):
    """Empêche deux scans concurrent (cron qui se chevauchent)."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings, store = load_settings_and_store()
    lock_path = Path(settings.sqlite_path).resolve().parent / "agenda-scan.lock"
    lock_fd = _acquire_lock(lock_path)
    if lock_fd is None:
        log.warning("scan_doctolib_agenda already running — skip")
        return 0
    try:
        # 3 semaines : en fin de semaine (dimanche) weeks=2 ne couvre que ~7j futurs
        # (ex. RDV hors fenêtre → confirm lente via mail, cancel invisible).
        stats = sync_agenda_new_appointments(store, settings, weeks=3)
        log.info("scan_doctolib_agenda stats=%s", stats)
        return 0 if not stats.get("error") else 1
    finally:
        try:
            import fcntl

            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(lock_fd)


if __name__ == "__main__":
    raise SystemExit(main())

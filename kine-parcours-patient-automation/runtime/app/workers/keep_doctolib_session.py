"""Keep-alive session Doctolib Pro + précharge agenda (mois à venir).

Lancer depuis runtime/ :
  python3 -m app.workers.keep_doctolib_session
"""

from __future__ import annotations

import logging

from ..agenda_cache import PRELOAD_WEEKS, refresh_live_cache, write_cache
from ._common import load_settings_and_store

log = logging.getLogger(__name__)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings, _store = load_settings_and_store()

    # Précharge ~5 semaines pour que l'admin ouvre la page en instantané (SQLite + JSON)
    try:
        payload = refresh_live_cache(settings, weeks=PRELOAD_WEEKS)
        log.info(
            "agenda preload weeks=%s events=%s updated=%s",
            PRELOAD_WEEKS,
            len(payload.get("events") or []),
            payload.get("updated_at"),
        )
        return 0
    except Exception as exc:  # noqa: BLE001
        log.warning("agenda preload failed: %s", exc)
        write_cache(
            settings,
            events=[],
            weeks=PRELOAD_WEEKS,
            error=str(exc)[:300],
            connected=False,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

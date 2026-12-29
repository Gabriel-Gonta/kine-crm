from __future__ import annotations

from ..settings import settings
from ..store import Store


def load_settings_and_store():
    store = Store(settings.sqlite_path)
    store.init()
    return settings, store

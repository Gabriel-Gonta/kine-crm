"""Contexte partagé par tous les modules du CRM."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from fastapi import HTTPException, Request

from ..settings import Settings
from .config import CrmSettings
from .db import Database
from .security import Crypto, Principal, SessionManager, audit, client_ip, make_dependency


@dataclass
class CrmContext:
    db: Database
    cfg: CrmSettings
    crypto: Crypto
    sessions: SessionManager
    legacy: Settings
    get_store: Callable[[], Any]

    def __post_init__(self) -> None:
        self.tz = ZoneInfo(self.cfg.timezone)
        self.auth = make_dependency(self.sessions)
        self.auth_mfa_pending = make_dependency(self.sessions, allow_mfa_pending=True)

    # ------------------------------------------------------------------ temps
    def now(self) -> datetime:
        return datetime.now(self.tz)

    def today(self) -> date:
        return self.now().date()

    def parse_local(self, value: str) -> datetime:
        """Accepte 'YYYY-MM-DDTHH:MM[:SS][±HH:MM]' ; sans fuseau = heure de Paris."""
        try:
            dt = datetime.fromisoformat(value)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="Date invalide.") from exc
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=self.tz)
        return dt.astimezone(self.tz)

    def iso(self, dt: datetime) -> str:
        return dt.astimezone(self.tz).replace(microsecond=0).isoformat()

    def day_bounds(self, day: date) -> tuple[str, str]:
        start = datetime(day.year, day.month, day.day, tzinfo=self.tz)
        return self.iso(start), self.iso(start + timedelta(days=1))

    # ------------------------------------------------------------------ audit
    def audit(self, request: Request | None, principal: Principal | None, action: str, entity: str = "",
              entity_id: str = "", detail: str = "", actor: str = "") -> None:
        audit(self.db, principal, action, entity, entity_id, detail, client_ip(request) if request else "", actor)


PHONE_RE = re.compile(r"[^\d+]")


def normalize_phone(value: str) -> str:
    """Numéro français → E.164 (+33…). Laisse les numéros internationaux tels quels."""
    raw = PHONE_RE.sub("", value or "")
    if not raw:
        return ""
    if raw.startswith("00"):
        raw = "+" + raw[2:]
    if raw.startswith("0") and len(raw) == 10:
        raw = "+33" + raw[1:]
    if raw.startswith("33") and len(raw) == 11:
        raw = "+" + raw
    if not raw.startswith("+"):
        raw = "+" + raw
    if not (8 <= len(raw) <= 16):
        raise HTTPException(status_code=422, detail="Numéro de téléphone invalide.")
    return raw


def euros(cents: int) -> str:
    return f"{cents / 100:,.2f} €".replace(",", " ").replace(".", ",")


def paginate(limit: int | None, offset: int | None) -> tuple[int, int]:
    lim = max(1, min(int(limit or 50), 500))
    off = max(0, int(offset or 0))
    return lim, off


def utc_now() -> datetime:
    return datetime.now(timezone.utc)

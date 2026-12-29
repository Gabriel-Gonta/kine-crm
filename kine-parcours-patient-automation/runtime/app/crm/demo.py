"""Mode démo local (CRM_DEMO=1, jamais en production) : faux 360dialog pour que tous les envois WhatsApp
« réussissent » et apparaissent dans la messagerie, et code de connexion patient fixe."""

from __future__ import annotations

import os

from .config import STRICT_ENVS
import secrets
from typing import Any

from fastapi import APIRouter, FastAPI


def demo_enabled() -> bool:
    return os.getenv("CRM_DEMO", "") == "1" and os.getenv("CRM_ENV", "development").lower() not in STRICT_ENVS


def fixed_otp() -> str | None:
    code = os.getenv("CRM_DEMO_OTP", "")
    return code if demo_enabled() and code.isdigit() and len(code) == 6 else None


def mount(app: FastAPI) -> None:
    if not demo_enabled():
        return
    r = APIRouter()

    @r.post("/internal/demo/d360")
    def fake_d360(payload: dict[str, Any]) -> dict[str, Any]:
        return {"messaging_product": "whatsapp", "messages": [{"id": f"wamid.demo-{secrets.token_hex(6)}"}]}

    app.include_router(r)

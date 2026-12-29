"""Doctolib dans le CRM : reprend le code existant (identifiants Doctolib Pro, session Playwright, lecture de l'agenda)
et le relie à l'agenda du CRM. Rien n'est réécrit : on appelle doctolib_secrets, agenda_cache et la synchro."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import Field

from .. import agenda_cache, doctolib_secrets
from .context import CrmContext
from .jobs import sync_doctolib
from .routes_auth import Strict
from .security import Principal, rate_limiter, require_roles

log = logging.getLogger("crm.doctolib")


class DoctolibProBody(Strict):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(default="", max_length=200)


def build_router(ctx: CrmContext) -> APIRouter:
    r = APIRouter(prefix="/doctolib")
    legacy = ctx.legacy

    @r.get("/status")
    def status(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        creds = doctolib_secrets.load_doctolib_pro(legacy)
        cache = agenda_cache.read_cache(legacy) or {}
        return {
            "email": creds["email"] if p.role == "titulaire" else "",
            "configured": bool(creds["email"] and creds["password"]),
            "session": agenda_cache.session_status(legacy, live_check=False),
            "cache_updated_at": cache.get("updated_at"),
            "cache_events": len(cache.get("events") or []),
            "cache_error": cache.get("error") or "",
            "last_sync_at": ctx.db.scalar("SELECT last_run_at FROM crm_jobs WHERE key = 'job:doctolib_sync'"),
            "appointments": ctx.db.scalar("SELECT COUNT(*) FROM crm_appointments WHERE source = 'doctolib' AND start_at >= ?", (ctx.iso(ctx.now()),)),
        }

    @r.put("/credentials")
    def credentials(body: DoctolibProBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        require_roles(p, "titulaire")
        try:
            doctolib_secrets.save_doctolib_pro(legacy, email=body.email, password=body.password or None)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        ctx.audit(request, p, "doctolib_identifiants_modifies", "settings", "doctolib")
        return {"ok": True}

    @r.post("/refresh")
    async def refresh(request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        """Relit l'agenda Doctolib Pro (30 à 90 s) puis met à jour l'agenda du CRM."""
        require_roles(p, "titulaire", "secretariat")
        rate_limiter.check("doctolib-refresh", limit=4, per_seconds=600)
        try:
            payload = await run_in_threadpool(agenda_cache.refresh_live_cache, legacy, weeks=agenda_cache.PRELOAD_WEEKS)
        except Exception as exc:  # noqa: BLE001
            log.warning("doctolib refresh failed: %s", exc)
            agenda_cache.write_cache(legacy, events=[], weeks=agenda_cache.PRELOAD_WEEKS, error=str(exc)[:300], connected=False)
            raise HTTPException(status_code=502, detail="Doctolib inaccessible. Vérifiez la session ou les identifiants.") from exc
        changed = await run_in_threadpool(sync_doctolib, ctx)
        ctx.audit(request, p, "doctolib_actualise", "settings", "doctolib", f"events={len(payload.get('events') or [])}")
        return {"events": len(payload.get("events") or []), "crm_changes": changed, "updated_at": payload.get("updated_at")}

    @r.post("/sync")
    def sync(request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, int]:
        """Recopie dans l'agenda du CRM ce que le serveur a déjà récupéré (mails et extension Doctolib)."""
        return {"changes": sync_doctolib(ctx)}

    @r.get("/live")
    def live(date_from: str, date_to: str, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        """Vue brute de l'agenda Doctolib (cache + pastilles de confirmation WhatsApp), comme l'ancien écran."""
        return agenda_cache.merge_admin_agenda(ctx.get_store(), legacy, date_from=date_from[:10], date_to=date_to[:10])

    return r

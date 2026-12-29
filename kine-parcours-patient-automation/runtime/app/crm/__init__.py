"""CRM du Cabinet Belkhaan, monté sous /admin/api/v2 (même domaine que l'admin, derrière nginx)."""

from __future__ import annotations

import logging
import sqlite3
import os
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ..settings import Settings
from . import accounting, billing, door, jobs, portal, routes_agenda, routes_auth, routes_clinical, routes_docs, routes_doctolib, routes_messaging, routes_ops, routes_patients
from .config import CrmSettings, crm_settings
from .context import CrmContext
from .db import Database
from .security import Crypto, SessionManager, apply_security_headers, password_problem

log = logging.getLogger("crm")
PREFIX = "/admin/api/v2"


def build_context(legacy: Settings | None = None, get_store: Callable[[], Any] | None = None, cfg: CrmSettings | None = None,
                  db_path: Path | None = None) -> CrmContext:
    from ..settings import settings as default_settings

    legacy = legacy or default_settings
    cfg = cfg or crm_settings
    db = Database(db_path or Path(legacy.sqlite_path))
    db.init()
    ctx = CrmContext(db=db, cfg=cfg, crypto=Crypto(cfg), sessions=SessionManager(db, cfg), legacy=legacy,
                     get_store=get_store or (lambda: None))
    return ctx


def bootstrap(ctx: CrmContext) -> None:
    billing.seed_tariffs(ctx)
    accounting.seed_rules(ctx)
    door.ensure_env_device(ctx)
    if not ctx.db.scalar("SELECT COUNT(*) FROM crm_users") and ctx.cfg.bootstrap_email and ctx.cfg.bootstrap_password:
        problem = password_problem(ctx.cfg.bootstrap_password)
        if problem:
            log.error("CRM_BOOTSTRAP_PASSWORD refusé : %s", problem)
        else:
            routes_auth.create_user_row(ctx, {"email": ctx.cfg.bootstrap_email, "first_name": ctx.cfg.bootstrap_first_name,
                                              "last_name": ctx.cfg.bootstrap_last_name, "role": "titulaire"},
                                        ctx.cfg.bootstrap_password, must_change=True)
            log.warning("Compte titulaire initial créé pour %s (mot de passe à changer à la 1re connexion).", ctx.cfg.bootstrap_email)
    if not ctx.db.scalar("SELECT COUNT(*) FROM crm_motifs"):
        from .db import insert, new_id
        with ctx.db.tx() as c:
            for name, kind, dur, col, cap in (("Séance de rééducation", "seance", 30, "#FFFDF9", 1), ("Bilan initial", "bilan", 45, "#F3E3D3", 1),
                                              ("Rééducation post-opératoire", "postop", 45, "#E3ECE7", 1), ("Séance à domicile", "domicile", 45, "#F6EBD2", 1),
                                              ("Atelier dos (groupe)", "atelier", 60, "#EDE7F3", 6), ("Télésoin", "telesoin", 30, "#E6EEF5", 1)):
                insert(c, "crm_motifs", {"id": new_id(), "name": name, "kind": kind, "duration_min": dur, "color": col, "capacity": cap,
                                         "online_bookable": 0 if kind in ("postop", "domicile") else 1, "active": 1})
    if not ctx.db.scalar("SELECT COUNT(*) FROM crm_quick_replies"):
        from .db import insert, new_id
        with ctx.db.tx() as c:
            for i, (label, body) in enumerate((
                ("Bien reçu", "Bien reçu, merci ! Je transmets au kiné et on revient vers vous rapidement."),
                ("Ordonnance", "Pouvez-vous nous envoyer une photo de votre ordonnance ici ? Merci !"),
                ("Retard", "Pas de souci, prévenez-nous si le retard dépasse 10 minutes : la séance pourrait être raccourcie."),
                ("Venir avec", "Pour la séance : une tenue souple, une serviette, votre carte Vitale et vos examens (radio, IRM)."),
                ("Avis médical", "Je ne peux pas vous répondre sur ce point par message : votre kiné en parlera avec vous en séance. En cas d'urgence, appelez le 15."),
            )):
                insert(c, "crm_quick_replies", {"id": new_id(), "label": label, "body": body, "position": i})


def create_crm(app: FastAPI, legacy: Settings, get_store: Callable[[], Any], *, start_jobs: bool | None = None,
               ctx: CrmContext | None = None) -> CrmContext:
    ctx = ctx or build_context(legacy, get_store)
    bootstrap(ctx)
    routes_messaging.install_hooks(ctx)

    api = APIRouter(prefix=PREFIX)
    for module in (routes_auth, routes_agenda, routes_patients, routes_clinical, routes_docs, routes_messaging, billing, accounting, routes_ops, routes_doctolib):
        api.include_router(module.build_router(ctx))
    staff_door, gate = door.build_router(ctx)
    api.include_router(staff_door)
    api.include_router(gate)
    api.include_router(portal.build_router(ctx))
    api.include_router(portal.build_display_router(ctx))

    @api.get("/health")
    def health() -> dict[str, Any]:
        # Public : ne dit rien de la configuration (quels services sont branchés) à un inconnu.
        return {"ok": True}

    app.include_router(api)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        apply_security_headers(response, request.url.path)
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = []
        for e in exc.errors()[:5]:
            loc = ".".join(str(x) for x in e.get("loc", []) if x not in ("body", "query", "path"))
            fields.append({"field": loc, "message": e.get("msg", "")[:120]})
        return JSONResponse(status_code=422, content={"detail": "Certains champs sont invalides.", "fields": fields})

    @app.exception_handler(sqlite3.IntegrityError)
    async def integrity_handler(request: Request, exc: sqlite3.IntegrityError) -> JSONResponse:
        # Référence vers un élément inexistant, doublon… : c'est la requête qui est fausse, pas le serveur.
        log.info("requête refusée par la base sur %s : %s", request.url.path, exc)
        return JSONResponse(status_code=409, content={"detail": "Cette opération est impossible : un élément lié est introuvable ou existe déjà."})

    @app.exception_handler(ValueError)
    @app.exception_handler(OverflowError)
    async def bad_value_handler(request: Request, exc: Exception) -> JSONResponse:
        log.info("valeur invalide sur %s : %s", request.url.path, type(exc).__name__)
        return JSONResponse(status_code=422, content={"detail": "Une valeur envoyée est invalide (date, nombre ou format)."})

    @app.exception_handler(Exception)
    async def crash_handler(request: Request, exc: Exception) -> JSONResponse:
        log.exception("erreur non gérée sur %s", request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Erreur interne. L'équipe technique a été prévenue."})

    run_jobs = start_jobs if start_jobs is not None else os.getenv("CRM_JOBS", "on").lower() not in ("off", "0", "false")
    if run_jobs:
        jobs.start_background(ctx)
    app.state.crm = ctx
    return ctx

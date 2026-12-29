from __future__ import annotations

import logging
from typing import Any

import hashlib
import hmac
import os

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .admin_routes import create_admin_router
from .crm import create_crm
from .crm import jobs as crm_jobs
from .dispatcher_service import handle_webhook_payload
from .doctolib_service import process_incoming_email, process_rdv_payload
from .settings import settings
from .store import Store

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("cabinet_runtime")

from .crm.config import STRICT_ENVS  # noqa: E402

# Pré-prod et production : mêmes protections. Hors développement, aucune documentation d'API n'est publiée.
STRICT = os.getenv("CRM_ENV", "development").lower() in STRICT_ENVS
_no_docs = {"docs_url": None, "redoc_url": None, "openapi_url": None} if STRICT else {}
app = FastAPI(title="Cabinet WhatsApp runtime", version="0.1.0", **_no_docs)


def _csv_env(name: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, "").split(",") if x.strip()]


def _secret_ok(given: str | None, expected: str) -> bool:
    """Comparaison à temps constant. En pré-prod/prod, un secret absent ferme la porte au lieu de l'ouvrir."""
    if not expected:
        return not STRICT
    return bool(given) and hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))


# Les erreurs internes et de validation sont rendues sans détail par le CRM (voir app/crm/__init__.py).


MAX_BODY = (int(os.getenv("CRM_MAX_UPLOAD_MB", "25")) + 1) * 1024 * 1024


@app.middleware("http")
async def _limit_body(request: Request, call_next):  # type: ignore[no-untyped-def]
    length = request.headers.get("content-length")
    if length and (not length.isdigit() or int(length) > MAX_BODY):
        return JSONResponse({"detail": "Requête trop volumineuse."}, status_code=413)
    return await call_next(request)
_store: Store | None = None


def _require_store() -> Store:
    if _store is None:
        raise RuntimeError("Store not initialized")
    return _store


_cors_origins = _csv_env("CRM_ALLOWED_ORIGINS") or ["https://admin.belkhaan-kine.fr"]
if not STRICT:
    _cors_origins += ["http://localhost:5174", "http://127.0.0.1:5174"]

# Refuse les requêtes adressées à un autre nom de domaine (Host header attack).
_hosts = _csv_env("CRM_ALLOWED_HOSTS")
if _hosts:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[*_hosts, "127.0.0.1", "localhost"])

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization", "X-CSRF-Token", "X-Requested-With"],
)

app.include_router(create_admin_router(settings, _require_store))
crm = create_crm(app, settings, _require_store, start_jobs=False)

from .crm import demo as crm_demo  # noqa: E402

crm_demo.mount(app)  # uniquement si CRM_DEMO=1 hors production


@app.on_event("startup")
def _startup() -> None:
    global _store
    _store = Store(settings.sqlite_path)
    _store.init()
    if not settings.d360_api_key:
        logger.warning("D360_API_KEY is empty: outbound WhatsApp will fail until set.")
    if os.getenv("CRM_JOBS", "on").lower() not in ("off", "0", "false"):
        crm_jobs.start_background(crm)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


def _check_webhook(request: Request, raw: bytes, token: str | None) -> None:
    expected_token = os.getenv("WEBHOOK_PATH_TOKEN", "")
    if expected_token and not (token and hmac.compare_digest(token.encode(), expected_token.encode())):
        raise HTTPException(status_code=404, detail="Not Found")
    app_secret = os.getenv("META_APP_SECRET", "")
    if app_secret:  # API Cloud de Meta en direct : chaque appel est signé
        sig = request.headers.get("X-Hub-Signature-256", "")
        good = "sha256=" + hmac.new(app_secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig.encode(), good.encode()):
            raise HTTPException(status_code=401, detail="invalid signature")


@app.post("/webhooks/360dialog/{token}")
async def webhook_360dialog_token(token: str, request: Request) -> dict[str, Any]:
    return await _webhook(request, token)


@app.post("/webhooks/360dialog")
async def webhook_360dialog(request: Request) -> dict[str, Any]:
    return await _webhook(request, None)


async def _webhook(request: Request, token: str | None) -> dict[str, Any]:
    """
    Inbound webhook from 360dialog (Meta Cloud API payload).
    Point 360dialog Channel Webhook URL to: https://YOUR_VPS/webhooks/360dialog

    Pas de X-Webhook-Secret ici : 360dialog ne l'envoie pas ; la sécurité repose sur HTTPS
    et l'URL non divulguée (optionnel : restriction IP au reverse-proxy).
    """
    raw = await request.body()
    _check_webhook(request, raw, token)
    try:
        import json as _json

        payload = _json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="invalid json") from exc

    if isinstance(payload, dict):
        logger.info(
            "webhook 360dialog POST top-level keys=%s object=%r",
            list(payload.keys()),
            payload.get("object"),
        )
    else:
        logger.info("webhook 360dialog POST body type=%s", type(payload).__name__)

    try:
        # Hors de la boucle asynchrone : les appels réseau (WhatsApp, IA) ne bloquent plus le serveur.
        result = await run_in_threadpool(handle_webhook_payload, settings, _require_store(), payload)
    except Exception as exc:  # noqa: BLE001
        logger.exception("dispatcher failure")
        raise HTTPException(status_code=500, detail="dispatcher failure") from exc

    logger.info("webhook 360dialog result=%s", result)
    return result


class DoctolibEmailBody(BaseModel):
    subject: str = Field(..., max_length=500)
    body: str = Field(..., max_length=2_000_000)


@app.post("/internal/doctolib-email")
async def internal_doctolib_email(
    payload: DoctolibEmailBody,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
) -> dict[str, Any]:
    """
    Traitement e-mail style Doctolib (sujet + corps) : mise à jour SQLite + envoi confirmation WA si nouveau dossier.
    À appeler depuis un worker IMAP, un forwarder HTTP, ou un test curl — pas exposé sans secret en prod.
    """
    if not _secret_ok(x_webhook_secret, settings.webhook_secret):
        raise HTTPException(status_code=401, detail="invalid webhook secret")

    result = await run_in_threadpool(
        lambda: process_incoming_email(_require_store(), settings, subject=payload.subject, body=payload.body)
    )
    return {
        "processed": result.processed,
        "reason": result.reason,
        "action": result.action,
        "appointment_id": result.appointment_id,
    }


class DoctolibRdvBody(BaseModel):
    patient_phone: str = Field(..., min_length=8, max_length=20)
    patient_name: str = Field(default="", max_length=200)
    patient_email: str = Field(default="", max_length=200)
    appointment_date: str = Field(default="", max_length=32)
    appointment_time: str = Field(default="", max_length=16)
    appointment_id: str = Field(default="", max_length=120)
    send_whatsapp: bool = True


@app.post("/internal/doctolib-rdv")
async def internal_doctolib_rdv(
    payload: DoctolibRdvBody,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
) -> dict[str, Any]:
    """
    RDV structuré (extension Chrome Doctolib Pro, saisie manuelle).
    Crée le dossier + envoie la confirmation WhatsApp si nouveau.
    """
    if not _secret_ok(x_webhook_secret, settings.webhook_secret):
        raise HTTPException(status_code=401, detail="invalid webhook secret")

    result = await run_in_threadpool(lambda: process_rdv_payload(
        _require_store(),
        settings,
        patient_phone=payload.patient_phone,
        patient_name=payload.patient_name,
        patient_email=payload.patient_email,
        appointment_date=payload.appointment_date,
        appointment_time=payload.appointment_time,
        appointment_id=payload.appointment_id or None,
        source="extension",
        send_whatsapp=payload.send_whatsapp,
    ))
    return {
        "processed": result.processed,
        "reason": result.reason,
        "action": result.action,
        "appointment_id": result.appointment_id,
    }

"""Routes API admin cabinet (messages + paramètres)."""

from __future__ import annotations

import hmac
import time

import json
import logging
import re
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import admin_auth, agenda_cache, d360, doctolib_secrets, use_cases
from .admin_catalog import CABINET_EDITABLE_FIELDS, MESSAGE_CATALOG
from .doctolib_service import process_rdv_payload
from .settings import Settings
from .store import Store

log = logging.getLogger("cabinet_runtime.admin")

SAFE_FILENAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,120}\.txt$")
ALLOWED_IDS = {m["id"] for m in MESSAGE_CATALOG}
PHONE_RE = re.compile(r"^\+[1-9]\d{6,14}$")


class LoginBody(BaseModel):
    username: str = Field(default="admin", max_length=64)
    password: str = Field(..., min_length=1, max_length=200)


class MessageUpdateBody(BaseModel):
    content: str = Field(..., max_length=20_000)


class CabinetUpdateBody(BaseModel):
    fields: dict[str, Any]


class EscaladeReplyBody(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)


class AdminRdvBody(BaseModel):
    patient_phone: str = Field(..., min_length=8, max_length=20)
    patient_name: str = Field(default="", max_length=200)
    patient_email: str = Field(default="", max_length=200)
    appointment_date: str = Field(default="", max_length=32)
    appointment_time: str = Field(default="", max_length=16)
    appointment_id: str = Field(default="", max_length=120)
    send_whatsapp: bool = True


class DoctolibProBody(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)
    password: str = Field(default="", max_length=200)


class UseCaseCreateBody(BaseModel):
    label: str = Field(..., min_length=2, max_length=120)
    keywords: list[str] = Field(..., min_length=1)
    reply: str = Field(..., min_length=1, max_length=20_000)
    category: str = Field(default="Personnalisé", max_length=120)
    description: str = Field(default="", max_length=500)
    example_patient: str = Field(default="", max_length=500)


class ReplyItem(BaseModel):
    id: str | None = None
    text: str = Field(..., min_length=1, max_length=20_000)


class UseCaseUpdateBody(BaseModel):
    label: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    enabled: bool | None = None
    priority: int | None = Field(default=None, ge=0, le=200)
    keywords: list[str] | None = None
    example_patient: str | None = Field(default=None, max_length=500)
    example_context: str | None = Field(default=None, max_length=500)
    replies: list[ReplyItem] | None = None


def create_admin_router(settings: Settings, get_store: Callable[[], Store]) -> APIRouter:
    router = APIRouter(prefix="/admin/api", tags=["admin"])

    def _secret() -> str:
        secret = (settings.admin_jwt_secret or settings.webhook_secret or "").strip()
        if not secret:
            raise HTTPException(status_code=503, detail="ADMIN_JWT_SECRET non configuré")
        return secret

    def _password_ok(password: str) -> bool:
        stored = (settings.admin_password_hash or "").strip()
        plain = (settings.admin_password or "").strip()
        if stored:
            return admin_auth.verify_password(password, stored)
        if plain:
            return hmac.compare_digest(password.encode("utf-8"), plain.encode("utf-8"))
        return False

    def _auth(request: Request) -> dict[str, Any]:
        if not (settings.admin_password or settings.admin_password_hash):
            raise HTTPException(status_code=503, detail="Admin non configuré (ADMIN_PASSWORD)")
        return admin_auth.require_admin(request, secret=_secret())

    def _config_dir() -> Path:
        return Path(settings.config_dir)

    def _sync_message_into_use_case(message_id: str, content: str) -> None:
        intent = use_cases.FILE_TO_INTENT.get(message_id)
        if not intent:
            return
        uc = use_cases.get_use_case(_config_dir(), intent)
        if not uc:
            return
        replies = list(uc.get("replies") or [])
        if replies:
            replies[0] = {**replies[0], "text": content.strip()}
        else:
            replies = [{"id": use_cases._new_id(), "text": content.strip()}]
        try:
            use_cases.update_use_case(_config_dir(), intent, {"replies": replies})
        except Exception:  # noqa: BLE001
            log.exception("sync message→use_case failed id=%s", message_id)

    failures: dict[str, list[float]] = {}

    @router.post("/login")
    def login(body: LoginBody, request: Request) -> dict[str, Any]:
        if not (settings.admin_password or settings.admin_password_hash):
            raise HTTPException(status_code=503, detail="Admin non configuré")
        ip = request.client.host if request.client else "?"
        now = time.time()
        recent = [t for t in failures.get(ip, []) if now - t < 900]
        if len(recent) >= 5:  # 5 essais ratés en 15 min : on bloque
            raise HTTPException(status_code=429, detail="Trop de tentatives. Réessayez dans 15 minutes.")
        if not _password_ok(body.password):
            failures[ip] = [*recent, now]
            raise HTTPException(status_code=401, detail="identifiants invalides")
        failures.pop(ip, None)
        username = (body.username or "admin").strip() or "admin"
        token = admin_auth.issue_token(secret=_secret(), username=username)
        return {"token": token, "username": username}

    @router.get("/me")
    def me(request: Request) -> dict[str, Any]:
        payload = _auth(request)
        return {"username": payload.get("u"), "ok": True}

    @router.get("/use-cases")
    def list_use_cases(request: Request) -> dict[str, Any]:
        _auth(request)
        data = use_cases.load_use_cases(_config_dir())
        return {"use_cases": data.get("use_cases") or []}

    @router.post("/use-cases")
    def create_use_case(body: UseCaseCreateBody, request: Request) -> dict[str, Any]:
        _auth(request)
        try:
            uc = use_cases.create_use_case(
                _config_dir(),
                label=body.label,
                keywords=body.keywords,
                reply=body.reply,
                category=body.category,
                description=body.description,
                example_patient=body.example_patient,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        log.info("admin use-case created id=%s", uc.get("id"))
        return {"ok": True, "use_case": uc}

    @router.get("/use-cases/{use_case_id}")
    def get_use_case(use_case_id: str, request: Request) -> dict[str, Any]:
        _auth(request)
        uc = use_cases.get_use_case(_config_dir(), use_case_id)
        if not uc:
            raise HTTPException(status_code=404, detail="cas introuvable")
        return uc

    @router.put("/use-cases/{use_case_id}")
    def update_use_case(use_case_id: str, body: UseCaseUpdateBody, request: Request) -> dict[str, Any]:
        _auth(request)
        patch = body.model_dump(exclude_unset=True)
        if "replies" in patch and patch["replies"] is not None:
            patch["replies"] = [
                r.model_dump() if isinstance(r, ReplyItem) else r for r in body.replies or []
            ]
        try:
            uc = use_cases.update_use_case(_config_dir(), use_case_id, patch)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="cas introuvable") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        log.info("admin use-case updated id=%s", use_case_id)
        return {"ok": True, "use_case": uc}

    @router.delete("/use-cases/{use_case_id}")
    def delete_use_case(use_case_id: str, request: Request) -> dict[str, Any]:
        _auth(request)
        try:
            use_cases.delete_use_case(_config_dir(), use_case_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="cas introuvable") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        log.info("admin use-case deleted id=%s", use_case_id)
        return {"ok": True}

    @router.get("/messages")
    def list_messages(request: Request) -> dict[str, Any]:
        _auth(request)
        cfg = _config_dir()
        items: list[dict[str, Any]] = []
        for meta in MESSAGE_CATALOG:
            path = cfg / meta["id"]
            content = path.read_text(encoding="utf-8") if path.is_file() else ""
            items.append({**meta, "content": content, "exists": path.is_file()})
        return {"messages": items}

    @router.get("/messages/{message_id}")
    def get_message(message_id: str, request: Request) -> dict[str, Any]:
        _auth(request)
        if message_id not in ALLOWED_IDS or not SAFE_FILENAME.match(message_id):
            raise HTTPException(status_code=404, detail="message inconnu")
        path = _config_dir() / message_id
        meta = next(m for m in MESSAGE_CATALOG if m["id"] == message_id)
        content = path.read_text(encoding="utf-8") if path.is_file() else ""
        return {**meta, "content": content, "exists": path.is_file()}

    @router.put("/messages/{message_id}")
    def update_message(message_id: str, body: MessageUpdateBody, request: Request) -> dict[str, Any]:
        _auth(request)
        if message_id not in ALLOWED_IDS or not SAFE_FILENAME.match(message_id):
            raise HTTPException(status_code=404, detail="message inconnu")
        path = _config_dir() / message_id
        text = body.content.replace("\r\n", "\n").strip() + "\n"
        if not text.strip():
            raise HTTPException(status_code=400, detail="contenu vide interdit")
        if path.is_file():
            bak = path.with_suffix(path.suffix + ".bak")
            bak.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        path.write_text(text, encoding="utf-8")
        _sync_message_into_use_case(message_id, text)
        log.info("admin message updated id=%s", message_id)
        return {"ok": True, "id": message_id}

    @router.get("/cabinet")
    def get_cabinet(request: Request) -> dict[str, Any]:
        _auth(request)
        path = _config_dir() / "cabinet-config.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        parking = data.get("parking") if isinstance(data.get("parking"), dict) else {}
        editable = {
            f["key"]: data.get(f["key"], "")
            for f in CABINET_EDITABLE_FIELDS
        }
        editable["parking_street_1"] = parking.get("parking_street_1", "")
        editable["parking_street_2"] = parking.get("parking_street_2", "")
        editable["secondary_access_note"] = parking.get("secondary_access_note", "")
        editable["payment_methods"] = ", ".join(data.get("payment_methods") or [])
        editable["documents_essentiels"] = ", ".join(data.get("documents_essentiels") or [])
        return {
            "fields_schema": CABINET_EDITABLE_FIELDS
            + [
                {"key": "parking_street_1", "label": "Parking — rue 1", "type": "text"},
                {"key": "parking_street_2", "label": "Parking — rue 2", "type": "text"},
                {"key": "secondary_access_note", "label": "Parking — note accès", "type": "text"},
                {"key": "payment_methods", "label": "Moyens de paiement (séparés par virgule)", "type": "text"},
                {"key": "documents_essentiels", "label": "Documents essentiels (virgules)", "type": "text"},
            ],
            "values": editable,
        }

    @router.put("/cabinet")
    def update_cabinet(body: CabinetUpdateBody, request: Request) -> dict[str, Any]:
        _auth(request)
        path = _config_dir() / "cabinet-config.json"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="cabinet-config.json introuvable")
        data = json.loads(path.read_text(encoding="utf-8"))
        allowed = {f["key"] for f in CABINET_EDITABLE_FIELDS} | {
            "parking_street_1",
            "parking_street_2",
            "secondary_access_note",
            "payment_methods",
            "documents_essentiels",
        }
        fields = body.fields or {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key in ("parking_street_1", "parking_street_2", "secondary_access_note"):
                parking = data.setdefault("parking", {})
                if not isinstance(parking, dict):
                    parking = {}
                    data["parking"] = parking
                parking[key] = str(value).strip()
            elif key == "payment_methods":
                data["payment_methods"] = [p.strip() for p in str(value).split(",") if p.strip()]
            elif key == "documents_essentiels":
                data["documents_essentiels"] = [p.strip() for p in str(value).split(",") if p.strip()]
            else:
                data[key] = str(value).strip()
        bak = path.with_suffix(".json.bak")
        bak.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        log.info("admin cabinet-config updated keys=%s", list(fields.keys()))
        return {"ok": True}

    @router.get("/status")
    def status(request: Request) -> dict[str, Any]:
        _auth(request)
        data = use_cases.load_use_cases(_config_dir())
        return {
            "config_dir": str(_config_dir()),
            "messages_count": len(MESSAGE_CATALOG),
            "use_cases_count": len(data.get("use_cases") or []),
            "escalations_open": len(get_store().list_active_escalations()),
        }

    @router.get("/escalations")
    def list_escalations(request: Request) -> dict[str, Any]:
        _auth(request)
        items = get_store().list_active_escalations()
        return {"escalations": items, "count": len(items)}

    @router.get("/escalations/{phone}")
    def get_escalation(phone: str, request: Request) -> dict[str, Any]:
        _auth(request)
        phone_e164 = phone if phone.startswith("+") else f"+{phone}"
        if not PHONE_RE.match(phone_e164):
            raise HTTPException(status_code=400, detail="numéro invalide")
        store = get_store()
        dossier = store.get_dossier_row(phone_e164)
        if dossier is None:
            raise HTTPException(status_code=404, detail="dossier introuvable")
        logs = store.list_conversation_logs(phone_e164)
        return {
            "patient_phone": phone_e164,
            "patient_name": dossier.get("patient_name") or "",
            "appointment_date": dossier.get("appointment_date") or "",
            "appointment_time": dossier.get("appointment_time") or "",
            "escalade_active": bool(dossier.get("escalade_active")),
            "messages": [
                {
                    "id": row["id"],
                    "timestamp": row["timestamp"],
                    "event_type": row["event_type"],
                    "detail": row["detail"],
                    "channel": row["channel"],
                    "role": (
                        "patient"
                        if row["event_type"] == "patient_inbound"
                        else "admin"
                        if row["event_type"] == "admin_reply_sent"
                        else "bot"
                    ),
                }
                for row in logs
            ],
        }

    @router.post("/escalations/{phone}/reply")
    def reply_escalation(phone: str, body: EscaladeReplyBody, request: Request) -> dict[str, Any]:
        _auth(request)
        phone_e164 = phone if phone.startswith("+") else f"+{phone}"
        if not PHONE_RE.match(phone_e164):
            raise HTTPException(status_code=400, detail="numéro invalide")
        if not settings.d360_api_key:
            raise HTTPException(status_code=503, detail="D360_API_KEY manquant")
        store = get_store()
        dossier = store.get_dossier_by_phone(phone_e164)
        if dossier is None:
            raise HTTPException(status_code=404, detail="dossier introuvable")
        text = body.message.strip()
        if not text:
            raise HTTPException(status_code=400, detail="message vide")
        digits = phone_e164.lstrip("+")
        try:
            d360.send_text_message(
                api_key=settings.d360_api_key,
                url=settings.d360_messages_url,
                to_digits=digits,
                body=text,
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("admin reply failed phone=%s", phone_e164)
            raise HTTPException(status_code=502, detail=f"envoi WhatsApp échoué: {exc}") from exc
        store.add_log(phone_e164, "admin_reply_sent", text[:4000], "whatsapp")
        store.touch_last_outbound(phone_e164)
        log.info("admin reply sent to %s", phone_e164)
        return {"ok": True, "patient_phone": phone_e164}

    @router.post("/escalations/{phone}/close")
    def close_escalation(phone: str, request: Request) -> dict[str, Any]:
        _auth(request)
        phone_e164 = phone if phone.startswith("+") else f"+{phone}"
        if not PHONE_RE.match(phone_e164):
            raise HTTPException(status_code=400, detail="numéro invalide")
        store = get_store()
        if store.get_dossier_by_phone(phone_e164) is None:
            raise HTTPException(status_code=404, detail="dossier introuvable")
        store.set_escalade_active(phone_e164, False)
        store.reset_unresolved_on_resolution(phone_e164)
        store.add_log(phone_e164, "escalade_closed", "closed_by_admin", "system")
        return {"ok": True, "patient_phone": phone_e164}

    @router.post("/rdv")
    def create_rdv(body: AdminRdvBody, request: Request) -> dict[str, Any]:
        _auth(request)
        result = process_rdv_payload(
            get_store(),
            settings,
            patient_phone=body.patient_phone,
            patient_name=body.patient_name,
            patient_email=body.patient_email,
            appointment_date=body.appointment_date,
            appointment_time=body.appointment_time,
            appointment_id=body.appointment_id or None,
            source="admin",
            send_whatsapp=body.send_whatsapp,
        )
        if result.reason == "missing_phone":
            raise HTTPException(status_code=400, detail="téléphone manquant")
        if result.reason == "whatsapp_send_failed":
            raise HTTPException(status_code=502, detail="dossier créé mais WhatsApp a échoué")
        log.info("admin rdv phone=%s reason=%s", body.patient_phone, result.reason)
        return {
            "ok": True,
            "processed": result.processed,
            "reason": result.reason,
            "action": result.action,
            "appointment_id": result.appointment_id,
        }

    @router.get("/doctolib-pro")
    def get_doctolib_pro(request: Request) -> dict[str, Any]:
        _auth(request)
        creds = doctolib_secrets.load_doctolib_pro(settings)
        configured = bool(creds["email"] and creds["password"])
        return {
            "email": creds["email"],
            "configured": configured,
            "password_set": bool(creds["password"]),
        }

    @router.put("/doctolib-pro")
    def update_doctolib_pro(body: DoctolibProBody, request: Request) -> dict[str, Any]:
        _auth(request)
        try:
            doctolib_secrets.save_doctolib_pro(
                settings,
                email=body.email,
                password=body.password or None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        log.info("admin doctolib-pro credentials updated email=%s", body.email.strip())
        return {"ok": True, "configured": True}

    @router.get("/agenda")
    def get_agenda(
        request: Request,
        date_from: str = "",
        date_to: str = "",
    ) -> dict[str, Any]:
        """Emploi du temps (cache live + seen) avec pastilles confirmation WA."""
        _auth(request)
        from datetime import date, timedelta

        today = date.today()
        monday = today - timedelta(days=today.weekday())
        if not date_from:
            date_from = monday.isoformat()
        if not date_to:
            date_to = (monday + timedelta(days=6)).isoformat()
        # Validation basique ISO
        try:
            date.fromisoformat(date_from[:10])
            date.fromisoformat(date_to[:10])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="dates invalides") from exc
        return agenda_cache.merge_admin_agenda(
            get_store(),
            settings,
            date_from=date_from[:10],
            date_to=date_to[:10],
        )

    @router.post("/agenda/refresh")
    def refresh_agenda(request: Request) -> dict[str, Any]:
        """Force un scrape Doctolib Pro → cache (peut prendre 30–90s)."""
        _auth(request)
        try:
            payload = agenda_cache.refresh_live_cache(settings, weeks=agenda_cache.PRELOAD_WEEKS)
        except Exception as exc:  # noqa: BLE001
            log.warning("admin agenda refresh failed: %s", exc)
            agenda_cache.write_cache(
                settings,
                events=[],
                weeks=agenda_cache.PRELOAD_WEEKS,
                error=str(exc)[:300],
                connected=False,
            )
            raise HTTPException(
                status_code=502,
                detail=f"Doctolib inaccessible: {str(exc)[:200]}",
            ) from exc
        return {
            "ok": True,
            "updated_at": payload.get("updated_at"),
            "events": len(payload.get("events") or []),
            "session": agenda_cache.session_status(settings, live_check=False),
        }

    @router.get("/doctolib-session")
    def get_doctolib_session(request: Request) -> dict[str, Any]:
        _auth(request)
        return agenda_cache.session_status(settings, live_check=False)

    return router

"""Connexion, double authentification, sessions, équipe, salles, motifs, réglages du cabinet."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field

from .context import CrmContext
from .db import insert, new_id, now_iso, update
from .security import (
    SESSION_COOKIE, Principal, check_login_allowed, client_ip, hash_password, new_totp_secret,
    password_problem, public_user, rate_limiter, register_failed_login, require_roles, totp_uri,
    verify_password, verify_totp,
)

TIME_RE = r"^([01]\d|2[0-3]):[0-5]\d$"
DATE_RE = r"^\d{4}-\d{2}-\d{2}$"
COLOR_RE = r"^#[0-9A-Fa-f]{6}$"
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LoginBody(Strict):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class CodeBody(Strict):
    code: str = Field(min_length=6, max_length=8)


class PasswordBody(Strict):
    current: str = Field(min_length=1, max_length=200)
    new: str = Field(min_length=12, max_length=200)


class UserCreate(Strict):
    email: EmailStr
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    role: Literal["titulaire", "kine", "remplacant", "secretariat"]
    color: str = Field(default="#2E5A4C", pattern=COLOR_RE)
    rpps: str = Field(default="", max_length=11, pattern=r"^\d{0,11}$")
    specialties: str = Field(default="", max_length=300)
    default_room_id: str | None = None
    access_start: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    access_end: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    replaces_user_id: str | None = None


class UserPatch(Strict):
    first_name: str | None = Field(default=None, min_length=1, max_length=80)
    last_name: str | None = Field(default=None, min_length=1, max_length=80)
    role: Literal["titulaire", "kine", "remplacant", "secretariat"] | None = None
    color: str | None = Field(default=None, pattern=COLOR_RE)
    rpps: str | None = Field(default=None, max_length=11, pattern=r"^\d{0,11}$")
    specialties: str | None = Field(default=None, max_length=300)
    default_room_id: str | None = None
    access_start: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    access_end: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    replaces_user_id: str | None = None
    active: bool | None = None


class ScheduleSlot(Strict):
    weekday: int = Field(ge=0, le=6)
    start_time: str = Field(pattern=TIME_RE)
    end_time: str = Field(pattern=TIME_RE)


class SchedulesBody(Strict):
    slots: list[ScheduleSlot] = Field(max_length=40)


class AbsenceBody(Strict):
    start_at: str = Field(max_length=32)
    end_at: str = Field(max_length=32)
    reason: str = Field(default="", max_length=200)


class RoomBody(Strict):
    name: str = Field(min_length=1, max_length=60)
    kind: Literal["box", "plateau", "balneo", "groupe"] = "box"
    equipment: str = Field(default="", max_length=300)
    active: bool = True


class MotifBody(Strict):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["seance", "bilan", "postop", "atelier", "domicile", "telesoin"] = "seance"
    duration_min: int = Field(default=30, ge=5, le=240)
    color: str = Field(default="#FFFDF9", pattern=COLOR_RE)
    capacity: int = Field(default=1, ge=1, le=30)
    online_bookable: bool = True
    new_patients_only: bool = False
    room_kind: str = Field(default="", max_length=20)
    active: bool = True


class CabinetBody(Strict):
    name: str = Field(default="Cabinet Belkhaan", max_length=120)
    address: str = Field(default="", max_length=300)
    phone: str = Field(default="", max_length=30)
    email_from: str = Field(default="", max_length=120)
    sms_sender: str = Field(default="Belkhaan", max_length=11)
    siret: str = Field(default="", max_length=20)
    opening_hours: str = Field(default="", max_length=300)
    late_cancel_hours: int = Field(default=24, ge=0, le=168)
    no_show_block_after: int = Field(default=3, ge=0, le=20)
    access_instructions: str = Field(default="", max_length=1000)
    wifi_info: str = Field(default="", max_length=200)
    google_review_url: str = Field(default="", max_length=300)
    require_mfa: bool = True
    code_lead_minutes: int = Field(default=30, ge=5, le=180)
    reminder_hours: int = Field(default=24, ge=1, le=72)
    retention_years: int = Field(default=20, ge=1, le=30)


DEFAULT_CABINET = CabinetBody().model_dump()


def cabinet_settings(ctx: CrmContext) -> dict[str, Any]:
    return {**DEFAULT_CABINET, **(ctx.db.get_setting("cabinet", {}) or {})}


def create_user_row(ctx: CrmContext, data: dict[str, Any], password: str, *, must_change: bool = True) -> str:
    uid = new_id()
    ts = now_iso()
    with ctx.db.tx() as c:
        insert(c, "crm_users", {
            "id": uid, "email": data["email"].lower(), "first_name": data["first_name"], "last_name": data["last_name"],
            "role": data["role"], "color": data.get("color") or "#2E5A4C", "rpps": data.get("rpps") or "",
            "specialties": data.get("specialties") or "", "default_room_id": data.get("default_room_id"),
            "password_hash": hash_password(password), "access_start": data.get("access_start") or "",
            "access_end": data.get("access_end") or "", "replaces_user_id": data.get("replaces_user_id"),
            "must_change_password": 1 if must_change else 0, "created_at": ts, "updated_at": ts,
        })
    return uid


def temp_password() -> str:
    # 4 groupes lisibles + chiffres + symbole : respecte la politique de mot de passe.
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ"
    core = "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3))
    return f"{core}-{secrets.randbelow(90) + 10}!"


def build_router(ctx: CrmContext) -> APIRouter:
    r = APIRouter()
    db = ctx.db

    def me_payload(p: Principal) -> dict[str, Any]:
        cab = cabinet_settings(ctx)
        return {"user": p.user, "csrf": p.csrf, "cabinet": {"name": cab["name"]}, "mfa_pending": p.mfa_pending}

    # ------------------------------------------------------------------ connexion
    @r.post("/auth/login")
    def login(body: LoginBody, request: Request, response: Response) -> dict[str, Any]:
        ip = client_ip(request)
        rate_limiter.check(f"login-ip:{ip}", limit=20, per_seconds=900)
        rate_limiter.check(f"login-mail:{body.email.lower()}", limit=8, per_seconds=900)
        user = db.one("SELECT * FROM crm_users WHERE email = ?", (body.email.lower(),))
        check_login_allowed(db, user)
        ok = verify_password(body.password, user["password_hash"] if user else DUMMY_HASH)
        if not user or not ok or not user["active"]:
            register_failed_login(db, user)
            ctx.audit(request, None, "connexion_refusee", "user", user["id"] if user else "", actor=body.email.lower())
            raise HTTPException(status_code=401, detail="E-mail ou mot de passe incorrect.")
        db.execute("UPDATE crm_users SET failed_logins = 0, locked_until = '' WHERE id = ?", (user["id"],))
        require_mfa = cabinet_settings(ctx)["require_mfa"]
        mfa_pending = bool(user["totp_enabled"]) or require_mfa
        _, csrf = ctx.sessions.create(response, user["id"], request, mfa_pending=mfa_pending)
        if not mfa_pending:
            db.execute("UPDATE crm_users SET last_login_at = ? WHERE id = ?", (now_iso(), user["id"]))
            ctx.audit(request, None, "connexion", "user", user["id"], actor=f"{user['first_name']} {user['last_name']}")
        return {
            "csrf": csrf,
            "mfa_required": bool(user["totp_enabled"]),
            "mfa_setup_required": (not user["totp_enabled"]) and require_mfa,
            "must_change_password": bool(user["must_change_password"]),
            "user": public_user(user) if not mfa_pending else None,
        }

    @r.post("/auth/mfa")
    def mfa(body: CodeBody, request: Request, p: Principal = Depends(ctx.auth_mfa_pending)) -> dict[str, Any]:
        rate_limiter.check(f"mfa:{p.id}", limit=6, per_seconds=300)
        user = db.one("SELECT * FROM crm_users WHERE id = ?", (p.id,))
        if not user or not user["totp_enabled"]:
            raise HTTPException(status_code=400, detail="Double authentification non activée.")
        if not verify_totp(ctx.crypto.decrypt(user["totp_secret_enc"]), body.code):
            register_failed_login(db, user)
            ctx.audit(request, p, "mfa_refuse", "user", p.id)
            raise HTTPException(status_code=401, detail="Code incorrect.")
        db.execute("UPDATE crm_sessions SET mfa_pending = 0 WHERE id = ?", (p.session_id,))
        db.execute("UPDATE crm_users SET last_login_at = ?, failed_logins = 0 WHERE id = ?", (now_iso(), p.id))
        ctx.audit(request, p, "connexion", "user", p.id)
        p.mfa_pending = False
        return me_payload(p)

    @r.get("/auth/totp/setup")
    def totp_setup(request: Request, p: Principal = Depends(ctx.auth_mfa_pending)) -> dict[str, Any]:
        user = db.one("SELECT * FROM crm_users WHERE id = ?", (p.id,))
        if user["totp_enabled"]:
            raise HTTPException(status_code=400, detail="Déjà activée.")
        secret = new_totp_secret()
        db.execute("UPDATE crm_users SET totp_secret_enc = ? WHERE id = ?", (ctx.crypto.encrypt(secret), p.id))
        return {"secret": secret, "uri": totp_uri(secret, user["email"], cabinet_settings(ctx)["name"])}

    @r.post("/auth/totp/enable")
    def totp_enable(body: CodeBody, request: Request, p: Principal = Depends(ctx.auth_mfa_pending)) -> dict[str, Any]:
        rate_limiter.check(f"mfa:{p.id}", limit=6, per_seconds=300)
        user = db.one("SELECT * FROM crm_users WHERE id = ?", (p.id,))
        secret = ctx.crypto.decrypt(user["totp_secret_enc"])
        if user["totp_enabled"] or not verify_totp(secret, body.code):
            raise HTTPException(status_code=400, detail="Code incorrect. Vérifiez l'heure du téléphone.")
        db.execute("UPDATE crm_users SET totp_enabled = 1 WHERE id = ?", (p.id,))
        db.execute("UPDATE crm_sessions SET mfa_pending = 0 WHERE id = ?", (p.session_id,))
        ctx.audit(request, p, "mfa_activee", "user", p.id)
        p.mfa_pending = False
        return me_payload(p)

    @r.post("/auth/logout")
    def logout(request: Request, response: Response, p: Principal = Depends(ctx.auth_mfa_pending)) -> dict[str, bool]:
        ctx.sessions.revoke(p.session_id)
        response.delete_cookie(SESSION_COOKIE, path="/admin/api")
        ctx.audit(request, p, "deconnexion", "user", p.id)
        return {"ok": True}

    @r.get("/auth/me")
    def me(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return me_payload(p)

    @r.post("/auth/password")
    def change_password(body: PasswordBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        rate_limiter.check(f"pwd:{p.id}", limit=5, per_seconds=900)
        user = db.one("SELECT * FROM crm_users WHERE id = ?", (p.id,))
        if not verify_password(body.current, user["password_hash"]):
            raise HTTPException(status_code=400, detail="Mot de passe actuel incorrect.")
        problem = password_problem(body.new, email=user["email"])
        if problem:
            raise HTTPException(status_code=422, detail=problem)
        db.execute("UPDATE crm_users SET password_hash = ?, must_change_password = 0, updated_at = ? WHERE id = ?",
                   (hash_password(body.new), now_iso(), p.id))
        ctx.sessions.revoke_all(p.id, except_id=p.session_id)
        ctx.audit(request, p, "mot_de_passe_change", "user", p.id)
        return {"ok": True}

    @r.get("/auth/sessions")
    def my_sessions(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        rows = db.all("SELECT id, created_at, last_seen_at, ip, user_agent FROM crm_sessions "
                      "WHERE user_id = ? AND revoked = 0 AND expires_at > ? ORDER BY last_seen_at DESC",
                      (p.id, datetime.now(timezone.utc).isoformat()))
        return {"items": [{**s, "current": s["id"] == p.session_id} for s in rows]}

    @r.delete("/auth/sessions/{sid}")
    def end_session(sid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        db.execute("UPDATE crm_sessions SET revoked = 1 WHERE id = ? AND user_id = ?", (sid, p.id))
        ctx.audit(request, p, "session_fermee", "session", sid)
        return {"ok": True}

    # ------------------------------------------------------------------ équipe
    @r.get("/users")
    def list_users(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        rows = db.all("SELECT * FROM crm_users ORDER BY active DESC, role, last_name")
        return {"items": [public_user(u) for u in rows]}

    @r.post("/users")
    def create_user(body: UserCreate, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        require_roles(p, "titulaire")
        if db.scalar("SELECT 1 FROM crm_users WHERE email = ?", (body.email.lower(),)):
            raise HTTPException(status_code=409, detail="Cette adresse e-mail est déjà utilisée.")
        pwd = temp_password()
        uid = create_user_row(ctx, body.model_dump(), pwd)
        ctx.audit(request, p, "compte_cree", "user", uid, f"role={body.role}")
        # Le mot de passe provisoire n'est montré qu'une fois, à transmettre de vive voix.
        return {"id": uid, "temporary_password": pwd}

    @r.patch("/users/{uid}")
    def patch_user(uid: str, body: UserPatch, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        if uid != p.id:
            require_roles(p, "titulaire")
        data = body.model_dump(exclude_unset=True)
        if uid == p.id and p.role != "titulaire":
            forbidden = [k for k in data if k not in ("first_name", "last_name", "color", "specialties")]
            if forbidden:  # rôle, dates d'accès, remplacement… : seul le titulaire peut les changer
                ctx.audit(request, p, "droits_refuses", "user", uid, ",".join(forbidden))
                raise HTTPException(status_code=403, detail="Seul le titulaire peut modifier ces informations.")
        if uid == p.id and data.get("active") is False:
            raise HTTPException(status_code=400, detail="Vous ne pouvez pas désactiver votre propre compte.")
        if "role" in data and uid == p.id and data["role"] != "titulaire":
            others = db.scalar("SELECT COUNT(*) FROM crm_users WHERE role = 'titulaire' AND active = 1 AND id != ?", (uid,))
            if not others:
                raise HTTPException(status_code=400, detail="Il faut au moins un titulaire actif.")
        if "active" in data:
            data["active"] = 1 if data["active"] else 0
        data["updated_at"] = now_iso()
        with db.tx() as c:
            if not update(c, "crm_users", uid, data):
                raise HTTPException(status_code=404, detail="Compte introuvable.")
        if data.get("active") == 0:
            ctx.sessions.revoke_all(uid)
        ctx.audit(request, p, "compte_modifie", "user", uid, ",".join(k for k in data if k != "updated_at"))
        return public_user(db.one("SELECT * FROM crm_users WHERE id = ?", (uid,)))  # type: ignore[arg-type]

    @r.post("/users/{uid}/reset")
    def reset_user(uid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        require_roles(p, "titulaire")
        pwd = temp_password()
        n = db.execute("UPDATE crm_users SET password_hash = ?, must_change_password = 1, totp_enabled = 0, "
                       "totp_secret_enc = '', failed_logins = 0, locked_until = '', updated_at = ? WHERE id = ?",
                       (hash_password(pwd), now_iso(), uid))
        if not n:
            raise HTTPException(status_code=404, detail="Compte introuvable.")
        ctx.sessions.revoke_all(uid)
        ctx.audit(request, p, "compte_reinitialise", "user", uid)
        return {"temporary_password": pwd}

    @r.get("/users/{uid}/schedules")
    def get_schedules(uid: str, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return {
            "slots": db.all("SELECT weekday, start_time, end_time FROM crm_schedules WHERE user_id = ? ORDER BY weekday, start_time", (uid,)),
            "absences": db.all("SELECT * FROM crm_absences WHERE user_id = ? AND end_at >= ? ORDER BY start_at",
                               (uid, ctx.iso(ctx.now()))),
        }

    @r.put("/users/{uid}/schedules")
    def put_schedules(uid: str, body: SchedulesBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        if uid != p.id:
            require_roles(p, "titulaire", "secretariat")
        for s in body.slots:
            if s.end_time <= s.start_time:
                raise HTTPException(status_code=422, detail="Une plage horaire se termine avant de commencer.")
        with db.tx() as c:
            c.execute("DELETE FROM crm_schedules WHERE user_id = ?", (uid,))
            for s in body.slots:
                insert(c, "crm_schedules", {"id": new_id(), "user_id": uid, **s.model_dump()})
        ctx.audit(request, p, "horaires_modifies", "user", uid)
        return {"ok": True}

    @r.post("/users/{uid}/absences")
    def add_absence(uid: str, body: AbsenceBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        if uid != p.id:
            require_roles(p, "titulaire", "secretariat")
        start, end = ctx.parse_local(body.start_at), ctx.parse_local(body.end_at)
        if end <= start:
            raise HTTPException(status_code=422, detail="La fin doit être après le début.")
        aid = new_id()
        with db.tx() as c:
            insert(c, "crm_absences", {"id": aid, "user_id": uid, "start_at": ctx.iso(start), "end_at": ctx.iso(end), "reason": body.reason})
        conflicts = db.all("SELECT a.id, a.start_at, p.first_name, p.last_name FROM crm_appointments a "
                           "LEFT JOIN crm_patients p ON p.id = a.patient_id WHERE a.kine_id = ? AND a.status IN ('booked','confirmed') "
                           "AND a.start_at < ? AND a.end_at > ?", (uid, ctx.iso(end), ctx.iso(start)))
        ctx.audit(request, p, "absence_ajoutee", "user", uid)
        return {"id": aid, "conflicts": conflicts}

    @r.delete("/absences/{aid}")
    def del_absence(aid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        row = db.one("SELECT user_id FROM crm_absences WHERE id = ?", (aid,))
        if not row:
            raise HTTPException(status_code=404, detail="Absence introuvable.")
        if row["user_id"] != p.id:
            require_roles(p, "titulaire", "secretariat")
        db.execute("DELETE FROM crm_absences WHERE id = ?", (aid,))
        return {"ok": True}

    # ------------------------------------------------------------------ salles et motifs
    def simple_crud(path: str, table: str, model: type[Strict], order: str) -> None:
        @r.get(f"/{path}", name=f"list_{path}")
        def _list(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
            return {"items": db.all(f"SELECT * FROM {table} ORDER BY {order}")}

        def _create(body, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:  # type: ignore[no-untyped-def]
            require_roles(p, "titulaire")
            rid = new_id()
            data = {k: (1 if v is True else 0 if v is False else v) for k, v in body.model_dump().items()}
            with db.tx() as c:
                insert(c, table, {"id": rid, **data})
            ctx.audit(request, p, f"{path}_cree", path, rid)
            return {"id": rid}

        def _update(rid: str, body, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:  # type: ignore[no-untyped-def]
            require_roles(p, "titulaire")
            data = {k: (1 if v is True else 0 if v is False else v) for k, v in body.model_dump().items()}
            with db.tx() as c:
                if not update(c, table, rid, data):
                    raise HTTPException(status_code=404, detail="Introuvable.")
            ctx.audit(request, p, f"{path}_modifie", path, rid)
            return {"ok": True}

        # Annotations résolues ici (le module utilise « from __future__ import annotations »).
        _create.__annotations__.update({"body": model, "request": Request, "p": Principal, "return": dict[str, Any]})
        _update.__annotations__.update({"rid": str, "body": model, "request": Request, "p": Principal, "return": dict[str, bool]})
        r.add_api_route(f"/{path}", _create, methods=["POST"], name=f"create_{path}")
        r.add_api_route(f"/{path}/{{rid}}", _update, methods=["PUT"], name=f"update_{path}")

    simple_crud("rooms", "crm_rooms", RoomBody, "name")
    simple_crud("motifs", "crm_motifs", MotifBody, "kind, name")

    # ------------------------------------------------------------------ réglages
    @r.get("/settings/cabinet")
    def get_cabinet(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return cabinet_settings(ctx)

    @r.put("/settings/cabinet")
    def put_cabinet(body: CabinetBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        require_roles(p, "titulaire")
        db.set_setting("cabinet", body.model_dump())
        ctx.audit(request, p, "reglages_modifies", "settings", "cabinet")
        return cabinet_settings(ctx)

    return r

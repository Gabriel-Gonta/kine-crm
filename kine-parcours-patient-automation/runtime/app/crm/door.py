"""Porte connectée : codes à usage unique, passerelle (boîtier près du digicode), ouverture à distance.

Le digicode Sewosy actuel est autonome (pas d'API). Le boîtier passerelle (Raspberry Pi + clavier Wiegand
+ relais câblé en parallèle sur la gâche existante) interroge ce serveur. Voir scripts/belkhaan_gate.py.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import Field

from .context import CrmContext
from .db import insert, new_id, now_iso
from .notify import notify_users, send_patient_message
from .routes_auth import Strict, cabinet_settings
from .security import Principal, rate_limiter, require_roles

MAX_FAILS = 5
LOCK_SECONDS = 120


def _key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def new_code(ctx: CrmContext, length: int = 6) -> str:
    for _ in range(50):
        code = "".join(secrets.choice("0123456789") for _ in range(length))
        if len(set(code)) < 3 or code in "0123456789" or code in "9876543210":
            continue
        if not ctx.db.scalar("SELECT 1 FROM crm_access_codes WHERE code_hash = ? AND status = 'actif'", (ctx.crypto.fingerprint(code),)):
            return code
    raise RuntimeError("impossible de générer un code unique")


def create_code(ctx: CrmContext, *, kind: str, valid_from: datetime, valid_to: datetime, appointment_id: str | None = None,
                patient_id: str | None = None, user_id: str | None = None, label: str = "", single_use: bool = True,
                weekdays: str = "", daily_from: str = "", daily_to: str = "") -> tuple[str, str]:
    code = new_code(ctx, 6 if kind != "staff" else 8)
    cid = new_id()
    with ctx.db.tx() as c:
        insert(c, "crm_access_codes", {
            "id": cid, "kind": kind, "appointment_id": appointment_id, "patient_id": patient_id, "user_id": user_id, "label": label,
            "code_hash": ctx.crypto.fingerprint(code), "code_enc": ctx.crypto.encrypt(code), "valid_from": ctx.iso(valid_from),
            "valid_to": ctx.iso(valid_to), "weekdays": weekdays, "daily_from": daily_from, "daily_to": daily_to,
            "single_use": 1 if single_use else 0, "status": "actif", "created_at": now_iso(),
        })
    return cid, code


def issue_due_codes(ctx: CrmContext) -> int:
    """Crée et envoie les codes des rendez-vous qui commencent dans la fenêtre d'avance (tâche planifiée)."""
    cab = cabinet_settings(ctx)
    lead = int(cab.get("code_lead_minutes") or ctx.cfg.code_lead_minutes)
    now = ctx.now()
    rows = ctx.db.all(
        "SELECT a.id, a.start_at, a.end_at, a.patient_id, a.home_address, p.phone, p.first_name, p.email, p.language, m.kind AS motif_kind "
        "FROM crm_appointments a JOIN crm_patients p ON p.id = a.patient_id LEFT JOIN crm_motifs m ON m.id = a.motif_id "
        "WHERE a.status IN ('booked','confirmed') AND a.start_at > ? AND a.start_at <= ? AND a.home_address = '' "
        "AND COALESCE(m.kind,'') NOT IN ('domicile','telesoin') "
        "AND NOT EXISTS (SELECT 1 FROM crm_access_codes c WHERE c.appointment_id = a.id AND c.status IN ('actif','utilise'))",
        (ctx.iso(now), ctx.iso(now + timedelta(minutes=lead))))
    sent = 0
    for a in rows:
        start = ctx.parse_local(a["start_at"])
        cid, code = create_code(ctx, kind="patient", appointment_id=a["id"], patient_id=a["patient_id"],
                                valid_from=start - timedelta(minutes=lead), valid_to=start + timedelta(minutes=ctx.cfg.code_grace_minutes))
        instructions = cab.get("access_instructions") or ""
        body = (f"Bonjour {a['first_name']}, votre code d'entrée pour {start.strftime('%Hh%M')} : {code}\n"
                f"Il marche une seule fois, jusqu'à {(start + timedelta(minutes=ctx.cfg.code_grace_minutes)).strftime('%Hh%M')}. "
                f"{instructions}".strip())
        res = send_patient_message(ctx, phone=a["phone"], email=a["email"], subject="Votre code d'entrée", body=body, author="systeme")
        ctx.db.execute("UPDATE crm_access_codes SET sent_at = ?, sent_channel = ? WHERE id = ?", (now_iso(), res.get("channel", ""), cid))
        sent += 1
    # Expiration des codes dépassés
    ctx.db.execute("UPDATE crm_access_codes SET status = 'expire' WHERE status = 'actif' AND valid_to < ?", (ctx.iso(now),))
    ctx.db.execute("UPDATE crm_door_commands SET status = 'expire' WHERE status = 'en_attente' AND created_at < ?",
                   ((datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(),))
    return sent


def _code_window_ok(ctx: CrmContext, row: dict[str, Any], now: datetime) -> bool:
    if not (ctx.parse_local(row["valid_from"]) <= now <= ctx.parse_local(row["valid_to"])):
        return False
    if row["weekdays"] and str(now.weekday()) not in row["weekdays"].split(","):
        return False
    hm = now.strftime("%H:%M")
    if row["daily_from"] and hm < row["daily_from"]:
        return False
    if row["daily_to"] and hm > row["daily_to"]:
        return False
    return True


def verify_code(ctx: CrmContext, device: dict[str, Any], code: str) -> dict[str, Any]:
    now = ctx.now()
    db = ctx.db
    if device["locked_until"] and datetime.fromisoformat(device["locked_until"]) > datetime.now(timezone.utc):
        _event(ctx, device["id"], "verrouille", detail="clavier bloqué après erreurs")
        return {"open": False, "reason": "locked"}
    row = db.one("SELECT * FROM crm_access_codes WHERE code_hash = ? AND status = 'actif'", (ctx.crypto.fingerprint(code),)) if code.isdigit() else None
    if not row or not _code_window_ok(ctx, row, now):
        fails = device["failed_streak"] + 1
        locked = ""
        if fails >= MAX_FAILS:
            locked = (datetime.now(timezone.utc) + timedelta(seconds=LOCK_SECONDS)).isoformat()
            notify_users(ctx, None, "porte", f"Porte : {fails} codes faux d'affilée, clavier bloqué 2 minutes.", "/porte")
            fails = 0
        db.execute("UPDATE crm_door_devices SET failed_streak = ?, locked_until = ? WHERE id = ?", (fails, locked, device["id"]))
        _event(ctx, device["id"], "refuse", code_id=row["id"] if row else None, detail="hors créneau" if row else "code inconnu")
        return {"open": False, "reason": "invalid"}
    db.execute("UPDATE crm_door_devices SET failed_streak = 0 WHERE id = ?", (device["id"],))
    if row["single_use"]:
        db.execute("UPDATE crm_access_codes SET status = 'utilise', used_at = ? WHERE id = ?", (now_iso(), row["id"]))
    _event(ctx, device["id"], "ouvert", code_id=row["id"], appointment_id=row["appointment_id"], patient_id=row["patient_id"], user_id=row["user_id"])
    if row["appointment_id"]:
        appt = db.one("SELECT a.*, p.first_name, p.last_name FROM crm_appointments a LEFT JOIN crm_patients p ON p.id = a.patient_id WHERE a.id = ?",
                      (row["appointment_id"],))
        if appt and appt["status"] in ("booked", "confirmed"):
            db.execute("UPDATE crm_appointments SET status = 'arrived', arrived_at = ?, updated_at = ? WHERE id = ?",
                       (ctx.iso(now), now_iso(), appt["id"]))
            mins = int((ctx.parse_local(appt["start_at"]) - now).total_seconds() // 60)
            when = f"{mins} min avant son rendez-vous" if mins > 0 else ("à l'heure" if mins >= -2 else f"{-mins} min en retard")
            notify_users(ctx, [appt["kine_id"]], "arrivee", f"{appt['first_name']} {appt['last_name']} est arrivé(e), {when}.", "/journee")
    return {"open": True, "duration_s": 5, "label": row["label"] or row["kind"]}


def _event(ctx: CrmContext, device_id: str | None, result: str, **kw: Any) -> None:
    with ctx.db.tx() as c:
        insert(c, "crm_door_events", {"at": now_iso(), "device_id": device_id, "result": result, "code_id": kw.get("code_id"),
                                      "appointment_id": kw.get("appointment_id"), "patient_id": kw.get("patient_id"),
                                      "user_id": kw.get("user_id"), "detail": kw.get("detail", "")})


class VerifyBody(Strict):
    code: str = Field(min_length=1, max_length=12)


class OfflineEvent(Strict):
    at: str = Field(max_length=40)
    result: Literal["ouvert", "refuse"]
    detail: str = Field(default="", max_length=200)


class EventsBody(Strict):
    events: list[OfflineEvent] = Field(max_length=500)


class TempCodeBody(Strict):
    kind: Literal["staff", "temp"]
    label: str = Field(min_length=1, max_length=80)
    user_id: str | None = None
    valid_from: str = Field(max_length=32)
    valid_to: str = Field(max_length=32)
    single_use: bool = False
    weekdays: str = Field(default="", pattern=r"^([0-6](,[0-6])*)?$")
    daily_from: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    daily_to: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")


class DeviceBody(Strict):
    name: str = Field(min_length=1, max_length=60)


def build_router(ctx: CrmContext) -> tuple[APIRouter, APIRouter]:
    staff = APIRouter()
    gate = APIRouter()
    db = ctx.db

    def device_from_key(request: Request, key: str) -> dict[str, Any]:
        rate_limiter.check(f"gate:{request.headers.get('X-Real-IP', '')}", limit=120, per_seconds=60)
        if not key:
            raise HTTPException(status_code=401, detail="unauthorized")
        dev = db.one("SELECT * FROM crm_door_devices WHERE key_hash = ?", (_key_hash(key),))
        if not dev:
            raise HTTPException(status_code=401, detail="unauthorized")
        db.execute("UPDATE crm_door_devices SET last_seen_at = ?, state = 'en_ligne' WHERE id = ?", (now_iso(), dev["id"]))
        return dev

    # ------------------------------------------------------------------ API du boîtier
    @gate.post("/gate/verify")
    def gate_verify(body: VerifyBody, request: Request, x_gate_key: str = Header(default="")) -> dict[str, Any]:
        dev = device_from_key(request, x_gate_key)
        return verify_code(ctx, dev, body.code.strip())

    @gate.get("/gate/sync")
    def gate_sync(request: Request, x_gate_key: str = Header(default="")) -> dict[str, Any]:
        """Codes valides dans les 3 prochaines heures, salés pour le mode hors connexion (le boîtier ne voit jamais les codes)."""
        device_from_key(request, x_gate_key)
        now = ctx.now()
        salt = secrets.token_hex(16)
        rows = db.all("SELECT * FROM crm_access_codes WHERE status = 'actif' AND valid_from <= ? AND valid_to >= ?",
                      (ctx.iso(now + timedelta(hours=3)), ctx.iso(now)))
        entries = []
        for r in rows:
            code = ctx.crypto.decrypt(r["code_enc"])
            if not code:
                continue
            entries.append({"h": hashlib.sha256((salt + code).encode()).hexdigest(), "from": r["valid_from"], "to": r["valid_to"],
                            "single": bool(r["single_use"]), "weekdays": r["weekdays"], "daily_from": r["daily_from"], "daily_to": r["daily_to"]})
        return {"salt": salt, "codes": entries, "server_time": ctx.iso(now)}

    @gate.post("/gate/events")
    def gate_events(body: EventsBody, request: Request, x_gate_key: str = Header(default="")) -> dict[str, int]:
        dev = device_from_key(request, x_gate_key)
        for e in body.events:
            _event(ctx, dev["id"], e.result, detail=f"hors connexion {e.at} {e.detail}"[:200])
        return {"stored": len(body.events)}

    @gate.get("/gate/commands")
    def gate_commands(request: Request, x_gate_key: str = Header(default="")) -> dict[str, Any]:
        dev = device_from_key(request, x_gate_key)
        cutoff = (datetime.now(timezone.utc) - timedelta(seconds=90)).isoformat()
        return {"items": db.all("SELECT id, command FROM crm_door_commands WHERE device_id = ? AND status = 'en_attente' AND created_at > ?",
                                (dev["id"], cutoff))}

    @gate.post("/gate/commands/{cid}/done")
    def gate_command_done(cid: str, request: Request, x_gate_key: str = Header(default="")) -> dict[str, bool]:
        dev = device_from_key(request, x_gate_key)
        cmd = db.one("SELECT * FROM crm_door_commands WHERE id = ? AND device_id = ?", (cid, dev["id"]))
        if cmd:
            db.execute("UPDATE crm_door_commands SET status = 'execute', executed_at = ? WHERE id = ?", (now_iso(), cid))
            _event(ctx, dev["id"], "ouvert_distance", user_id=cmd["requested_by"])
        return {"ok": True}

    # ------------------------------------------------------------------ écrans du cabinet
    @staff.get("/door/status")
    def door_status(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        s, e = ctx.day_bounds(ctx.today())
        devices = db.all("SELECT id, name, state, last_seen_at, locked_until FROM crm_door_devices ORDER BY name")
        for d in devices:
            seen = datetime.fromisoformat(d["last_seen_at"]) if d["last_seen_at"] else None
            d["online"] = bool(seen and datetime.now(timezone.utc) - seen < timedelta(minutes=2))
        codes = db.all("SELECT c.id, c.kind, c.label, c.valid_from, c.valid_to, c.status, c.sent_at, c.sent_channel, c.used_at, "
                       "p.first_name, p.last_name, a.start_at FROM crm_access_codes c LEFT JOIN crm_patients p ON p.id = c.patient_id "
                       "LEFT JOIN crm_appointments a ON a.id = c.appointment_id "
                       "WHERE (c.valid_to >= ? AND c.valid_from < ?) OR (c.kind != 'patient' AND c.status = 'actif') ORDER BY c.valid_from", (s, e))
        events = db.all("SELECT e.*, p.first_name, p.last_name, u.first_name AS user_first_name FROM crm_door_events e "
                        "LEFT JOIN crm_patients p ON p.id = e.patient_id LEFT JOIN crm_users u ON u.id = e.user_id "
                        "WHERE e.at >= ? ORDER BY e.at DESC LIMIT 100", (datetime.now(timezone.utc).replace(hour=0, minute=0).isoformat(),))
        return {"devices": devices, "codes": codes, "events": events,
                "counts": {"entries": sum(1 for x in events if x["result"].startswith("ouvert")), "refused": sum(1 for x in events if x["result"] == "refuse")}}

    @staff.get("/door/events")
    def door_events(day: str = Query(default="", max_length=10), p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        require_roles(p, "titulaire", "secretariat")
        from datetime import date
        d = date.fromisoformat(day) if day else ctx.today()
        s, e = ctx.day_bounds(d)
        s_utc = ctx.parse_local(s).astimezone(timezone.utc).isoformat()
        e_utc = ctx.parse_local(e).astimezone(timezone.utc).isoformat()
        return {"items": db.all("SELECT e.*, p.first_name, p.last_name FROM crm_door_events e LEFT JOIN crm_patients p ON p.id = e.patient_id "
                                "WHERE e.at >= ? AND e.at < ? ORDER BY e.at DESC", (s_utc, e_utc))}

    @staff.post("/door/open")
    def remote_open(request: Request, device_id: str = Query(default=""), p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        rate_limiter.check(f"open:{p.id}", limit=10, per_seconds=60)
        dev = db.one("SELECT * FROM crm_door_devices WHERE id = ?", (device_id,)) if device_id else db.one("SELECT * FROM crm_door_devices ORDER BY created_at LIMIT 1")
        if not dev:
            raise HTTPException(status_code=404, detail="Aucun boîtier de porte enregistré.")
        cid = new_id()
        with db.tx() as c:
            insert(c, "crm_door_commands", {"id": cid, "device_id": dev["id"], "command": "open", "status": "en_attente",
                                            "requested_by": p.id, "created_at": now_iso()})
        ctx.audit(request, p, "porte_ouverte_distance", "door", dev["id"])
        return {"command_id": cid}

    @staff.post("/door/codes")
    def create_temp_code(body: TempCodeBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        require_roles(p, "titulaire", "secretariat")
        start, end = ctx.parse_local(body.valid_from), ctx.parse_local(body.valid_to)
        if end <= start or end - start > timedelta(days=400):
            raise HTTPException(status_code=422, detail="Période invalide.")
        cid, code = create_code(ctx, kind=body.kind, label=body.label, user_id=body.user_id, valid_from=start, valid_to=end,
                                single_use=body.single_use, weekdays=body.weekdays, daily_from=body.daily_from, daily_to=body.daily_to)
        ctx.audit(request, p, "code_porte_cree", "access_code", cid, body.label)
        return {"id": cid, "code": code}

    @staff.delete("/door/codes/{cid}")
    def revoke(cid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        require_roles(p, "titulaire", "secretariat")
        db.execute("UPDATE crm_access_codes SET status = 'revoque' WHERE id = ?", (cid,))
        ctx.audit(request, p, "code_porte_revoque", "access_code", cid)
        return {"ok": True}

    @staff.post("/door/appointments/{aid}/resend")
    def resend(aid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        """Nouveau code (l'ancien est révoqué) renvoyé au patient."""
        a = db.one("SELECT a.*, p.phone, p.first_name, p.email FROM crm_appointments a JOIN crm_patients p ON p.id = a.patient_id WHERE a.id = ?", (aid,))
        if not a:
            raise HTTPException(status_code=404, detail="Rendez-vous introuvable.")
        db.execute("UPDATE crm_access_codes SET status = 'revoque' WHERE appointment_id = ? AND status = 'actif'", (aid,))
        start = ctx.parse_local(a["start_at"])
        now = ctx.now()
        cid, code = create_code(ctx, kind="patient", appointment_id=aid, patient_id=a["patient_id"],
                                valid_from=min(now, start - timedelta(minutes=ctx.cfg.code_lead_minutes)),
                                valid_to=start + timedelta(minutes=ctx.cfg.code_grace_minutes))
        res = send_patient_message(ctx, phone=a["phone"], email=a["email"], subject="Votre code d'entrée", user_id=p.id, author="cabinet",
                                   body=f"Bonjour {a['first_name']}, voici votre nouveau code d'entrée : {code} (valable une fois).")
        db.execute("UPDATE crm_access_codes SET sent_at = ?, sent_channel = ? WHERE id = ?", (now_iso(), res.get("channel", ""), cid))
        ctx.audit(request, p, "code_porte_renvoye", "appointment", aid)
        return res

    @staff.post("/door/devices")
    def add_device(body: DeviceBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        require_roles(p, "titulaire")
        key = secrets.token_urlsafe(32)
        did = new_id()
        with db.tx() as c:
            insert(c, "crm_door_devices", {"id": did, "name": body.name, "key_hash": _key_hash(key), "created_at": now_iso()})
        ctx.audit(request, p, "boitier_porte_ajoute", "door", did)
        return {"id": did, "key": key}

    @staff.delete("/door/devices/{did}")
    def del_device(did: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        require_roles(p, "titulaire")
        db.execute("DELETE FROM crm_door_devices WHERE id = ?", (did,))
        ctx.audit(request, p, "boitier_porte_retire", "door", did)
        return {"ok": True}

    return staff, gate


def ensure_env_device(ctx: CrmContext) -> None:
    key = ctx.cfg.gate_device_key
    if key and not ctx.db.scalar("SELECT 1 FROM crm_door_devices WHERE key_hash = ?", (_key_hash(key),)):
        with ctx.db.tx() as c:
            insert(c, "crm_door_devices", {"id": new_id(), "name": "Porte d'entrée", "key_hash": _key_hash(key), "created_at": now_iso()})


def constant_time_equal(a: str, b: str) -> bool:
    return hmac.compare_digest((a or "").encode("utf-8"), (b or "").encode("utf-8"))

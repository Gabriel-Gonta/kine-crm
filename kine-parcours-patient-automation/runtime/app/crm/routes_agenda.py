"""Agenda multi-kinés : rendez-vous, séries, groupes, créneaux libres, liste d'attente, journée."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field

from .context import CrmContext
from .db import insert, new_id, now_iso, update
from .notify import notify_users, send_patient_message
from .routes_auth import Strict, cabinet_settings
from .security import Principal, assert_patient_access

ACTIVE = ("booked", "confirmed", "arrived", "in_session")
TRANSITIONS = {
    "booked": {"confirmed", "arrived", "cancelled", "no_show", "in_session"},
    "confirmed": {"booked", "arrived", "cancelled", "no_show", "in_session"},
    "arrived": {"in_session", "done", "cancelled", "confirmed"},
    "in_session": {"done", "arrived"},
    "done": {"in_session"},
    "no_show": {"booked"},
    "cancelled": {"booked"},
}


class Repeat(Strict):
    weekdays: list[int] = Field(min_length=1, max_length=7)
    count: int = Field(ge=1, le=60)


class AppointmentCreate(Strict):
    patient_id: str | None = None
    kine_id: str
    motif_id: str | None = None
    room_id: str | None = None
    episode_id: str | None = None
    start_at: str = Field(max_length=32)
    duration_min: int | None = Field(default=None, ge=5, le=480)
    title: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=2000)
    home_address: str = Field(default="", max_length=300)
    repeat: Repeat | None = None
    force: bool = False
    notify_patient: bool = True


class AppointmentPatch(Strict):
    kine_id: str | None = None
    room_id: str | None = None
    motif_id: str | None = None
    episode_id: str | None = None
    start_at: str | None = Field(default=None, max_length=32)
    duration_min: int | None = Field(default=None, ge=5, le=480)
    title: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=2000)
    home_address: str | None = Field(default=None, max_length=300)
    force: bool = False
    notify_patient: bool = True


class StatusBody(Strict):
    status: Literal["booked", "confirmed", "arrived", "in_session", "done", "no_show", "cancelled"]
    reason: str = Field(default="", max_length=300)
    notify_patient: bool = True


class ParticipantBody(Strict):
    patient_id: str


class WaitlistBody(Strict):
    patient_id: str
    kine_id: str | None = None
    motif_id: str | None = None
    preferences: str = Field(default="", max_length=300)


class OfferBody(Strict):
    start_at: str = Field(max_length=32)
    kine_id: str


def fr_datetime(ctx: CrmContext, iso: str) -> str:
    dt = ctx.parse_local(iso)
    days = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
    months = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    return f"{days[dt.weekday()]} {dt.day} {months[dt.month - 1]} à {dt.strftime('%H:%M').replace(':', 'h')}"


APPT_SELECT = (
    "SELECT a.*, p.first_name AS patient_first_name, p.last_name AS patient_last_name, p.phone AS patient_phone, "
    "m.name AS motif_name, m.kind AS motif_kind, m.color AS motif_color, m.capacity AS motif_capacity, "
    "r.name AS room_name, u.first_name AS kine_first_name, u.last_name AS kine_last_name, u.color AS kine_color, "
    "(SELECT COUNT(*) FROM crm_group_participants g WHERE g.appointment_id = a.id) AS participants "
    "FROM crm_appointments a LEFT JOIN crm_patients p ON p.id = a.patient_id "
    "LEFT JOIN crm_motifs m ON m.id = a.motif_id LEFT JOIN crm_rooms r ON r.id = a.room_id "
    "JOIN crm_users u ON u.id = a.kine_id "
)


def conflicts_for(ctx: CrmContext, kine_id: str, room_id: str | None, start: datetime, end: datetime,
                  exclude_id: str = "") -> list[str]:
    s, e = ctx.iso(start), ctx.iso(end)
    issues: list[str] = []
    marks = ",".join("?" for _ in ACTIVE)
    if ctx.db.scalar(f"SELECT 1 FROM crm_appointments WHERE kine_id = ? AND id != ? AND status IN ({marks}) "
                     f"AND start_at < ? AND end_at > ? LIMIT 1", (kine_id, exclude_id, *ACTIVE, e, s)):
        issues.append("Le kiné a déjà un rendez-vous sur ce créneau.")
    if room_id and ctx.db.scalar(f"SELECT 1 FROM crm_appointments WHERE room_id = ? AND id != ? AND status IN ({marks}) "
                                 f"AND start_at < ? AND end_at > ? LIMIT 1", (room_id, exclude_id, *ACTIVE, e, s)):
        issues.append("La salle est déjà occupée.")
    if ctx.db.scalar("SELECT 1 FROM crm_absences WHERE user_id = ? AND start_at < ? AND end_at > ? LIMIT 1", (kine_id, e, s)):
        issues.append("Le kiné est absent à cette date.")
    slots = ctx.db.all("SELECT start_time, end_time FROM crm_schedules WHERE user_id = ? AND weekday = ?", (kine_id, start.weekday()))
    if slots and not any(sl["start_time"] <= start.strftime("%H:%M") and end.strftime("%H:%M") <= sl["end_time"] for sl in slots):
        issues.append("Le créneau est en dehors des horaires du kiné.")
    return issues


def free_slots(ctx: CrmContext, kine_id: str, duration: int, day_from: date, days: int, *, step: int = 15,
               online_only_future_minutes: int = 120) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    now = ctx.now()
    for i in range(days):
        d = day_from + timedelta(days=i)
        sched = ctx.db.all("SELECT start_time, end_time FROM crm_schedules WHERE user_id = ? AND weekday = ? ORDER BY start_time",
                           (kine_id, d.weekday()))
        if not sched:
            continue
        day_start, day_end = ctx.day_bounds(d)
        marks = ",".join("?" for _ in ACTIVE)
        busy = [(ctx.parse_local(b["start_at"]), ctx.parse_local(b["end_at"])) for b in ctx.db.all(
            f"SELECT start_at, end_at FROM crm_appointments WHERE kine_id = ? AND status IN ({marks}) AND start_at < ? AND end_at > ?",
            (kine_id, *ACTIVE, day_end, day_start))]
        busy += [(ctx.parse_local(b["start_at"]), ctx.parse_local(b["end_at"])) for b in ctx.db.all(
            "SELECT start_at, end_at FROM crm_absences WHERE user_id = ? AND start_at < ? AND end_at > ?", (kine_id, day_end, day_start))]
        for sl in sched:
            h, m = map(int, sl["start_time"].split(":"))
            eh, em = map(int, sl["end_time"].split(":"))
            cur = datetime(d.year, d.month, d.day, h, m, tzinfo=ctx.tz)
            limit = datetime(d.year, d.month, d.day, eh, em, tzinfo=ctx.tz)
            while cur + timedelta(minutes=duration) <= limit:
                end = cur + timedelta(minutes=duration)
                if cur > now + timedelta(minutes=online_only_future_minutes) and not any(bs < end and be > cur for bs, be in busy):
                    out.append({"start_at": ctx.iso(cur), "end_at": ctx.iso(end), "kine_id": kine_id})
                cur += timedelta(minutes=step)
    return out


def set_status(ctx: CrmContext, appt: dict[str, Any], status: str, *, reason: str = "", actor: Principal | None = None,
               notify_patient: bool = True, by_patient: bool = False) -> dict[str, Any]:
    current = appt["status"]
    if status != current and status not in TRANSITIONS.get(current, set()):
        raise HTTPException(status_code=409, detail=f"Passage de « {current} » à « {status} » impossible.")
    now = ctx.now()
    data: dict[str, Any] = {"status": status, "updated_at": now_iso()}
    if status == "arrived" and not appt["arrived_at"]:
        data["arrived_at"] = ctx.iso(now)
    if status == "in_session":
        data["started_at"] = ctx.iso(now)
    if status == "done":
        data["finished_at"] = ctx.iso(now)
    if status == "cancelled":
        cab = cabinet_settings(ctx)
        late = ctx.parse_local(appt["start_at"]) - now < timedelta(hours=cab["late_cancel_hours"])
        data["cancelled_reason"] = reason or ("Annulé par le patient" if by_patient else "")
        data["cancelled_late"] = 1 if late and by_patient else 0
        data["cancelled_at"] = now_iso()
        data["cancelled_source"] = "patient" if by_patient else "cabinet"
    with ctx.db.tx() as c:
        update(c, "crm_appointments", appt["id"], data)
        if status in ("cancelled", "no_show"):
            c.execute("UPDATE crm_access_codes SET status = 'revoque' WHERE appointment_id = ? AND status = 'actif'", (appt["id"],))
    if status == "no_show" and appt.get("patient_id"):
        cab = cabinet_settings(ctx)
        n = ctx.db.scalar("SELECT COUNT(*) FROM crm_appointments WHERE patient_id = ? AND status = 'no_show'", (appt["patient_id"],))
        if cab["no_show_block_after"] and n >= cab["no_show_block_after"]:
            ctx.db.execute("UPDATE crm_patients SET booking_blocked = 1 WHERE id = ?", (appt["patient_id"],))
    if status == "cancelled":
        offer_waitlist(ctx, appt)
        # Règle du cabinet : la confirmation d'annulation n'est JAMAIS envoyée automatiquement.
        if by_patient or (actor and actor.id != appt["kine_id"]):
            who = "a annulé" if by_patient else f"annulé par {actor.name if actor else 'le cabinet'} :"
            notify_users(ctx, [appt["kine_id"]], "annulation",
                         f"{appt.get('patient_first_name') or ''} {appt.get('patient_last_name') or ''} {who} rendez-vous du "
                         f"{fr_datetime(ctx, appt['start_at'])}. Confirmation d'annulation non envoyée.", f"/agenda?rdv={appt['id']}")
    return ctx.db.one(APPT_SELECT + "WHERE a.id = ?", (appt["id"],))  # type: ignore[return-value]


def send_legacy_or_crm(ctx: CrmContext, appt: dict[str, Any], *, kind: str, user_id: str | None) -> dict[str, Any]:
    """Envoie la confirmation (rdv ou annulation) avec les mêmes modèles WhatsApp que le serveur existant
    (modèles Meta approuvés si configurés, sinon texte). Repli SMS si WhatsApp indisponible."""
    from .. import doctolib_service
    from .notify import record_message

    phone = appt["patient_phone"]
    start = ctx.parse_local(appt["start_at"])
    day, hm = start.date().isoformat(), start.strftime("%H:%M")
    legacy = ctx.legacy
    if legacy.d360_api_key:
        try:
            store = ctx.get_store()
            if kind == "annulation":
                doctolib_service.send_cancellation_whatsapp(legacy, patient_phone=phone, appointment_date=day, appointment_time=hm,
                                                           store=store, source="manuel_crm")
                tpl = doctolib_service._read_cancellation_detected_template(legacy.config_dir)
            else:
                doctolib_service.send_confirmation_whatsapp(legacy, patient_phone=phone, appointment_date=day, appointment_time=hm, store=store)
                tpl = doctolib_service._read_confirmation_template(legacy.config_dir)
            body = tpl.replace("[appointment_date]", start.strftime("%d/%m/%Y")).replace("[appointment_time]", hm)
            record_message(ctx, phone=phone, direction="out", body=body, author="cabinet", user_id=user_id, channel="whatsapp")
            if store is not None:
                event = "annulation_rdv_sent" if kind == "annulation" else "confirmation_sent_manual"
                store.add_log(phone, event, f"source=manuel_crm date={day} time={hm}", "whatsapp")
                if kind == "annulation":
                    for key in store.list_seen_keys_for_slot(patient_phone=phone, appointment_date=day, appointment_time=hm):
                        store.mark_appointment_cancelled(key, cancel_whatsapp_sent=True)
            return {"sent": True, "channel": "whatsapp"}
        except Exception:  # noqa: BLE001
            pass
    name = cabinet_settings(ctx)["name"]
    if kind == "annulation":
        body = (f"Bonjour {appt.get('patient_first_name') or ''}, nous avons bien pris en compte l'annulation de votre rendez-vous du "
                f"{fr_datetime(ctx, appt['start_at'])}. Pour reprendre un créneau : {ctx.cfg.portal_base_url} — {name}")
    else:
        body = (f"Bonjour {appt.get('patient_first_name') or ''}, votre rendez-vous du {fr_datetime(ctx, appt['start_at'])} est bien confirmé. — {name}")
    return send_patient_message(ctx, phone=phone, body=body, author="cabinet", user_id=user_id, channels=("whatsapp", "sms"))


def offer_waitlist(ctx: CrmContext, appt: dict[str, Any]) -> None:
    """Un créneau se libère : on le propose au premier patient en attente qui correspond."""
    if ctx.parse_local(appt["start_at"]) < ctx.now() + timedelta(hours=2):
        return
    w = ctx.db.one("SELECT w.*, p.phone, p.first_name FROM crm_waitlist w JOIN crm_patients p ON p.id = w.patient_id "
                   "WHERE w.status = 'attente' AND (w.kine_id IS NULL OR w.kine_id = ?) ORDER BY w.created_at LIMIT 1",
                   (appt["kine_id"],))
    if not w:
        return
    ctx.db.execute("UPDATE crm_waitlist SET status = 'propose', offered_slot = ? WHERE id = ?",
                   (f"{appt['start_at']}|{appt['kine_id']}", w["id"]))
    send_patient_message(ctx, phone=w["phone"], author="cabinet",
                         body=f"Bonjour {w['first_name']}, un créneau vient de se libérer le {fr_datetime(ctx, appt['start_at'])}. "
                              f"Vous le voulez ? Réservez-le ici : {ctx.cfg.portal_base_url} (premier arrivé, premier servi).")


def build_router(ctx: CrmContext) -> APIRouter:
    r = APIRouter()
    db = ctx.db

    def load(aid: str) -> dict[str, Any]:
        row = db.one(APPT_SELECT + "WHERE a.id = ?", (aid,))
        if not row:
            raise HTTPException(status_code=404, detail="Rendez-vous introuvable.")
        return row

    def strip_clinical(p: Principal, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if p.is_clinical():
            return rows
        return [{**x, "notes": ""} for x in rows]

    @r.get("/agenda")
    def agenda(start: str = Query(..., max_length=32), end: str = Query(..., max_length=32),
               kine_ids: str = Query(default="", max_length=2000), p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        s, e = ctx.parse_local(start), ctx.parse_local(end)
        if e - s > timedelta(days=62):
            raise HTTPException(status_code=422, detail="Période trop longue (2 mois maximum).")
        ids = [k for k in kine_ids.split(",") if k][:20]
        sql = APPT_SELECT + "WHERE a.start_at < ? AND a.end_at > ?"
        params: list[Any] = [ctx.iso(e), ctx.iso(s)]
        if ids:
            sql += f" AND a.kine_id IN ({','.join('?' for _ in ids)})"
            params += ids
        rows = db.all(sql + " ORDER BY a.start_at", params)
        abs_sql = "SELECT * FROM crm_absences WHERE start_at < ? AND end_at > ?"
        return {
            "appointments": strip_clinical(p, rows),
            "absences": db.all(abs_sql, (ctx.iso(e), ctx.iso(s))),
            "schedules": db.all("SELECT user_id, weekday, start_time, end_time FROM crm_schedules"),
        }

    @r.get("/agenda/free-slots")
    def get_free_slots(kine_id: str = Query(default=""), motif_id: str = Query(default=""),
                       day: str = Query(default="", max_length=10), days: int = Query(default=7, ge=1, le=31),
                       p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        duration = 30
        if motif_id:
            m = db.one("SELECT duration_min FROM crm_motifs WHERE id = ?", (motif_id,))
            duration = m["duration_min"] if m else 30
        d0 = date.fromisoformat(day) if day else ctx.today()
        kines = [kine_id] if kine_id else [u["id"] for u in db.all("SELECT id FROM crm_users WHERE active = 1 AND role != 'secretariat'")]
        slots: list[dict[str, str]] = []
        for k in kines:
            slots += free_slots(ctx, k, duration, d0, days, online_only_future_minutes=0)
        slots.sort(key=lambda x: x["start_at"])
        return {"items": slots[:300]}

    @r.post("/appointments")
    def create_appt(body: AppointmentCreate, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        if body.patient_id:
            patient = assert_patient_access(db, p, body.patient_id)
            if patient["archived"]:
                raise HTTPException(status_code=409, detail="Patient archivé.")
        if not db.scalar("SELECT 1 FROM crm_users WHERE id = ? AND active = 1", (body.kine_id,)):
            raise HTTPException(status_code=404, detail="Kiné introuvable.")
        motif = db.one("SELECT * FROM crm_motifs WHERE id = ?", (body.motif_id,)) if body.motif_id else None
        duration = body.duration_min or (motif["duration_min"] if motif else 30)
        start = ctx.parse_local(body.start_at)
        starts = [start]
        if body.repeat:
            starts = []
            cur = start
            while len(starts) < body.repeat.count and cur < start + timedelta(days=366):
                if cur.weekday() in body.repeat.weekdays:
                    starts.append(cur)
                cur += timedelta(days=1)
        all_issues = []
        for st in starts:
            issues = conflicts_for(ctx, body.kine_id, body.room_id, st, st + timedelta(minutes=duration))
            if issues:
                all_issues.append({"start_at": ctx.iso(st), "issues": issues})
        if all_issues and not body.force:
            raise HTTPException(status_code=409, detail={"message": "Conflit d'agenda.", "conflicts": all_issues})
        series = new_id() if len(starts) > 1 else ""
        ids = []
        with db.tx() as c:
            for st in starts:
                aid = new_id()
                ids.append(aid)
                insert(c, "crm_appointments", {
                    "id": aid, "patient_id": body.patient_id, "kine_id": body.kine_id, "room_id": body.room_id,
                    "motif_id": body.motif_id, "episode_id": body.episode_id, "start_at": ctx.iso(st),
                    "end_at": ctx.iso(st + timedelta(minutes=duration)), "status": "booked", "source": "crm",
                    "series_id": series, "title": body.title, "notes": body.notes, "home_address": body.home_address,
                    "created_by": p.id, "created_at": now_iso(), "updated_at": now_iso(),
                })
        ctx.audit(request, p, "rdv_cree", "appointment", ids[0], f"n={len(ids)}")
        first = load(ids[0])
        if body.notify_patient and first.get("patient_phone"):
            when = fr_datetime(ctx, first["start_at"]) + (f" (et {len(ids) - 1} autres séances)" if len(ids) > 1 else "")
            res = send_patient_message(ctx, phone=first["patient_phone"], author="cabinet", user_id=p.id,
                                 body=f"Bonjour {first['patient_first_name']}, votre rendez-vous est confirmé le {when} "
                                      f"avec {first['kine_first_name']} {first['kine_last_name']}. "
                                      f"Votre code d'entrée vous sera envoyé {cabinet_settings(ctx)['code_lead_minutes']} minutes avant. — {cabinet_settings(ctx)['name']}")
            if res.get("sent"):
                marks = ",".join("?" for _ in ids)
                db.execute(f"UPDATE crm_appointments SET confirmation_sent_at = ?, confirmation_channel = ? WHERE id IN ({marks})",
                           (now_iso(), res["channel"], *ids))
        return {"ids": ids, "series_id": series, "warnings": all_issues}

    @r.get("/appointments/{aid}")
    def get_appt(aid: str, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        a = load(aid)
        if a["patient_id"]:
            assert_patient_access(db, p, a["patient_id"])
        a["group"] = db.all("SELECT g.status, p.id, p.first_name, p.last_name FROM crm_group_participants g "
                            "JOIN crm_patients p ON p.id = g.patient_id WHERE g.appointment_id = ?", (aid,))
        return strip_clinical(p, [a])[0]

    @r.patch("/appointments/{aid}")
    def patch_appt(aid: str, body: AppointmentPatch, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        a = load(aid)
        if a["patient_id"]:
            assert_patient_access(db, p, a["patient_id"])
        data = body.model_dump(exclude_unset=True, exclude={"force", "notify_patient", "duration_min", "start_at"})
        start = ctx.parse_local(body.start_at) if body.start_at else ctx.parse_local(a["start_at"])
        old_duration = int((ctx.parse_local(a["end_at"]) - ctx.parse_local(a["start_at"])).total_seconds() // 60)
        duration = body.duration_min or old_duration
        moved = body.start_at is not None or body.duration_min is not None or body.kine_id is not None
        if moved:
            issues = conflicts_for(ctx, body.kine_id or a["kine_id"], body.room_id if body.room_id is not None else a["room_id"],
                                   start, start + timedelta(minutes=duration), exclude_id=aid)
            if issues and not body.force:
                raise HTTPException(status_code=409, detail={"message": "Conflit d'agenda.", "conflicts": [{"start_at": ctx.iso(start), "issues": issues}]})
            data["start_at"] = ctx.iso(start)
            data["end_at"] = ctx.iso(start + timedelta(minutes=duration))
            data["reminder_sent"] = 0
        data["updated_at"] = now_iso()
        with db.tx() as c:
            update(c, "crm_appointments", aid, data)
            if moved:
                c.execute("UPDATE crm_access_codes SET status = 'revoque' WHERE appointment_id = ? AND status = 'actif'", (aid,))
        ctx.audit(request, p, "rdv_modifie", "appointment", aid)
        b = load(aid)
        if moved and body.notify_patient and b.get("patient_phone") and b["start_at"] != a["start_at"]:
            send_patient_message(ctx, phone=b["patient_phone"], author="cabinet", user_id=p.id,
                                 body=f"Bonjour {b['patient_first_name']}, votre rendez-vous est déplacé au {fr_datetime(ctx, b['start_at'])}. "
                                      f"Répondez si l'horaire ne vous convient pas. — {cabinet_settings(ctx)['name']}")
        return b

    @r.post("/appointments/{aid}/status")
    def change_status(aid: str, body: StatusBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        a = load(aid)
        if a["patient_id"]:
            assert_patient_access(db, p, a["patient_id"])
        if body.status in ("in_session", "done") and not p.is_clinical():
            raise HTTPException(status_code=403, detail="Réservé aux kinés.")
        out = set_status(ctx, a, body.status, reason=body.reason, actor=p, notify_patient=body.notify_patient)
        ctx.audit(request, p, f"rdv_{body.status}", "appointment", aid, body.reason)
        return out

    @r.post("/appointments/{aid}/cancel-series")
    def cancel_series(aid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, int]:
        a = load(aid)
        if not a["series_id"]:
            raise HTTPException(status_code=400, detail="Ce rendez-vous ne fait pas partie d'une série.")
        if a["patient_id"]:
            assert_patient_access(db, p, a["patient_id"])
        rows = db.all(APPT_SELECT + "WHERE a.series_id = ? AND a.start_at >= ? AND a.status IN ('booked','confirmed')",
                      (a["series_id"], a["start_at"]))
        for row in rows:
            set_status(ctx, row, "cancelled", reason="Série annulée", actor=p, notify_patient=False)
        ctx.audit(request, p, "serie_annulee", "appointment", aid, f"n={len(rows)}")
        return {"cancelled": len(rows)}

    @r.post("/appointments/{aid}/send-confirmation")
    def send_confirmation(aid: str, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        """Envoi (ou renvoi) manuel de la confirmation de rendez-vous."""
        a = load(aid)
        if a["patient_id"]:
            assert_patient_access(db, p, a["patient_id"])
        if a["status"] not in ("booked", "confirmed") or not a.get("patient_phone"):
            raise HTTPException(status_code=409, detail="Rendez-vous non confirmable.")
        res = send_legacy_or_crm(ctx, a, kind="confirmation", user_id=p.id)
        if res.get("sent"):
            db.execute("UPDATE crm_appointments SET confirmation_sent_at = ?, confirmation_channel = ? WHERE id = ?", (now_iso(), res["channel"], aid))
        ctx.audit(request, p, "confirmation_envoyee", "appointment", aid, res.get("channel", ""))
        return {**res, "appointment": load(aid)}

    @r.post("/appointments/{aid}/send-cancel-confirmation")
    def send_cancel_confirmation(aid: str, request: Request, cancel_too: bool = Query(default=False),
                                 p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        """Seul moyen d'envoyer un message de confirmation d'annulation : un clic d'un membre de l'équipe."""
        a = load(aid)
        if a["patient_id"]:
            assert_patient_access(db, p, a["patient_id"])
        if not a.get("patient_phone"):
            raise HTTPException(status_code=409, detail="Pas de téléphone pour ce patient.")
        if a["status"] != "cancelled":
            if not cancel_too:
                raise HTTPException(status_code=409, detail="Annulez d'abord le rendez-vous (ou cochez « annuler et confirmer »).")
            a = set_status(ctx, a, "cancelled", reason="Demande du patient" if a["cancel_requested_at"] else "", actor=p)
        if a["cancel_confirmation_sent_at"]:
            raise HTTPException(status_code=409, detail=f"Confirmation d'annulation déjà envoyée le {a['cancel_confirmation_sent_at'][:16].replace('T', ' à ')}.")
        res = send_legacy_or_crm(ctx, a, kind="annulation", user_id=p.id)
        if res.get("sent"):
            db.execute("UPDATE crm_appointments SET cancel_confirmation_sent_at = ?, cancel_confirmation_by = ? WHERE id = ?", (now_iso(), p.name, aid))
            db.execute("UPDATE crm_notifications SET read = 1 WHERE link = ? AND kind IN ('annulation','annulation_demande')", (f"/agenda?rdv={aid}",))
        ctx.audit(request, p, "confirmation_annulation_envoyee", "appointment", aid, res.get("channel", ""))
        return {**res, "appointment": load(aid)}

    @r.post("/appointments/{aid}/participants")
    def add_participant(aid: str, body: ParticipantBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        a = load(aid)
        assert_patient_access(db, p, body.patient_id)
        n = db.scalar("SELECT COUNT(*) FROM crm_group_participants WHERE appointment_id = ?", (aid,))
        if n >= (a["motif_capacity"] or 1):
            raise HTTPException(status_code=409, detail="Atelier complet.")
        with db.tx() as c:
            c.execute("INSERT OR IGNORE INTO crm_group_participants(appointment_id, patient_id) VALUES (?, ?)", (aid, body.patient_id))
        ctx.audit(request, p, "atelier_inscription", "appointment", aid, body.patient_id)
        return {"participants": n + 1}

    @r.delete("/appointments/{aid}/participants/{pid}")
    def remove_participant(aid: str, pid: str, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        assert_patient_access(db, p, pid)
        db.execute("DELETE FROM crm_group_participants WHERE appointment_id = ? AND patient_id = ?", (aid, pid))
        return {"ok": True}

    # ------------------------------------------------------------------ liste d'attente
    @r.get("/waitlist")
    def list_waitlist(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return {"items": db.all("SELECT w.*, p.first_name, p.last_name, p.phone, m.name AS motif_name, u.first_name AS kine_first_name "
                                "FROM crm_waitlist w JOIN crm_patients p ON p.id = w.patient_id LEFT JOIN crm_motifs m ON m.id = w.motif_id "
                                "LEFT JOIN crm_users u ON u.id = w.kine_id WHERE w.status IN ('attente','propose') ORDER BY w.created_at")}

    @r.post("/waitlist")
    def add_waitlist(body: WaitlistBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        assert_patient_access(db, p, body.patient_id)
        wid = new_id()
        with db.tx() as c:
            insert(c, "crm_waitlist", {"id": wid, **body.model_dump(), "status": "attente", "created_at": now_iso()})
        ctx.audit(request, p, "attente_ajout", "patient", body.patient_id)
        return {"id": wid}

    @r.post("/waitlist/{wid}/offer")
    def offer(wid: str, body: OfferBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        w = db.one("SELECT w.*, p.phone, p.first_name FROM crm_waitlist w JOIN crm_patients p ON p.id = w.patient_id WHERE w.id = ?", (wid,))
        if not w:
            raise HTTPException(status_code=404, detail="Introuvable.")
        start = ctx.parse_local(body.start_at)
        db.execute("UPDATE crm_waitlist SET status = 'propose', offered_slot = ? WHERE id = ?", (f"{ctx.iso(start)}|{body.kine_id}", wid))
        res = send_patient_message(ctx, phone=w["phone"], author="cabinet", user_id=p.id,
                                   body=f"Bonjour {w['first_name']}, un créneau est disponible le {fr_datetime(ctx, ctx.iso(start))}. "
                                        "Répondez OUI pour le réserver.")
        ctx.audit(request, p, "attente_proposition", "waitlist", wid)
        return res

    @r.patch("/waitlist/{wid}")
    def close_waitlist(wid: str, status: Literal["place", "annule", "attente"] = Query(...), p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        db.execute("UPDATE crm_waitlist SET status = ? WHERE id = ?", (status, wid))
        return {"ok": True}

    # ------------------------------------------------------------------ ma journée
    @r.get("/today")
    def today(day: str = Query(default="", max_length=10), kine_id: str = Query(default=""), all: bool = False,
              p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        d = date.fromisoformat(day) if day else ctx.today()
        s, e = ctx.day_bounds(d)
        who = "" if all and p.role in ("titulaire", "secretariat") else (kine_id or (p.id if p.role != "secretariat" else ""))
        sql = APPT_SELECT + "WHERE a.start_at >= ? AND a.start_at < ? AND a.status != 'cancelled'"
        params: list[Any] = [s, e]
        if who:
            sql += " AND a.kine_id = ?"
            params.append(who)
        appts = strip_clinical(p, db.all(sql + " ORDER BY a.start_at", params))
        for a in appts:
            if a["patient_id"]:
                a["flags"] = patient_flags(a["patient_id"], a.get("episode_id"))
        tasks = db.all("SELECT * FROM crm_tasks WHERE done = 0 AND (assignee_id = ? OR assignee_id IS NULL) "
                       "AND (due_on = '' OR due_on <= ?) ORDER BY due_on", (p.id, d.isoformat()))
        esc = db.scalar("SELECT COUNT(*) FROM crm_escalations WHERE status != 'resolue' AND (assigned_to = ? OR assigned_to IS NULL)", (p.id,))
        drafts = db.scalar("SELECT COUNT(*) FROM crm_treatments WHERE kine_id = ? AND note_status = 'brouillon'", (p.id,))
        unread = db.scalar("SELECT COUNT(*) FROM crm_notifications WHERE user_id = ? AND read = 0", (p.id,))
        done = [a for a in appts if a["status"] == "done"]
        return {"day": d.isoformat(), "appointments": appts, "tasks": tasks, "open_escalations": esc,
                "draft_notes": drafts, "unread_notifications": unread,
                "counts": {"total": len(appts), "done": len(done), "arrived": sum(1 for a in appts if a["status"] == "arrived")}}

    def patient_flags(pid: str, episode_id: str | None) -> list[str]:
        flags = []
        pt = db.one("SELECT contraindications, birth_date, created_at FROM crm_patients WHERE id = ?", (pid,))
        if pt and pt["contraindications"]:
            flags.append("vigilance")
        if db.scalar("SELECT COUNT(*) FROM crm_appointments WHERE patient_id = ? AND status = 'done'", (pid,)) == 0:
            flags.append("nouveau")
        if episode_id:
            ep = db.one("SELECT sessions_prescribed, kind FROM crm_episodes WHERE id = ?", (episode_id,))
            done_n = db.scalar("SELECT COUNT(*) FROM crm_appointments WHERE episode_id = ? AND status = 'done'", (episode_id,))
            if ep and ep["sessions_prescribed"] and done_n >= ep["sessions_prescribed"] - 2:
                flags.append("fin_ordonnance")
            if ep and ep["kind"] == "acces_direct" and done_n >= 6:
                flags.append("acces_direct_limite")
        if db.scalar("SELECT COUNT(*) FROM crm_invoices WHERE patient_id = ? AND status IN ('emise','partielle') AND kind != 'avoir'", (pid,)):
            flags.append("impaye")
        if not db.scalar("SELECT COUNT(*) FROM crm_documents WHERE patient_id = ? AND kind = 'ordonnance'", (pid,)):
            flags.append("ordonnance_manquante")
        return flags

    return r

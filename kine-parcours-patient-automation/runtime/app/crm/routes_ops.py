"""Pilotage (statistiques), tâches, stock, matériel, notifications, journal d'audit, recherche universelle."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field

from . import ai
from .context import CrmContext
from .db import insert, new_id, now_iso, update
from .routes_auth import Strict
from .security import Principal, accessible_patient_filter, require_roles


class TaskBody(Strict):
    title: str = Field(min_length=1, max_length=160)
    detail: str = Field(default="", max_length=2000)
    assignee_id: str | None = None
    patient_id: str | None = None
    due_on: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")


class TaskPatch(Strict):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    detail: str | None = Field(default=None, max_length=2000)
    assignee_id: str | None = None
    due_on: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    done: bool | None = None


class StockBody(Strict):
    name: str = Field(min_length=1, max_length=120)
    quantity: int = Field(ge=0, le=100000)
    threshold: int = Field(default=0, ge=0, le=100000)
    unit: str = Field(default="", max_length=20)


class EquipmentBody(Strict):
    name: str = Field(min_length=1, max_length=120)
    room_id: str | None = None
    bookable: bool = False
    next_check_on: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    notes: str = Field(default="", max_length=1000)


class AskBody(Strict):
    question: str = Field(min_length=3, max_length=500)


def month_range(month: str) -> tuple[str, str]:
    y, m = map(int, month.split("-"))
    start = date(y, m, 1)
    end = date(y + (m == 12), m % 12 + 1, 1)
    return start.isoformat(), end.isoformat()


def build_router(ctx: CrmContext) -> APIRouter:
    r = APIRouter()
    db = ctx.db

    # ------------------------------------------------------------------ pilotage
    def compute_stats(start: str, end: str, kine_id: str = "") -> dict[str, Any]:
        k_sql, k_p = (" AND a.kine_id = ?", [kine_id]) if kine_id else ("", [])
        appts = db.all(f"SELECT a.status, a.kine_id, a.start_at, a.end_at, a.cancelled_late, a.source FROM crm_appointments a "
                       f"WHERE a.start_at >= ? AND a.start_at < ?{k_sql}", (start, end, *k_p))
        done = [a for a in appts if a["status"] == "done"]
        no_show = sum(1 for a in appts if a["status"] == "no_show")
        cancelled = sum(1 for a in appts if a["status"] == "cancelled")
        late = sum(1 for a in appts if a["cancelled_late"])
        i_sql, i_p = (" AND i.kine_id = ?", [kine_id]) if kine_id else ("", [])
        ca = db.scalar(f"SELECT COALESCE(SUM(CASE WHEN kind = 'avoir' THEN -total_cents ELSE total_cents END),0) FROM crm_invoices i "
                       f"WHERE i.issued_on >= ? AND i.issued_on < ? AND i.status != 'annulee'{i_sql}", (start[:10], end[:10], *i_p))
        cash = db.scalar(f"SELECT COALESCE(SUM(y.amount_cents),0) FROM crm_payments y JOIN crm_invoices i ON i.id = y.invoice_id "
                         f"WHERE y.paid_on >= ? AND y.paid_on < ?{i_sql}", (start[:10], end[:10], *i_p))
        # Occupation : minutes réservées / minutes ouvertes selon les horaires
        users = [kine_id] if kine_id else [u["id"] for u in db.all("SELECT id FROM crm_users WHERE active = 1 AND role != 'secretariat'")]
        open_min = 0
        d0, d1 = date.fromisoformat(start[:10]), date.fromisoformat(end[:10])
        sched = db.all("SELECT user_id, weekday, start_time, end_time FROM crm_schedules")
        d = d0
        while d < d1:
            for s in sched:
                if s["user_id"] in users and s["weekday"] == d.weekday():
                    h1, m1 = map(int, s["start_time"].split(":"))
                    h2, m2 = map(int, s["end_time"].split(":"))
                    open_min += (h2 * 60 + m2) - (h1 * 60 + m1)
            d += timedelta(days=1)
        booked_min = sum((ctx.parse_local(a["end_at"]) - ctx.parse_local(a["start_at"])).total_seconds() / 60
                         for a in appts if a["status"] in ("booked", "confirmed", "arrived", "in_session", "done"))
        new_patients = db.scalar("SELECT COUNT(*) FROM crm_patients WHERE created_at >= ? AND created_at < ?", (start, end))
        origins = db.all("SELECT origin, COUNT(*) AS n FROM crm_patients WHERE created_at >= ? AND created_at < ? GROUP BY origin", (start, end))
        prescribers = db.all("SELECT pr.name, COUNT(*) AS n FROM crm_episodes e JOIN crm_prescribers pr ON pr.id = e.prescriber_id "
                             "WHERE e.opened_at >= ? AND e.opened_at < ? GROUP BY pr.id ORDER BY n DESC LIMIT 10", (start, end))
        avg_sessions = db.scalar("SELECT AVG(n) FROM (SELECT COUNT(*) AS n FROM crm_appointments a JOIN crm_episodes e ON e.id = a.episode_id "
                                 "WHERE e.status = 'clos' AND e.closed_at >= ? AND e.closed_at < ? AND a.status = 'done' GROUP BY e.id)", (start, end))
        by_kine = db.all("SELECT u.id, u.first_name, u.last_name, u.color, "
                         "(SELECT COUNT(*) FROM crm_appointments a WHERE a.kine_id = u.id AND a.status = 'done' AND a.start_at >= ? AND a.start_at < ?) AS sessions, "
                         "(SELECT COALESCE(SUM(CASE WHEN kind = 'avoir' THEN -total_cents ELSE total_cents END),0) FROM crm_invoices i WHERE i.kine_id = u.id "
                         "AND i.issued_on >= ? AND i.issued_on < ? AND i.status != 'annulee') AS ca_cents "
                         "FROM crm_users u WHERE u.active = 1 AND u.role != 'secretariat'", (start, end, start[:10], end[:10]))
        reviews = db.one("SELECT AVG(score) AS avg, COUNT(*) AS n FROM crm_reviews WHERE created_at >= ? AND created_at < ?", (start, end))
        door = db.scalar("SELECT COUNT(*) FROM crm_door_events WHERE result = 'ouvert' AND at >= ? AND at < ?", (start, end))
        msgs = db.one("SELECT SUM(direction = 'in') AS inbound, SUM(direction = 'out' AND author = 'bot') AS bot, "
                      "SUM(direction = 'out' AND author = 'cabinet') AS human FROM crm_messages WHERE created_at >= ? AND created_at < ?", (start, end))
        esc = db.one("SELECT COUNT(*) AS n, AVG((julianday(resolved_at) - julianday(opened_at)) * 24) AS hours FROM crm_escalations "
                     "WHERE opened_at >= ? AND opened_at < ?", (start, end))
        total_planned = len([a for a in appts if a["status"] != "cancelled"])
        return {
            "period": {"start": start, "end": end}, "sessions_done": len(done), "appointments": len(appts),
            "no_show_rate": round(100 * no_show / total_planned, 1) if total_planned else 0, "no_shows": no_show,
            "cancellations": cancelled, "late_cancellations": late,
            "ca_cents": ca, "cash_cents": cash, "avg_basket_cents": round(ca / len(done)) if done else 0,
            "occupancy": round(100 * booked_min / open_min, 1) if open_min else None,
            "new_patients": new_patients, "origins": origins, "top_prescribers": prescribers,
            "avg_sessions_per_episode": round(avg_sessions, 1) if avg_sessions else None, "by_kine": by_kine,
            "satisfaction": {"avg": round(reviews["avg"], 2) if reviews and reviews["avg"] else None, "count": reviews["n"] if reviews else 0},
            "door_entries": door, "messages": msgs, "escalations": {"count": esc["n"] if esc else 0,
                                                                   "avg_hours": round(esc["hours"], 1) if esc and esc["hours"] else None},
            "online_share": round(100 * sum(1 for a in appts if a["source"] in ("portail", "doctolib")) / len(appts), 1) if appts else 0,
        }

    @r.get("/stats")
    def stats(month: str = Query(default="", pattern=r"^(\d{4}-\d{2})?$"), kine_id: str = Query(default=""),
              p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        if p.role != "titulaire":
            kine_id = p.id if p.is_clinical() else kine_id
            if p.role == "secretariat":
                raise HTTPException(status_code=403, detail="Réservé aux kinés.")
        m = month or ctx.today().strftime("%Y-%m")
        s, e = month_range(m)
        cur = compute_stats(ctx.iso(ctx.parse_local(s + "T00:00")), ctx.iso(ctx.parse_local(e + "T00:00")), kine_id)
        y, mo = map(int, m.split("-"))
        prev = f"{y - (mo == 1)}-{(mo - 2) % 12 + 1:02d}"
        ps, pe = month_range(prev)
        previous = compute_stats(ctx.iso(ctx.parse_local(ps + "T00:00")), ctx.iso(ctx.parse_local(pe + "T00:00")), kine_id)
        trend = []
        for i in range(11, -1, -1):
            yy, mm = y, mo - i
            while mm <= 0:
                mm += 12
                yy -= 1
            ts, te = month_range(f"{yy}-{mm:02d}")
            k_sql, k_p = (" AND kine_id = ?", [kine_id]) if kine_id else ("", [])
            trend.append({"month": f"{yy}-{mm:02d}",
                          "ca_cents": db.scalar(f"SELECT COALESCE(SUM(CASE WHEN kind = 'avoir' THEN -total_cents ELSE total_cents END),0) FROM crm_invoices "
                                                f"WHERE issued_on >= ? AND issued_on < ? AND status != 'annulee'{k_sql}", (ts, te, *k_p)),
                          "sessions": db.scalar(f"SELECT COUNT(*) FROM crm_appointments WHERE status = 'done' AND start_at >= ? AND start_at < ?{k_sql}",
                                                (ts, te, *k_p))})
        return {"month": m, "current": cur, "previous": previous, "trend": trend, "at_risk": at_risk_patients(kine_id)}

    def at_risk_patients(kine_id: str = "") -> list[dict[str, Any]]:
        """Risque d'abandon : prise en charge ouverte, plus de rendez-vous prévu, dernière séance > 10 jours, ou exercices arrêtés."""
        k_sql, k_p = (" AND e.kine_id = ?", [kine_id]) if kine_id else ("", [])
        now = ctx.iso(ctx.now())
        rows = db.all(
            f"SELECT e.id AS episode_id, e.title, e.sessions_prescribed, p.id, p.first_name, p.last_name, p.phone, "
            f"(SELECT MAX(start_at) FROM crm_appointments a WHERE a.episode_id = e.id AND a.status = 'done') AS last_done, "
            f"(SELECT COUNT(*) FROM crm_appointments a WHERE a.episode_id = e.id AND a.status = 'done') AS done_n, "
            f"(SELECT COUNT(*) FROM crm_appointments a WHERE a.patient_id = p.id AND a.start_at > ? AND a.status IN ('booked','confirmed')) AS upcoming, "
            f"(SELECT COUNT(*) FROM crm_appointments a WHERE a.patient_id = p.id AND a.status = 'no_show') AS no_shows "
            f"FROM crm_episodes e JOIN crm_patients p ON p.id = e.patient_id WHERE e.status = 'ouvert' AND p.archived = 0{k_sql}", (now, *k_p))
        out = []
        cutoff = ctx.iso(ctx.now() - timedelta(days=10))
        for x in rows:
            score = 0
            reasons = []
            if not x["upcoming"]:
                score += 40
                reasons.append("aucun rendez-vous prévu")
            if x["last_done"] and x["last_done"] < cutoff:
                score += 30
                reasons.append("dernière séance il y a plus de 10 jours")
            if x["no_shows"]:
                score += 15 * min(2, x["no_shows"])
                reasons.append(f"{x['no_shows']} absence(s)")
            if x["sessions_prescribed"] and x["done_n"] >= x["sessions_prescribed"]:
                score -= 50  # ordonnance terminée : fin normale
            if score >= 40 and x["done_n"] > 0:
                out.append({**x, "score": min(100, score), "reasons": reasons})
        return sorted(out, key=lambda z: -z["score"])[:30]

    @r.post("/stats/ask")
    def ask(body: AskBody, month: str = Query(default="", pattern=r"^(\d{4}-\d{2})?$"), p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        require_roles(p, "titulaire")
        facts = stats(month, "", p)
        return {"answer": ai.stats_answer(ctx, body.question, facts)}

    # ------------------------------------------------------------------ tâches
    @r.get("/tasks")
    def tasks(scope: Literal["moi", "toutes", "faites"] = "moi", p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        sql = ("SELECT t.*, u.first_name AS assignee_first_name, pt.first_name AS patient_first_name, pt.last_name AS patient_last_name "
               "FROM crm_tasks t LEFT JOIN crm_users u ON u.id = t.assignee_id LEFT JOIN crm_patients pt ON pt.id = t.patient_id")
        if scope == "moi":
            rows = db.all(sql + " WHERE t.done = 0 AND (t.assignee_id = ? OR t.assignee_id IS NULL) ORDER BY t.due_on = '', t.due_on", (p.id,))
        elif scope == "faites":
            rows = db.all(sql + " WHERE t.done = 1 ORDER BY t.created_at DESC LIMIT 100")
        else:
            rows = db.all(sql + " WHERE t.done = 0 ORDER BY t.due_on = '', t.due_on")
        return {"items": rows}

    @r.post("/tasks")
    def add_task(body: TaskBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        tid = new_id()
        with db.tx() as c:
            insert(c, "crm_tasks", {"id": tid, **body.model_dump(), "done": 0, "created_by": p.id, "created_at": now_iso()})
        if body.assignee_id and body.assignee_id != p.id:
            from .notify import notify_users
            notify_users(ctx, [body.assignee_id], "tache", f"{p.name} vous a confié : {body.title}", "/journee")
        return {"id": tid}

    @r.patch("/tasks/{tid}")
    def patch_task(tid: str, body: TaskPatch, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        data = body.model_dump(exclude_unset=True)
        if "done" in data:
            data["done"] = 1 if data["done"] else 0
        with db.tx() as c:
            if not update(c, "crm_tasks", tid, data):
                raise HTTPException(status_code=404, detail="Introuvable.")
        return {"ok": True}

    # ------------------------------------------------------------------ stock et matériel
    @r.get("/stock")
    def stock(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return {"items": db.all("SELECT *, quantity <= threshold AS low FROM crm_stock ORDER BY low DESC, name")}

    @r.post("/stock")
    def add_stock(body: StockBody, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        sid = new_id()
        with db.tx() as c:
            insert(c, "crm_stock", {"id": sid, **body.model_dump()})
        return {"id": sid}

    @r.put("/stock/{sid}")
    def put_stock(sid: str, body: StockBody, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        with db.tx() as c:
            update(c, "crm_stock", sid, body.model_dump())
        return {"ok": True}

    @r.get("/equipment")
    def equipment(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return {"items": db.all("SELECT e.*, r.name AS room_name, (e.next_check_on != '' AND e.next_check_on <= ?) AS check_due "
                                "FROM crm_equipment e LEFT JOIN crm_rooms r ON r.id = e.room_id ORDER BY e.name",
                                ((ctx.today() + timedelta(days=30)).isoformat(),))}

    @r.post("/equipment")
    def add_equipment(body: EquipmentBody, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        require_roles(p, "titulaire", "secretariat")
        eid = new_id()
        with db.tx() as c:
            insert(c, "crm_equipment", {"id": eid, **body.model_dump(), "bookable": 1 if body.bookable else 0})
        return {"id": eid}

    @r.put("/equipment/{eid}")
    def put_equipment(eid: str, body: EquipmentBody, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        require_roles(p, "titulaire", "secretariat")
        with db.tx() as c:
            update(c, "crm_equipment", eid, {**body.model_dump(), "bookable": 1 if body.bookable else 0})
        return {"ok": True}

    # ------------------------------------------------------------------ notifications
    @r.get("/notifications")
    def notifications(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return {"items": db.all("SELECT * FROM crm_notifications WHERE user_id = ? ORDER BY created_at DESC LIMIT 60", (p.id,)),
                "unread": db.scalar("SELECT COUNT(*) FROM crm_notifications WHERE user_id = ? AND read = 0", (p.id,))}

    @r.post("/notifications/read")
    def read_all(p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        db.execute("UPDATE crm_notifications SET read = 1 WHERE user_id = ?", (p.id,))
        return {"ok": True}

    # ------------------------------------------------------------------ audit
    @r.get("/audit")
    def audit_log(entity: str = Query(default=""), entity_id: str = Query(default=""), user_id: str = Query(default=""),
                  limit: int = Query(default=200, ge=1, le=1000), p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        require_roles(p, "titulaire")
        sql = "SELECT * FROM crm_audit WHERE 1=1"
        params: list[Any] = []
        for col, val in (("entity", entity), ("entity_id", entity_id), ("user_id", user_id)):
            if val:
                sql += f" AND {col} = ?"
                params.append(val)
        return {"items": db.all(sql + " ORDER BY id DESC LIMIT ?", (*params, limit))}

    # ------------------------------------------------------------------ recherche universelle
    @r.get("/search")
    def search(q: str = Query(min_length=2, max_length=80), p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        like = f"%{q.lower()}%"
        clause, params = accessible_patient_filter(p)
        digits = "".join(ch for ch in q if ch.isdigit())
        patients = db.all(f"SELECT p.id, p.first_name, p.last_name, p.phone, p.birth_date FROM crm_patients p WHERE {clause} AND p.archived = 0 AND "
                          f"(lower(p.first_name || ' ' || p.last_name) LIKE ? OR lower(p.last_name || ' ' || p.first_name) LIKE ?"
                          + (" OR replace(p.phone,'+33','0') LIKE ?" if len(digits) >= 4 else "") + ") LIMIT 8",
                          (*params, like, like, *([f"%{digits}%"] if len(digits) >= 4 else [])))
        if p.role in ("kine", "remplacant"):
            invoices = db.all("SELECT id, number, total_cents FROM crm_invoices WHERE lower(number) LIKE ? AND kine_id = ? LIMIT 5", (like, p.id))
        else:
            invoices = db.all("SELECT id, number, total_cents FROM crm_invoices WHERE lower(number) LIKE ? LIMIT 5", (like,))
        prescribers = db.all("SELECT id, name, specialty FROM crm_prescribers WHERE lower(name) LIKE ? LIMIT 5", (like,))
        exercises = db.all("SELECT id, title, region FROM crm_exercises WHERE lower(title) LIKE ? LIMIT 5", (like,))
        pages = [x for x in PAGES if q.lower() in x["label"].lower()]
        return {"patients": patients, "invoices": invoices, "prescribers": prescribers, "exercises": exercises, "pages": pages[:5]}

    return r


PAGES = [
    {"label": "Ma journée", "path": "/journee"}, {"label": "Agenda", "path": "/agenda"}, {"label": "Patients", "path": "/patients"},
    {"label": "Messagerie", "path": "/messagerie"}, {"label": "Porte", "path": "/porte"}, {"label": "Exercices", "path": "/exercices"},
    {"label": "Facturation", "path": "/facturation"}, {"label": "Comptabilité", "path": "/compta"}, {"label": "Pilotage", "path": "/pilotage"},
    {"label": "Équipe", "path": "/equipe"}, {"label": "Réglages", "path": "/reglages"}, {"label": "Journal d'audit", "path": "/audit"},
    {"label": "Documents à vérifier", "path": "/documents"}, {"label": "Accueil (secrétariat)", "path": "/accueil"},
]

"""Démarre le vrai serveur du CRM dans le navigateur (Pyodide) pour la démo autonome."""
import asyncio, json, os, re, sqlite3, sys
from datetime import date, datetime, timedelta

os.environ.update({
    "CRM_ENV": "development", "CRM_DEMO": "1", "CRM_DEMO_OTP": "424242", "CRM_COOKIE_SECURE": "false", "CRM_JOBS": "off",
    "CRM_DATA_DIR": "/data", "SQLITE_PATH": "/data/cabinet-demo.db", "CRM_GATE_DEVICE_KEY": "demo-gate-key-local-only",
    "CRM_PORTAL_URL": "(lien de l'espace patient)", "D360_API_KEY": "demo", "D360_MESSAGES_URL": "http://demo.invalid/d360",
    "BREVO_API_KEY": "", "ANTHROPIC_API_KEY": "", "CONFIG_DIR": "/config", "ADMIN_PASSWORD": "demo-admin",
})
sys.path.insert(0, "/srv")

import hashlib  # noqa: E402
if not hasattr(hashlib, "scrypt"):  # Python du navigateur compilé sans scrypt : même algorithme via cryptography
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    def _scrypt(password, *, salt, n, r, p, dklen=64, maxmem=0):
        return Scrypt(salt=salt, length=dklen, n=n, r=r, p=p).derive(password)

    hashlib.scrypt = _scrypt

# Pas de fils d'exécution dans le navigateur : les fonctions synchrones tournent directement.
import anyio.to_thread, starlette.concurrency  # noqa: E401

async def _direct(func, *args, **kwargs):
    kwargs.pop("abandon_on_cancel", None); kwargs.pop("cancellable", None); kwargs.pop("limiter", None)
    return func(*args, **kwargs)

anyio.to_thread.run_sync = _direct
starlette.concurrency.run_in_threadpool = _direct


def shift_dates(path: str, seed_day: str) -> int:
    """Décale toutes les dates de la base pour que « aujourd'hui » de la démo soit aujourd'hui."""
    delta = (date.today() - date.fromisoformat(seed_day)).days
    if delta == 0:
        return 0
    rx = re.compile(r"^(\d{4}-\d{2}-\d{2})(.*)$", re.S)
    db = sqlite3.connect(path)
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    for t in tables:
        cols = [r[1] for r in db.execute(f"PRAGMA table_info({t})") if (r[2] or "").upper() in ("TEXT", "")]
        pk = "rowid"
        for row in db.execute(f"SELECT rowid, {', '.join(cols)} FROM {t}").fetchall() if cols else []:
            upd = {}
            for c, v in zip(cols, row[1:]):
                if isinstance(v, str):
                    m = rx.match(v)
                    if m:
                        try:
                            upd[c] = (date.fromisoformat(m.group(1)) + timedelta(days=delta)).isoformat() + m.group(2)
                        except ValueError:
                            pass
            if upd:
                db.execute(f"UPDATE {t} SET {', '.join(c + ' = ?' for c in upd)} WHERE {pk} = ?", (*upd.values(), row[0]))
    db.commit()
    db.close()
    return delta


DEMO = json.load(open("/srv/demo.json"))
shift_dates("/data/cabinet-demo.db", DEMO["seed_day"])

from app import d360  # noqa: E402

def _fake_send(**kw):
    return {"messaging_product": "whatsapp", "messages": [{"id": "wamid.demo-" + os.urandom(4).hex()}]}

d360.send_text_message = _fake_send
d360.send_template_message = _fake_send

from app.main import app, _startup  # noqa: E402
from app import main as _main  # noqa: E402
_startup()
from app.crm import jobs  # noqa: E402


async def handle(method: str, path: str, query: str, headers: list, body: bytes):
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "https",
             "path": path, "raw_path": path.encode(), "query_string": query.encode(), "root_path": "",
             "headers": [(k.lower().encode(), v.encode()) for k, v in headers] + [(b"host", b"demo.local"), (b"x-real-ip", b"127.0.0.1")],
             "client": ("127.0.0.1", 1), "server": ("demo.local", 443)}
    chunks = [bytes(body or b"")]
    out = {"status": 500, "headers": [], "body": b""}

    async def receive():
        if chunks:
            return {"type": "http.request", "body": chunks.pop(0), "more_body": False}
        return {"type": "http.disconnect"}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
            out["headers"] = [(k.decode("latin-1"), v.decode("latin-1")) for k, v in msg.get("headers", [])]
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    await app(scope, receive, send)
    return out["status"], json.dumps(out["headers"]), out["body"]


def tick():
    jobs.tick(_main.crm)


def demo_soon(minutes: int = 20) -> str:
    """Crée un rdv qui commence bientôt (pour tester le code de porte) et émet son code tout de suite."""
    from app.crm.door import issue_due_codes
    from app.crm.db import insert, new_id, now_iso
    ctx = _main.crm
    p = ctx.db.one("SELECT id, first_name, last_name, referent_id FROM crm_patients WHERE first_name = 'Yasmine' LIMIT 1")
    start = ctx.now() + timedelta(minutes=minutes)
    start = start.replace(second=0, microsecond=0)
    with ctx.db.tx() as c:
        insert(c, "crm_appointments", {"id": new_id(), "patient_id": p["id"], "kine_id": p["referent_id"], "start_at": ctx.iso(start),
                                       "end_at": ctx.iso(start + timedelta(minutes=30)), "status": "booked", "source": "crm",
                                       "created_at": now_iso(), "updated_at": now_iso()})
    issue_due_codes(ctx)
    row = ctx.db.one("SELECT code_enc FROM crm_access_codes WHERE patient_id = ? AND status = 'actif' ORDER BY created_at DESC LIMIT 1", (p["id"],))
    return json.dumps({"patient": f"{p['first_name']} {p['last_name']}", "time": start.strftime("%H:%M"),
                       "code": ctx.crypto.decrypt(row["code_enc"]) if row else ""})

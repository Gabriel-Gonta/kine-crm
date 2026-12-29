"""Sécurité du CRM : mots de passe, sessions, CSRF, 2FA, chiffrement, limitation, audit, droits."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import struct
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request, Response

from .config import CrmSettings
from .db import Database, insert, new_id, now_iso

log = logging.getLogger("crm.security")

SESSION_COOKIE = "bk_session"
CSRF_HEADER = "X-CSRF-Token"
ROLES = ("titulaire", "kine", "remplacant", "secretariat")
CLINICAL_ROLES = ("titulaire", "kine", "remplacant")
MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15

_COMMON_PASSWORDS = {
    "123456789012", "motdepasse123", "azertyuiop12", "password1234", "belkhaan2024", "belkhaan2025",
    "belkhaan2026", "kinesitherapie", "cabinetkine1", "qwertyuiop12", "000000000000", "111111111111",
}


# --------------------------------------------------------------------------- chiffrement
class Crypto:
    def __init__(self, cfg: CrmSettings) -> None:
        key = (cfg.encryption_key or "").strip()
        pepper = (cfg.hash_pepper or "").strip()
        if cfg.is_production and (not key or not pepper):
            raise RuntimeError("CRM_ENCRYPTION_KEY et CRM_HASH_PEPPER sont obligatoires en production.")
        if not key or not pepper:
            # Développement uniquement : clés générées et gardées hors du dépôt (data/ est ignoré par git).
            dev = Path(cfg.data_dir) / ".crm_dev_keys"
            dev.parent.mkdir(parents=True, exist_ok=True)
            if dev.exists():
                stored_key, stored_pepper = dev.read_text().strip().split("\n", 1)
            else:
                stored_key, stored_pepper = Fernet.generate_key().decode(), secrets.token_urlsafe(32)
                dev.write_text(f"{stored_key}\n{stored_pepper}")
                dev.chmod(0o600)
                log.warning("Clés de développement générées dans %s (ne pas utiliser en production).", dev)
            key = key or stored_key
            pepper = pepper or stored_pepper
        self._fernet = Fernet(key.encode())
        self._pepper = pepper.encode()

    def encrypt(self, value: str) -> str:
        if not value:
            return ""
        return self._fernet.encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        if not token:
            return ""
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken:
            log.error("déchiffrement impossible (clé changée ?)")
            return ""

    def fingerprint(self, value: str) -> str:
        """Empreinte à sens unique (HMAC poivré) pour comparer sans stocker la valeur."""
        return hmac.new(self._pepper, value.encode("utf-8"), hashlib.sha256).hexdigest()


# --------------------------------------------------------------------------- mots de passe
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def safe_equal(a: str | None, b: str | None) -> bool:
    """Comparaison à temps constant qui accepte n'importe quel texte (accents, emoji) sans planter."""
    return hmac.compare_digest((a or "").encode("utf-8"), (b or "").encode("utf-8"))


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt_hex, digest_hex = stored.split("$", 2)
    except ValueError:
        return False
    if algo != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(digest.hex(), digest_hex)


def password_problem(password: str, *, email: str = "") -> str | None:
    if len(password) < 12:
        return "Le mot de passe doit faire au moins 12 caractères."
    if len(password) > 200:
        return "Mot de passe trop long."
    low = password.lower()
    if low in _COMMON_PASSWORDS or len(set(password)) < 5:
        return "Ce mot de passe est trop courant."
    if email and email.split("@")[0].lower() in low:
        return "Le mot de passe ne doit pas contenir votre adresse e-mail."
    classes = sum(bool(any(f(c) for c in password)) for f in (str.islower, str.isupper, str.isdigit, lambda c: not c.isalnum()))
    if classes < 3:
        return "Mélangez au moins trois types : minuscules, majuscules, chiffres, symboles."
    return None


# --------------------------------------------------------------------------- TOTP (RFC 6238)
def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _totp_at(secret: str, counter: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def verify_totp(secret: str, code: str, *, window: int = 1, at: float | None = None) -> bool:
    code = (code or "").strip().replace(" ", "")
    if not (code.isascii() and code.isdigit() and len(code) == 6) or not secret:
        return False
    counter = int((at or time.time()) // 30)
    return any(safe_equal(_totp_at(secret, counter + d), code) for d in range(-window, window + 1))


def totp_uri(secret: str, email: str, issuer: str) -> str:
    return f"otpauth://totp/{quote(issuer)}:{quote(email)}?secret={secret}&issuer={quote(issuer)}&digits=6&period=30"


# --------------------------------------------------------------------------- limitation de débit
class RateLimiter:
    """Fenêtre glissante en mémoire (un seul processus uvicorn derrière nginx)."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, *, limit: int, per_seconds: int) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > per_seconds:
                q.popleft()
            if len(q) >= limit:
                raise HTTPException(status_code=429, detail="Trop de tentatives. Réessayez dans quelques minutes.")
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


rate_limiter = RateLimiter()


def client_ip(request: Request) -> str:
    # nginx place l'adresse réelle dans X-Real-IP ; on ne fait confiance qu'à cet en-tête.
    return (request.headers.get("X-Real-IP") or (request.client.host if request.client else "") or "")[:64]


# --------------------------------------------------------------------------- sessions
@dataclass
class Principal:
    user: dict[str, Any]
    session_id: str
    csrf: str
    mfa_pending: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return self.user["id"]

    @property
    def role(self) -> str:
        return self.user["role"]

    @property
    def name(self) -> str:
        return f"{self.user['first_name']} {self.user['last_name']}".strip()

    def is_clinical(self) -> bool:
        return self.role in CLINICAL_ROLES

    def is_owner(self) -> bool:
        return self.role == "titulaire"


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _utc(ts: str) -> datetime:
    return datetime.fromisoformat(ts) if ts else datetime.min.replace(tzinfo=timezone.utc)


class SessionManager:
    def __init__(self, db: Database, cfg: CrmSettings) -> None:
        self.db = db
        self.cfg = cfg

    def create(self, response: Response, user_id: str, request: Request, *, mfa_pending: bool) -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(24)
        sid = new_id()
        now = datetime.now(timezone.utc)
        with self.db.tx() as c:
            insert(
                c,
                "crm_sessions",
                {
                    "id": sid,
                    "token_hash": _hash_token(token),
                    "user_id": user_id,
                    "csrf_token": csrf,
                    "mfa_pending": 1 if mfa_pending else 0,
                    "created_at": now.isoformat(),
                    "last_seen_at": now.isoformat(),
                    "expires_at": (now + timedelta(hours=self.cfg.session_hours)).isoformat(),
                    "ip": client_ip(request),
                    "user_agent": (request.headers.get("User-Agent") or "")[:200],
                },
            )
        response.set_cookie(
            SESSION_COOKIE,
            token,
            httponly=True,
            secure=self.cfg.cookie_secure,
            samesite="strict",
            path="/admin/api",
            max_age=self.cfg.session_hours * 3600,
        )
        return sid, csrf

    def revoke(self, session_id: str) -> None:
        self.db.execute("UPDATE crm_sessions SET revoked = 1 WHERE id = ?", (session_id,))

    def revoke_all(self, user_id: str, *, except_id: str = "") -> None:
        self.db.execute("UPDATE crm_sessions SET revoked = 1 WHERE user_id = ? AND id != ?", (user_id, except_id))

    def resolve(self, request: Request, *, allow_mfa_pending: bool = False) -> Principal:
        token = request.cookies.get(SESSION_COOKIE) or ""
        if not token:
            raise HTTPException(status_code=401, detail="Connexion requise.")
        row = self.db.one(
            "SELECT s.*, u.id AS uid FROM crm_sessions s JOIN crm_users u ON u.id = s.user_id "
            "WHERE s.token_hash = ? AND s.revoked = 0",
            (_hash_token(token),),
        )
        now = datetime.now(timezone.utc)
        if not row or _utc(row["expires_at"]) < now:
            raise HTTPException(status_code=401, detail="Session expirée.")
        if _utc(row["last_seen_at"]) + timedelta(minutes=self.cfg.idle_minutes) < now:
            self.revoke(row["id"])
            raise HTTPException(status_code=401, detail="Session expirée après inactivité.")
        if row["mfa_pending"] and not allow_mfa_pending:
            raise HTTPException(status_code=401, detail="Code de double authentification requis.")
        user = self.db.one("SELECT * FROM crm_users WHERE id = ?", (row["user_id"],))
        if not user or not user["active"]:
            raise HTTPException(status_code=401, detail="Compte désactivé.")
        if not access_window_open(user):
            raise HTTPException(status_code=403, detail="Votre accès n'est pas ouvert à cette date.")
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            sent = request.headers.get(CSRF_HEADER) or ""
            if not safe_equal(sent, row["csrf_token"]):
                raise HTTPException(status_code=403, detail="Jeton de sécurité invalide. Rechargez la page.")
        # Mise à jour de l'activité au plus toutes les 60 s pour limiter les écritures.
        if _utc(row["last_seen_at"]) + timedelta(seconds=60) < now:
            self.db.execute("UPDATE crm_sessions SET last_seen_at = ? WHERE id = ?", (now.isoformat(), row["id"]))
        return Principal(user=public_user(user), session_id=row["id"], csrf=row["csrf_token"], mfa_pending=bool(row["mfa_pending"]))


def access_window_open(user: dict[str, Any]) -> bool:
    today = datetime.now(timezone.utc).date().isoformat()
    if user.get("access_start") and today < user["access_start"]:
        return False
    if user.get("access_end") and today > user["access_end"]:
        return False
    return True


def public_user(user: dict[str, Any]) -> dict[str, Any]:
    hidden = {"password_hash", "totp_secret_enc", "failed_logins", "locked_until"}
    return {k: v for k, v in user.items() if k not in hidden}


# --------------------------------------------------------------------------- audit
def audit(db: Database, principal: Principal | None, action: str, entity: str = "", entity_id: str = "",
          detail: str = "", ip: str = "", actor: str = "") -> None:
    try:
        with db.tx() as c:
            insert(
                c,
                "crm_audit",
                {
                    "at": now_iso(),
                    "user_id": principal.id if principal else None,
                    "actor": actor or (principal.name if principal else "système"),
                    "action": action,
                    "entity": entity,
                    "entity_id": entity_id,
                    "ip": ip,
                    "detail": detail[:1000],
                },
            )
    except Exception:  # noqa: BLE001 — l'audit ne doit jamais bloquer une action métier
        log.exception("audit impossible")


# --------------------------------------------------------------------------- droits
def require_roles(principal: Principal, *roles: str) -> None:
    if principal.role not in roles:
        raise HTTPException(status_code=403, detail="Action réservée à un autre rôle.")


def accessible_patient_filter(principal: Principal) -> tuple[str, list[Any]]:
    """Clause SQL (sur l'alias p) limitant les patients visibles."""
    if principal.role in ("titulaire", "secretariat"):
        return "1=1", []
    ids = [principal.id]
    if principal.role == "remplacant" and principal.user.get("replaces_user_id"):
        ids.append(principal.user["replaces_user_id"])
    marks = ",".join("?" for _ in ids)
    clause = (
        f"(p.referent_id IN ({marks}) OR p.referent_id IS NULL "
        f"OR EXISTS (SELECT 1 FROM crm_patient_shares s WHERE s.patient_id = p.id AND s.user_id IN ({marks})) "
        f"OR EXISTS (SELECT 1 FROM crm_appointments a WHERE a.patient_id = p.id AND a.kine_id IN ({marks})))"
    )
    return clause, [*ids, *ids, *ids]


def assert_patient_access(db: Database, principal: Principal, patient_id: str, *, clinical: bool = False) -> dict[str, Any]:
    if clinical and not principal.is_clinical():
        raise HTTPException(status_code=403, detail="Les données de soin sont réservées aux kinés.")
    clause, params = accessible_patient_filter(principal)
    row = db.one(f"SELECT p.* FROM crm_patients p WHERE p.id = ? AND {clause}", (patient_id, *params))
    if not row:
        # Même réponse que « inexistant » pour ne rien révéler.
        raise HTTPException(status_code=404, detail="Patient introuvable.")
    return row


def check_login_allowed(db: Database, user: dict[str, Any] | None) -> None:
    if user and user.get("locked_until") and _utc(user["locked_until"]) > datetime.now(timezone.utc):
        raise HTTPException(status_code=429, detail="Compte temporairement verrouillé après plusieurs échecs.")


def register_failed_login(db: Database, user: dict[str, Any] | None) -> None:
    if not user:
        return
    fails = int(user.get("failed_logins") or 0) + 1
    locked = ""
    if fails >= MAX_FAILED_LOGINS:
        locked = (datetime.now(timezone.utc) + timedelta(minutes=LOCK_MINUTES)).isoformat()
        fails = 0
    db.execute("UPDATE crm_users SET failed_logins = ?, locked_until = ? WHERE id = ?", (fails, locked, user["id"]))


def make_dependency(sessions: SessionManager, *, allow_mfa_pending: bool = False) -> Callable[[Request], Principal]:
    def dep(request: Request) -> Principal:
        principal = sessions.resolve(request, allow_mfa_pending=allow_mfa_pending)
        request.state.principal = principal
        return principal

    return dep


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(self), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
}


def apply_security_headers(response: Response, path: str) -> None:
    for k, v in SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    if path.startswith("/admin/api"):
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")

"""Récupère le code 2FA Doctolib via IMAP (boîte contact@ ou autre déjà configurée)."""

from __future__ import annotations

import email
import email.policy
import imaplib
import logging
import re
import time
from email.header import decode_header
from email.utils import parsedate_to_datetime
from datetime import timezone

from .settings import Settings

log = logging.getLogger(__name__)

OTP_RE = re.compile(r"\b(\d{6})\b")
DOCTOLIB_HINTS = (
    "doctolib",
    "code de vérification",
    "code de verification",
    "verification code",
    "authentification",
    "se connecter",
)


def fetch_doctolib_otp_from_imap(
    settings: Settings,
    *,
    since_ts: float | None = None,
    timeout_s: float = 90,
    poll_every_s: float = 3,
) -> str:
    """Attend un mail Doctolib récent et extrait le code à 6 chiffres."""
    if not settings.imap_host or not settings.imap_user or not settings.imap_password:
        raise RuntimeError("IMAP non configuré — impossible de lire le code 2FA automatiquement")

    deadline = time.time() + max(15.0, timeout_s)
    since = since_ts if since_ts is not None else time.time() - 30
    seen: set[str] = set()

    while time.time() < deadline:
        code = _scan_inbox_once(settings, since_ts=since, seen=seen)
        if code:
            log.info("doctolib otp: code trouvé via IMAP")
            return code
        time.sleep(poll_every_s)

    raise RuntimeError(
        "Code 2FA Doctolib non reçu sur la boîte IMAP. "
        "Transfère les mails Doctolib du compte Doctolib vers la boîte IMAP du cabinet "
        "(filtre Gmail), puis réessaie."
    )


def _scan_inbox_once(settings: Settings, *, since_ts: float, seen: set[str]) -> str:
    with imaplib.IMAP4_SSL(settings.imap_host) as M:
        M.login(settings.imap_user, settings.imap_password)
        M.select(settings.imap_folder)
        # Recent-ish messages (UNSEEN first, then last 15 ALL)
        candidates: list[bytes] = []
        for criteria in ("UNSEEN", "ALL"):
            typ, data = M.search(None, criteria)
            if typ != "OK" or not data or not data[0]:
                continue
            ids = data[0].split()
            if criteria == "ALL":
                ids = ids[-15:]
            for raw_id in ids:
                num = raw_id if isinstance(raw_id, bytes) else raw_id.encode()
                if num not in candidates:
                    candidates.append(num)

        for num in reversed(candidates):
            key = num.decode(errors="replace")
            if key in seen:
                continue
            typ, data = M.fetch(num, "(RFC822)")
            if typ != "OK" or not data or not data[0]:
                continue
            raw = data[0][1]
            if not isinstance(raw, (bytes, bytearray)):
                continue
            msg = email.message_from_bytes(bytes(raw), policy=email.policy.default)
            when = _msg_ts(msg)
            if when and when < since_ts - 5:
                seen.add(key)
                continue
            subject = _decode_header_value(msg.get("Subject"))
            frm = _decode_header_value(msg.get("From"))
            body = _message_plain_body(msg)
            blob = f"{subject}\n{frm}\n{body}".lower()
            if not any(h in blob for h in DOCTOLIB_HINTS):
                seen.add(key)
                continue
            # Prefer codes near verification wording
            code = _extract_otp(subject + "\n" + body)
            seen.add(key)
            if code:
                try:
                    M.store(num, "+FLAGS", "\\Seen")
                except Exception:  # noqa: BLE001
                    pass
                return code
    return ""


def _extract_otp(text: str) -> str:
    # Avoid matching years / phone fragments when possible
    for m in OTP_RE.finditer(text or ""):
        code = m.group(1)
        # skip obvious non-OTP (e.g. 202608)
        if code.startswith("20") and int(code[:4]) >= 2020:
            continue
        return code
    return ""


def _msg_ts(msg: email.message.Message) -> float | None:
    raw = msg.get("Date")
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:  # noqa: BLE001
        return None


def _decode_header_value(raw: str | None) -> str:
    if not raw:
        return ""
    parts: list[str] = []
    for frag, enc in decode_header(raw):
        if isinstance(frag, bytes):
            parts.append(frag.decode(enc or "utf-8", errors="replace"))
        else:
            parts.append(frag)
    return "".join(parts).strip()


def _message_plain_body(msg: email.message.Message) -> str:
    html = ""
    plain = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_filename():
                continue
            ctype = part.get_content_type()
            payload = part.get_payload(decode=True)
            text = ""
            if isinstance(payload, bytes):
                text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
            if ctype == "text/plain":
                plain = text
            elif ctype == "text/html" and not html:
                html = text
    else:
        payload = msg.get_payload(decode=True)
        text = (
            payload.decode(msg.get_content_charset() or "utf-8", errors="replace")
            if isinstance(payload, bytes)
            else str(payload or "")
        )
        if msg.get_content_type() == "text/html":
            html = text
        else:
            plain = text
    return f"{plain}\n{html}".strip()

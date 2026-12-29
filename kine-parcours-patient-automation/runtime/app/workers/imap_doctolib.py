"""
Lit les e-mails non lus (IMAP), passe chaque message à la logique Doctolib (confirmation / logs).

Configurer IMAP_HOST, IMAP_USER, IMAP_PASSWORD dans .env (boîte qui reçoit les mails Doctolib).

  python3 -m app.workers.imap_doctolib
"""

from __future__ import annotations

import email
import email.policy
import imaplib
import logging
from email.header import decode_header

from ..doctolib_service import process_incoming_email
from ._common import load_settings_and_store

log = logging.getLogger(__name__)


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
        text = payload.decode(msg.get_content_charset() or "utf-8", errors="replace") if isinstance(payload, bytes) else str(payload or "")
        if msg.get_content_type() == "text/html":
            html = text
        else:
            plain = text
    return f"{plain}\n{html}".strip()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings, store = load_settings_and_store()
    if not settings.imap_host or not settings.imap_user or not settings.imap_password:
        log.warning("IMAP non configuré (IMAP_HOST / IMAP_USER / IMAP_PASSWORD).")
        return 0
    limit = max(1, min(100, settings.imap_poll_limit))
    processed = 0
    with imaplib.IMAP4_SSL(settings.imap_host, timeout=30) as M:
        M.login(settings.imap_user, settings.imap_password)
        M.select(settings.imap_folder)
        typ, data = M.search(None, "UNSEEN")
        if typ != "OK" or not data or not data[0]:
            log.info("imap: aucun UNSEEN")
            return 0
        ids = data[0].split()
        for raw_id in ids[:limit]:
            num_b = raw_id if isinstance(raw_id, bytes) else raw_id.encode()
            typ, data = M.fetch(num_b, "(RFC822)")
            if typ != "OK" or not data or not data[0]:
                continue
            raw = data[0][1]
            if not isinstance(raw, (bytes, bytearray)):
                continue
            msg = email.message_from_bytes(bytes(raw), policy=email.policy.default)
            subject = _decode_header_value(msg.get("Subject"))
            body = _message_plain_body(msg)
            try:
                result = process_incoming_email(store, settings, subject=subject, body=body)
                log.info("imap doctolib subject=%s reason=%s", subject[:80], result.reason)
                processed += 1
                # Ne pas marquer lu si téléphone manquant → retente + laisse l'agenda enrichir
                if result.reason not in {"missing_phone", "cancel_missing_phone"}:
                    M.store(num_b, "+FLAGS", "\\Seen")
            except Exception as exc:  # noqa: BLE001
                log.exception("imap message %s", num_b)
                store.add_log(
                    "+000000000",
                    "imap_doctolib_failed",
                    f"uid={num_b!r} err={str(exc)[:200]}",
                    "email",
                )
    log.info("imap_doctolib processed=%s", processed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

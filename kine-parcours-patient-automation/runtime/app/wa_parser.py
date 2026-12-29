from __future__ import annotations

from typing import Any


def _first_inbound_message(payload: dict[str, Any]) -> dict[str, Any] | None:
    """
    Meta Cloud API / 360dialog webhook shape:
    object, entry[].changes[].value.messages[].

    Parcourt **tous** les entry/changes : le premier change n'a pas toujours le message
    (souvent statuts / synchronisation sans `messages`).
    """
    if payload.get("object") != "whatsapp_business_account":
        return None
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            messages = value.get("messages") or []
            if messages:
                return messages[0]
    return None


def _first_message_bundle(payload: dict[str, Any]) -> dict[str, Any] | None:
    msg = _first_inbound_message(payload)
    if msg and msg.get("type") == "text":
        return msg
    return None


def describe_webhook_skip(payload: dict[str, Any]) -> str:
    """Résumé court pour logs quand aucun message texte entrant (ex. que des statuses)."""
    if payload.get("object") != "whatsapp_business_account":
        return f"object={payload.get('object')!r}"
    bits: list[str] = []
    for ei, entry in enumerate(payload.get("entry") or []):
        for ci, change in enumerate(entry.get("changes") or []):
            field = change.get("field")
            value = change.get("value") or {}
            n_msg = len(value.get("messages") or [])
            n_st = len(value.get("statuses") or [])
            m0 = (value.get("messages") or [{}])[0] if n_msg else {}
            mtype = m0.get("type") if isinstance(m0, dict) else None
            bits.append(f"e{ei}c{ci}:field={field} messages={n_msg} statuses={n_st} first_type={mtype!r}")
    return "; ".join(bits) if bits else "no_entry_changes"


_J1_DELIVERED_STATUSES = frozenset({"delivered", "read"})


def iter_status_events(payload: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    """
    Événements de statut webhook (messages sortants).
    Retourne (recipient_digits, status, message_id, error_detail).
    """
    out: list[tuple[str, str, str, str]] = []
    if payload.get("object") != "whatsapp_business_account":
        return out
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for st in value.get("statuses") or []:
                if not isinstance(st, dict):
                    continue
                recipient = str(st.get("recipient_id") or "").strip()
                status = str(st.get("status") or "").strip().lower()
                mid = str(st.get("id") or "").strip()
                err_bits: list[str] = []
                for err in st.get("errors") or []:
                    if not isinstance(err, dict):
                        continue
                    code = err.get("code")
                    title = err.get("title") or err.get("message") or ""
                    details = ""
                    data = err.get("error_data") or {}
                    if isinstance(data, dict):
                        details = str(data.get("details") or "")
                    err_bits.append(f"{code}:{title}:{details}".strip(":"))
                err_detail = " | ".join(err_bits)
                if recipient and status and mid:
                    out.append((recipient, status, mid, err_detail))
    return out


def is_j1_delivery_status(status: str) -> bool:
    return status.lower() in _J1_DELIVERED_STATUSES


def extract_text_message(payload: dict[str, Any]) -> tuple[str, str, str] | None:
    """
    Returns (wa_from_digits, body, message_id) or None if not a text inbound message.
    wa_from_digits: e.g. 33600000001 (no +)
    """
    msg = _first_message_bundle(payload)
    if not msg:
        return None
    from_digits = str(msg.get("from") or "").strip()
    if not from_digits:
        return None
    text = (msg.get("text") or {}).get("body")
    if text is None:
        return None
    body = str(text)
    mid = str(msg.get("id") or "")
    return from_digits, body, mid


def extract_media_message(payload: dict[str, Any]) -> tuple[str, str, str, str] | None:
    """
    Returns (wa_from_digits, message_type, media_id, message_id) for image/document.
    message_type in image | document
    """
    msg = _first_inbound_message(payload)
    if not msg:
        return None
    mtype = str(msg.get("type") or "")
    if mtype not in {"image", "document"}:
        return None
    from_digits = str(msg.get("from") or "").strip()
    if not from_digits:
        return None
    block = msg.get(mtype) or {}
    media_id = str(block.get("id") or "").strip()
    if not media_id:
        return None
    mid = str(msg.get("id") or "")
    return from_digits, mtype, media_id, mid


def to_e164_fr(digits: str) -> str:
    """Normalize to +33... for DB lookup when French mobile without +."""
    d = digits.strip()
    if d.startswith("+"):
        return d
    if d.startswith("33"):
        return "+" + d
    if d.startswith("0") and len(d) >= 10:
        return "+33" + d.lstrip("0")
    return "+" + d

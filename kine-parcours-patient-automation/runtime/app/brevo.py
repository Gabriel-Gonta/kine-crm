from __future__ import annotations

import json
from typing import Any

import httpx


def send_transactional_sms(
    *,
    api_key: str,
    sender: str,
    recipient_e164: str,
    content: str,
    timeout: float = 20.0,
) -> dict[str, Any]:
    payload = {
        "sender": sender,
        "recipient": recipient_e164,
        "content": content,
        "type": "transactional",
    }
    headers = {"accept": "application/json", "api-key": api_key, "content-type": "application/json"}
    with httpx.Client(timeout=timeout) as client:
        r = client.post(
            "https://api.brevo.com/v3/transactionalSMS/sms",
            headers=headers,
            content=json.dumps(payload),
        )
        r.raise_for_status()
        if not r.content:
            return {"status": r.status_code}
        return r.json()


def send_transactional_email(
    *,
    api_key: str,
    sender_email: str,
    sender_name: str,
    to_email: str,
    subject: str,
    text_content: str,
    timeout: float = 20.0,
) -> dict[str, Any]:
    payload = {
        "sender": {"email": sender_email, "name": sender_name},
        "to": [{"email": to_email}],
        "subject": subject,
        "textContent": text_content,
    }
    headers = {"accept": "application/json", "api-key": api_key, "content-type": "application/json"}
    with httpx.Client(timeout=timeout) as client:
        r = client.post(
            "https://api.brevo.com/v3/smtp/email",
            headers=headers,
            content=json.dumps(payload),
        )
        r.raise_for_status()
        if not r.content:
            return {"messageId": "", "status": r.status_code}
        return r.json()

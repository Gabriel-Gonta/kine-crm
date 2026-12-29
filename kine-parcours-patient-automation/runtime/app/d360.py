from __future__ import annotations

import logging
from typing import Any

import httpx

_log = logging.getLogger("cabinet_runtime")


def normalize_whatsapp_to(to_e164_or_digits: str) -> str:
    s = to_e164_or_digits.strip().replace(" ", "")
    if s.startswith("+"):
        return s[1:]
    return s


def send_text_message(
    *,
    api_key: str,
    url: str,
    to_digits: str,
    body: str,
    timeout: float = 15.0,
    preview_url: bool = False,
) -> dict[str, Any]:
    """
    POST Cloud API / 360dialog. Ne pas envoyer preview_url=false : certains canaux
    répondent 400 ; on n'ajoute la clé que si preview_url est True.
    """
    to_norm = normalize_whatsapp_to(to_digits)
    text: dict[str, Any] = {"body": body}
    if preview_url:
        text["preview_url"] = True
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_norm,
        "type": "text",
        "text": text,
    }
    headers = {
        "D360-API-KEY": api_key,
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=timeout) as client:
        r = client.post(url, headers=headers, json=payload)
        if r.is_error:
            err_body = (r.text or "")[:2000]
            _log.error(
                "360dialog POST %s status=%s to=%s err=%s",
                url,
                r.status_code,
                to_norm,
                err_body,
            )
        r.raise_for_status()
        if not r.content:
            return {"status": r.status_code}
        return r.json()


def send_template_message(
    *,
    api_key: str,
    url: str,
    to_digits: str,
    template_name: str,
    language_code: str = "fr",
    body_parameters: list[str] | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Envoi template Meta (hors fenêtre 24h). body_parameters = variables {{1}}, {{2}}, …"""
    to_norm = normalize_whatsapp_to(to_digits)
    template: dict[str, Any] = {
        "name": template_name,
        "language": {"code": language_code},
    }
    if body_parameters:
        template["components"] = [
            {
                "type": "body",
                "parameters": [{"type": "text", "text": str(p)} for p in body_parameters],
            }
        ]
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_norm,
        "type": "template",
        "template": template,
    }
    headers = {
        "D360-API-KEY": api_key,
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=timeout) as client:
        r = client.post(url, headers=headers, json=payload)
        if r.is_error:
            err_body = (r.text or "")[:2000]
            _log.error(
                "360dialog TEMPLATE POST %s status=%s to=%s name=%s err=%s",
                url,
                r.status_code,
                to_norm,
                template_name,
                err_body,
            )
        r.raise_for_status()
        if not r.content:
            return {"status": r.status_code}
        return r.json()


def message_id_from_response(resp: dict[str, Any]) -> str:
    for msg in resp.get("messages") or []:
        if isinstance(msg, dict) and msg.get("id"):
            return str(msg["id"])
    return ""


def fetch_media_download_url(
    *,
    api_key: str,
    media_id: str,
    media_base_url: str = "https://waba.360dialog.io/v1/media",
    timeout: float = 20.0,
) -> str:
    """GET /v1/media/{id} → URL temporaire pour analyse Claude."""
    url = f"{media_base_url.rstrip('/')}/{media_id}"
    headers = {"D360-API-KEY": api_key}
    with httpx.Client(timeout=timeout) as client:
        r = client.get(url, headers=headers)
        r.raise_for_status()
        data = r.json()
    media_url = data.get("url") or (data.get("media") or {}).get("url")
    if not media_url:
        raise RuntimeError(f"360dialog media response missing url: {data!r}")
    return str(media_url)

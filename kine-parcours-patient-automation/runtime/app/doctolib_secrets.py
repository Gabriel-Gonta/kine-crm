"""Identifiants Doctolib Pro saisis depuis l'admin (hors .env, hors git)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .settings import Settings


def _secrets_path(settings: Settings) -> Path:
    return Path(settings.sqlite_path).resolve().parent / "doctolib-pro.json"


def load_doctolib_pro(settings: Settings) -> dict[str, str]:
    path = _secrets_path(settings)
    file_email = ""
    file_password = ""
    file_pin = ""
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                file_email = str(data.get("email") or "").strip()
                file_password = str(data.get("password") or "")
                file_pin = str(data.get("pin") or "").strip()
        except (OSError, json.JSONDecodeError):
            pass
    email = file_email or (settings.doctolib_pro_email or "").strip()
    password = file_password or (settings.doctolib_pro_password or "")
    return {"email": email, "password": password, "pin": file_pin}


def save_doctolib_pro(settings: Settings, *, email: str, password: str | None) -> dict[str, str]:
    path = _secrets_path(settings)
    current = load_doctolib_pro(settings)
    new_email = email.strip()
    new_password = password if password is not None and password.strip() else current["password"]
    if not new_email:
        raise ValueError("L'e-mail Doctolib Pro est requis")
    if not new_password:
        raise ValueError("Le mot de passe Doctolib Pro est requis")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"email": new_email, "password": new_password}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return {"email": new_email, "password": new_password}


def is_doctolib_pro_configured(settings: Settings) -> bool:
    creds = load_doctolib_pro(settings)
    return bool(creds["email"] and creds["password"])

"""Use cases WhatsApp : variantes de réponses + cas personnalisés."""

from __future__ import annotations

import json
import random
import re
import unicodedata
import uuid
from pathlib import Path
from typing import Any

from .admin_catalog import MESSAGE_CATALOG

USE_CASES_FILE = "use-cases.json"

# intent runtime id -> fichier .txt historique
INTENT_TO_FILE: dict[str, str] = {
    "wa_accueil": "wa-accueil-message.txt",
    "salutation": "wa-salutation-message.txt",
    "faq_acces": "faq-acces-message.txt",
    "faq_stationnement": "faq-stationnement-message.txt",
    "faq_paiement": "faq-paiement-message.txt",
    "faq_documents": "faq-documents-message.txt",
    "faq_tenue": "faq-tenue-message.txt",
    "faq_regles": "wa-regles-cabinet-message.txt",
    "rdv": "doctolib-orientation-message.txt",
    "confirmation_rdv": "wa-confirmation-rdv-message.txt",
    "mon_rdv": "wa-mon-rdv-message.txt",
    "rappel_j1": "rappel-j1-message.txt",
    "rappel_h2": "rappel-h2-message.txt",
    "retard": "wa-retard-message.txt",
    "annulation": "wa-annulation-message.txt",
    "modification": "wa-modification-message.txt",
    "post_consultation": "post-consultation-message.txt",
    "besoin_humain": "wa-escalade-message.txt",
    "relance_doc_manquant": "wa-relance-doc-manquant-message.txt",
    "relance_doc_illisible": "wa-relance-doc-illisible-message.txt",
    "sms_fallback_j1": "sms-fallback-j1-message.txt",
    "sms_no_response": "sms-no-response-message.txt",
}

FILE_TO_INTENT = {v: k for k, v in INTENT_TO_FILE.items()}

# Mots-clés / priorité par défaut pour les cas inbound
DEFAULT_KEYWORDS: dict[str, list[str]] = {
    "retard": ["retard"],
    "annulation": ["annul"],
    "rdv": ["rdv", "rendez", "doctolib"],
    "besoin_humain": [
        "humain",
        "appel",
        "besoin d'un",
        "besoin d un",
        "parler a",
        "parler à",
        "quelqu'un",
        "quelqu un",
        "operateur",
        "opérateur",
        "conseiller",
    ],
    "faq_paiement": ["payer", "tarif", "prix", "paiement"],
    "faq_stationnement": [
        "parking",
        "stationnement",
        "garer",
        "gare",
        "voiture",
        "se garer",
        "me garer",
        "stationner",
    ],
    "faq_documents": ["document", "ordonnance"],
    "faq_acces": ["adresse", "acces", "localiser", "localisation", "se trouve", "trouver le cabinet"],
    "faq_tenue": ["tenue", "habits"],
    "faq_regles": ["regle", "règle", "calme", "hygiene", "hygiène", "respect", "materiel", "matériel"],
}

# Plus haut = matché en premier (après les priorités critiques)
DEFAULT_PRIORITY: dict[str, int] = {
    "retard": 100,
    "annulation": 95,
    "rdv": 90,
    "besoin_humain": 85,
    "faq_paiement": 70,
    "faq_stationnement": 65,
    "faq_documents": 60,
    "faq_tenue": 55,
    "faq_regles": 50,
    "faq_acces": 20,
}

SYSTEM_INTENTS = {
    "wa_accueil",
    "confirmation_rdv",
    "rappel_j1",
    "rappel_h2",
    "modification",
    "post_consultation",
    "relance_doc_manquant",
    "relance_doc_illisible",
    "sms_fallback_j1",
    "sms_no_response",
}


def _normalize(text: str) -> str:
    s = unicodedata.normalize("NFKD", text)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.lower().replace("’", "'").replace("`", "'")


def _slug(label: str) -> str:
    base = _normalize(label)
    base = re.sub(r"[^a-z0-9]+", "_", base).strip("_")
    return (base or "cas")[:40]


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _path(config_dir: Path) -> Path:
    return config_dir / USE_CASES_FILE


def _read_txt(config_dir: Path, filename: str) -> str:
    p = config_dir / filename
    if not p.is_file():
        return ""
    return p.read_text(encoding="utf-8").strip()


def seed_use_cases(config_dir: Path) -> dict[str, Any]:
    """Construit le fichier initial à partir des .txt + catalogue admin."""
    use_cases: list[dict[str, Any]] = []
    for meta in MESSAGE_CATALOG:
        filename = meta["id"]
        intent_id = FILE_TO_INTENT.get(filename, _slug(filename.replace(".txt", "")))
        text = _read_txt(config_dir, filename)
        trigger = "system" if intent_id in SYSTEM_INTENTS else "inbound"
        use_cases.append(
            {
                "id": intent_id,
                "label": meta["label"],
                "category": meta.get("category") or "Personnalisé",
                "description": meta.get("description") or "",
                "builtin": True,
                "enabled": True,
                "trigger": trigger,
                "priority": DEFAULT_PRIORITY.get(intent_id, 40),
                "keywords": list(DEFAULT_KEYWORDS.get(intent_id, [])),
                "example_patient": meta.get("example_patient") or "",
                "example_context": meta.get("example_context") or "",
                "example_placeholder_values": meta.get("example_placeholder_values") or {},
                "placeholders": list(meta.get("placeholders") or []),
                "legacy_file": filename,
                "replies": [{"id": _new_id(), "text": text}] if text else [{"id": _new_id(), "text": ""}],
            }
        )
    data = {"version": 1, "use_cases": use_cases}
    save_use_cases(config_dir, data)
    return data


def load_use_cases(config_dir: Path) -> dict[str, Any]:
    path = _path(config_dir)
    if not path.is_file():
        return seed_use_cases(config_dir)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data.get("use_cases"), list):
        return seed_use_cases(config_dir)
    return data


def save_use_cases(config_dir: Path, data: dict[str, Any]) -> None:
    path = _path(config_dir)
    if path.is_file():
        from datetime import datetime, timezone

        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        dated = path.with_name(f"use-cases.{stamp}.json.bak")
        dated.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        bak = path.with_suffix(".json.bak")
        bak.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        # garde les 20 derniers backups datés
        dated_backs = sorted(config_dir.glob("use-cases.*.json.bak"), reverse=True)
        for old in dated_backs[20:]:
            try:
                old.unlink()
            except OSError:
                pass
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # Sync la 1re variante vers le .txt legacy (workers / rétrocompat)
    for uc in data.get("use_cases") or []:
        legacy = uc.get("legacy_file")
        replies = uc.get("replies") or []
        if legacy and replies and uc.get("builtin"):
            text = str(replies[0].get("text") or "").strip()
            if text:
                (config_dir / legacy).write_text(text + "\n", encoding="utf-8")


def get_use_case(config_dir: Path, use_case_id: str) -> dict[str, Any] | None:
    data = load_use_cases(config_dir)
    for uc in data.get("use_cases") or []:
        if uc.get("id") == use_case_id:
            return uc
    return None


def pick_reply_text(config_dir: Path, intent: str) -> str | None:
    uc = get_use_case(config_dir, intent)
    if not uc or not uc.get("enabled", True):
        return None
    replies = [r for r in (uc.get("replies") or []) if str(r.get("text") or "").strip()]
    if not replies:
        return None
    chosen = random.choice(replies)
    return str(chosen.get("text") or "").strip()


def classify_with_use_cases(config_dir: Path, message_body: str) -> str | None:
    """Retourne un intent id si un use case inbound matche, sinon None."""
    text = _normalize(message_body)
    data = load_use_cases(config_dir)
    candidates: list[tuple[int, str, int]] = []  # priority, id, keyword_len
    for uc in data.get("use_cases") or []:
        if not uc.get("enabled", True):
            continue
        if uc.get("trigger") != "inbound":
            continue
        keywords = uc.get("keywords") or []
        if not keywords:
            continue
        matched_len = 0
        for kw in keywords:
            nkw = _normalize(str(kw))
            if nkw and nkw in text:
                matched_len = max(matched_len, len(nkw))
        if matched_len:
            candidates.append((int(uc.get("priority") or 0), str(uc["id"]), matched_len))
    if not candidates:
        return None
    # priorité desc, puis mot-clé le plus long
    candidates.sort(key=lambda x: (x[0], x[2]), reverse=True)
    return candidates[0][1]


def create_use_case(
    config_dir: Path,
    *,
    label: str,
    keywords: list[str],
    reply: str,
    category: str = "Personnalisé",
    description: str = "",
    example_patient: str = "",
) -> dict[str, Any]:
    data = load_use_cases(config_dir)
    base = _slug(label)
    existing = {uc["id"] for uc in data["use_cases"]}
    uid = base
    n = 2
    while uid in existing:
        uid = f"{base}_{n}"
        n += 1
    uc = {
        "id": uid,
        "label": label.strip(),
        "category": category.strip() or "Personnalisé",
        "description": description.strip(),
        "builtin": False,
        "enabled": True,
        "trigger": "inbound",
        "priority": 75,
        "keywords": [k.strip() for k in keywords if k.strip()],
        "example_patient": example_patient.strip() or (keywords[0] if keywords else "…"),
        "example_context": "Cas personnalisé créé depuis l'admin.",
        "example_placeholder_values": {},
        "placeholders": [],
        "legacy_file": None,
        "replies": [{"id": _new_id(), "text": reply.strip()}],
    }
    if not uc["keywords"]:
        raise ValueError("Au moins un mot-clé est requis")
    if not uc["replies"][0]["text"]:
        raise ValueError("La première réponse est requise")
    data["use_cases"].append(uc)
    save_use_cases(config_dir, data)
    return uc


def update_use_case(config_dir: Path, use_case_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    data = load_use_cases(config_dir)
    for i, uc in enumerate(data["use_cases"]):
        if uc.get("id") != use_case_id:
            continue
        for key in (
            "label",
            "category",
            "description",
            "enabled",
            "priority",
            "keywords",
            "example_patient",
            "example_context",
            "replies",
        ):
            if key in patch:
                uc[key] = patch[key]
        if "keywords" in patch:
            uc["keywords"] = [str(k).strip() for k in (patch["keywords"] or []) if str(k).strip()]
        if "replies" in patch:
            cleaned = []
            for r in patch["replies"] or []:
                text = str(r.get("text") or "").strip()
                if not text:
                    continue
                cleaned.append({"id": str(r.get("id") or _new_id()), "text": text})
            if not cleaned:
                raise ValueError("Au moins une réponse non vide est requise")
            uc["replies"] = cleaned
        data["use_cases"][i] = uc
        save_use_cases(config_dir, data)
        return uc
    raise KeyError(use_case_id)


def delete_use_case(config_dir: Path, use_case_id: str) -> None:
    data = load_use_cases(config_dir)
    for uc in data["use_cases"]:
        if uc.get("id") == use_case_id:
            if uc.get("builtin"):
                raise ValueError("Impossible de supprimer un cas natif (désactivez-le plutôt)")
            data["use_cases"] = [u for u in data["use_cases"] if u.get("id") != use_case_id]
            save_use_cases(config_dir, data)
            return
    raise KeyError(use_case_id)


def add_reply(config_dir: Path, use_case_id: str, text: str) -> dict[str, Any]:
    uc = get_use_case(config_dir, use_case_id)
    if not uc:
        raise KeyError(use_case_id)
    replies = list(uc.get("replies") or [])
    replies.append({"id": _new_id(), "text": text.strip()})
    return update_use_case(config_dir, use_case_id, {"replies": replies})

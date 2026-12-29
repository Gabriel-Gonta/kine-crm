from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import httpx

from . import use_cases


def _normalize_for_intent(message_body: str) -> str:
    """Minuscules + apostrophes typographiques (’ → ') pour l’heuristique."""
    s = unicodedata.normalize("NFKD", message_body)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.lower().replace("’", "'").replace("`", "'")

ALLOWED_INTENTS = frozenset(
    {
        "rdv",
        "mon_rdv",
        "faq_acces",
        "faq_paiement",
        "faq_documents",
        "faq_stationnement",
        "faq_tenue",
        "faq_regles",
        "retard",
        "annulation",
        "besoin_humain",
        "salutation",
    }
)

_GREETING_RE = re.compile(
    r"^\s*(bonjour|bonsoir|salut|hello|hey|coucou|hola|bon matin|"
    r"bonne\s+journ[ée]e|bonne\s+soir[ée]e)"
    r"([\s!,.?;:-]*|(\s+👋)?)*\s*$",
    re.IGNORECASE,
)

_OWN_APPOINTMENT_MARKERS = (
    "mon rendez",
    "mon rdv",
    "mes rendez",
    "mes rdv",
    "quand est mon",
    "c est quand mon",
    "c'est quand mon",
    "quelle heure mon",
    "quelle est mon",
    "date de mon",
    "heure de mon",
    "j ai un rdv",
    "j'ai un rdv",
    "j ai rendez",
    "j'ai rendez",
    "rappel mon rdv",
    "confirme mon rdv",
    "confirmer mon rdv",
    "a quelle heure mon",
    "à quelle heure mon",
)


def is_greeting_only(message_body: str) -> bool:
    """True si le message est essentiellement une salutation seule."""
    text = (message_body or "").strip()
    if not text or len(text) > 40:
        return False
    return bool(_GREETING_RE.match(text))


def asks_about_own_appointment(message_body: str) -> bool:
    """True si le patient demande la date/heure de SON rendez-vous."""
    text = _normalize_for_intent(message_body)
    # Annulation / report : autre intent (ne pas confondre avec « mon RDV »)
    if "annul" in text or "reporter" in text or "deplacer" in text or "déplacer" in text:
        return False
    return any(m in text for m in _OWN_APPOINTMENT_MARKERS)


_MEDICAL_KEYWORDS = (
    "douleur",
    "symptom",
    "symptôme",
    "diagnostic",
    "maladie",
    "cancer",
    "fracture",
    "inflammation",
    "ordonnance pour",
    "est-ce grave",
    "guérir",
    "guerir",
    "traitement pour",
    "médical",
    "medical",
)


def looks_medical(message_body: str) -> bool:
    text = _normalize_for_intent(message_body)
    return any(k in text for k in _MEDICAL_KEYWORDS)


def classify_intent_heuristic(message_body: str, config_dir: Path | None = None) -> str:
    """Classifie via use-cases.json (mots-clés + cas perso), sinon heuristique legacy."""
    if is_greeting_only(message_body):
        return "salutation"

    text = _normalize_for_intent(message_body)
    # Priorité haute : annulation / retard avant « mon RDV »
    if "annul" in text:
        return "annulation"
    if "retard" in text:
        return "retard"
    if asks_about_own_appointment(message_body):
        return "mon_rdv"
    # « Je n'ai pas de rendez-vous » → mon_rdv (réponse absent si dossier vidé)
    if ("pas de rendez" in text or "pas de rdv" in text or "aucun rendez" in text or "aucun rdv" in text) and (
        "pas" in text or "aucun" in text or "plus" in text
    ):
        return "mon_rdv"

    if config_dir is not None:
        found = use_cases.classify_with_use_cases(config_dir, message_body)
        if found:
            return found

    if "rdv" in text or "rendez" in text or "doctolib" in text:
        return "rdv"
    if any(
        k in text
        for k in (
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
        )
    ):
        return "besoin_humain"
    if "payer" in text or "tarif" in text or "prix" in text or "paiement" in text:
        return "faq_paiement"
    # Stationnement AVANT faq_acces : "où je me gare" contient "où" sinon.
    if any(
        k in text
        for k in (
            "parking",
            "stationnement",
            "garer",
            "gare ",
            "voiture",
            "se garer",
            "me garer",
            "stationner",
        )
    ):
        return "faq_stationnement"
    if "document" in text or "ordonnance" in text:
        return "faq_documents"
    if "adresse" in text or "acces" in text or "localis" in text or "se trouve" in text:
        return "faq_acces"
    if any(k in text for k in ("ou est", "ou se trouve", "trouver le cabinet", "trouver cabinet", "venir au cabinet")):
        return "faq_acces"
    if "tenue" in text or "habits" in text:
        return "faq_tenue"
    if any(k in text for k in ("regle", "règle", "calme", "hygiene", "hygiène", "respect", "materiel", "matériel")):
        return "faq_regles"
    return "salutation"


def classify_intent_claude(message_body: str, api_key: str, timeout: float = 10.0) -> str:
    if is_greeting_only(message_body):
        return "salutation"
    if asks_about_own_appointment(message_body):
        return "mon_rdv"
    system = (
        "Tu es un classificateur pour un cabinet de kinésithérapie. "
        "Réponds par UN SEUL mot-clé parmi: salutation, mon_rdv, rdv, faq_acces, faq_paiement, faq_documents, "
        "faq_stationnement, faq_tenue, faq_regles, retard, annulation, besoin_humain. "
        "Pour un simple bonjour/salut/bonsoir sans autre demande: salutation. "
        "Si le patient demande la date/heure de SON rendez-vous déjà pris: mon_rdv. "
        "Si le patient veut prendre/réserver un rendez-vous: rdv. "
        "Uniquement le mot-clé, minuscules, sans ponctuation."
    )
    body = {
        "model": "claude-haiku-4-5",
        "max_tokens": 32,
        "system": system,
        "messages": [{"role": "user", "content": message_body}],
    }
    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    with httpx.Client(timeout=timeout) as client:
        r = client.post("https://api.anthropic.com/v1/messages", headers=headers, json=body)
        r.raise_for_status()
        data = r.json()
    chunks = data.get("content") or []
    if not chunks or chunks[0].get("type") != "text":
        raise RuntimeError("Unexpected Claude response shape")
    raw = str(chunks[0].get("text", "")).strip().lower()
    token = raw.split()[0] if raw else "salutation"
    token = token.rstrip(".,;:!?")
    if token not in ALLOWED_INTENTS:
        return "salutation"
    return token

"""Fonctions d'IA du CRM (Claude). Chaque fonction a un repli sans clé ou en cas d'erreur.

Règles : l'IA prépare, le kiné valide. Jamais d'avis médical envoyé au patient sans relecture.
Les données envoyées sont réduites au strict nécessaire (pas de NIR, pas d'adresse).
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from .context import CrmContext

log = logging.getLogger("crm.ai")

GUARD = (
    "Tu assistes l'équipe du cabinet de kinésithérapie. Tu écris en français, simplement. "
    "Tu ne poses jamais de diagnostic et ne donnes aucun avis médical destiné au patient. "
    "Tu n'inventes aucun fait : si une information manque, tu l'écris entre crochets."
)


def _call(ctx: CrmContext, system: str, user: str, *, max_tokens: int = 700) -> str | None:
    key = ctx.legacy.anthropic_api_key
    if not key:
        return None
    try:
        with httpx.Client(timeout=40) as client:
            r = client.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={"model": ctx.cfg.claude_model, "max_tokens": max_tokens, "system": f"{GUARD}\n\n{system}",
                      "messages": [{"role": "user", "content": user}]},
            )
            r.raise_for_status()
            data = r.json()
        parts = [p.get("text", "") for p in data.get("content", []) if p.get("type") == "text"]
        return "".join(parts).strip() or None
    except Exception as exc:  # noqa: BLE001
        log.warning("appel IA échoué: %s", exc)
        return None


def ai_available(ctx: CrmContext) -> bool:
    return bool(ctx.legacy.anthropic_api_key)


def summarize_conversation(ctx: CrmContext, messages: list[dict[str, Any]]) -> dict[str, Any]:
    lines = [f"[{m['created_at'][:16]}] {m['author']}: {m['body'][:600]}" for m in messages[-60:]]
    text = _call(ctx, "Résume cette conversation WhatsApp patient/cabinet en 3 puces maximum, puis une ligne "
                      "« À faire : … » (ou « À faire : rien »). Réponds en JSON {\"points\": [...], \"todo\": \"...\"}.",
                 "\n".join(lines), max_tokens=400)
    if text:
        try:
            obj = json.loads(re.search(r"\{.*\}", text, re.S).group(0))  # type: ignore[union-attr]
            return {"points": [str(p) for p in obj.get("points", [])][:4], "todo": str(obj.get("todo", "")), "ai": True}
        except Exception:  # noqa: BLE001
            return {"points": [text[:400]], "todo": "", "ai": True}
    # Repli : derniers messages du patient.
    last_in = [m["body"][:160] for m in messages if m["direction"] == "in"][-3:]
    return {"points": last_in or ["Pas encore de message du patient."], "todo": "", "ai": False}


def draft_reply(ctx: CrmContext, messages: list[dict[str, Any]], context_note: str = "") -> str:
    lines = [f"{m['author']}: {m['body'][:500]}" for m in messages[-20:]]
    text = _call(ctx, "Propose une réponse courte et chaleureuse du cabinet au dernier message du patient. "
                      "Pas de conseil médical : si la question est médicale, propose d'en parler au kiné en séance. "
                      "Réponds uniquement avec le texte du message.",
                 f"Contexte : {context_note}\n\nConversation :\n" + "\n".join(lines), max_tokens=300)
    return text or "Bonjour, merci pour votre message. Je reviens vers vous très vite. — Le cabinet"


def patient_brief(ctx: CrmContext, data: dict[str, Any]) -> dict[str, Any]:
    text = _call(ctx, "Prépare un brief de 4 lignes maximum pour le kiné avant la séance : où en est le patient, "
                      "ce qui a changé depuis la dernière séance, un point de vigilance. Texte simple, pas de titre.",
                 json.dumps(data, ensure_ascii=False, default=str)[:12000], max_tokens=300)
    if text:
        return {"text": text, "ai": True}
    t = data.get("last_treatment") or {}
    bits = [f"Séance {data.get('session_index', '?')} sur {data.get('sessions_prescribed') or '?'}."]
    if t:
        bits.append(f"Dernière séance le {t.get('performed_on', '')[:10]} : douleur {t.get('pain_before', '?')} → {t.get('pain_after', '?')}.")
    if data.get("adherence") is not None:
        bits.append(f"Exercices faits {data['adherence']} % des jours sur 7 jours.")
    if data.get("contraindications"):
        bits.append(f"Vigilance : {data['contraindications']}.")
    return {"text": " ".join(bits), "ai": False}


def structure_note(ctx: CrmContext, dictation: str) -> dict[str, Any]:
    text = _call(ctx, "Transforme cette dictée de kiné en compte rendu de séance structuré en JSON : "
                      "{\"techniques\": [..], \"note\": \"texte clair\", \"pain_before\": int|null, \"pain_after\": int|null}. "
                      "Ne rajoute rien qui n'est pas dans la dictée.", dictation[:6000], max_tokens=600)
    if text:
        try:
            obj = json.loads(re.search(r"\{.*\}", text, re.S).group(0))  # type: ignore[union-attr]
            return {"techniques": obj.get("techniques") or [], "note": obj.get("note") or dictation,
                    "pain_before": obj.get("pain_before"), "pain_after": obj.get("pain_after"), "ai": True}
        except Exception:  # noqa: BLE001
            pass
    nums = [int(n) for n in re.findall(r"\b(10|[0-9])\s*(?:/\s*10)?\b", dictation)][:2]
    return {"techniques": [], "note": dictation.strip(), "pain_before": nums[0] if nums else None,
            "pain_after": nums[1] if len(nums) > 1 else None, "ai": False}


def draft_report(ctx: CrmContext, data: dict[str, Any]) -> str:
    text = _call(ctx, "Rédige un courrier de fin de prise en charge d'un kiné au médecin prescripteur : "
                      "motif, nombre de séances, évolution (douleur, mesures), état à la sortie, suite proposée. "
                      "Ton confraternel, 15 lignes maximum. Termine par « Confraternellement, [SIGNATURE] ».",
                 json.dumps(data, ensure_ascii=False, default=str)[:12000], max_tokens=900)
    if text:
        return text
    return (
        f"Cher confrère,\n\nVous m'avez adressé {data.get('patient', '[PATIENT]')} pour {data.get('title', '[MOTIF]')}. "
        f"{data.get('sessions_done', '[N]')} séances ont été réalisées. "
        f"Évolution de la douleur : {data.get('pain_first', '?')}/10 → {data.get('pain_last', '?')}/10.\n\n"
        "[ÉTAT À LA SORTIE ET SUITE PROPOSÉE]\n\nConfraternellement,\n[SIGNATURE]"
    )


def read_prescription(ctx: CrmContext, text: str) -> dict[str, Any]:
    """Extraction des champs d'une ordonnance à partir du texte (OCR fait côté client ou PDF texte)."""
    out = _call(ctx, "Extrais de cette ordonnance de kinésithérapie, en JSON : {\"prescriber\": \"\", \"rpps\": \"\", "
                     "\"date\": \"AAAA-MM-JJ\", \"sessions\": int|null, \"region\": \"\", \"at_home\": bool, \"title\": \"\"}. "
                     "Chaîne vide si absent.", text[:8000], max_tokens=300)
    if out:
        try:
            return {**json.loads(re.search(r"\{.*\}", out, re.S).group(0)), "ai": True}  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            pass
    sessions = re.search(r"(\d{1,2})\s*s[ée]ances", text, re.I)
    rpps = re.search(r"\b(\d{11})\b", text)
    d = re.search(r"(\d{2})[/.-](\d{2})[/.-](\d{4})", text)
    return {"prescriber": "", "rpps": rpps.group(1) if rpps else "", "date": f"{d.group(3)}-{d.group(2)}-{d.group(1)}" if d else "",
            "sessions": int(sessions.group(1)) if sessions else None, "region": "", "at_home": "domicile" in text.lower(),
            "title": "", "ai": False}


def categorize_transactions(ctx: CrmContext, labels: list[str], categories: list[str]) -> dict[str, str]:
    if not labels:
        return {}
    out = _call(ctx, "Classe chaque libellé bancaire d'un kiné libéral dans une des catégories données. "
                     "Réponds en JSON {\"libellé\": \"catégorie\"}. Catégorie vide si doute.",
                 json.dumps({"categories": categories, "libelles": labels[:80]}, ensure_ascii=False), max_tokens=1500)
    if not out:
        return {}
    try:
        obj = json.loads(re.search(r"\{.*\}", out, re.S).group(0))  # type: ignore[union-attr]
        return {k: v for k, v in obj.items() if v in categories}
    except Exception:  # noqa: BLE001
        return {}


def translate(ctx: CrmContext, text: str, language: str) -> str:
    if language in ("", "fr"):
        return text
    out = _call(ctx, f"Traduis ce message de cabinet de kiné en langue « {language} ». Réponds uniquement avec la traduction.",
                text[:3000], max_tokens=800)
    return out or text


def stats_answer(ctx: CrmContext, question: str, facts: dict[str, Any]) -> str:
    out = _call(ctx, "Tu réponds à une question du titulaire sur l'activité du cabinet, uniquement à partir des chiffres "
                     "fournis. Si la réponse n'est pas dans les chiffres, dis-le. 4 phrases maximum.",
                f"Question : {question}\n\nChiffres : {json.dumps(facts, ensure_ascii=False, default=str)[:12000]}",
                max_tokens=400)
    return out or "L'assistant n'est pas configuré (clé Anthropic manquante). Les chiffres détaillés sont affichés ci-dessus."

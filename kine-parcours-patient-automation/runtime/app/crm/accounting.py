"""Comptabilité libérale (BNC, déclaration 2035) : banque, catégories, rapprochement, justificatifs,
immobilisations, frais communs, synthèse annuelle, livre des recettes, export FEC.

Chaque kiné libéral a sa propre comptabilité : il ne voit que ses comptes. Le titulaire voit aussi les frais communs.
Rapprochement bancaire automatique : import CSV/OFX (l'agrégation bancaire en direct demande un prestataire agréé DSP2).
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import Field

from . import ai
from .context import CrmContext
from .db import insert, new_id, now_iso, update
from .routes_auth import Strict
from .security import Principal, require_roles

# catégorie → (ligne 2035, compte du plan comptable pour le FEC, libellé)
CATEGORIES: dict[str, tuple[str, str, str]] = {
    "honoraires": ("AA", "706000", "Honoraires encaissés"),
    "retrocessions_recues": ("AA", "706100", "Rétrocessions reçues"),
    "produits_financiers": ("AE", "768000", "Produits financiers"),
    "achats": ("BA", "601000", "Achats (consommables)"),
    "retrocessions_versees": ("BD", "622100", "Rétrocessions versées"),
    "loyer": ("BG", "613200", "Loyer et charges locatives"),
    "frais_communs_scm": ("BG", "614000", "Quote-part frais communs (SCM)"),
    "location_materiel": ("BG", "613500", "Location de matériel"),
    "entretien": ("BH", "615000", "Entretien et réparations"),
    "petit_materiel": ("BH", "606300", "Petit matériel et outillage"),
    "assurances": ("BH", "616000", "Assurances professionnelles"),
    "vehicule": ("BJ", "625100", "Frais de véhicule"),
    "deplacements": ("BJ", "625600", "Déplacements, repas"),
    "charges_sociales": ("BT", "646000", "Cotisations sociales obligatoires (URSSAF, CARPIMKO)"),
    "cotisations_facultatives": ("BT", "646100", "Cotisations facultatives (Madelin)"),
    "honoraires_tiers": ("BM", "622600", "Honoraires (comptable, avocat)"),
    "telecom": ("BM", "626000", "Téléphone, internet, logiciels"),
    "formation": ("BM", "618500", "Formation, congrès"),
    "cotisations_pro": ("BM", "628100", "Cotisations professionnelles (Ordre, syndicat, AGA)"),
    "frais_bancaires": ("BN", "627000", "Frais bancaires"),
    "taxes": ("BS", "635000", "Taxes (CFE…)"),
    "csg_deductible": ("BV", "646200", "CSG déductible"),
    "autres_frais": ("BM", "628000", "Autres frais de gestion"),
    "prelevement_perso": ("", "108000", "Prélèvement personnel (non déductible)"),
    "apport_perso": ("", "108000", "Apport personnel"),
    "virement_interne": ("", "580000", "Virement entre comptes"),
    "immobilisation": ("", "218000", "Achat d'immobilisation (amorti)"),
}
DEFAULT_RULES = [
    ("urssaf", "charges_sociales"), ("carpimko", "charges_sociales"), ("cpam", "honoraires"), ("caisse primaire", "honoraires"),
    ("harmonie", "honoraires"), ("mgen", "honoraires"), ("almerys", "honoraires"), ("viamedis", "honoraires"), ("sumup", "honoraires"),
    ("orange", "telecom"), ("free mobile", "telecom"), ("sfr", "telecom"), ("bouygues", "telecom"), ("ordre des masseurs", "cotisations_pro"),
    ("frais de tenue", "frais_bancaires"), ("cotisation carte", "frais_bancaires"), ("commission", "frais_bancaires"), ("dgfip", "taxes"),
    ("cfe", "taxes"), ("total energies", "vehicule"), ("esso", "vehicule"), ("sncf", "deplacements"), ("amazon", "achats"),
]


class AccountBody(Strict):
    label: str = Field(min_length=1, max_length=80)
    iban_last4: str = Field(default="", pattern=r"^\d{0,4}$")
    is_shared: bool = False
    owner_user_id: str | None = None


class TxPatch(Strict):
    category: str | None = Field(default=None, max_length=40)
    status: Literal["a_verifier", "valide"] | None = None
    receipt_doc_id: str | None = None
    note: str | None = Field(default=None, max_length=300)
    remember: bool = False


class RuleBody(Strict):
    pattern: str = Field(min_length=2, max_length=80)
    category: str = Field(max_length=40)


class AssetBody(Strict):
    label: str = Field(min_length=1, max_length=120)
    acquired_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    amount_cents: int = Field(ge=1, le=100_000_000)
    years: int = Field(default=5, ge=1, le=30)
    is_shared: bool = False


class SharedCostBody(Strict):
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    label: str = Field(min_length=1, max_length=120)
    amount_cents: int = Field(ge=1, le=100_000_000)


class MatchBody(Strict):
    invoice_ids: list[str] = Field(min_length=1, max_length=50)


def parse_amount(raw: str) -> int:
    s = raw.strip().replace("\u00a0", "").replace(" ", "").replace("€", "")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    else:
        s = s.replace(",", ".")
    if not re.fullmatch(r"[+-]?\d+(\.\d{1,2})?", s):
        raise ValueError(raw)
    return round(float(s) * 100)


def parse_date(raw: str) -> str:
    raw = raw.strip()
    for pat, order in ((r"(\d{2})/(\d{2})/(\d{4})", "dmy"), (r"(\d{4})-(\d{2})-(\d{2})", "ymd"), (r"(\d{2})-(\d{2})-(\d{4})", "dmy"),
                       (r"(\d{2})\.(\d{2})\.(\d{4})", "dmy"), (r"^(\d{4})(\d{2})(\d{2})", "ymd")):
        m = re.search(pat, raw)
        if m:
            a, b, c = m.groups()
            y, mo, d = (c, b, a) if order == "dmy" else (a, b, c)
            return date(int(y), int(mo), int(d)).isoformat()
    raise ValueError(raw)


def parse_csv(text: str) -> list[tuple[str, str, int]]:
    sample = text[:4000]
    delim = ";" if sample.count(";") >= sample.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        return []
    header = [h.strip().lower() for h in rows[0]]

    def find(*names: str) -> int | None:
        for i, h in enumerate(header):
            if any(n in h for n in names):
                return i
        return None

    i_date = find("date")
    i_label = find("libell", "label", "description", "intitul")
    i_amount = find("montant", "amount")
    i_debit, i_credit = find("débit", "debit"), find("crédit", "credit")
    body = rows[1:] if i_date is not None else rows
    if i_date is None:
        i_date, i_label, i_amount = 0, 1, 2
    out = []
    for r in body:
        try:
            d = parse_date(r[i_date])
            label = (r[i_label] if i_label is not None and i_label < len(r) else "").strip()
            if i_amount is not None and i_amount < len(r) and r[i_amount].strip():
                amt = parse_amount(r[i_amount])
            else:
                deb = parse_amount(r[i_debit]) if i_debit is not None and i_debit < len(r) and r[i_debit].strip() else 0
                cre = parse_amount(r[i_credit]) if i_credit is not None and i_credit < len(r) and r[i_credit].strip() else 0
                amt = cre - abs(deb)
            out.append((d, label[:200], amt))
        except (ValueError, IndexError):
            continue
    return out


def parse_ofx(text: str) -> list[tuple[str, str, int]]:
    out = []
    for block in re.findall(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|</BANKTRANLIST>)", text, re.S | re.I):
        def tag(name: str, block: str = block) -> str:
            m = re.search(rf"<{name}>([^<\r\n]*)", block, re.I)
            return m.group(1).strip() if m else ""
        try:
            label = " ".join(x for x in (tag("NAME"), tag("MEMO")) if x)
            out.append((parse_date(tag("DTPOSTED")[:8]), label[:200], parse_amount(tag("TRNAMT"))))
        except ValueError:
            continue
    return out


def amortization(asset: dict[str, Any], year: int) -> int:
    """Linéaire, prorata temporis au jour la première année."""
    start = date.fromisoformat(asset["acquired_on"])
    total, years = asset["amount_cents"], asset["years"]
    annual = total / years
    end_year = start.year + years
    if year < start.year or year > end_year:
        return 0
    first = annual * ((date(start.year, 12, 31) - start).days + 1) / 365
    if year == start.year:
        return round(first)
    if year < end_year:
        return round(annual)
    return round(total - first - annual * (years - 1))


def build_router(ctx: CrmContext) -> APIRouter:
    r = APIRouter()
    db = ctx.db

    def practitioner(p: Principal) -> None:
        require_roles(p, "titulaire", "kine", "remplacant")

    def account_or_404(aid: str, p: Principal) -> dict[str, Any]:
        acc = db.one("SELECT * FROM crm_bank_accounts WHERE id = ?", (aid,))
        if not acc or (acc["owner_user_id"] != p.id and not (acc["is_shared"] and p.role == "titulaire")):
            raise HTTPException(status_code=404, detail="Compte introuvable.")
        return acc

    def visible_accounts(p: Principal) -> list[dict[str, Any]]:
        if p.role == "titulaire":
            return db.all("SELECT * FROM crm_bank_accounts WHERE owner_user_id = ? OR is_shared = 1 ORDER BY label", (p.id,))
        return db.all("SELECT * FROM crm_bank_accounts WHERE owner_user_id = ? ORDER BY label", (p.id,))

    def categorize(owner: str, label: str) -> str:
        low = label.lower()
        for rule in db.all("SELECT pattern, category FROM crm_category_rules WHERE owner_user_id = ? OR owner_user_id IS NULL "
                           "ORDER BY owner_user_id IS NULL, length(pattern) DESC", (owner,)):
            if rule["pattern"].lower() in low:
                return rule["category"]
        return ""

    @r.get("/accounting/categories")
    def categories(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return {"items": [{"key": k, "line": v[0], "account": v[1], "label": v[2]} for k, v in CATEGORIES.items()]}

    @r.get("/accounting/accounts")
    def accounts(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        practitioner(p)
        items = visible_accounts(p)
        for a in items:
            a["balance_cents"] = db.scalar("SELECT COALESCE(SUM(amount_cents),0) FROM crm_bank_tx WHERE account_id = ?", (a["id"],))
            a["to_review"] = db.scalar("SELECT COUNT(*) FROM crm_bank_tx WHERE account_id = ? AND status = 'a_verifier'", (a["id"],))
        return {"items": items}

    @r.post("/accounting/accounts")
    def add_account(body: AccountBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        practitioner(p)
        if body.is_shared:
            require_roles(p, "titulaire")
        aid = new_id()
        with db.tx() as c:
            insert(c, "crm_bank_accounts", {"id": aid, "owner_user_id": None if body.is_shared else p.id, "is_shared": 1 if body.is_shared else 0,
                                            "label": body.label, "iban_last4": body.iban_last4, "created_at": now_iso()})
        ctx.audit(request, p, "compte_bancaire_ajoute", "bank_account", aid)
        return {"id": aid}

    @r.post("/accounting/accounts/{aid}/import")
    async def import_statement(aid: str, request: Request, file: UploadFile = File(...), p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        practitioner(p)
        acc = account_or_404(aid, p)
        raw = await file.read(5 * 1024 * 1024 + 1)
        if len(raw) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Relevé trop lourd (5 Mo maximum).")
        text = ""
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        name = (file.filename or "").lower()
        rows = parse_ofx(text) if ("<ofx>" in text.lower() or name.endswith((".ofx", ".qfx"))) else parse_csv(text)
        if not rows:
            raise HTTPException(status_code=422, detail="Aucune opération lue. Format attendu : CSV (date ; libellé ; montant) ou OFX.")
        owner = acc["owner_user_id"] or p.id
        seen: dict[str, int] = {}
        added, uncategorized = 0, []
        with db.tx() as c:
            for d, label, amt in rows:
                key = f"{d}|{label}|{amt}"
                seen[key] = seen.get(key, 0) + 1
                ref = hashlib.sha256(f"{key}|{seen[key]}".encode()).hexdigest()[:32]
                if c.execute("SELECT 1 FROM crm_bank_tx WHERE account_id = ? AND import_ref = ?", (aid, ref)).fetchone():
                    continue
                cat = categorize(owner, label)
                tid = new_id()
                insert(c, "crm_bank_tx", {"id": tid, "account_id": aid, "booked_on": d, "label": label, "amount_cents": amt,
                                          "category": cat, "category_source": "regle" if cat else "", "status": "a_verifier",
                                          "import_ref": ref, "created_at": now_iso()})
                if not cat:
                    uncategorized.append((tid, label))
                added += 1
        if uncategorized:
            guesses = ai.categorize_transactions(ctx, sorted({lbl for _, lbl in uncategorized}), list(CATEGORIES))
            with db.tx() as c:
                for tid, lbl in uncategorized:
                    if guesses.get(lbl):
                        c.execute("UPDATE crm_bank_tx SET category = ?, category_source = 'ia' WHERE id = ?", (guesses[lbl], tid))
        ctx.audit(request, p, "releve_importe", "bank_account", aid, f"n={added}")
        return {"imported": added, "skipped": len(rows) - added}

    @r.get("/accounting/transactions")
    def transactions(account_id: str = Query(default=""), status: str = Query(default=""), year: int = Query(default=0),
                     p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        practitioner(p)
        ids = [a["id"] for a in visible_accounts(p)] if not account_id else [account_or_404(account_id, p)["id"]]
        if not ids:
            return {"items": []}
        sql = f"SELECT t.*, b.label AS account_label FROM crm_bank_tx t JOIN crm_bank_accounts b ON b.id = t.account_id WHERE t.account_id IN ({','.join('?' for _ in ids)})"
        params: list[Any] = list(ids)
        if status:
            sql += " AND t.status = ?"
            params.append(status)
        if year:
            sql += " AND substr(t.booked_on,1,4) = ?"
            params.append(str(year))
        return {"items": db.all(sql + " ORDER BY t.booked_on DESC LIMIT 2000", params, ("matched_invoice_ids",))}

    def tx_or_404(tid: str, p: Principal) -> dict[str, Any]:
        t = db.one("SELECT * FROM crm_bank_tx WHERE id = ?", (tid,))
        if not t:
            raise HTTPException(status_code=404, detail="Opération introuvable.")
        account_or_404(t["account_id"], p)
        return t

    @r.patch("/accounting/transactions/{tid}")
    def patch_tx(tid: str, body: TxPatch, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        practitioner(p)
        t = tx_or_404(tid, p)
        if body.category is not None and body.category not in CATEGORIES and body.category != "":
            raise HTTPException(status_code=422, detail="Catégorie inconnue.")
        data = body.model_dump(exclude_unset=True, exclude={"remember"})
        if "category" in data:
            data["category_source"] = "manuel"
        with db.tx() as c:
            update(c, "crm_bank_tx", tid, data)
            if body.remember and body.category:
                words = re.sub(r"[\d/.\-*]+", " ", t["label"].lower()).split()
                pattern = " ".join(words[:3]).strip()
                if len(pattern) >= 3:
                    insert(c, "crm_category_rules", {"id": new_id(), "owner_user_id": p.id, "pattern": pattern, "category": body.category, "created_at": now_iso()})
        return {"ok": True}

    @r.post("/accounting/transactions/validate-all")
    def validate_all(account_id: str = Query(...), p: Principal = Depends(ctx.auth)) -> dict[str, int]:
        practitioner(p)
        account_or_404(account_id, p)
        n = db.execute("UPDATE crm_bank_tx SET status = 'valide' WHERE account_id = ? AND status = 'a_verifier' AND category != ''", (account_id,))
        return {"validated": n}

    @r.get("/accounting/transactions/{tid}/matches")
    def suggest_matches(tid: str, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        """Factures dont les paiements attendus correspondent au crédit (tolérance ±5 jours)."""
        practitioner(p)
        t = tx_or_404(tid, p)
        if t["amount_cents"] <= 0:
            return {"items": []}
        d = date.fromisoformat(t["booked_on"])
        rows = db.all("SELECT i.id, i.number, i.issued_on, i.total_cents, i.amo_cents, i.amc_cents, i.patient_cents, p.first_name, p.last_name, "
                      "(SELECT COALESCE(SUM(amount_cents),0) FROM crm_payments y WHERE y.invoice_id = i.id) AS paid_cents FROM crm_invoices i "
                      "LEFT JOIN crm_patients p ON p.id = i.patient_id WHERE i.kine_id = ? AND i.kind != 'avoir' AND i.status IN ('emise','partielle') "
                      "AND i.issued_on <= ? ORDER BY i.issued_on DESC LIMIT 200", (p.id, (d).isoformat()))
        exact = [x for x in rows if t["amount_cents"] in (x["amo_cents"], x["amc_cents"], x["total_cents"] - x["paid_cents"])]
        return {"items": exact or rows[:30]}

    @r.post("/accounting/transactions/{tid}/match")
    def match(tid: str, body: MatchBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        """Rapproche un virement (CPAM, mutuelle, patient) de factures : crée les paiements correspondants."""
        practitioner(p)
        t = tx_or_404(tid, p)
        remaining = t["amount_cents"]
        from .billing import refresh_status
        created = 0
        for iid in body.invoice_ids:
            inv = db.one("SELECT * FROM crm_invoices WHERE id = ? AND kine_id = ?", (iid, p.id))
            if not inv or remaining <= 0:
                continue
            paid = db.scalar("SELECT COALESCE(SUM(amount_cents),0) FROM crm_payments WHERE invoice_id = ?", (iid,))
            due = inv["total_cents"] - paid
            amt = min(due, remaining)
            if amt <= 0:
                continue
            label = t["label"].lower()
            payer = "amo" if any(k in label for k in ("cpam", "caisse primaire", "ameli")) else ("amc" if inv["amc_cents"] and amt == inv["amc_cents"] else "patient")
            with db.tx() as c:
                insert(c, "crm_payments", {"id": new_id(), "invoice_id": iid, "amount_cents": amt, "method": "virement" if payer == "patient" else payer,
                                           "payer": payer, "paid_on": t["booked_on"], "bank_tx_id": tid, "created_at": now_iso()})
            refresh_status(ctx, iid)
            remaining -= amt
            created += 1
        matched = list(set((db.one("SELECT matched_invoice_ids FROM crm_bank_tx WHERE id = ?", (tid,), ("matched_invoice_ids",)) or {}).get("matched_invoice_ids") or []) | set(body.invoice_ids))
        with db.tx() as c:
            update(c, "crm_bank_tx", tid, {"matched_invoice_ids": matched, "category": t["category"] or "honoraires", "status": "valide"})
        ctx.audit(request, p, "rapprochement", "bank_tx", tid, f"n={created}")
        return {"payments": created, "unallocated_cents": remaining}

    @r.get("/accounting/rules")
    def rules(p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        return {"items": db.all("SELECT * FROM crm_category_rules WHERE owner_user_id = ? OR owner_user_id IS NULL ORDER BY pattern", (p.id,))}

    @r.post("/accounting/rules")
    def add_rule(body: RuleBody, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        practitioner(p)
        if body.category not in CATEGORIES:
            raise HTTPException(status_code=422, detail="Catégorie inconnue.")
        rid = new_id()
        with db.tx() as c:
            insert(c, "crm_category_rules", {"id": rid, "owner_user_id": p.id, "pattern": body.pattern.lower(), "category": body.category, "created_at": now_iso()})
        return {"id": rid}

    @r.delete("/accounting/rules/{rid}")
    def del_rule(rid: str, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        db.execute("DELETE FROM crm_category_rules WHERE id = ? AND owner_user_id = ?", (rid, p.id))
        return {"ok": True}

    # ------------------------------------------------------------------ immobilisations
    @r.get("/accounting/assets")
    def assets(year: int = Query(default=0), p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        practitioner(p)
        y = year or ctx.today().year
        items = db.all("SELECT * FROM crm_assets WHERE owner_user_id = ? OR (is_shared = 1 AND ? = 'titulaire') ORDER BY acquired_on", (p.id, p.role))
        for a in items:
            a["amortization_year_cents"] = amortization(a, y)
            a["schedule"] = [{"year": yy, "cents": amortization(a, yy)} for yy in range(int(a["acquired_on"][:4]), int(a["acquired_on"][:4]) + a["years"] + 1) if amortization(a, yy)]
        return {"items": items, "year": y}

    @r.post("/accounting/assets")
    def add_asset(body: AssetBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        practitioner(p)
        if body.is_shared:
            require_roles(p, "titulaire")
        aid = new_id()
        with db.tx() as c:
            insert(c, "crm_assets", {"id": aid, "owner_user_id": None if body.is_shared else p.id, "is_shared": 1 if body.is_shared else 0,
                                     "label": body.label, "acquired_on": body.acquired_on, "amount_cents": body.amount_cents, "years": body.years,
                                     "created_at": now_iso()})
        ctx.audit(request, p, "immobilisation_ajoutee", "asset", aid)
        return {"id": aid}

    # ------------------------------------------------------------------ frais communs (SCM)
    def sharing_kines() -> list[dict[str, Any]]:
        return db.all("SELECT id, first_name, last_name FROM crm_users WHERE active = 1 AND role IN ('titulaire','kine')")

    @r.get("/accounting/shared-costs")
    def shared_costs(year: int = Query(default=0), p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        practitioner(p)
        y = str(year or ctx.today().year)
        items = db.all("SELECT * FROM crm_shared_costs WHERE substr(month,1,4) = ? ORDER BY month", (y,))
        kines = sharing_kines()
        shares = db.get_setting("scm_shares", {}) or {}
        total = sum(x["amount_cents"] for x in items)
        split = []
        for k in kines:
            pct = float(shares.get(k["id"], 100 / max(1, len(kines))))
            split.append({**k, "percent": round(pct, 2), "cents": round(total * pct / 100)})
        return {"items": items, "total_cents": total, "split": split}

    @r.post("/accounting/shared-costs")
    def add_shared_cost(body: SharedCostBody, request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, str]:
        require_roles(p, "titulaire")
        sid = new_id()
        with db.tx() as c:
            insert(c, "crm_shared_costs", {"id": sid, **body.model_dump(), "created_at": now_iso()})
        ctx.audit(request, p, "frais_commun_ajoute", "shared_cost", sid)
        return {"id": sid}

    @r.put("/accounting/shared-costs/shares")
    def set_shares(shares: dict[str, float], request: Request, p: Principal = Depends(ctx.auth)) -> dict[str, bool]:
        require_roles(p, "titulaire")
        if abs(sum(shares.values()) - 100) > 0.01 or any(v < 0 for v in shares.values()):
            raise HTTPException(status_code=422, detail="Les parts doivent totaliser 100 %.")
        db.set_setting("scm_shares", shares)
        ctx.audit(request, p, "repartition_scm", "settings", "scm_shares")
        return {"ok": True}

    # ------------------------------------------------------------------ synthèse annuelle (2035)
    def summary_for(user_id: str, year: int) -> dict[str, Any]:
        y = str(year)
        own_accounts = [a["id"] for a in db.all("SELECT id FROM crm_bank_accounts WHERE owner_user_id = ?", (user_id,))]
        by_cat: dict[str, int] = {}
        if own_accounts:
            marks = ",".join("?" for _ in own_accounts)
            for row in db.all(f"SELECT category, SUM(amount_cents) AS s FROM crm_bank_tx WHERE account_id IN ({marks}) AND substr(booked_on,1,4) = ? "
                              f"AND category != '' GROUP BY category", (*own_accounts, y)):
                by_cat[row["category"]] = row["s"]
        receipts_book = db.scalar("SELECT COALESCE(SUM(y.amount_cents),0) FROM crm_payments y JOIN crm_invoices i ON i.id = y.invoice_id "
                                  "WHERE i.kine_id = ? AND substr(y.paid_on,1,4) = ?", (user_id, y))
        shared = shared_costs(year, Principal(user={"id": user_id, "role": "kine", "first_name": "", "last_name": ""}, session_id="", csrf=""))
        my_share = next((s["cents"] for s in shared["split"] if s["id"] == user_id), 0)
        amort = sum(amortization(a, year) for a in db.all("SELECT * FROM crm_assets WHERE owner_user_id = ?", (user_id,)))
        lines: dict[str, int] = {}
        for cat, cents in by_cat.items():
            line = CATEGORIES.get(cat, ("", "", ""))[0]
            if line:
                lines[line] = lines.get(line, 0) + (cents if line.startswith("A") else -cents)
        if my_share and "frais_communs_scm" not in by_cat:
            lines["BG"] = lines.get("BG", 0) + my_share
        lines["CH"] = amort
        recettes = sum(v for k, v in lines.items() if k.startswith("A"))
        depenses = sum(v for k, v in lines.items() if k.startswith("B")) + amort
        return {"year": year, "by_category": by_cat, "lines_2035": lines, "recettes_cents": recettes, "depenses_cents": depenses,
                "benefice_cents": recettes - depenses, "livre_recettes_cents": receipts_book, "scm_share_cents": my_share,
                "amortissements_cents": amort,
                "to_review": db.scalar(f"SELECT COUNT(*) FROM crm_bank_tx WHERE account_id IN ({','.join('?' for _ in own_accounts) or 'NULL'}) "
                                       f"AND status = 'a_verifier'", own_accounts) if own_accounts else 0,
                "missing_receipts": db.scalar(f"SELECT COUNT(*) FROM crm_bank_tx WHERE account_id IN ({','.join('?' for _ in own_accounts) or 'NULL'}) "
                                              f"AND amount_cents < 0 AND receipt_doc_id IS NULL AND category NOT IN ('prelevement_perso','virement_interne','charges_sociales','frais_bancaires') "
                                              f"AND substr(booked_on,1,4) = ?", (*own_accounts, y)) if own_accounts else 0}

    @r.get("/accounting/summary")
    def summary(year: int = Query(default=0), p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        practitioner(p)
        return summary_for(p.id, year or ctx.today().year)

    @r.get("/accounting/receipts-book")
    def receipts_book(year: int = Query(default=0), p: Principal = Depends(ctx.auth)) -> dict[str, Any]:
        """Livre-journal des recettes (obligatoire en BNC)."""
        practitioner(p)
        y = str(year or ctx.today().year)
        rows = db.all("SELECT y.paid_on, y.amount_cents, y.method, y.payer, i.number, p.last_name, p.first_name FROM crm_payments y "
                      "JOIN crm_invoices i ON i.id = y.invoice_id LEFT JOIN crm_patients p ON p.id = i.patient_id "
                      "WHERE i.kine_id = ? AND substr(y.paid_on,1,4) = ? ORDER BY y.paid_on", (p.id, y))
        return {"items": rows, "total_cents": sum(x["amount_cents"] for x in rows)}

    @r.get("/accounting/fec", response_class=PlainTextResponse)
    def fec(request: Request, year: int = Query(...), p: Principal = Depends(ctx.auth)) -> PlainTextResponse:
        """Fichier des écritures comptables (format DGFiP, séparateur |) à partir des opérations validées."""
        practitioner(p)
        own = [a["id"] for a in db.all("SELECT id FROM crm_bank_accounts WHERE owner_user_id = ?", (p.id,))]
        head = "JournalCode|JournalLib|EcritureNum|EcritureDate|CompteNum|CompteLib|CompAuxNum|CompAuxLib|PieceRef|PieceDate|EcritureLib|Debit|Credit|EcritureLet|DateLet|ValidDate|Montantdevise|Idevise"
        lines = [head]
        if own:
            marks = ",".join("?" for _ in own)
            rows = db.all(f"SELECT * FROM crm_bank_tx WHERE account_id IN ({marks}) AND status = 'valide' AND substr(booked_on,1,4) = ? "
                          f"ORDER BY booked_on, id", (*own, str(year)))
            for n, t in enumerate(rows, 1):
                d = t["booked_on"].replace("-", "")
                acct, acct_lib = CATEGORIES.get(t["category"], ("", "471000", "Compte d'attente"))[1:]
                amt = f"{abs(t['amount_cents']) / 100:.2f}".replace(".", ",")
                lib = re.sub(r"[|\r\n]", " ", t["label"])[:100]
                num = f"BQ{year}{n:06d}"
                bank_d, bank_c = (amt, "0,00") if t["amount_cents"] > 0 else ("0,00", amt)
                lines.append(f"BQ|Banque|{num}|{d}|512000|Banque|||{t['id'][:12]}|{d}|{lib}|{bank_d}|{bank_c}|||{d}||")
                lines.append(f"BQ|Banque|{num}|{d}|{acct}|{acct_lib}|||{t['id'][:12]}|{d}|{lib}|{bank_c}|{bank_d}|||{d}||")
        ctx.audit(request, p, "export_fec", "accounting", str(year))
        kine = db.one("SELECT rpps FROM crm_users WHERE id = ?", (p.id,)) or {"rpps": ""}
        return PlainTextResponse("\r\n".join(lines) + "\r\n", headers={
            "Content-Disposition": f'attachment; filename="{kine["rpps"] or "FEC"}FEC{year}1231.txt"'})

    return r


def seed_rules(ctx: CrmContext) -> None:
    if ctx.db.scalar("SELECT COUNT(*) FROM crm_category_rules WHERE owner_user_id IS NULL"):
        return
    with ctx.db.tx() as c:
        for pattern, cat in DEFAULT_RULES:
            insert(c, "crm_category_rules", {"id": new_id(), "owner_user_id": None, "pattern": pattern, "category": cat, "created_at": now_iso()})

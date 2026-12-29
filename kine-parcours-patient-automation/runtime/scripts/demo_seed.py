#!/usr/bin/env python3
"""Remplit une base de DÉMO avec des comptes et des données factices (aucune vraie personne).

Utilisé par scripts/demo.sh. Ne jamais lancer sur la base de production : le script refuse si CRM_DEMO != 1.
Écrit belkhaan-admin/demo/acces.json (comptes, secrets 2FA de démo, liens) lu par la page http://localhost:5174/demo/
"""

from __future__ import annotations

import json
import os
import random
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if os.getenv("CRM_DEMO") != "1" or os.getenv("CRM_ENV", "development").lower() in ("prod", "production"):
    sys.exit("Refusé : ce script ne tourne qu'en mode démo (CRM_DEMO=1).")
os.environ["CRM_JOBS"] = "off"
os.environ["D360_API_KEY"] = ""  # pendant le remplissage, aucun envoi (le serveur de démo n'est pas encore lancé)
import logging  # noqa: E402

logging.basicConfig(level=logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)

from fastapi.testclient import TestClient  # noqa: E402

from app.crm.security import _totp_at  # noqa: E402
from app.main import app  # noqa: E402

TZ = ZoneInfo("Europe/Paris")
random.seed(42)
# En pré-prod, le mot de passe et l'emplacement du fichier d'accès sont fournis par le script d'installation.
PWD = os.environ.get("CRM_DEMO_PASSWORD") or "Demo-Belkhaan-2026!"
OUT = Path(os.environ.get("CRM_DEMO_OUT") or ROOT.parent.parent / "belkhaan-admin" / "demo" / "acces.json")
GATE_KEY = os.environ.get("CRM_GATE_DEVICE_KEY", "")
ACCOUNTS = [
    ("titulaire", "samir@demo.belkhaan.fr", "Samir", "Belkhaan", "#B4472A", "Sport, genou"),
    ("kine", "lea@demo.belkhaan.fr", "Léa", "Marchand", "#2E5A4C", "Pédiatrie, respiratoire"),
    ("kine", "hugo@demo.belkhaan.fr", "Hugo", "Perrin", "#D99A2B", "Dos, rachis"),
    ("remplacant", "julie@demo.belkhaan.fr", "Julie", "Renaud", "#5B6B8C", "Remplaçante"),
    ("secretariat", "ines@demo.belkhaan.fr", "Inès", "Garnier", "#6B635A", ""),
]
PATIENTS = [("Camille", "Durand"), ("Nora", "Lefèvre"), ("Thomas", "Bernard"), ("Yasmine", "Haddad"), ("Julien", "Moreau"), ("Sofia", "Lambert"),
            ("Malik", "Benali"), ("Chloé", "Rousseau"), ("Paul", "Girard"), ("Emma", "Fontaine"), ("Karim", "Mansouri"), ("Lucie", "Chevalier"),
            ("Antoine", "Faure"), ("Sarah", "Roche"), ("Hélène", "Vasseur"), ("Bastien", "Collin")]
TITLES = [("Entorse cheville droite", "Cheville"), ("Lombalgie chronique", "Lombaires"), ("Ligamentoplastie genou gauche (LCA)", "Genou"),
          ("Tendinopathie épaule droite", "Épaule"), ("Cervicalgie", "Cervical"), ("Rééducation après fracture du poignet", "Poignet")]


class Api:
    def __init__(self, client: TestClient) -> None:
        self.c = client
        self.csrf = ""

    def __call__(self, method: str, path: str, **kw):  # noqa: ANN204
        h = {"X-CSRF-Token": self.csrf} if self.csrf else {}
        r = self.c.request(method, "/admin/api/v2" + path, headers=h, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path} → {r.status_code} {r.text[:300]}")
        return r.json() if "json" in r.headers.get("content-type", "") else r.text


def login(client: TestClient, email: str, pwd: str, new_pwd: str | None) -> tuple[Api, str]:
    client.cookies.clear()
    a = Api(client)
    r = a("POST", "/auth/login", json={"email": email, "password": pwd})
    a.csrf = r["csrf"]
    secret = ""
    if r["mfa_setup_required"]:
        secret = a("GET", "/auth/totp/setup")["secret"]
        a("POST", "/auth/totp/enable", json={"code": _totp_at(secret, int(time.time() // 30))})
    if r["must_change_password"] and new_pwd:
        a("POST", "/auth/password", json={"current": pwd, "new": new_pwd})
    return a, secret


def main() -> None:
    db_path = Path(os.environ["SQLITE_PATH"])
    with TestClient(app) as client:
        admin, s_secret = login(client, ACCOUNTS[0][1], PWD, PWD)  # mot de passe de démo identique pour tous
        me = admin("GET", "/auth/me")["user"]["id"]
        admin("PATCH", f"/users/{me}", json={"color": ACCOUNTS[0][4], "rpps": "10000000001", "specialties": ACCOUNTS[0][5]})
        users = {"samir": me}
        secrets_ = {ACCOUNTS[0][1]: s_secret}
        temp: dict[str, str] = {}
        today = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
        for role, email, fn, ln, col, spec in ACCOUNTS[1:]:
            body = {"email": email, "first_name": fn, "last_name": ln, "role": role, "color": col, "specialties": spec}
            if role != "secretariat":
                body["rpps"] = f"1000000000{len(users) + 1}"
            if role == "remplacant":
                body |= {"access_start": (today - timedelta(days=7)).date().isoformat(), "access_end": (today + timedelta(days=60)).date().isoformat(), "replaces_user_id": me}
            r = admin("POST", "/users", json=body)
            users[fn.lower().replace("é", "e").replace("è", "e")] = r["id"]
            temp[email] = r["temporary_password"]
        for role, email, *_ in ACCOUNTS[1:]:
            a, sec = login(client, email, temp[email], PWD)
            secrets_[email] = sec
        # le titulaire se reconnecte (2FA déjà activée)
        client.cookies.clear()
        admin = Api(client)
        r = admin("POST", "/auth/login", json={"email": ACCOUNTS[0][1], "password": PWD})
        admin.csrf = r["csrf"]
        admin("POST", "/auth/mfa", json={"code": _totp_at(s_secret, int(time.time() // 30))})

        kines = [users["samir"], users["lea"], users["hugo"], users["julie"]]
        for k in kines:
            slots = [{"weekday": d, "start_time": "08:00", "end_time": "12:30"} for d in range(5)]
            slots += [{"weekday": d, "start_time": "13:30", "end_time": "19:30"} for d in range(5)]
            slots += [{"weekday": 5, "start_time": "09:00", "end_time": "12:00"}]
            admin("PUT", f"/users/{k}/schedules", json={"slots": slots})
        admin("POST", f"/users/{users['hugo']}/absences", json={"start_at": (today + timedelta(days=8)).strftime("%Y-%m-%dT08:00"),
                                                             "end_at": (today + timedelta(days=12)).strftime("%Y-%m-%dT20:00"), "reason": "Congés"})
        rooms = [admin("POST", "/rooms", json={"name": n, "kind": k})["id"] for n, k in (("Box 1", "box"), ("Box 2", "box"), ("Box 3", "box"), ("Plateau technique", "plateau"))]
        admin("POST", "/tariffs", json={"code": "AMK", "label": "Lettre clé AMK — VALEUR FICTIVE DE DÉMO", "amount_cents": 250, "valid_from": "2026-01-01", "source": "démo, à remplacer"})
        admin("POST", "/tariffs", json={"code": "IFD", "label": "Indemnité de déplacement — VALEUR FICTIVE", "amount_cents": 250, "valid_from": "2026-01-01", "source": "démo"})
        admin("PUT", "/settings/cabinet", json={"name": "Cabinet Belkhaan", "address": "12 rue de la Démo, 95100 Argenteuil (fictif)", "phone": "01 00 00 00 00",
                                                "email_from": "", "opening_hours": "Lundi au vendredi 8 h – 19 h 30, samedi 9 h – 12 h",
                                                "access_instructions": "Tapez le code puis # sur le clavier à droite de la porte. Salle d'attente au fond du couloir.",
                                                "wifi_info": "Belkhaan-Patients / mot de passe à l'accueil", "require_mfa": True, "code_lead_minutes": 30})
        motifs = {m["kind"]: m["id"] for m in admin("GET", "/motifs")["items"]}
        pr = [admin("POST", "/prescribers", json={"name": n, "rpps": r, "specialty": s, "email": "medecin@demo.invalid"})["id"]
              for n, r, s in (("Dr Martin Leroy", "10000000091", "Médecin généraliste"), ("Dr Anne Vidal", "10000000092", "Chirurgien orthopédiste"),
                              ("Dr Paul Nguyen", "10000000093", "Rhumatologue"))]
        proto = admin("POST", "/protocols", json={"name": "Ligamentoplastie LCA (DT4)", "region": "Genou", "weeks": 24, "milestones": [
            {"week": 1, "label": "Verrouillage actif, flexion 90°"}, {"week": 3, "label": "Marche sans cannes"}, {"week": 6, "label": "Vélo, proprioception"},
            {"week": 12, "label": "Course dans l'axe"}, {"week": 24, "label": "Reprise du sport pivot (tests)"}]})["id"]

        patients = []
        for i, (fn, ln) in enumerate(PATIENTS):
            ref = kines[i % 3]
            phone = f"06{12000000 + i * 1111111:08d}"[:10]
            body = {"first_name": fn, "last_name": ln, "phone": phone, "email": f"{fn.lower()}.{ln.lower()}@patient.demo".replace("é", "e").replace("è", "e").replace("ç", "c"),
                    "birth_date": f"{1955 + i * 3}-{1 + i % 12:02d}-{10 + i % 18}", "referent_id": ref, "origin": random.choice(["doctolib", "medecin", "bouche_a_oreille", "google", "site"]),
                    "tags": random.choice([["sportif"], ["post-op"], [], ["lombalgie"], ["senior"]]), "mutuelle": "Mutuelle Démo", "mutuelle_number": f"MD{100000 + i}",
                    "nir": f"{1 + i % 2}{60 + i:02d}{1 + i % 12:02d}75{100 + i:03d}{200 + i:03d}{10 + i:02d}", "data_consent": i % 5 != 0,
                    "contraindications": "Sous anticoagulants" if i == 2 else ("Ostéoporose" if i == 14 else ""), "marketing_opt_in": i % 2 == 0,
                    "language": "en" if i == 15 else "fr"}
            pid = admin("POST", "/patients", json=body)["id"]
            t, region = TITLES[i % len(TITLES)]
            ep = admin("POST", "/episodes", json={"patient_id": pid, "kine_id": ref, "title": t, "region": region, "kind": "acces_direct" if i == 5 else "prescription",
                                                  "prescriber_id": None if i == 5 else pr[i % 3], "prescription_date": (today - timedelta(days=30)).date().isoformat(),
                                                  "sessions_prescribed": 8 if i == 5 else (10 if i % 3 else 15), "protocol_id": proto if region == "Genou" else None,
                                                  "protocol_start": (today - timedelta(days=20)).date().isoformat() if region == "Genou" else ""})["id"]
            patients.append({"id": pid, "first_name": fn, "last_name": ln, "phone": phone, "ref": ref, "episode": ep})

        # Séances passées (faites, avec notes) + quelques absences
        for i, p in enumerate(patients):
            for k in range(3 + i % 5):
                st = today - timedelta(days=2 + k * 3) + timedelta(hours=8 + (i * 7 + k) % 10, minutes=30 * (i % 2))
                if st.weekday() > 4:
                    continue
                r = admin("POST", "/appointments", json={"patient_id": p["id"], "kine_id": p["ref"], "episode_id": p["episode"], "motif_id": motifs["seance"],
                                                         "room_id": rooms[i % 3], "start_at": st.isoformat(), "duration_min": 30, "force": True, "notify_patient": False})
                aid = r["ids"][0]
                if k == 2 and i % 6 == 0:
                    admin("POST", f"/appointments/{aid}/status", json={"status": "no_show"})
                    continue
                for s in ("arrived", "in_session", "done"):
                    admin("POST", f"/appointments/{aid}/status", json={"status": s})
                pb = max(1, 7 - k + i % 3)
                admin("POST", "/treatments", json={"appointment_id": aid, "patient_id": p["id"], "pain_before": pb, "pain_after": max(0, pb - 2),
                                                   "techniques": random.sample(["Mobilisation active", "Renforcement", "Proprioception", "Massage", "Étirements"], 2),
                                                   "note": "Amplitude en progrès, bonne tolérance. Exercices à domicile revus.", "measures": {"Flexion (°)": 90 + k * 8},
                                                   "validate_now": k > 0})

        # Aujourd'hui (Samir surtout, pour « Ma journée »)
        plan = [(8, 0, "samir", 0, "done"), (8, 30, "samir", 3, "done"), (9, 0, "samir", 6, "done"), (9, 30, "samir", 9, "in_session"), (10, 0, "samir", 12, "arrived"),
                (10, 30, "samir", 15, "booked"), (11, 0, "samir", 1, "booked"), (11, 30, "samir", 4, "confirmed"), (14, 0, "samir", 7, "booked"),
                (14, 30, "samir", 10, "booked"), (15, 0, "samir", 13, "booked"), (16, 0, "samir", 2, "booked"), (17, 0, "samir", 5, "booked"), (18, 0, "samir", 8, "booked"),
                (8, 30, "lea", 1, "done"), (9, 30, "lea", 4, "arrived"), (10, 30, "lea", 7, "booked"), (14, 0, "lea", 10, "booked"), (16, 0, "lea", 13, "booked"),
                (9, 0, "hugo", 2, "done"), (11, 0, "hugo", 5, "booked"), (15, 30, "hugo", 8, "booked"), (17, 30, "hugo", 11, "booked")]
        today_ids = {}
        for h, m, k, pi, status in plan:
            p = patients[pi]
            st = today.replace(hour=h, minute=m)
            aid = admin("POST", "/appointments", json={"patient_id": p["id"], "kine_id": users[k], "episode_id": p["episode"],
                                                       "motif_id": motifs["bilan" if pi == 13 else "seance"], "room_id": rooms[{"samir": 0, "lea": 1, "hugo": 2}[k]],
                                                       "start_at": st.isoformat(), "duration_min": 45 if pi == 13 else 30, "force": True, "notify_patient": False})["ids"][0]
            today_ids[(h, m, k)] = aid
            for s in {"done": ["arrived", "in_session", "done"], "in_session": ["arrived", "in_session"], "arrived": ["arrived"], "confirmed": ["confirmed"], "booked": []}[status]:
                admin("POST", f"/appointments/{aid}/status", json={"status": s})
        # Rendez-vous imminents pour tester la porte (le code part 30 min avant)
        soon = datetime.now(TZ) + timedelta(minutes=20)
        soon = soon.replace(minute=soon.minute - soon.minute % 5, second=0, microsecond=0)
        for delta, pi in ((0, 3), (35, 11)):
            p = patients[pi]
            admin("POST", "/appointments", json={"patient_id": p["id"], "kine_id": users["samir"], "episode_id": p["episode"], "motif_id": motifs["seance"],
                                                  "room_id": rooms[0], "start_at": (soon + timedelta(minutes=delta)).isoformat(), "duration_min": 30, "force": True,
                                                  "notify_patient": False})
        # Atelier de groupe demain
        tomorrow = today + timedelta(days=1)
        if tomorrow.weekday() < 5:
            atelier = admin("POST", "/appointments", json={"kine_id": users["hugo"], "motif_id": motifs["atelier"], "room_id": rooms[3], "title": "Atelier dos",
                                                           "start_at": tomorrow.replace(hour=18).isoformat(), "duration_min": 60, "force": True})["ids"][0]
            for p in patients[:4]:
                admin("POST", f"/appointments/{atelier}/participants", json={"patient_id": p["id"]})
        # Séance à domicile
        admin("POST", "/appointments", json={"patient_id": patients[14]["id"], "kine_id": users["lea"], "motif_id": motifs["domicile"], "home_address": "3 allée des Tilleuls (fictif)",
                                              "start_at": (today + timedelta(days=2)).replace(hour=12).isoformat(), "duration_min": 45, "force": True, "notify_patient": False})
        # Semaine à venir, avec une série
        for d in range(1, 12):
            day = today + timedelta(days=d)
            if day.weekday() > 4:
                continue
            for k in kines[:3]:
                for slot in random.sample(range(8, 19), 5):
                    if slot == 12 or slot == 13:
                        continue
                    p = random.choice(patients)
                    try:
                        admin("POST", "/appointments", json={"patient_id": p["id"], "kine_id": k, "episode_id": p["episode"], "motif_id": motifs["seance"],
                                                              "start_at": day.replace(hour=slot, minute=random.choice([0, 30])).isoformat(), "duration_min": 30, "notify_patient": False})
                    except RuntimeError:
                        pass
        admin("POST", "/appointments", json={"patient_id": patients[2]["id"], "kine_id": users["samir"], "episode_id": patients[2]["episode"], "motif_id": motifs["postop"],
                                              "start_at": (today + timedelta(days=14)).replace(hour=9).isoformat(), "duration_min": 45, "notify_patient": False, "force": True,
                                              "repeat": {"weekdays": [0, 3], "count": 8}})
        # Liste d'attente
        for p in patients[5:8]:
            admin("POST", "/waitlist", json={"patient_id": p["id"], "preferences": random.choice(["Plutôt le matin", "Après 17 h", "Pas le mercredi"])})

        # Exercices + programmes
        ex = []
        for t, reg, ins, eq in (("Pont fessier", "Rachis lombaire", "Allongé sur le dos, genoux pliés : montez le bassin en serrant les fessiers, tenez 3 s, redescendez lentement.", ""),
                                ("Gainage latéral", "Rachis lombaire", "Sur le côté, en appui sur l'avant-bras, corps bien aligné. Tenez sans creuser le dos.", "Tapis"),
                                ("Chaise contre le mur", "Genou", "Dos au mur, descendez jusqu'à 60° de flexion et tenez 20 s.", ""),
                                ("Rotation externe à l'élastique", "Épaule", "Coude collé au corps, écartez la main vers l'extérieur sans hausser l'épaule.", "Élastique"),
                                ("Équilibre sur une jambe", "Cheville et pied", "Tenez 30 s sur une jambe, yeux ouverts puis fermés.", ""),
                                ("Mobilisation cervicale douce", "Rachis cervical", "Tournez lentement la tête à droite puis à gauche, sans forcer.", "")):
            e = admin("POST", "/exercises", json={"title": t, "region": reg, "instructions": ins, "level": 2, "duration_s": 45, "equipment": eq})["id"]
            if t != "Mobilisation cervicale douce":
                admin("POST", f"/exercises/{e}/validate")
            ex.append(e)
        progs = {}
        for pi, items in ((2, [2, 0, 4]), (1, [0, 1]), (3, [3])):
            g = admin("POST", "/programs", json={"patient_id": patients[pi]["id"], "name": "Programme maison", "pain_alert_threshold": 6,
                                                 "items": [{"exercise_id": ex[x], "sets": 3, "reps": "12"} for x in items]})["id"]
            progs[pi] = g
            admin("POST", f"/programs/{g}/send")

        # Facturation : quelques factures, paiements, un avoir
        tb = admin("GET", "/billing/to-bill")["items"]
        groups: dict[tuple[str, str], list[str]] = {}
        for x in tb:
            groups.setdefault((x["patient_id"], x["kine_id"]), []).append(x["id"])
        inv_ids = []
        for i, ids in enumerate(list(groups.values())[:10]):
            inv = admin("POST", "/invoices/from-appointments", json={"appointment_ids": ids[:3], "code": "AMK", "coef": 7.5})
            if isinstance(inv, dict) and inv.get("id"):
                inv_ids.append(inv)
                if i % 3 != 2:
                    admin("POST", f"/invoices/{inv['id']}/payments", json={"amount_cents": inv["amo_cents"], "method": "amo", "payer": "amo", "paid_on": today.date().isoformat()})
        if inv_ids:
            admin("POST", f"/invoices/{inv_ids[-1]['id']}/credit", json={"reason": "Erreur de cotation (démo)"})
        admin("POST", "/packages", json={"patient_id": patients[0]["id"], "label": "Forfait 10 séances de remise en forme", "total_sessions": 10, "price_cents": 40000})
        ct = admin("POST", "/contracts", json={"kind": "remplacement", "titulaire_id": me, "other_id": users["julie"], "start_on": (today - timedelta(days=7)).date().isoformat(),
                                                "end_on": (today + timedelta(days=60)).date().isoformat(), "retro_percent": 25})

        # Comptabilité : compte + relevé CSV fictif
        acc = admin("POST", "/accounting/accounts", json={"label": "Compte pro (démo)", "iban_last4": "0042"})["id"]
        lines = ["Date;Libellé;Montant"]
        for d in range(1, 60, 3):
            day = (today - timedelta(days=d)).strftime("%d/%m/%Y")
            lines.append(f"{day};VIR CPAM 95 REMBOURSEMENT;{random.randint(300, 1500)},{random.randint(10, 99)}")
            if d % 9 == 1:
                lines.append(f"{day};VIR HARMONIE MUTUELLE;{random.randint(50, 400)},00")
        lines += [f"{(today - timedelta(days=5)).strftime('%d/%m/%Y')};PRLV URSSAF;-830,00", f"{(today - timedelta(days=6)).strftime('%d/%m/%Y')};PRLV CARPIMKO;-412,50",
                  f"{(today - timedelta(days=8)).strftime('%d/%m/%Y')};PRLV ORANGE PRO;-49,99", f"{(today - timedelta(days=10)).strftime('%d/%m/%Y')};CB AMAZON ELECTRODES;-64,90",
                  f"{(today - timedelta(days=12)).strftime('%d/%m/%Y')};VIR LOYER CABINET;-950,00", f"{(today - timedelta(days=14)).strftime('%d/%m/%Y')};CB TOTAL ENERGIES;-72,30",
                  f"{(today - timedelta(days=15)).strftime('%d/%m/%Y')};FRAIS TENUE DE COMPTE;-9,50", f"{(today - timedelta(days=18)).strftime('%d/%m/%Y')};CB FORMATION KINE CONGRES;-280,00"]
        admin("POST", f"/accounting/accounts/{acc}/import", files={"file": ("releve-demo.csv", "\n".join(lines).encode(), "text/csv")})
        admin("POST", "/accounting/assets", json={"label": "Table électrique (démo)", "acquired_on": f"{today.year}-03-15", "amount_cents": 280000, "years": 7})
        for mo in range(1, today.month + 1):
            admin("POST", "/accounting/shared-costs", json={"month": f"{today.year}-{mo:02d}", "label": "Loyer et charges du cabinet", "amount_cents": 240000})

        # Tâches, stock, matériel, réponses types
        admin("POST", "/tasks", json={"title": "Rappeler le Dr Leroy au sujet de Thomas Bernard", "assignee_id": me, "due_on": today.date().isoformat()})
        admin("POST", "/tasks", json={"title": "Commander des électrodes", "due_on": (today - timedelta(days=1)).date().isoformat()})
        admin("POST", "/stock", json={"name": "Électrodes adhésives", "quantity": 4, "threshold": 10, "unit": "sachets"})
        admin("POST", "/stock", json={"name": "Huile de massage", "quantity": 12, "threshold": 3, "unit": "flacons"})
        admin("POST", "/equipment", json={"name": "Appareil d'électrothérapie", "room_id": rooms[3], "next_check_on": (today + timedelta(days=5)).date().isoformat()})
        display = admin("POST", "/display-token")["token"]

    # ---- Données « serveur WhatsApp » (dossiers, messages, statuts) écrites directement ----
    db = sqlite3.connect(db_path)
    now_utc = datetime.now(ZoneInfo("UTC"))
    for p in patients:
        nxt = db.execute("SELECT start_at FROM crm_appointments WHERE patient_id = ? AND start_at > ? AND status IN ('booked','confirmed') ORDER BY start_at LIMIT 1",
                         (p["id"], datetime.now(TZ).isoformat())).fetchone()
        d, t = (nxt[0][:10], nxt[0][11:16]) if nxt else ("", "")
        db.execute("INSERT OR IGNORE INTO dossiers(patient_id, patient_phone, patient_first_name, patient_last_name, patient_name, whatsapp_opt_in, welcome_sent, "
                   "appointment_id, appointment_date, appointment_time, praticien_name, statut, confirmation_sent, created_at, updated_at) VALUES (?,?,?,?,?,1,1,?,?,?,?,?,1,?,?)",
                   (p["id"], "+33" + p["phone"][1:], p["first_name"], p["last_name"], f"{p['first_name']} {p['last_name']}", f"DEMO-{p['id'][:8]}", d, t,
                    "M. Belkhaan", "actif", now_utc.isoformat(), now_utc.isoformat()))
    db.execute("UPDATE crm_appointments SET confirmation_sent_at = created_at, confirmation_channel = 'whatsapp' WHERE status != 'cancelled' AND rowid % 5 != 0")
    db.execute("UPDATE crm_appointments SET source = 'doctolib' WHERE rowid % 4 = 0 AND source = 'crm'")
    cancel_id = today_ids[(16, 0, "samir")]
    db.execute("UPDATE crm_appointments SET cancel_requested_at = ?, cancel_request_message = 'Bonjour, je ne pourrai pas venir cet après-midi, je dois annuler.', "
               "cancel_request_email_sent = 1 WHERE id = ?", (now_utc.isoformat(), cancel_id))
    cancelled = today_ids[(17, 0, "samir")]
    db.execute("UPDATE crm_appointments SET status = 'cancelled', cancelled_at = ?, cancelled_source = 'doctolib', cancelled_reason = 'Annulé sur Doctolib' WHERE id = ?",
               (now_utc.isoformat(), cancelled))
    users_admin = [r[0] for r in db.execute("SELECT id FROM crm_users WHERE role IN ('titulaire','secretariat')")]

    def notif(uid: str, kind: str, text: str, link: str) -> None:
        db.execute("INSERT INTO crm_notifications(id, user_id, kind, text, link, read, created_at) VALUES (hex(randomblob(16)),?,?,?,?,0,?)",
                   (uid, kind, text, link, now_utc.isoformat()))

    p2, p13 = patients[2], patients[13]
    for uid in users_admin:
        notif(uid, "annulation_demande", f"{p2['first_name']} {p2['last_name']} veut annuler son rendez-vous d'aujourd'hui à 16 h 00. Message : « je ne pourrai pas venir ». "
              "E-mail envoyé au cabinet. Annulez puis envoyez la confirmation depuis la fiche (jamais automatique).", f"/agenda?rdv={cancel_id}")
    notif(users["samir"], "annulation", f"{p13['first_name']} {p13['last_name']} : rendez-vous de 17 h 00 annulé sur Doctolib. Confirmation d'annulation non envoyée.", f"/agenda?rdv={cancelled}")
    notif(users["samir"], "douleur", f"{p2['first_name']} {p2['last_name']} signale une douleur de 7/10 pendant ses exercices.", f"/patients/{p2['id']}")

    def msg(p: dict, direction: str, author: str, body: str, minutes: int) -> None:
        phone = "+33" + p["phone"][1:]
        db.execute("INSERT INTO crm_messages(id, phone, patient_id, direction, author, channel, body, status, created_at) VALUES (hex(randomblob(16)),?,?,?,?,?,?,?,?)",
                   (phone, p["id"], direction, author, "whatsapp", body, "envoye", (now_utc - timedelta(minutes=minutes)).isoformat()))
        db.execute("INSERT OR IGNORE INTO crm_conversations(phone, patient_id) VALUES (?, ?)", (phone, p["id"]))

    msg(p2, "in", "patient", "Bonjour, mon genou est gonflé et chaud depuis hier soir, c'est normal ?", 95)
    msg(p2, "out", "bot", "Bonjour, je transmets tout de suite à votre kiné, qui vous répond rapidement. Si la douleur devient forte ou avec de la fièvre, appelez le 15.", 94)
    msg(p2, "in", "patient", "D'accord merci. Je viens quand même cet après-midi ? En fait je préfère annuler.", 40)
    msg(patients[0], "in", "patient", "Merci pour la séance ! À jeudi.", 300)
    msg(patients[0], "out", "bot", "Avec plaisir, à jeudi !", 299)
    msg(patients[15], "in", "patient", "Hello, can I bring my MRI to the next session?", 20)
    msg(patients[7], "in", "patient", "Bonjour, voici mon ordonnance.", 180)
    db.execute("INSERT INTO crm_escalations(id, phone, patient_id, level, reason, status, assigned_to, due_at, opened_at) VALUES (hex(randomblob(16)),?,?,?,?,?,?,?,?)",
               ("+33" + p2["phone"][1:], p2["id"], "urgent", "Genou gonflé et chaud après ligamentoplastie", "ouverte", users["samir"],
                (datetime.now(TZ) + timedelta(minutes=45)).isoformat(), now_utc.isoformat()))
    for d in range(6):
        day = (datetime.now(TZ) - timedelta(days=d)).date().isoformat()
        if d % 3 != 2:
            db.execute("INSERT INTO crm_exercise_logs(id, program_id, patient_id, logged_on, completed, pain, comment, created_at) VALUES (hex(randomblob(16)),?,?,?,1,?,?,?)",
                       (progs[2], p2["id"], day, 7 if d == 0 else 4, "Un peu douloureux à la fin" if d == 0 else "", now_utc.isoformat()))
    db.execute("INSERT INTO crm_reviews(id, patient_id, score, comment, created_at) VALUES (hex(randomblob(16)),?,5,'Équipe au top, très à l''écoute.',?)", (patients[0]["id"], now_utc.isoformat()))
    db.execute("INSERT INTO crm_reviews(id, patient_id, score, comment, created_at) VALUES (hex(randomblob(16)),?,4,'Bien, un peu d''attente.',?)", (patients[1]["id"], now_utc.isoformat()))
    db.commit()
    db.close()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "generated_at": datetime.now(TZ).isoformat(),
        "password": PWD,
        "accounts": [{"role": role, "email": email, "name": f"{fn} {ln}", "totp_secret": secrets_.get(email, "")} for role, email, fn, ln, _, _ in ACCOUNTS],
        "patients": [{"name": f"{p['first_name']} {p['last_name']}", "phone": p["phone"], "id": p["id"]} for p in patients],
        "patient_otp": os.environ.get("CRM_DEMO_OTP", ""),
        "display_token": display,
        "gate_key": GATE_KEY,
        "cancel_request_appointment": cancel_id,
    }, ensure_ascii=False, indent=2))
    print(f"Démo prête : {len(patients)} patients, {len(ACCOUNTS)} comptes. Accès : {OUT}")


if __name__ == "__main__":
    main()

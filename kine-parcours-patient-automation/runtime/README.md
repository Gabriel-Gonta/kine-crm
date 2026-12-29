# Full-code WhatsApp runtime (FastAPI)

Ce dossier remplace **Make** pour le cœur **entrant WhatsApp → réponses** : webhook **360dialog** (format Meta Cloud API), logique **RGPD / accueil / intentions / messages** lue depuis `automation-core/config/*.txt`, stockage **SQLite** (`data/cabinet.db`).

## Limites importantes (à lire)

### WhatsApp « compte perso »

**Il n’existe pas d’API officielle** pour automatiser l’envoi depuis un compte WhatsApp **grand public** comme un humain sur son téléphone. Les bibliothèques non officielles (Baileys, etc.) **contreviennent aux conditions d’utilisation** de WhatsApp, exposent à des **bannissements**, et sont **inadaptées** à un cabinet (RGPD, preuve, fiabilité).

**Ce service utilise uniquement l’API WhatsApp Business (Cloud)** : aujourd’hui via **360dialog** (sandbox `+1` ou plus tard WABA `+33`). C’est la voie **supportée** en production.

### Contrôle documentaire (Sonnet)

Les messages **image** / **document** WhatsApp sont analysés via **Claude Sonnet** dans le webhook (`document_service.py`) : relances PDF 12.4/12.5, e-mails patient 12.18 et alertes cabinet 12.19/12.20, synthèse dossier e-mail cabinet.

### Patient sans réponse

Worker cron `python3 -m app.workers.no_response` (voir `deploy/crontab.example`) : SMS + alerte cabinet si pas de réponse après relance (policy `no-response-policy.json`).

La **détection des nouveaux RDV** se fait par **scan de l’agenda Doctolib Pro** (`python -m app.workers.scan_doctolib_agenda`, cron toutes les 5 min) : ouverture des fiches → téléphone → confirmation WhatsApp. Le premier run enregistre une **baseline** sans envoyer de messages.

Le worker IMAP (`imap_doctolib`) et `POST /internal/doctolib-email` restent disponibles en secours, mais ne sont plus le chemin principal (les mails Doctolib n’incluent souvent pas le téléphone).

**Rappels J-1 / H-2**, **post-consultation**, **SMS fallback Brevo** : `app/workers/reminders.py`, `post_consult.py` — planifier avec **cron** (voir `deploy/crontab.example`).

---

## Prérequis VPS

- Python **3.11+**
- Un domaine ou sous-domaine en **HTTPS** (reverse proxy **Caddy** ou **nginx** + cert Let’s Encrypt) pointant vers ce service.
- Variables d’environnement (voir `.env.example`).

---

## Installation

Déploiement **automatisé sur Ubuntu (OVH)** : après avoir cloné le dépôt sur le VPS et pointé le DNS `A` vers l’IP du VPS, voir **`deploy/bootstrap_vps.sh`** (nginx, TLS certbot, systemd, UFW).  
**Mises à jour du code** depuis ton Mac : **`deploy/deploy_prod.sh`** (rsync + `pip` + `systemctl restart cabinet-runtime`).

```bash
cd kine-parcours-patient-automation/runtime
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# éditer .env : D360_API_KEY, optionnel ANTHROPIC_API_KEY / INTENT_CLASSIFIER=claude
```

### Créer au moins un dossier patient (SQLite)

Après un premier démarrage (pour créer `data/`), insère une ligne **avec le même format** que ton numéro test (ex. `+33600000000`) :

```bash
sqlite3 data/cabinet.db "INSERT OR REPLACE INTO dossiers (
  patient_id, patient_phone, whatsapp_opt_in, welcome_sent,
  created_at, updated_at
) VALUES (
  'seed-001', '+33600000000', 1, 0,
  datetime('now'), datetime('now')
);"
```

`welcome_sent=0` déclenche le message d’accueil **12.1** au premier message.

---

## Lancer le serveur

```bash
cd kine-parcours-patient-automation/runtime
source .venv/bin/activate
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

Endpoint :

- `GET /healthz` — sonde.
- `POST /webhooks/360dialog` — URL à configurer chez **360dialog** (Channel Webhook).
- `POST /internal/doctolib-email` — JSON `{"subject":"...","body":"..."}` : branche **confirmation** Doctolib → SQLite + message `wa-confirmation-rdv-message.txt` via **360dialog**. Si `WEBHOOK_SECRET` est défini dans `.env`, envoyer l’en-tête **`X-Webhook-Secret`** (obligatoire pour cette route ; **pas** utilisé par 360dialog sur `/webhooks/360dialog`).

**Webhook 360dialog** : ne pas compter sur un secret partagé côté app (la plateforme ne l’envoie pas) ; HTTPS + pare-feu / allowlist au proxy si besoin.

---

## 360dialog : quoi mettre à jour

1. **Hub 360dialog** → canal WhatsApp (sandbox ou prod) → **Channel Webhook**  
   - Mettre : `https://TON_DOMAINE/webhooks/360dialog`  
   - **Supprimer** l’URL Make (`hook.eu1.make.com/...`) pour ce canal.
2. Garder la même **`D360-API-KEY`** dans `.env` que celle utilisée pour les **POST** `/messages`.

---

## Make : quoi faire

| Action | Détail |
|--------|--------|
| **Désactiver** | Scénarios **WA-Dispatcher**, **WA-Confirmation-RDV**, et tout scénario qui dupliquait ces flux. |
| **Ne plus appeler** | Webhooks / modules HTTP qui pointaient vers 360dialog pour le même numéro. |
| **Conserver (temporaire)** | Scénarios **non** couverts par le runtime (rappels, SMS, Sonnet docs) **jusqu’à migration** — puis les couper aussi. |
| **Données** | Si tu restes sur **Google Sheets** en parallèle, le runtime **SQLite** est séparé : soit tu **synchronises** plus tard (export / API Sheets), soit tu considères SQLite comme **source de vérité** pour la phase code-only. |

---

## Meta / WABA

Quand le compte pro sera OK : **même code** ; tu changes **clé API** + **numéro de canal** côté 360dialog et les **templates** si la politique Meta l’exige (remplacer `type: text` par `template` dans `d360.py`).

---

## Fichiers utiles

| Fichier | Rôle |
|---------|------|
| `app/main.py` | FastAPI, routes (360dialog + Doctolib interne) |
| `app/doctolib_service.py` | E-mail confirmation → dossier + WA 360dialog |
| `app/dispatcher_service.py` | Orchestration métier |
| `app/wa_parser.py` | Extraction message Meta |
| `app/d360.py` | Envoi sortant |
| `app/claude.py` | Classification (heuristique ou Claude) |
| `app/store.py` | SQLite `dossiers` + `logs` |
| `../automation-core/config/` | Textes PDF / FAQ (déjà versionnés) |

---

## Prochaines étapes de développement (recommandé)

1. **Worker Doctolib** : poller IMAP (ou autre) et `POST` chaque mail pertinent vers `/internal/doctolib-email`.  
2. **Cron rappels** : réutiliser `handle_rappels.py` + envoi `d360.send_text_message`.  
3. **Sync Sheets** (optionnel) : service account Google + écriture miroir des tables.  
4. **systemd** : `ExecStart=.../uvicorn app.main:app --host 127.0.0.1 --port 8080` derrière nginx.

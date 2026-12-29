# CRM — Cabinet Belkhaan

Logiciel tout-en-un d'un cabinet de kinésithérapie à plusieurs kinés : agenda partagé, dossiers patients et suivi clinique,
messagerie WhatsApp avec résumés et escalades, porte à code, exercices, facturation et comptabilité, espace patient.

| Dossier | Contenu |
|---|---|
| `kine-parcours-patient-automation/runtime/` | Serveur (Python, FastAPI) : le CRM (`app/crm/`), le bot WhatsApp, la reprise Doctolib |
| `kine-parcours-patient-automation/automation-core/config/` | Messages et règles du bot (modifiables depuis le CRM) |
| `belkhaan-admin/` | Interface (React + TypeScript) : CRM, espace patient, écran de salle d'attente |
| `belkhaan-doctolib-extension/` | Extension Chrome qui transmet les rendez-vous Doctolib |
| `deploy/preprod/` | Installation et mise à jour de la pré-prod |

## Lancer en local

```bash
# Serveur
cd kine-parcours-patient-automation/runtime
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q                     # tests unitaires + tests d'attaque
uvicorn app.main:app --port 8080

# Interface (autre terminal)
cd belkhaan-admin
npm ci && npm run dev         # http://localhost:5174
npm test                      # tests de l'interface
```

`scripts/demo.sh` lance une démo complète avec des comptes et des patients fictifs.

## CI/CD

À chaque push, GitHub Actions (`.github/workflows/ci.yml`) lance :

1. **Serveur** : lint (ruff, règles de sécurité comprises) et tous les tests, dont `tests/test_security.py` qui attaque l'API
   (accès sans session sur les 175 routes, CSRF sur chaque écriture, cookies, droits par rôle, injections SQL,
   fichiers piégés, force brute, mode pré-prod verrouillé).
2. **Interface** : vérification des types, tests (vitest), build.
3. **Sécurité** : gitleaks (aucun secret dans l'historique), bandit, pip-audit, npm audit.
4. **Attaque automatique** : OWASP ZAP attaque chaque route de l'API démarrée.
5. **Pré-prod** : seulement si tout est vert, la version est publiée sur la branche `deploy-preprod`.
   Le serveur la récupère tout seul toutes les 5 minutes : aucun accès au serveur n'est stocké sur GitHub.

CodeQL analyse aussi le code à chaque push sur `main` et chaque semaine. Dependabot propose les mises à jour de sécurité.

## Pré-prod

https://crm.belkhaan-kine.fr — tout le site est protégé par un mot de passe que seul le propriétaire connaît,
et ne contient **que des données factices**. Installation : voir l'en-tête de `deploy/preprod/install.sh`.

Protections du serveur : HTTPS seul (TLS 1.2/1.3, HSTS), en-têtes de sécurité stricts, limitation de débit sur
l'API et la connexion, et fail2ban qui bannit toute IP ratant 5 fois le mot de passe d'accès en 10 minutes.

## Sécurité

Voir [SECURITY.md](SECURITY.md).

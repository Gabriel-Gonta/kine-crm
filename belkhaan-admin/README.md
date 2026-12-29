# Admin cabinet — BELKHAAN KINE

Interface pour que la kiné paramètre les réponses WhatsApp et les infos cabinet.

URL prod : **https://admin.belkhaan-kine.fr**

## Dev local

```bash
# Terminal 1 — API (runtime FastAPI avec ADMIN_PASSWORD)
cd kine-parcours-patient-automation/runtime
# dans .env :
#   ADMIN_PASSWORD=...
#   ADMIN_JWT_SECRET=...
uvicorn app.main:app --reload --port 8080

# Terminal 2 — UI
cd belkhaan-admin
npm install
npm run dev
```

Ouvre http://localhost:5174 (proxy `/admin/api` → :8080).

## Déploiement

1. DNS OVH : enregistrement **A** `admin` → IP du VPS (`151.80.232.253`)
2. Sur le VPS `.env` :
   ```
   ADMIN_PASSWORD='mot-de-passe-fort'
   ADMIN_JWT_SECRET='chaine-aleatoire-longue'
   ```
3. Redémarrer `cabinet-runtime`
4. Depuis ta machine :
   ```bash
   export DEPLOY_HOST=belkhaan-vps
   bash belkhaan-admin/deploy_admin.sh
   ```

## Fonctionnalités

- Connexion par mot de passe
- Édition de toutes les réponses WhatsApp / SMS (par cas)
- Édition des paramètres cabinet (adresse, Doctolib, parking, e-mails d’alerte…)
- Sauvegarde immédiate sur les fichiers `automation-core/config/` (backup `.bak`)

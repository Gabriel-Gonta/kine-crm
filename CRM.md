# CRM Cabinet Belkhaan

Application complète du cabinet, branchée sur le serveur WhatsApp existant (même base SQLite, même domaine).

## Ce qui est livré

| Espace | Pages |
|---|---|
| Kiné | Ma journée, Agenda multi-kinés (jour / semaine, séries, ateliers, domicile), Patients et fiche 360°, Séance en cours (douleur, dictée, mise en forme IA, mesures), Exercices et programmes, Pilotage |
| Secrétariat | Accueil du jour (arrivées, demandes d'annulation, liste d'attente), Agenda, Patients, Messagerie, Porte, Documents, Facturation |
| Titulaire | Tout, plus Équipe, Réglages (cabinet, Doctolib, bot WhatsApp, salles, motifs, tarifs, réponses types, porte, écran de salle, stock, protocoles), Journal d'audit, Campagnes |
| Patient (`/patient`) | Connexion par code SMS/WhatsApp, rendez-vous (réserver, confirmer, annuler), code d'entrée, exercices vidéo avec suivi de la douleur, factures, documents, avis |
| Salle d'attente (`/salle/<lien>`) | Appel des patients (prénom + initiale), retards, Wi-Fi |

Serveur : `kine-parcours-patient-automation/runtime/app/crm/` (API sous `/admin/api/v2`).
Front : `belkhaan-admin/src/` (l'ancien écran du bot est conservé dans Réglages → Bot WhatsApp).

## Règle des annulations

Aucun message de confirmation d'annulation ne part jamais automatiquement, quelle que soit l'origine
(demande WhatsApp, mail Doctolib, espace patient, annulation par le cabinet).
- Le patient demande à annuler par WhatsApp : e-mail au cabinet (comme avant) **et** notification dans le CRM
  (« X veut annuler son rendez-vous du … »), rendez-vous marqué « demande d'annulation ».
- Mail Doctolib d'annulation : le rendez-vous passe en « Annulé », le kiné est prévenu, rien n'est envoyé au patient.
- La fiche du rendez-vous affiche : « Message de confirmation WhatsApp envoyé », « Le patient a demandé l'annulation »,
  « Confirmation d'annulation non envoyée » ou « Message de confirmation d'annulation envoyé · date · par qui ».
- Le bouton « Envoyer la confirmation d'annulation » (avec une confirmation) est le seul déclencheur ; il réutilise les
  modèles WhatsApp existants (modèle Meta si configuré) et ne peut être utilisé qu'une fois.

## Doctolib

Le code existant est repris tel quel : identifiants Doctolib Pro (Réglages → Doctolib), session Playwright,
lecture de l'agenda, traitement des mails. Les rendez-vous Doctolib sont recopiés dans l'agenda du CRM toutes les
5 minutes (ou bouton « Synchroniser »), avec l'état de leur confirmation WhatsApp.

## Sécurité (failles classiques des applis faites vite avec l'IA, évitées ici)

- Aucun secret dans le front ; clés uniquement dans le `.env` du serveur.
- Session par cookie HttpOnly + SameSite=Strict + jeton anti-CSRF ; plus de jeton dans le localStorage.
- Double authentification (TOTP) obligatoire, verrouillage après 5 erreurs, limitation des tentatives.
- Droits vérifiés côté serveur sur chaque route ; un kiné ne voit que ses patients (pas d'accès par simple id).
- Données sensibles chiffrées (NIR, n° mutuelle, codes de porte, secrets 2FA) ; mots de passe hachés (scrypt).
- Requêtes SQL paramétrées, validation stricte des entrées, fichiers vérifiés par leur contenu, signatures SVG filtrées.
- Messages d'erreur génériques, en-têtes de sécurité, CORS restreint, journal d'audit de toutes les consultations.
- Sauvegarde quotidienne de la base (14 jours) dans `data/backups/`.

## Mise en service

1. Ajouter au `.env` les variables de `runtime/crm.env.example` (générer la clé de chiffrement et la garder à part).
2. `pip install -r requirements.txt` (nouvelles dépendances : cryptography, python-multipart, email-validator).
3. Lancer uvicorn avec **un seul worker** (les tâches planifiées tournent dans le processus).
4. `cd belkhaan-admin && npm ci && npm run build`, publier `dist/` comme avant ; mettre à jour la conf nginx
   (`deploy/nginx-admin.conf` : en-têtes de sécurité, taille d'envoi, délai Doctolib).
5. Se connecter avec le compte titulaire, activer la 2FA, puis : Réglages → Tarifs (valeurs de la convention en vigueur),
   Équipe (comptes et horaires), Réglages → Porte (boîtier) et Écran de salle.

## Ce qui demande un contrat ou du matériel tiers

- **Télétransmission SESAM-Vitale** : moteur agréé (Intellio Éditeurs, AreaFSE…). En attendant, mode simulation
  clairement signalé ; il suffira de renseigner `CRM_BILLING_ENGINE=http` et l'URL/clé du moteur.
- **Porte** : boîtier passerelle (Raspberry Pi + clavier Wiegand + relais en parallèle de la gâche Sewosy),
  script `runtime/scripts/belkhaan_gate.py`. Le digicode actuel continue de marcher seul.
- **Banque** : import CSV/OFX ; la synchronisation automatique demande un agrégateur agréé.
- **MSSanté** : envoi des courriers par e-mail ou impression ; MSSanté nécessite un opérateur.
- **IA** : clé Anthropic existante ; sans clé, chaque fonction a un repli simple.

## Tests

`cd kine-parcours-patient-automation/runtime && CRM_JOBS=off pytest` — 14 tests CRM (sécurité, agenda, porte,
messagerie, facturation, comptabilité, espace patient, synchro Doctolib, annulations jamais automatiques).

## Démo locale (comptes et données factices)

```bash
cd kine-parcours-patient-automation/runtime
./scripts/demo.sh          # PYTHON=/chemin/python ./scripts/demo.sh si besoin
```

Puis ouvrir **http://localhost:5174/demo/** : comptes de test (titulaire, 2 kinés, remplaçante, secrétariat) avec le code de
double authentification calculé en direct, 16 patients fictifs, code patient fixe `424242`, raccourcis vers chaque page,
simulateur de messages WhatsApp entrants et clavier de porte simulé. La démo utilise sa propre base
(`runtime/data/demo/`), un faux WhatsApp local et n'envoie rien. Le mode démo (`CRM_DEMO=1`) est refusé en production.

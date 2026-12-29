# Sécurité

## Signaler une faille

N'ouvrez pas d'issue publique. Écrivez à contact@belkhaan-kine.fr avec les détails ; nous répondons sous 72 heures.

## Ce qui protège l'application

**Accès**
- Connexion par mot de passe (haché avec scrypt) **et** code à usage unique (TOTP) obligatoire pour toute l'équipe.
- Blocage après 5 essais ratés, limitation du nombre de requêtes par adresse.
- Session dans un cookie `HttpOnly`, `Secure`, `SameSite=Strict`, expirée après inactivité ; jeton anti-CSRF sur chaque écriture.
- Droits par rôle (titulaire, kiné, remplaçant, secrétariat) : un kiné ne voit que ses patients, le secrétariat ne lit jamais les notes de soin.
- Espace patient : code à usage unique, chaque patient ne voit que ses propres documents et rendez-vous.

**Données**
- Numéro de Sécurité sociale, mutuelle, codes de porte et secrets 2FA chiffrés en base (Fernet).
- Requêtes SQL toujours paramétrées ; noms de colonnes vérifiés contre le schéma.
- Fichiers reçus vérifiés par leur contenu réel (pas leur extension), renommés au hasard, servis sans exécution.
- Journal d'audit de chaque action sensible.

**Serveur**
- En pré-prod et en prod : pas de documentation d'API publiée, appels internes refusés sans secret, noms de domaine filtrés,
  taille des requêtes limitée, erreurs renvoyées sans détail technique.
- Service systemd cloisonné (compte dédié sans shell, système en lecture seule, aucun privilège).
- nginx : HTTPS uniquement, en-têtes de sécurité stricts (CSP, HSTS, anti-iframe), limitation de débit.
- Aucun secret dans le dépôt : les clés sont générées sur le serveur à l'installation.

**Vérifié à chaque push** par la CI : tests d'attaque, gitleaks, bandit, pip-audit, npm audit, OWASP ZAP, CodeQL.

## Données de santé

La pré-prod ne contient que des données factices. Avant d'y mettre de vrais patients, l'hébergement doit être certifié HDS.

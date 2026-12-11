# SOLOB+ sur une VM Vultr

Ce document ne déploie rien. Aucune adresse IP, aucun domaine et aucune clé ne sont inscrits ici. Le domaine `.online` reste la variable `SOLOB_DOMAIN`.

## Ce que Koami fournit

| Variable | Où | Rôle |
|---|---|---|
| `VULTR_SSH_HOST` | Secret GitHub de l'environnement `vultr` | Adresse de la VM |
| `VULTR_SSH_USER` | Secret GitHub | Compte SSH, après bootstrap : `solob` |
| `VULTR_SSH_KEY` | Secret GitHub | Clé privée SSH |
| `VULTR_SSH_KNOWN_HOSTS` | Secret GitHub | Empreinte de l'hôte |
| `SOLOB_DOMAIN` | `/opt/solob/apps/.env` | Nom `.online` |
| `SOLOB_ACME_EMAIL` | `.env` | Adresse pour le certificat |
| `ADMIN_SSH_CIDR` | `.env` | Plage autorisée pour le SSH, jamais `0.0.0.0/0` |
| `POSTGRES_PASSWORD` | `.env` | Mot de passe du rôle de connexion Postgres |
| `SESSION_SECRET` | `.env` | Au moins 32 caractères |
| `SERVICE_SECRET` | `.env` | Au moins 32 caractères |
| `BACKUP_PASSPHRASE` | `.env` | Phrase pour chiffrer les sauvegardes |
| `BACKUP_S3_ENDPOINT` | `.env` | URL de l'Object Storage |
| `BACKUP_S3_BUCKET` | `.env` | Nom du conteneur |
| `BACKUP_S3_ACCESS_KEY` | `.env` | Clé d'accès |
| `BACKUP_S3_SECRET_KEY` | `.env` | Clé secrète |

Le modèle vide est `deploy/vultr/env.example`. Le copier vers `/opt/solob/apps/.env` en mode 600. Ne pas le committer.

## Machine

Une VM Cloud Compute, Ubuntu 24.04, 2 vCPU, 4 Go, Paris. Le script `deploy/vultr/bootstrap.sh` est idempotent. Il crée l'utilisateur non root `solob`, installe Docker, fail2ban et les mises à jour automatiques, et ouvre le pare-feu : 80 et 443 pour tout le monde, le port 22 seulement depuis `ADMIN_SSH_CIDR`.

## Pile

`deploy/vultr/docker-compose.yml` démarre Postgres 17, la migration (rôles `solob_app`, `solob_worker`, `solob_migrator`, `solob_readonly`, RLS forcé), la passerelle, School, Business Python, Flow, le worker Flow, et Caddy. Le correcteur C++ est dans l'image Flow (`GRADER_BIN`) et dans l'image `grading` (profil `manual`, le binaire lit une copie sur stdin puis quitte). La passerelle n'écoute pas sur l'hôte. Caddy termine le HTTPS et relaie vers elle. Le paiement reste désactivé.

## Sauvegardes

`deploy/vultr/backup-encrypted.sh` écrit un `pg_dump` chiffré en AES-256 et l'envoie vers l'Object Storage. `deploy/vultr/restore-encrypted.sh` restaure la dernière copie dans une base jetable, compare le nombre de tables, puis supprime cette base. La base vivante n'est pas remplacée.

## Mise à jour et retour

`deploy/vultr/release-compose.sh` construit les images et démarre la pile. Il affiche un identifiant de release. `deploy/vultr/rollback-compose.sh <id>` retrouve la release précédente. Les migrations sont additives : le retour ne les défait pas.

Le workflow `.github/workflows/deploy-vultr.yml` ne part que manuellement, après l'approbation de l'environnement `vultr`. Il s'arrête avant toute connexion si un secret SSH manque. Il appelle `release-compose.sh`, puis le contrôle de fumée, puis `rollback-compose.sh` si ce contrôle échoue.

## Ce que ce dépôt ne fait pas

Il ne crée pas la VM, ne change pas le DNS, ne crée pas de tunnel Cloudflare, et n'écrit pas de certificat.

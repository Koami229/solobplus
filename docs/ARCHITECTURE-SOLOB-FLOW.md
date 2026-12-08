# Architecture SOLOB — Plateforme IA d'entreprise sur Vultr

Proposition pour reconstruire SOLOB en plateforme d'opérations pilotée par l'IA, présentée au parcours « Powering the Future of Work » de Vultr. Elle fait tourner les propres métiers de SOLOB (Business, Staffing, School) sur cinq familles de workflows, avec validation humaine aux étapes sensibles. État au 7 décembre 2026 (heure de Porto-Novo).

Sources :

- https://github.com/Koami229/solobplus
- https://lablab.build/ai-hackathons/vultr-hackathon
- https://api.vultrinference.com/docs/models
- https://www.vultr.com/pricing/
- https://www.vultr.com/products/managed-databases/
- https://docs.vultr.com/product-overviews

Ce fichier reprend le document d'architecture approuvé. Les décisions plus récentes du propriétaire, lorsqu'elles sont plus précises, sont appliquées dans le code et signalées dans `ARCHITECTURE.md` (pas de seuil de montant, toute somme approuvée par le rôle Comptabilité et Finance, dollars d'abord, deux tentatives de test de langue, codes à usage unique sans mot de passe).

## L'essentiel

L'IA propose, les règles décident, l'humain valide. SOLOB devient la plateforme qui fait tourner ses propres opérations (vendre ses services de données IA, recruter et former ses talents, livrer, facturer, acheter), puis la même plateforme se vend aux entreprises.

| | |
|---|---|
| Nom de travail | SOLOB Flow (proposition, à valider) |
| Parcours visé | Vultr — « Powering the Future of Work » (VM Vultr obligatoire, Serverless Inference facultatif) |
| Profondeur | 3 flux complets (Ventes, RH/Staffing + School, Finance) et 2 flux plus courts (Support, Achats) |
| Stack recommandée | Rust (passerelle et pages, réutilisée) + Python (moteur, agents, School, IA) + PostgreSQL 16. Java et C++ retirés de la démo |
| Hébergement | 1 VM Vultr Paris 2 vCPU / 4 Go, Docker Compose, Vultr Object Storage, Vultr Serverless Inference, Cloudflare devant |
| Règle de contenu | Aucun prix, client ni référence inventés ; données de démo fictives et signalées comme telles |

## Ce que contient le dépôt aujourd'hui

| Module | Langage | Taille | Ce qu'il fait | Décision |
|---|---|---|---|---|
| gateway-rust | Rust · Axum 0.7 · sqlx | 3 329 lignes | Seul service exposé : auth Argon2id, sessions, CSRF, RBAC, limite de débit, audit, pages SSR sans JS, démo, devis, annotation | Réutiliser |
| school-python | Python · FastAPI · psycopg | 970 lignes | Profil, catalogue, documents, tuteur ancré sur sources, exercices, notation | Réutiliser dans solob-flow |
| business-java | Java 21 | 1 222 lignes | Projets, matching de talents, tâches, revues | Porter en Python |
| grading-cpp | C++20 | 78 lignes | Bibliothèque de notation | Porter en Python |
| solob-ai | Python · PyTorch CPU | 2 486 lignes | Corpus langues africaines, tokeniseur, entraînement, évaluation | Garder hors démo |
| solob-local-rs | Rust · candle | 271 lignes | Serveur d'inférence du modèle SOLOB (petit modèle, réponses marquées expérimentales) | Fournisseur optionnel |
| db/migrations | SQL PostgreSQL 16 | 11 migrations | 30 tables, RLS par espace, recherche plein texte français, consentements | Garder, ajouter |
| polyglot/ops | Bash · Python | 9 scripts | Sauvegarde chiffrée, restauration testée, release, rollback, watchdog, alertes | Adapter à Vultr |
| archive/legacy-nextjs | TypeScript | archivé | Ancienne version, encore testée dans la CI | Sortir de la CI |

- PR #12 → #16 : chaîne de 5 PR empilées (démo publique, durcissement, stories Must, devis, écran annotatrice), toutes ouvertes. Non fusionnées.
- PR #17 : site public « Nuit » (accueil, Studio, Staffing, Core, Trading, Telegram, contact), ouverte vers main. Non fusionnée.
- Branche staging/integration-nuit-wave4 : fusion locale #17 + vague 4, 12 commits au-dessus de main, présente seulement sur la machine de travail. Non poussée. *(Ce constat date du document. La branche a ensuite été poussée et la PR #18 y a été fusionnée.)*
- CI GitHub Actions : jobs Rust et Python contre PostgreSQL 16 ; deux jobs portent encore sur l'archive Next.js.

Le socle de sécurité et le schéma de données sont solides et réutilisables. Ce qui manque pour le défi Vultr : un moteur de workflows multi-étapes, les domaines Finance, Support et Achats, une interface produit (tableau de bord, boîte d'approbation, suivi d'exécution) et un vrai déploiement Vultr.

## Concept produit

SOLOB Flow est l'espace de travail où les équipes de SOLOB et de ses clients font avancer leurs dossiers : chaque demande devient une exécution de workflow visible, avec des étapes IA, des règles écrites en code et des validations humaines. Le récit pour le jury : une entreprise africaine de données IA qui gère tout son cycle (du prospect au paiement du contributeur) sur une seule plateforme Vultr, dans plusieurs langues.

**SOLOB Business.** Services de données pour l'IA (annotation texte, audio, image, vidéo, évaluation, red-teaming) dans les langues africaines et du monde. Flux : Ventes, Livraison, Support client.

**SOLOB Staffing.** Talents à distance pour tous les métiers. Flux : RH et recrutement, intégration, suivi des contributeurs et de leur rémunération.

**SOLOB School.** Apprentissage gratuit : formation et certification des talents, preuve de niveau de langue utilisée par le recrutement et l'affectation.

- Écrans clés : Tableau de bord, Boîte d'approbation, Exécutions (chronologie en direct), Dossiers par domaine, Centre de commande (agents, coûts IA, erreurs), Éditeur de règles en lecture.
- Ce qui distingue SOLOB : le multilingue africain, et des humains qualifiés (formés par School) dans la boucle de validation.
- Les corrections humaines, avec consentement, enrichissent les jeux de données de SOLOB AI : la plateforme alimente le métier.

## Rôles utilisateurs

| Rôle | Peut | Ne peut pas |
|---|---|---|
| Admin plateforme | Configurer l'organisation, les rôles, les seuils, les workflows | Approuver ses propres dépenses |
| Commercial | Gérer prospects et CRM, valider les e-mails d'approche | Modifier les règles de scoring |
| Recruteur / RH | Trier, planifier, décider, lancer l'intégration | Voir les paiements |
| Chef de projet | Créer projets et tâches, affecter, valider la livraison | Approuver les paiements |
| Agent support | Traiter les tickets, exécuter les actions à faible risque | Rembourser sans approbation |
| Finance | Rapprocher, approuver selon seuil, lancer les lots de rémunération | Être seul sur un lot (double validation) |
| Acheteur | Demandes de devis, comparaisons, commandes | Approuver au-dessus de son seuil |
| Contributeur / talent | Tâches affectées, School, tickets, voir sa rémunération | Voir les tâches et fichiers des autres |
| Client entreprise | Demander un devis, suivre son projet, ouvrir un ticket, accepter une livraison | Voir les autres clients |
| Apprenant / enseignant School | Cours, exercices, tuteur IA | Accéder à Business (séparation conservée) |

## Les cinq domaines appliqués à SOLOB

| Domaine Vultr | Chez SOLOB | Flux phare | Profondeur |
|---|---|---|---|
| Opérations de vente | SOLOB Business : vendre les services de données IA | Prospect → recherche → score → CRM → e-mail validé → relances | Complet |
| RH et recrutement | SOLOB Staffing + School | Besoin → tri → test School → entretien → décision → intégration | Complet |
| Finance et comptabilité | Factures, encaissements, rémunération des contributeurs | Facture → extraction → rapprochement → anomalies → approbation → paiement simulé | Complet |
| Support client | Clients Business et contributeurs | Ticket → enquête multi-systèmes → action ou escalade | Court |
| Achats | Matériel, licences, calcul, sous-traitance linguistique | Demande → devis → comparaison → commande → suivi des retards | Court |

### Ventes

| Étape | Ce qui se passe |
|---|---|
| Déclencheur | Demande de devis sur le site, formulaire contact, ou prospect ajouté par SOLOB+ Closer |
| 1. Recherche | Agent Recherche : fiche entreprise à partir de sources publiques citées (site, offres d'emploi, publications) |
| 2. Qualification | Règles en code : langues demandées, type de service, volume déclaré, délai, pays. Score + raisons |
| 3. CRM | Création ou mise à jour compte, contact, opportunité ; historique d'activité |
| 4. Approche | SOLOB Rédaction écrit l'e-mail (FR/EN + langue du prospect) à partir des seuls faits du dossier |
| 5. Validation | Un commercial relit et approuve ; contrôle automatique : aucun prix, client ni référence inventés |
| 6. Relances | Relances planifiées J+3 et J+7 tant qu'il n'y a pas de réponse ; arrêt automatique si réponse |
| Sortie | Devis sur demande → création du projet SOLOB Business (flux Livraison) |

### RH / Staffing

| Étape | Ce qui se passe |
|---|---|
| Déclencheur | Besoin en personnel : projet Business signé ou demande client SOLOB Staffing |
| 1. Offre | SOLOB Rédaction rédige l'offre ; un recruteur valide |
| 2. Tri | Règles : langue vérifiée, disponibilité, fuseau, compétences. L'IA résume le CV en citant le texte |
| 3. Test | Évaluation de langue ou de compétence passée dans SOLOB School (notation automatique + relecture) |
| 4. Entretien | Créneaux proposés selon les agendas, invitation rédigée, rappel automatique |
| 5. Décision | Toujours humaine : embauche, refus ou vivier |
| 6. Intégration | Checklist (contrat, consentement données, paiement Mobile Money) + parcours School obligatoire |
| Sortie | Talent actif, affecté aux tâches du projet ou placé chez le client |

### Support

| Étape | Ce qui se passe |
|---|---|
| Déclencheur | Ticket d'un client (livraison, qualité) ou d'un contributeur (tâche, paiement) |
| 1. Tri | L'IA classe le ticket (catégorie, urgence, langue) ; règles de SLA |
| 2. Enquête | L'agent consulte plusieurs systèmes : projet, tâches, fichiers livrés, paiements, historique |
| 3. Proposition | Action proposée avec preuves : renvoi d'un fichier, réouverture d'une tâche, correction de paiement |
| 4. Règle de risque | Action à faible risque exécutée ; argent, données ou client mécontent → escalade humaine |
| 5. Réponse | Réponse rédigée dans la langue du demandeur, relue si escaladée |
| Sortie | Ticket résolu, SLA mesuré, cause enregistrée |

### Finance

| Étape | Ce qui se passe |
|---|---|
| Déclencheur | Facture fournisseur reçue, facture client à émettre, relevé bancaire ou Mobile Money importé |
| 1. Extraction | L'IA lit la facture (PDF/image) et remplit un schéma strict |
| 2. Rapprochement | Code : bon de commande ↔ réception ↔ facture ; relevé ↔ factures |
| 3. Anomalies | Doublon, écart hors tolérance, coordonnées de paiement modifiées, consigne cachée dans le document |
| 4. Approbation | Seuils par montant ; le demandeur ne peut pas approuver sa propre dépense |
| 5. Paiement | Paiement simulé en démo (fournisseur de paiement désactivé) ; lots de rémunération des contributeurs à double validation |
| 6. Relances | Relances clients planifiées sur factures impayées, ton gradué |
| Sortie | Écritures rapprochées, anomalies tracées, journal d'audit |

### Achats

| Étape | Ce qui se passe |
|---|---|
| Déclencheur | Demande d'achat : matériel d'enregistrement, licences, crédits de calcul, sous-traitance linguistique |
| 1. Contrôle | Règles : budget du projet, catégorie, montant |
| 2. Appel d'offres | Demandes de devis rédigées pour plusieurs fournisseurs |
| 3. Comparaison | Le code calcule le classement (prix, délai, conformité) ; l'IA l'explique |
| 4. Approbation | Responsable selon seuil |
| 5. Commande | Bon de commande, date de livraison attendue |
| 6. Suivi | Minuteur : retard détecté → relance fournisseur rédigée → escalade si le retard bloque un projet |
| Sortie | Commande reçue et rapprochée avec la facture (flux Finance) |

## Vue d'ensemble

```mermaid
flowchart LR
  U[Navigateur public] --> CF[Cloudflare DNS + proxy, domaine .online]
  CF --> VM
  subgraph VM[Vultr Cloud Compute - Paris - Ubuntu 24.04]
    C[Caddy TLS] --> G[gateway-rust : auth, RBAC, CSRF, audit, pages]
    G --> F[solob-flow API Python]
    F --> W[Workers + planificateur]
    F --> PG[(PostgreSQL 16)]
    W --> PG
  end
  W --> AI[Vultr Serverless Inference]
  F --> OS[(Vultr Object Storage)]
  W --> OS
  W -. optionnel .-> L[solob-local, modèle SOLOB expérimental]
```

Tout le contrôle (planification, exécutions, règles, minuteurs, journal) tourne sur la VM Vultr, ce qui répond à l'exigence « Vultr comme backend central ». L'inférence est un fournisseur interchangeable derrière une seule interface.

## Moteur de workflows et règles

```mermaid
stateDiagram-v2
  [*] --> EnCours
  EnCours --> EtapeIA: étape ia
  EtapeIA --> Regle: sortie validée par schéma
  Regle --> EtapeAction: règle OK
  Regle --> AttenteHumaine: seuil, risque, doute
  AttenteHumaine --> EtapeAction: approuvé
  AttenteHumaine --> Annule: refusé
  EtapeAction --> Minuteur: attendre réponse / délai
  Minuteur --> EnCours: réveil planifié
  EtapeAction --> Termine
  Termine --> [*]
  Annule --> [*]
```

- Définitions versionnées. Un fichier YAML par flux dans `workflows/`, chargé en base avec un numéro de version ; une exécution garde la version avec laquelle elle a démarré.
- Six types d'étape : `ia`, `regle`, `action`, `humain`, `minuteur`, `sous_flux` (ex. Ventes lance Livraison, Livraison lance Staffing).
- File de travail dans PostgreSQL. Table `step_jobs` lue avec `FOR UPDATE SKIP LOCKED` : pas de Redis à opérer, transactions et reprise après redémarrage gratuites.
- Planificateur. Minuteurs (`wake_at`) et tâches périodiques (relances, SLA, retards fournisseurs, rapprochement de nuit) dans le même processus worker.
- Idempotence et reprise. Clé d'idempotence par action, nouvelles tentatives avec délai croissant, étape en échec visible et relançable par un admin.
- Validation humaine. Une étape `humain` crée une demande dans la boîte d'approbation avec le contexte, les preuves de l'IA et la décision du code ; séparation des tâches imposée.
- Boîte d'envoi. E-mails et messages passent par une table `outbox` : en démo, rien ne part vers l'extérieur sans un mode d'envoi réel activé.

```yaml
id: finance.facture_fournisseur
version: 3
declencheur: { type: document_recu, categorie: facture }
etapes:
  - id: extraire
    type: ia
    tache: extraction_facture        # SOLOB Rédaction / Vultr Inference
    schema: schemas/facture.json      # sortie refusée si elle ne valide pas
  - id: rapprocher
    type: action
    appel: finance.rapprochement_3_voies
  - id: anomalies
    type: regle
    si_un_de:
      - doublon: true
      - ecart_pct: { sup: 2 }
      - coordonnees_paiement_modifiees: true
      - consigne_cachee_detectee: true
    alors: approbation_renforcee
  - id: approbation
    type: humain
    role: finance_manager
    escalade_si: { montant_xof: { sup: SEUIL_DIRECTION } }   # valeur à fixer par Koami
    role_escalade: direction
    interdit: demandeur_approuve_sa_demande
  - id: payer
    type: action
    appel: paiements.simuler          # aucun argent réel en démo
  - id: relance
    type: minuteur
    apres: P7D
    si: non_rapproche
```

## Couche IA : SOLOB Rédaction et agents

SOLOB Rédaction est le module d'écriture de la plateforme : e-mails d'approche, offres d'emploi, réponses support, demandes de devis, relances, résumés. Les agents l'utilisent tous via une seule passerelle IA.

| Fournisseur | Usage | Statut |
|---|---|---|
| Vultr Serverless Inference | Rédaction, extraction, classification (modèles de chat), embeddings `qwen3-embedding-4b`, modération (modèle de sécurité de contenu), transcription audio pour l'annotation | Principal |
| solob-local (modèle SOLOB) | Démonstration du modèle maison sur les langues africaines, réponses marquées expérimentales | Optionnel |
| Mode démo déterministe | Réponses fixes si aucune clé n'est configurée, avec un badge visible | Secours |

| Agent | Lit | Produit | Ne décide jamais |
|---|---|---|---|
| Recherche prospect | Sources publiques fournies | Fiche avec citations | Le score |
| Rédacteur (SOLOB Rédaction) | Faits du dossier | Brouillon multilingue | L'envoi |
| Tri des candidatures | CV, résultats School | Résumé avec citations du CV | L'embauche |
| Lecteur de factures | PDF, image | Champs selon schéma | Le paiement |
| Enquêteur support | Projet, tâches, fichiers, paiements | Diagnostic et action proposée | Un remboursement |
| Comparateur fournisseurs | Devis reçus | Explication du classement | Le classement (calculé en code) |

- Toute sortie IA passe un schéma JSON ; sinon nouvelle tentative, puis escalade humaine.
- Contrôle anti-invention en code : un texte qui cite un montant, un client ou une référence absent du dossier est bloqué.
- Détection des consignes cachées dans les documents (facture, CV, ticket) signalée au responsable.
- Panneau « Pourquoi ? » sur chaque résultat : ce que l'IA a lu, ce que le code a décidé, qui a validé.
- Journal `ai_calls` : modèle, jetons, coût, durée, empreinte du prompt (sans contenu personnel dans les logs).
- Langues africaines : la qualité des modèles généralistes y est inégale, donc relecture par les linguistes SOLOB ; c'est justement le savoir-faire vendu.

## SOLOB School dans la plateforme

School reste gratuit et garde son volet scolaire (BAC, BEPC, WAEC) séparé de Business, comme aujourd'hui.

Il devient aussi l'académie des talents : certification de langue utilisée par la règle existante « pas d'affectation sans langue vérifiée ».

Le tuteur IA ancré sur sources et la notation (portée depuis C++) sont réutilisés pour les tests.

Une baisse du score qualité d'un annotateur déclenche automatiquement un module de recyclage.

## Modèle de données

| Schéma | Tables principales | Origine |
|---|---|---|
| core | organizations, users, memberships, roles, sessions, audit_events (ajout seul), notifications, stored_files, consents | Existant, étendu |
| engine | workflow_definitions, workflow_runs, step_runs, step_jobs, human_tasks, approvals, timers, outbox, rules_versions | Nouveau |
| ai | ai_calls, prompts_versions, ai_outputs, injection_flags, embeddings | Partiel (ai_usage_records) |
| crm | accounts, contacts, leads, opportunities, activities, quotes | Partiel (devis, public_inquiries) |
| staffing | job_requisitions, candidates, applications, screenings, interviews, onboarding_items, talent_profiles | Partiel (talents, évaluations) |
| school | curricula, courses, modules, enrollments, exercises, submissions, certifications | Existant, certifications nouvelles |
| delivery | projects, allocations, tasks, submissions, quality_reviews, deliveries, annotation_sources | Existant (Business) |
| support | tickets, ticket_messages, investigations, sla_policies | Nouveau |
| finance | invoices, invoice_lines, payments, bank_transactions, reconciliations, anomalies, payout_batches, compensation_ledger | Partiel (ledger) |
| procurement | vendors, purchase_requests, rfqs, vendor_quotes, purchase_orders, receipts | Nouveau |

- Multi-organisation : colonne `org_id` partout, RLS PostgreSQL (déjà en place par espace) étendue à l'organisation.
- Montants en entier `amount_minor` + `currency` ; le franc CFA (XOF) n'a pas de décimales.
- Migrations additives uniquement, à partir de la 012, appliquées par la commande `migrate` existante.

## Services et choix de stack

| Option | Contenu | Avis |
|---|---|---|
| A. Recentrer (recommandée) | Rust pour la passerelle et les pages, Python pour le moteur, les domaines, School et l'IA, PostgreSQL 16 | Meilleur rapport délai / risque |
| B. Garder les 4 langages | Rust, Python, Java, C++ comme aujourd'hui | Trop lent pour le délai |
| C. Tout réécrire (Next.js ou autre) | Nouvelle base unique | Perd le durcissement sécurité |

Pourquoi l'option A :

- Réutilise 3 300 lignes de Rust déjà testées pour la sécurité.
- Python est le meilleur écosystème pour agents, schémas et SDK compatibles OpenAI.
- Deux images Docker de moins à construire, tester et faire tenir dans 4 Go.
- Une seule équipe de domaines au lieu de trois services couplés par la base.

Ce qu'elle coûte :

- Porter environ 1 300 lignes Java et C++ en Python.
- Relâcher la règle « zéro JavaScript » pour une interface produit (petit JS auto-hébergé, CSP toujours sans inline).
- Le Java et le C++ disparaissent de la démo (ils restent dans l'historique Git).

| Service | Rôle | Port interne |
|---|---|---|
| caddy | TLS (certificat Cloudflare Origin ou automatique), seul port public 443 | 443 |
| gateway | Auth, RBAC, CSRF, limite de débit, audit, pages, relais vers flow | 8100 |
| flow-api | API métier, domaines, School, lecture des exécutions (SSE pour le suivi en direct) | 8101 |
| flow-worker | Exécute les étapes, minuteurs, planificateur, boîte d'envoi | aucun |
| postgres | PostgreSQL 16, volume persistant | 5432 (réseau interne) |
| solob-local | Inférence du modèle SOLOB, profil désactivé par défaut | 8300 (boucle locale) |

## Déploiement sur Vultr

| Ressource Vultr | Usage | Coût indiqué par Vultr | Phase |
|---|---|---|---|
| Cloud Compute, Paris, Ubuntu 24.04, 2 vCPU / 4 Go | Toute l'application en Docker Compose | environ 20 $/mois | Hackathon |
| Object Storage (compatible S3) | Documents, fichiers livrés, sauvegardes chiffrées | 18 $/mois de base | Hackathon |
| Serverless Inference | Rédaction, extraction, embeddings, transcription | À l'usage ; deux modèles gratuits limités à 30 requêtes/min | Hackathon |
| Firewall + VPC | Seuls 443 (depuis Cloudflare) et SSH (IP admin) ouverts | Inclus | Hackathon |
| Managed PostgreSQL | Base gérée avec sauvegardes et bascule | Prix à vérifier dans la console | Après |
| Load Balancer + 2e VM | Haute disponibilité de l'application | 10 $/mois le répartiteur | Après |
| Kubernetes (VKE) | Seulement si le trafic le justifie ; plan de contrôle gratuit | Prix des nœuds | Plus tard |

Avec les 200 $ de crédit, la VM et l'Object Storage font environ 38 $ par mois, soit environ cinq mois si le crédit n'expire pas avant (date d'expiration toujours inconnue). Les GPU Vultr n'étaient pas disponibles pour cet événement : rien dans l'architecture n'en dépend.

1. Créer la VM. Koami crée `solob-prod` (Paris, Ubuntu 24.04, 2 vCPU / 4 Go, clé SSH déjà préparée) et envoie l'adresse IP.
2. Préparer l'hôte. cloud-init : utilisateur non root, Docker, pare-feu, mises à jour automatiques, swap de 2 Go.
3. Déployer des images, pas du code. La CI construit les images et les publie ; la VM ne compile rien (4 Go ne suffisent pas pour compiler Rust confortablement).
4. Brancher le domaine. Domaine .online dans Cloudflare, proxy actif, mode SSL strict.
5. Charger la démo. Migrations, compte admin, données fictives, test de fumée de bout en bout.

## Sécurité

- Conservé : Argon2id, cookies Secure HttpOnly, CSRF, HSTS, CSP stricte, limite de débit, secret de service entre conteneurs, conteneurs en lecture seule sans privilèges.
- RLS PostgreSQL par organisation et par équipe ; rôle base de données distinct pour l'API, le worker et les migrations.
- Séparation des tâches dans le moteur : un demandeur n'approuve jamais sa propre demande ; lots de paiement à deux validateurs.
- Paiements désactivés : aucune somme réelle ne bouge pendant la démo, et l'interface l'indique.
- Secrets uniquement dans un `.env` sur la VM (droits 600) et dans les secrets GitHub ; jamais dans le dépôt.
- Données personnelles et voix : consentement v2 existant, rétention configurable, export et suppression sur demande.
- IA : schémas stricts, détection de consignes cachées, aucun outil exécuté directement par le modèle.
- Journal d'audit en ajout seul, avec acteur, action, avant / après et identifiant d'exécution.

## Observabilité

- Logs JSON structurés (déjà en place) avec `run_id` et `step_id` corrélés de la passerelle au worker.
- `/healthz` par service et `/metrics` au format Prometheus : exécutions en cours, étapes en échec, durée d'attente humaine, appels et coût IA.
- Centre de commande dans l'application : chronologie de chaque exécution, erreurs relançables, coût IA par flux.
- Alertes : reprise de la file d'alertes et du watchdog existants (indisponibilité, sauvegarde manquée, erreurs 5xx), plus une sonde externe Cloudflare.

## CI/CD

1. Sur chaque PR : Rust (fmt, clippy, tests contre PostgreSQL 16), Python (ruff, mypy, pytest contre PostgreSQL 16), validation des YAML de workflows, test de fumée Docker Compose.
2. Sur main : construction des images, signature par empreinte, publication dans GitHub Container Registry.
3. Déploiement : workflow manuel avec environnement protégé : SSH vers la VM, `release.sh` (tirage des images, migrations, redémarrage), test de fumée, `rollback.sh` si échec.
4. Nettoyage : retrait des deux jobs de l'archive Next.js qui ralentissent la CI.

## Structure du dépôt

```
solob/
├─ apps/
│  ├─ gateway/          Rust · Axum — réutilise gateway-rust (auth, RBAC, CSRF, audit, pages)
│  │  └─ web/           pages SSR + petit JS auto-hébergé (boîte d'approbation, suivi en direct)
│  └─ flow/             Python · FastAPI — API métier + moteur de workflows
│     ├─ engine/        définitions, exécutions, règles, minuteurs, file Postgres
│     ├─ domains/       ventes, staffing, school, livraison, support, finance, achats
│     ├─ ai/            SOLOB Rédaction : fournisseurs, prompts, schémas, garde-fous
│     └─ workers/       exécution des étapes, planificateur, boîte d'envoi
├─ workflows/           définitions YAML versionnées (une par flux)
├─ db/migrations/       001-011 conservées + nouvelles migrations additives
├─ ml/                  solob-ai (entraînement) + solob-local (inférence expérimentale)
├─ deploy/vultr/        compose de production, Caddy, cloud-init, scripts release/rollback/backup
├─ seed/                données de démo fictives, étiquetées comme telles
├─ docs/                ARCHITECTURE.md, USE-CASES.md, DEMO.md, SECURITY.md, diagrammes Mermaid
└─ .github/workflows/   ci.yml, deploy.yml
```

Le dépôt actuel garde les dossiers `polyglot/gateway-rust` et `polyglot/flow-python` plutôt que `apps/`. Les rôles sont les mêmes.

## Scénario de la vidéo de démo

Environ 4 minutes, données fictives annoncées dès l'écran d'accueil.

```mermaid
sequenceDiagram
  participant P as Prospect (fictif)
  participant V as Ventes
  participant S as Staffing + School
  participant D as Livraison
  participant F as Finance
  P->>V: Demande de devis (audio fon / yoruba)
  V->>V: Recherche, score, brouillon d'e-mail
  V-->>P: E-mail approuvé par un humain
  V->>S: Projet signé : besoin de 6 annotateurs
  S->>S: Tri, test de langue School, entretien, intégration
  S->>D: Équipe affectée, tâches, contrôle qualité
  D->>F: Livraison acceptée : facture client
  F->>F: Rapprochement, anomalie, lot de rémunération
  F-->>V: Relance de paiement planifiée
```

1. 0:00 — Le problème. Une équipe de données IA jongle entre tableurs, e-mails et paiements ; SOLOB Flow réunit tout sur Vultr.
2. 0:20 — Ventes. Une demande de devis pour de l'annotation audio en fon et en yoruba arrive. Recherche, score expliqué, CRM mis à jour, e-mail rédigé par SOLOB Rédaction, validé par le commercial.
3. 1:10 — Staffing et School. Le projet signé crée un besoin d'annotateurs. Tri des candidatures avec citations, test de langue School, entretien planifié, intégration.
4. 2:00 — Livraison et Support. Tâches affectées, contrôle qualité ; un ticket client sur un fichier manquant est enquêté puis résolu automatiquement (faible risque).
5. 2:40 — Finance. Facture client émise ; une facture fournisseur en double est bloquée ; lot de rémunération des contributeurs approuvé par deux personnes.
6. 3:20 — Achats. Demande de micros : trois devis comparés, commande approuvée, retard détecté et relance rédigée.
7. 3:45 — Sous le capot. Centre de commande, journal d'audit, coûts IA, VM Vultr et Serverless Inference à l'écran.

## Feuille de route

| Phase | Jours | Livrables | Jalon |
|---|---|---|---|
| 0. Décisions | J0 – J1 | Validation de cette architecture, sort des PR #12 à #17, branche `rebuild/solob-flow` | Plan figé |
| 1. Socle | J2 – J6 | Moteur (définitions, exécutions, file, minuteurs, approbations), migrations 012+, passerelle IA, squelette d'interface | Un flux de test de bout en bout |
| 2. Flux phares | J7 – J12 | Ventes, RH/Staffing + School, Finance ; SOLOB Rédaction branché sur Vultr Inference | Trois flux complets en local |
| 3. Compléments | J13 – J16 | Support, Achats, Centre de commande, panneau « Pourquoi ? », données de démo | Cinq domaines visibles |
| 4. Vultr | J17 – J19 | VM, Object Storage, domaine, CI/CD, sauvegardes, durcissement, test de charge léger | URL publique stable |
| 5. Soumission | J20 – J21 | Vidéo, README, ARCHITECTURE.md, USE-CASES.md, gel du code | Dossier soumis |

Les jours sont relatifs au démarrage ; ils seront recalés dès que la date limite du hackathon est connue. Si le délai est plus court, on coupe Support et Achats en écrans de lecture et on garde les trois flux phares complets.

## Risques

| Risque | Effet | Parade |
|---|---|---|
| Édition du hackathon incertaine : celle trouvée (Agent Rush) s'est terminée le 8 novembre 2026 | Mauvaise date ou mauvais règlement | Confirmer l'édition et la date limite avant J1 |
| Périmètre trop large (5 domaines) | Rien de fini | 3 flux complets, 2 courts |
| PR empilées non fusionnées et branche non poussée | Perte de travail, conflits | Fusionner ou geler avant la reconstruction |
| 4 Go de mémoire | Lenteurs ou arrêts | Images construites en CI, limites mémoire, swap ; passage à 8 Go si besoin |
| Qualité de l'IA en langues africaines | Textes faibles | Relecture humaine obligatoire, affichée comme une force |
| Crédit Vultr qui expire | Coupure | Vérifier la date ; coût mensuel faible |
| Envois réels par erreur | Messages vers de vraies personnes | Boîte d'envoi en mode démo par défaut |
| Domaine .online pas encore branché | Pas d'URL propre | Nom exact à fournir ; adresse IP en secours |

## Questions pour Koami

1. Quelle est l'édition exacte du hackathon et sa date limite ? Celle que j'ai trouvée en ligne est terminée depuis le 8 novembre 2026.
2. Le nom « SOLOB Flow » te convient-il, ou préfères-tu garder SOLOB+ ?
3. D'accord pour retirer Java et C++ de la nouvelle version (option A) ?
4. D'accord pour un peu de JavaScript auto-hébergé dans l'interface (boîte d'approbation, suivi en direct) ?
5. On fusionne d'abord les PR #12 à #17 dans main, ou on repart de main et on reprend seulement ce qui sert ?
6. Les seuils d'approbation en francs CFA (paiements, achats) : quelles valeurs veux-tu ?
7. Le nom exact du domaine .online et l'adresse IP de la VM Vultr une fois créée.

La question 6 a reçu une réponse plus récente : il n'y a pas de seuil. Toute somme, quelle que soit sa taille, est approuvée par le rôle Comptabilité et Finance. Les montants sont d'abord en dollars des États-Unis, avec une colonne de devise pour ajouter le franc CFA plus tard.

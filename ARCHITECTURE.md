# SOLOB — architecture

SOLOB is an enterprise AI workflow platform: **AI proposes, rules decide, a human validates**. The company runs that platform on its own operations first (Business, Staffing, School, Finance, Support, Procurement). This document describes the stack that is actually in the tree. The approved target architecture is [docs/ARCHITECTURE-SOLOB-FLOW.md](docs/ARCHITECTURE-SOLOB-FLOW.md). Where that document and a later owner decision disagree, the later decision is what the code does: no amount threshold, every amount approved by Comptabilité et Finance, USD first, two language-test attempts, passwordless one-time email codes. The old Next.js application is archived under `archive/legacy-nextjs/` and is not deployed.

## Shape

```
Browser
  │  HTML from the gateway, cookie session, CSRF
  │  one self-hosted script (/static/flow.js) on the flow pages only
  ▼
gateway-rust (Axum) :8100          the only process exposed to browsers
  │  security headers, CSP script-src 'self', sessions, CSRF, RBAC
  ├──▶ school-python  :8101        School, plus the C++ grader it already calls
  ├──▶ business-python :8102       Business projects, matching, tasks, reviews
  └──▶ flow-python    :8103        workflow engine, this staffing flow
           │
           ▼
     PostgreSQL 16    schema, sessions, rate limits, and the job queue
```

Business runs as Python. The Java sources stay in `apps/business` so the same characterization suite can be run against them; compose and CI no longer build that service. The gateway connects as `solob_app`, the flow engine as `solob_worker`, and migrations as `solob_migrator`. Row security is forced on workflow runs and business projects. A later deployment target is an Ubuntu 24.04 VM behind Cloudflare. That deployment is not part of this tree.

## SOLOB Flow

The engine lives in `apps/flow` (`solob_flow`).

- A **definition** is code: steps, and transitions guarded by named rules. `staffing_language_mission` (version 3) is the staffing definition. The same step ids are listed in `workflows/staffing_language_mission.yaml`. The engine still runs the Python definition.
- An **instance** is a row in `flow_instances` (migration `db/migrations/012_flow_engine.sql`, additive). Context is JSON. An idempotency key makes a second start of the same candidature return the same dossier.
- **System steps** run inside a Postgres transaction and are claimed from `step_jobs` with `FOR UPDATE SKIP LOCKED`. A crash mid-step rolls back the side effects; the worker retries. After the maximum number of attempts the step is `dead`. An administrator can put it back on the queue from `/commande`. The worker also marks due timers as fired and does not send the held reminders. Workflow YAML and the coded rules are stored in `workflow_definitions` and `rules_versions`; a run keeps the version it started with. Executable steps use the types `ia`, `regle`, `action`, `humain`, `minuteur`, and `sous_flux`. Terminal steps are end states.
- **Human steps** open a row in `flow_approvals`. Approve and reject are audited in `flow_events` and, for the language rule, in `audit_events`.
- **Wait steps** pause until an external command (here, the language-test answers).
- The **worker** thread polls new staffing candidatures and resumes instances left in `running`. The HTTP API drives the same steps immediately so a person does not have to wait for the poll.

### The staffing flow

1. A person posts the existing form `POST /staffing/candidater`. The candidature is stored in `public_inquiries` even if Flow is down.
2. When `FLOW_SERVICE_URL` is set, the gateway asks Flow to start the dossier. It does not set a long-lived cookie. The person opens `/staffing/suivi` with the email used on the form.
3. Flow sends a one-time code if that address has a staffing dossier. The reply is the same when it does not. The code lasts 15 minutes, is stored as a SHA-256 hash, is compared in constant time, and works once. Five failures in 15 minutes for that email or that client key stop further checks. The session cookie is `solob_flow_session`: HttpOnly, Secure, SameSite=Strict, rotated on each successful code. Nothing in the URL carries the code.
4. Mail transport is `MAIL_TRANSPORT=log` (development and test: the message is written to the log and to `flow_outbox`) or `MAIL_TRANSPORT=smtp` with `SMTP_HOST`, `SMTP_PORT` (default 587), `MAIL_FROM`, and optional `SMTP_USERNAME` / `SMTP_PASSWORD`. Those values are never invented. `MAIL_TRANSPORT=log` is refused when `APP_ENV=production`.
5. Flow opens a School exercise (`school_exercises`) and scores the copy with the existing C++ binary (`solob-grade`, protocol `SOLOBGRADE1`). The pass mark is the existing `talent_assessments.passing_score` default, **75**, which is also the grader's "strong" band. The page says this is an automatic check, not an external certificate.
6. Each attempt is a row in `flow_attempts` (score and time). A person may sit the check twice. The first failure returns them to a new exercise. The second failure rejects the dossier and stores the reason. The tracking page shows how many attempts remain. A passed check records `LANGUAGE_PROFICIENCY` with `passed = true`. No assignment exists without that pass.
7. The candidature opens an offer drafted from the form, with no rate (`staffing.offer.rate_usd` stays empty). A person validates that text. Rules then score the declared language, availability, skills, and say that no timezone is configured. The language check stays automatic, then a person reviews the copy. The interview slot is typed by that person: no calendar is connected, and no reminder delay is configured. The decision is hire, reject, or keep the person in the pool without a mission. Hire still requires Finance to approve the USD amount. The onboarding checklist (contract, consent, no live payment) is confirmed by a person before the mission is created. **Approve is refused while the language is not verified**. No task row is written before that.
8. Approval of the person opens a finance step. The amount is an integer of USD cents typed by a person. The role `finance` (Comptabilité et Finance) is the only role that can approve it. An administrator may type the initial amount and cannot approve it. There is no amount threshold. The older `flow_config` keys stay NULL and are not read.
9. After the finance approval, Flow opens the onboarding checklist. The mission on the organization **SOLOB Staffing** is created only after a person confirms that checklist. The task and the compensation row use the typed USD amount. The provider mode stays `DISABLED_NO_LIVE_TRANSFER`. Audit rows `AMOUNT_ENTERED` and `AMOUNT_DECIDED` store who acted and when. No mobile-money provider is configured (`staffing.mobile_money` stays empty).
10. Decision of 11 December 2026: only Finance may change an amount after it has been approved, and the reason is required. The command is `modify_amount`. Each change inserts a row in `flow_amount_revisions` (previous amount, new amount, author, reason, time) and an `AMOUNT_MODIFIED` audit row plus a `step_runs` event, both with a before state and an after state. Nothing in that history is overwritten. If the amount changes after approval, the approval is cleared and Finance must approve the new amount. The window stays open after assignment while every linked compensation row is still `PENDING`; those rows, the task, and the project amount are updated together. Outside that window the command is refused. An administrator cannot use this command. A correction of the initial amount, before Finance uses `modify_amount`, is also kept: `set_amount` inserts a revision (`change_kind = set`) instead of overwriting the previous value. After a Finance modification, `set_amount` is closed.
11. On rejection, a notification stores the reason. The person sees the same reason on `/staffing/suivi`.

### The finance flow

`finance_document` (version 1) reads a pasted document. The only facts are the labeled lines in that text (`direction`, `contrepartie`, `reference`, `montant_cents`, `bon_commande`, `reception`, `coordonnees`, `email`, and `ligne: reference=…; montant_cents=…`). A missing label stays empty. The reading is deterministic: `finance.extraction.model` is empty, so no model is called. Rules then match a recorded purchase order and a recorded receipt, a statement line to an existing invoice, a duplicate reference, a changed payment coordinate, and a hidden instruction. `finance.variance.tolerance_pct` is empty, so any amount difference is an anomaly. A person in Comptabilité et Finance, other than the person who submitted the document, validates. There is no amount threshold. The initial amount must be the `montant_cents` read from the document. Finance can later change it with `modify_amount`; the previous approval is cancelled and a simulated payment is voided until Finance approves again. Supplier payment and contributor payouts are rows with `provider_mode = DISABLED_NO_LIVE_TRANSFER` and status `SIMULATED`. A payout batch needs two Finance users, neither of whom opened the batch. Client reminders are not scheduled while `finance.reminder.days` is empty, and nothing is sent. `finance.payment.provider` and `finance.mobile_money` stay empty. The pages are `/finance`.

### Support and purchasing

`support_ticket` (version 1) reads a pasted ticket. Triage uses only labeled lines and the words in that text. The investigation cites a project, task, file, or invoice only when that row already exists. A payment ticket goes to Finance with the cited `montant_cents`; there is no threshold. Any other ticket waits for a person other than the requester to accept the drafted reply. The reply is stored as held. `support.sla.hours` and `support.reply.transport` stay empty, so no deadline is applied and nothing is sent.

`purchase_request` (version 1) reads a pasted request. Suppliers and quotes are only the labeled lines. The code ranks conforming quotes by the cited amount; the explanation does not reorder them. Finance approves that cited amount. A purchase order is recorded for a later invoice match. If the cited delivery date is already past, a person acknowledges the delay. `purchasing.reminder.days` and `purchasing.budget.default_usd` stay empty. Nothing is sent. The pages are `/support` and `/achats`.

### Screens

`/flux` lists every dossier waiting for a person, across Staffing, Sales, Finance, Support and Purchasing. A finance step is labelled for Comptabilité et Finance. The administrator can type an initial amount and cannot approve it. `/flux/domaines` counts dossiers. `/flux/regles` shows the stored rules and does not edit them. Each dossier page has a « Pourquoi ? » panel taken from the notes already on the dossier. `/commande` shows a short timeline, the dead steps an administrator may retry, and the recorded AI-call duration. No cost is stored, so none is shown. `/flux/direct` is a short server-sent event with the pending counts. Nothing on these pages sends a message.

### Observability

A dossier belongs to one organisation once that organisation exists. `workflow_runs.org_id` is set at that moment. PostgreSQL forces row security on the run and on the finance, support, purchasing and queue tables. A session for one organisation does not read another. A dossier with no organisation yet stays on the platform connection and is hidden from every organisation session. The flow worker is `solob_worker` with `app.staff` off; it may read runs in order to move the queue, and it writes a run only while the session is that run's organisation. School connects as `solob_app`. An approval row records the requester. The database refuses that requester as the approver, refuses anyone except Finance on a finance step, and refuses a payout batch that is not approved by two other people. The names commercial, recruiter, project lead, support agent and buyer are not roles in the account table; adding them would decide a permission matrix that is not set.

Each HTTP service answers `/healthz` (the process is up) and `/readyz` (the database answers). The gateway also keeps `/api/health`. `/metrics` is Prometheus text: queue depth, dead steps, the oldest human wait, and the recorded AI-call duration. Token counts and cost are not stored, so they are not emitted. A 16-character correlation id travels from the gateway to Flow, Business and School, and is written on the grader log line. A longer inbound id is ignored so a secret is not copied into the log. Log lines contain the method, the path without a query string, the status and the latency. They do not contain message bodies, addresses or secrets.

Currency of record for new amounts is `amounts.currency = USD` in `flow_config`. Further USD threshold keys exist and are NULL. They are not consulted.

`audit_events` and `step_runs` are append-only. A trigger refuses UPDATE, DELETE, and TRUNCATE, including for the table owner. `solob_app` and `solob_worker` can insert and read those tables; they cannot change or remove a row. Amount changes, human decisions, and status changes store `before_state` and `after_state`. Other audit rows leave those columns empty.

### The sales flow

`business_sales_quote` (version 1) starts from a public quote (`kind = quote` on `public_inquiries`) or from a manual entry on `/ventes`.

1. Intake copies the form from the contact page, a public quote, or a prospect entered by SOLOB+ Closer. A URL written in the message is cited and not fetched. If none is written, no company profile is produced. Rules score languages, service category, declared volume, an ISO date, and country, and they state why. The account, contact, opportunity and activities are stored from those fields only. A recorded reply stops the held J+3 and J+7 reminders. No price is added.
2. Rules score how complete the form is, keep an ISO date from the message when one is present, and set a Business category only when the service field is already one of the six categories stored on projects. Otherwise the category stays empty and the page asks a person to choose. Nothing is emailed.
3. The draft is deterministic and labelled as such. It repeats the form. A currency token that is not already in the dossier is refused.
4. A reviewer, operator or admin approves or rejects that text. Finance does not approve the text.
5. A person types the amount in USD cents. Only the `finance` role approves it. An administrator may type the initial amount and cannot approve it. Correcting that initial amount keeps the previous value, the new value, and the author. Only Finance can change it afterwards, with a mandatory reason, and only until the send is recorded. A change after approval cancels that approval until Finance validates the new amount. The history is kept in `flow_amount_revisions`.
6. A later click marks the message sent. The log transport records it. Two follow-up rows are stored as held and are not sent. After that click, the amount can no longer be changed.
7. Won or lost requires a reason. Won opens a project from the submitted fields and the approved amount. The category must be one of the six existing codes.

## Gateway pages

| Path | Who |
|---|---|
| `/staffing/candidater` | public form (unchanged fields) |
| `/staffing/suivi` | the candidate, after a one-time email code |
| `/staffing/approbations` | reviewer, operator, admin, and finance for the amount |
| `/static/flow.js` | self-hosted; no inline script |

Forms post without JavaScript. The script only refreshes the status text and submits the decision in place. CSP stays `script-src 'self'`.

## Local run

Docker (from `apps/`, secrets only in an untracked `.env`):

```bash
cd apps
printf '%s\n' "POSTGRES_PASSWORD=$(openssl rand -hex 24)" "SESSION_SECRET=$(openssl rand -hex 32)" "SERVICE_SECRET=$(openssl rand -hex 32)" "APP_ENV=development" > .env
docker compose --env-file .env up --build --wait
```

The gateway listens on `http://127.0.0.1:8100`.

Without Docker: PostgreSQL 16, apply `db/migrations/001`–`004`, `012` and `013` (or `cargo run -- migrate` in `apps/gateway`), build `apps/grading` (`solob-grade`), then:

```bash
export APP_ENV=development DATABASE_URL=postgres://solob:solob@127.0.0.1:5432/solob
export SESSION_SECRET=$(openssl rand -hex 32) SERVICE_SECRET=$(openssl rand -hex 32)
export GRADER_BIN=$PWD/apps/grading/build/solob-grade MAIL_TRANSPORT=log
cd apps/flow && uvicorn solob_flow.app:app --host 127.0.0.1 --port 8103
# other shell
cd apps/gateway && FLOW_SERVICE_URL=http://127.0.0.1:8103 cargo run
```

School (`:8101`) and Business (`:8102`) are not required for this one flow. They remain part of the full compose file.

## Tests

```bash
# engine + flow, needs TEST_DATABASE_ADMIN_URL and the grader binary
cd apps/flow && python -m pytest -q

# gateway pages, same admin URL
cd apps/gateway && cargo test --locked
```

CI runs both. The archived Next.js jobs are no longer in `.github/workflows/ci.yml`. The archive remains in the tree.

# SOLOB — architecture

SOLOB is an enterprise AI workflow platform: **AI proposes, rules decide, a human validates**. The company runs that platform on its own operations first (Business, Staffing, School, Finance, Support, Procurement). This document describes the stack that is actually in the tree. The old Next.js application is archived under `archive/legacy-nextjs/` and is not deployed.

## Shape

```
Browser
  │  HTML from the gateway, cookie session, CSRF
  │  one self-hosted script (/static/flow.js) on the flow pages only
  ▼
gateway-rust (Axum) :8100          the only process exposed to browsers
  │  security headers, CSP script-src 'self', sessions, CSRF, RBAC
  ├──▶ school-python  :8101        School, plus the C++ grader it already calls
  ├──▶ business-java  :8102        Business (to be replaced by Python over time)
  └──▶ flow-python    :8103        workflow engine, this staffing flow
           │
           ▼
     PostgreSQL 16    schema, sessions, rate limits, and the job queue
```

Java (Business) and C++ (the corrector) stay for now. New workflow, domain, School and AI work goes to Python. A later deployment target is an Ubuntu 24.04 VM behind Cloudflare. That deployment is not part of this tree.

## SOLOB Flow

The engine lives in `polyglot/flow-python` (`solob_flow`).

- A **definition** is code: steps, and transitions guarded by named rules. `staffing_language_mission` (version 1) is the first definition.
- An **instance** is a row in `flow_instances` (migration `db/migrations/012_flow_engine.sql`, additive). Context is JSON. An idempotency key makes a second start of the same candidature return the same dossier.
- **System steps** run inside a Postgres transaction and are claimed through `flow_jobs` (`FOR UPDATE`, attempts, dead-letter after the max). A crash mid-step rolls back the side effects; the worker retries.
- **Human steps** open a row in `flow_approvals`. Approve and reject are audited in `flow_events` and, for the language rule, in `audit_events`.
- **Wait steps** pause until an external command (here, the language-test answers).
- The **worker** thread polls new staffing candidatures and resumes instances left in `running`. The HTTP API drives the same steps immediately so a person does not have to wait for the poll.

### The staffing flow

1. A person posts the existing form `POST /staffing/candidater`. The candidature is stored in `public_inquiries` even if Flow is down.
2. When `FLOW_SERVICE_URL` is set, the gateway asks Flow to start the dossier and sets an HttpOnly cookie `solob_flow`. The token is not put in the URL.
3. Flow opens a School exercise (`school_exercises`) and scores the copy with the existing C++ binary (`solob-grade`, protocol `SOLOBGRADE1`). The pass mark is the existing `talent_assessments.passing_score` default, **75**, which is also the grader's "strong" band. The page says this is an automatic check, not an external certificate.
4. A passed check records `LANGUAGE_PROFICIENCY` with `passed = true`. A failed check does not.
5. A reviewer, operator or admin decides in `/staffing/approbations`. **Approve is refused while the language is not verified** (`UNVERIFIED_LANGUAGE_PROFICIENCY`, audit `TASK_ASSIGNMENT_BLOCKED_UNVERIFIED_LANGUAGE`). No task row is written.
6. On approval, Flow creates an internal staffing mission and assigns the person. Compensation is **0 XOF** because no amount is configured. The provider mode stays `DISABLED_NO_LIVE_TRANSFER`.
7. On rejection, a notification stores the reason. The person sees the same reason on `/staffing/suivi`.

Thresholds in CFA francs are rows in `flow_config`, inserted with `value_text` NULL:

- `approval.amount.staffing_mission_xof`
- `approval.amount.procurement_xof`
- `approval.amount.finance_payout_xof`

NULL means unset. The engine does not substitute a number. The other two keys exist for later Finance and Procurement flows; nothing reads them yet.

## Gateway pages

| Path | Who |
|---|---|
| `/staffing/candidater` | public form (unchanged fields) |
| `/staffing/suivi` | the candidate, cookie or a code they paste |
| `/staffing/approbations` | reviewer, operator, admin |
| `/static/flow.js` | self-hosted; no inline script |

Forms post without JavaScript. The script only refreshes the status text and submits the decision in place. CSP stays `script-src 'self'`.

## Local run

Docker (from `polyglot/`, secrets only in an untracked `.env`):

```bash
cd polyglot
printf '%s\n' "POSTGRES_PASSWORD=$(openssl rand -hex 24)" "SESSION_SECRET=$(openssl rand -hex 32)" "SERVICE_SECRET=$(openssl rand -hex 32)" "APP_ENV=development" > .env
docker compose --env-file .env up --build --wait
```

The gateway listens on `http://127.0.0.1:8100`.

Without Docker: PostgreSQL 16, apply `db/migrations/001`–`004` and `012` (or `cargo run -- migrate` in `polyglot/gateway-rust`), build `polyglot/grading-cpp` (`solob-grade`), then:

```bash
export APP_ENV=development DATABASE_URL=postgres://solob:solob@127.0.0.1:5432/solob
export SESSION_SECRET=$(openssl rand -hex 32) SERVICE_SECRET=$(openssl rand -hex 32)
export GRADER_BIN=$PWD/polyglot/grading-cpp/build/solob-grade
cd polyglot/flow-python && uvicorn solob_flow.app:app --host 127.0.0.1 --port 8103
# other shell
cd polyglot/gateway-rust && FLOW_SERVICE_URL=http://127.0.0.1:8103 cargo run
```

School (`:8101`) and Business (`:8102`) are not required for this one flow. They remain part of the full compose file.

## Tests

```bash
# engine + flow, needs TEST_DATABASE_ADMIN_URL and the grader binary
cd polyglot/flow-python && python -m pytest -q

# gateway pages, same admin URL
cd polyglot/gateway-rust && cargo test --locked
```

CI runs both, and still runs the archived Next.js jobs. Those jobs apply `db/migrations/*.sql`, including `012`.

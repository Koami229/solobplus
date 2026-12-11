//! Inbox and status pages. Decisions are rendered from Postgres; the engine is not required to read them.
use axum::{
    body::Body,
    http::{Request, StatusCode},
    Router,
};
use http_body_util::BodyExt;
use serde_json::json;
use solob_gateway::{app, config::Config, crypto, db};
use sqlx::PgPool;
use std::sync::Arc;
use tower::ServiceExt;

async fn fresh_db() -> Option<PgPool> {
    let Ok(admin) = std::env::var("TEST_DATABASE_ADMIN_URL") else {
        eprintln!("SKIP: TEST_DATABASE_ADMIN_URL unset");
        return None;
    };
    let name = format!("solob_flow_{}", crypto::random_hex(4));
    let a = PgPool::connect(&admin).await.unwrap();
    sqlx::query(&format!("CREATE DATABASE {name}"))
        .execute(&a)
        .await
        .unwrap();
    let pool = PgPool::connect(&format!("{}/{}", admin.rsplit_once('/').unwrap().0, name))
        .await
        .unwrap();
    db::migrate(&pool).await.unwrap();
    Some(pool)
}

fn router(pool: &PgPool) -> Router {
    app::router(app::AppState {
        pool: pool.clone(),
        cfg: Arc::new(Config::test_default()),
        http: reqwest::Client::new(),
    })
}

async fn send(r: &Router, req: Request<Body>) -> (StatusCode, String, Option<String>) {
    let res = r.clone().oneshot(req).await.unwrap();
    let status = res.status();
    let csp = res
        .headers()
        .get("content-security-policy")
        .map(|v| v.to_str().unwrap().to_string());
    let bytes = res.into_body().collect().await.unwrap().to_bytes();
    (status, String::from_utf8(bytes.to_vec()).unwrap(), csp)
}

async fn reviewer(r: &Router, pool: &PgPool) -> String {
    let (st, body, _) = send(r, Request::post("/api/auth").header("host", "app.test").header("content-type", "application/json")
        .body(Body::from(json!({"action":"register","email":"revue.ui@example.org","password":"Password123!","fullName":"Revue","role":"student"}).to_string())).unwrap()).await;
    assert_eq!(st, StatusCode::CREATED, "{body}");
    sqlx::query(
        "UPDATE users SET role='reviewer', pillar='business' WHERE email='revue.ui@example.org'",
    )
    .execute(pool)
    .await
    .unwrap();
    let res = r.clone().oneshot(Request::post("/api/auth").header("host", "app.test").header("content-type", "application/json")
        .body(Body::from(json!({"action":"login","email":"revue.ui@example.org","password":"Password123!"}).to_string())).unwrap()).await.unwrap();
    let cookies: Vec<String> = res
        .headers()
        .get_all("set-cookie")
        .iter()
        .map(|v| v.to_str().unwrap().split(';').next().unwrap().to_string())
        .collect();
    let s = cookies
        .iter()
        .find_map(|c| c.strip_prefix("solob_session="))
        .unwrap();
    let c = cookies
        .iter()
        .find_map(|c| c.strip_prefix("solob_csrf="))
        .unwrap();
    format!("solob_session={s}; solob_csrf={c}")
}

fn seed_sql() -> &'static str {
    "INSERT INTO public_inquiries (id, kind, service, full_name, email, organization, availability, skills, languages, message)
     VALUES ('inq_ui', 'talent', 'staffing', 'Ama K', 'ama.ui@example.org', 'Cotonou', 'plein', 'Relecture', 'fon', 'Candidature visible dans la file.');
     INSERT INTO workflow_runs (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key)
     VALUES ('flw_ui', 'staffing_language_mission', 1, 'public_inquiry', 'inq_ui', 'waiting_human', 'human_review',
       '{\"language_code\":\"fon\",\"language_verified\":true,\"score_percent\":100,\"prompts\":[{\"id\":\"q1\",\"prompt\":\"Écrivez une phrase de contrôle.\"}]}',
       'inquiry:inq_ui');
     INSERT INTO human_tasks (id, instance_id, step, status) VALUES ('apr_ui', 'flw_ui', 'human_review', 'pending');
     INSERT INTO workflow_runs (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key)
     VALUES ('flw_wait', 'staffing_language_mission', 1, 'public_inquiry', 'inq_ui', 'waiting', 'await_test',
       '{\"language_code\":\"fon\",\"language_verified\":false,\"prompts\":[{\"id\":\"q1\",\"prompt\":\"Écrivez une phrase de contrôle.\"}]}',
       'inquiry:inq_ui_wait');"
}

#[tokio::test]
async fn thresholds_stay_unset_and_pages_keep_a_strict_csp() {
    let Some(pool) = fresh_db().await else { return };
    let nulls: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM flow_config WHERE value_text IS NULL AND key LIKE 'approval.amount.%'")
        .fetch_one(&pool).await.unwrap();
    assert_eq!(nulls, 6);
    let currency: String =
        sqlx::query_scalar("SELECT value_text FROM flow_config WHERE key='amounts.currency'")
            .fetch_one(&pool)
            .await
            .unwrap();
    assert_eq!(currency, "USD");
    sqlx::raw_sql(seed_sql()).execute(&pool).await.unwrap();
    let token = "ab".repeat(20);
    let hash = crypto::sha256_hex(&token);
    sqlx::query("INSERT INTO flow_access_sessions (id, instance_id, email, token_hash, expires_at) VALUES ('fas_ui', 'flw_wait', 'ama.ui@example.org', $1, now() + interval '1 day')")
        .bind(hash).execute(&pool).await.unwrap();

    let r = router(&pool);
    let (st, js, _) = send(
        &r,
        Request::get("/static/flow.js")
            .header("host", "app.test")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK);
    assert!(js.contains("fetch("));
    assert!(!js.contains("eval("));

    let (st, anon, _) = send(
        &r,
        Request::get("/staffing/approbations")
            .header("host", "app.test")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::UNAUTHORIZED);
    assert!(anon.contains("Connectez-vous"));

    let ck = reviewer(&r, &pool).await;
    let (st, inbox, csp) = send(
        &r,
        Request::get("/staffing/approbations")
            .header("host", "app.test")
            .header("cookie", &ck)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{inbox}");
    assert!(inbox.contains("Ama K"));
    assert!(inbox.contains("Approuver"));
    assert!(inbox.contains("src=\"/static/flow.js\""));
    assert!(!inbox.contains("onclick"));
    assert_eq!(inbox.matches("<script").count(), 1);
    assert!(csp.unwrap().contains("script-src 'self'"));
    assert!(inbox.contains("Comptabilité"));
    assert!(inbox.contains("USD"));
    assert!(!inbox.contains("francs CFA"));
    assert!(!inbox.contains("FCFA"));
    for banned in ["Sofitel", "€", "$"] {
        assert!(!inbox.contains(banned), "{banned}");
    }

    let (st, _, _) = send(&r, Request::post("/api/auth").header("host", "app.test").header("content-type", "application/json")
        .body(Body::from(json!({"action":"register","email":"eleve.ui@example.org","password":"Password123!","fullName":"Eleve","role":"student"}).to_string())).unwrap()).await;
    assert_eq!(st, StatusCode::CREATED);
    let res = r.clone().oneshot(Request::post("/api/auth").header("host", "app.test").header("content-type", "application/json")
        .body(Body::from(json!({"action":"login","email":"eleve.ui@example.org","password":"Password123!"}).to_string())).unwrap()).await.unwrap();
    let cookies: Vec<String> = res
        .headers()
        .get_all("set-cookie")
        .iter()
        .map(|v| v.to_str().unwrap().split(';').next().unwrap().to_string())
        .collect();
    let student = format!(
        "solob_session={}; solob_csrf={}",
        cookies
            .iter()
            .find_map(|c| c.strip_prefix("solob_session="))
            .unwrap(),
        cookies
            .iter()
            .find_map(|c| c.strip_prefix("solob_csrf="))
            .unwrap()
    );
    let (st, denied, _) = send(
        &r,
        Request::get("/staffing/approbations")
            .header("host", "app.test")
            .header("cookie", &student)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::FORBIDDEN, "{denied}");

    let (st, status_page, _) = send(
        &r,
        Request::get("/staffing/suivi")
            .header("host", "app.test")
            .header("cookie", format!("solob_flow_session={token}"))
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{status_page}");
    assert!(status_page.contains("Écrivez une phrase de contrôle."));
    assert!(status_page.contains("src=\"/static/flow.js\""));
    assert_eq!(status_page.matches("<script").count(), 1);

    let (st, bare, _) = send(
        &r,
        Request::get("/staffing/suivi")
            .header("host", "app.test")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK);
    assert!(bare.contains("usage unique"));
    assert!(bare.contains("name=\"email\""));
    assert!(!bare.contains("Écrivez une phrase"));

    let csrf = ck.split("solob_csrf=").nth(1).unwrap();
    let (st, body, _) = send(
        &r,
        Request::post("/staffing/approbations/flw_ui/decision")
            .header("host", "app.test")
            .header("cookie", &ck)
            .header("content-type", "application/x-www-form-urlencoded")
            .body(Body::from(format!(
                "csrf={csrf}&decision=approve&reason=&idempotency_key=once"
            )))
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::SERVICE_UNAVAILABLE, "{body}");
    assert!(body.contains("démarré"), "{body}");
}

async fn login(r: &Router, pool: &PgPool, email: &str, role: &str) -> String {
    let (st, body, _) = send(r, Request::post("/api/auth").header("host", "app.test").header("content-type", "application/json")
        .body(Body::from(json!({"action":"register","email":email,"password":"Password123!","fullName":"Montant","role":"student"}).to_string())).unwrap()).await;
    assert_eq!(st, StatusCode::CREATED, "{body}");
    sqlx::query("UPDATE users SET role=$1, pillar='core' WHERE email=$2")
        .bind(role)
        .bind(email)
        .execute(pool)
        .await
        .unwrap();
    let res = r
        .clone()
        .oneshot(
            Request::post("/api/auth")
                .header("host", "app.test")
                .header("content-type", "application/json")
                .body(Body::from(
                    json!({"action":"login","email":email,"password":"Password123!"}).to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    let cookies: Vec<String> = res
        .headers()
        .get_all("set-cookie")
        .iter()
        .map(|v| v.to_str().unwrap().split(';').next().unwrap().to_string())
        .collect();
    let s = cookies
        .iter()
        .find_map(|c| c.strip_prefix("solob_session="))
        .unwrap();
    let c = cookies
        .iter()
        .find_map(|c| c.strip_prefix("solob_csrf="))
        .unwrap();
    format!("solob_session={s}; solob_csrf={c}")
}

#[tokio::test]
async fn finance_sees_modify_amount_and_admin_does_not() {
    let Some(pool) = fresh_db().await else { return };
    sqlx::raw_sql(
        "INSERT INTO public_inquiries (id, kind, service, full_name, email, organization, availability, skills, languages, message)
         VALUES ('inq_amt_done','talent','staffing','Kofi Done','kofi.done@example.org','Cotonou','plein','Relecture','fon','Dossier affecté.'),
                ('inq_amt_fin','talent','staffing','Ama Fin','ama.fin@example.org','Cotonou','plein','Relecture','fon','Dossier comptable.'),
                ('inq_sale_wait','quote','studio','Awa Send','awa.send@example.org','','','','fon','Demande avant envoi.'),
                ('inq_sale_fin','quote','studio','Awa Fin','awa.fin@example.org','','','','fon','Demande au montant.');
         INSERT INTO workflow_runs (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key)
         VALUES ('flw_amt_done','staffing_language_mission',2,'public_inquiry','inq_amt_done','completed','done',
                 '{\"amount_minor\":1500,\"currency\":\"USD\"}','inquiry:inq_amt_done'),
                ('flw_amt_fin','staffing_language_mission',2,'public_inquiry','inq_amt_fin','waiting_human','finance_amount',
                 '{\"amount_minor\":1500,\"currency\":\"USD\"}','inquiry:inq_amt_fin'),
                ('flw_sale_wait','business_sales_quote',1,'public_inquiry','inq_sale_wait','waiting_human','await_send',
                 '{\"amount_minor\":2500,\"currency\":\"USD\"}','quote:inq_sale_wait'),
                ('flw_sale_fin','business_sales_quote',1,'public_inquiry','inq_sale_fin','waiting_human','finance_amount',
                 '{\"amount_minor\":2500,\"currency\":\"USD\"}','quote:inq_sale_fin');",
    ).execute(&pool).await.unwrap();
    let r = router(&pool);
    let finance = login(&r, &pool, "finance.ui.modify@example.org", "finance").await;
    let admin = login(&r, &pool, "admin.ui.modify@example.org", "admin").await;

    let (st, inbox, _) = send(
        &r,
        Request::get("/staffing/approbations")
            .header("host", "app.test")
            .header("cookie", &finance)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{inbox}");
    assert!(inbox.contains("Modifier le montant"), "{inbox}");
    assert!(inbox.contains("Motif de la modification"), "{inbox}");
    assert!(!inbox.contains("pas tranché"), "{inbox}");
    let (st, admin_inbox, _) = send(
        &r,
        Request::get("/staffing/approbations")
            .header("host", "app.test")
            .header("cookie", &admin)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{admin_inbox}");
    assert!(
        admin_inbox.contains("Enregistrer le montant"),
        "{admin_inbox}"
    );
    assert!(
        !admin_inbox.contains("Modifier le montant"),
        "{admin_inbox}"
    );
    assert!(!admin_inbox.contains("pas tranché"), "{admin_inbox}");
    assert!(
        admin_inbox.contains("Après approbation, seule la comptabilité peut le modifier"),
        "{admin_inbox}"
    );

    let (st, sale, _) = send(
        &r,
        Request::get("/ventes/flw_sale_wait")
            .header("host", "app.test")
            .header("cookie", &finance)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{sale}");
    assert!(sale.contains("Modifier le montant"), "{sale}");
    assert!(!sale.contains("Marquer comme envoyé"), "{sale}");
    assert!(!sale.contains("pas tranché"), "{sale}");
    let (st, admin_sale, _) = send(
        &r,
        Request::get("/ventes/flw_sale_fin")
            .header("host", "app.test")
            .header("cookie", &admin)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{admin_sale}");
    assert!(
        admin_sale.contains("Enregistrer le montant"),
        "{admin_sale}"
    );
    assert!(!admin_sale.contains("Modifier le montant"), "{admin_sale}");
    assert!(!admin_sale.contains("pas tranché"), "{admin_sale}");

    let csrf = finance.split("solob_csrf=").nth(1).unwrap();
    let (st, missing_reason, _) = send(
        &r,
        Request::post("/staffing/approbations/flw_amt_done/decision")
            .header("host", "app.test")
            .header("cookie", &finance)
            .header("content-type", "application/x-www-form-urlencoded")
            .body(Body::from(format!(
                "csrf={csrf}&decision=modify_amount&amount_cents=1800&reason=&idempotency_key=mod1"
            )))
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::BAD_REQUEST, "{missing_reason}");
    assert!(missing_reason.contains("motif"), "{missing_reason}");
    let admin_csrf = admin.split("solob_csrf=").nth(1).unwrap();
    let (st, denied, _) = send(&r, Request::post("/staffing/approbations/flw_amt_done/decision").header("host", "app.test").header("cookie", &admin)
        .header("content-type", "application/x-www-form-urlencoded")
        .body(Body::from(format!("csrf={admin_csrf}&decision=modify_amount&amount_cents=1800&reason=Interdit&idempotency_key=mod2"))).unwrap()).await;
    assert_eq!(st, StatusCode::FORBIDDEN, "{denied}");
    assert!(
        denied.contains("Seul le rôle Comptabilité et Finance peut modifier un montant."),
        "{denied}"
    );
    let (st, called, _) = send(&r, Request::post("/ventes/flw_sale_wait").header("host", "app.test").header("cookie", &finance)
        .header("content-type", "application/x-www-form-urlencoded")
        .body(Body::from(format!("csrf={csrf}&decision=modify_amount&amount_cents=2700&reason=Ajustement%20avant%20envoi"))).unwrap()).await;
    assert_eq!(st, StatusCode::SERVICE_UNAVAILABLE, "{called}");
    assert!(called.contains("démarré"), "{called}");
}

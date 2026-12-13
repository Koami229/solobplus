//! Shared flow screens. An administrator never approves a finance step.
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
    let name = format!("solob_scr_{}", crypto::random_hex(4));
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
    let kind = res
        .headers()
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .map(|v| v.to_string());
    let bytes = res.into_body().collect().await.unwrap().to_bytes();
    (status, String::from_utf8(bytes.to_vec()).unwrap(), kind)
}

async fn session(r: &Router, pool: &PgPool, email: &str, role: &str) -> String {
    let (st, body, _) = send(
        r,
        Request::post("/api/auth")
            .header("host", "app.test")
            .header("content-type", "application/json")
            .body(Body::from(
                json!({"action":"register","email":email,"password":"Password123!","fullName":"Ecran","role":"student"}).to_string(),
            ))
            .unwrap(),
    )
    .await;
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
async fn shared_inbox_keeps_finance_approval_away_from_admin() {
    let Some(pool) = fresh_db().await else { return };
    let r = router(&pool);
    let admin = session(&r, &pool, "ecran.admin@example.org", "admin").await;
    let finance = session(&r, &pool, "ecran.fin@example.org", "finance").await;
    let uid: String =
        sqlx::query_scalar("SELECT id FROM users WHERE email='ecran.admin@example.org'")
            .fetch_one(&pool)
            .await
            .unwrap();
    sqlx::query(
        "INSERT INTO workflow_runs (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key) \
         VALUES ('flw_scr', 'finance_document', 1, 'finance_document', 'fin_scr', 'waiting_human', 'finance_amount', '{\"extracted_amount_minor\":100}', 'finance:fin_scr')"
    ).execute(&pool).await.unwrap();
    sqlx::query(
        "INSERT INTO finance_documents (id, kind, source_text, submitted_by, status, instance_id) VALUES ('fin_scr','payable','montant_cents: 100',$1,'open','flw_scr')"
    ).bind(&uid).execute(&pool).await.unwrap();
    sqlx::query(
        "INSERT INTO workflow_runs (id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key) \
         VALUES ('flw_staff', 'staffing_language_mission', 3, 'public_inquiry', 'inq_scr', 'waiting_human', 'human_review', '{}', 'inquiry:inq_scr')"
    ).execute(&pool).await.unwrap();

    let (st, inbox, _) = send(
        &r,
        Request::get("/flux")
            .header("host", "app.test")
            .header("cookie", &admin)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{inbox}");
    assert!(inbox.contains("Finance"));
    assert!(inbox.contains("Staffing"));
    assert!(inbox.contains("/finance/fin_scr"));
    assert!(inbox.contains("Comptabilité et Finance"));
    assert!(!inbox.contains("value=\"approve\""));

    let (st, admin_doc, _) = send(
        &r,
        Request::get("/finance/fin_scr")
            .header("host", "app.test")
            .header("cookie", &admin)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{admin_doc}");
    assert!(admin_doc.contains("pas l'approuver"));
    assert!(admin_doc.contains("Enregistrer le montant"));
    assert!(!admin_doc.contains("value=\"approve\""));
    assert!(admin_doc.contains("Pourquoi ?"));

    let (st, fin_doc, _) = send(
        &r,
        Request::get("/finance/fin_scr")
            .header("host", "app.test")
            .header("cookie", &finance)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{fin_doc}");
    assert!(fin_doc.contains("value=\"approve\""));
    assert!(fin_doc.contains("Modifier le montant"));

    let csrf = admin.split("solob_csrf=").nth(1).unwrap();
    let (st, denied, _) = send(
        &r,
        Request::post("/finance/fin_scr")
            .header("host", "app.test")
            .header("cookie", &admin)
            .header("content-type", "application/x-www-form-urlencoded")
            .body(Body::from(format!("csrf={csrf}&decision=approve")))
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::BAD_REQUEST, "{denied}");
    assert!(denied.contains("Seul le rôle Comptabilité et Finance"));

    let (st, cmd, _) = send(
        &r,
        Request::get("/commande")
            .header("host", "app.test")
            .header("cookie", &admin)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{cmd}");
    assert!(cmd.contains("Chronologie"));
    assert!(cmd.contains("Document financier"));
    assert!(cmd.contains("Aucun coût n'est enregistré"));
    assert!(!cmd.contains("value=\"approve\""));

    let (st, rules, _) = send(
        &r,
        Request::get("/flux/regles")
            .header("host", "app.test")
            .header("cookie", &admin)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{rules}");
    assert!(rules.contains("Lecture seule"));
    assert!(!rules.contains("<textarea"));

    let (st, domains, _) = send(
        &r,
        Request::get("/flux/domaines")
            .header("host", "app.test")
            .header("cookie", &admin)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{domains}");
    assert!(domains.contains("Staffing"));
    assert!(domains.contains("Finance"));

    let (st, stream, kind) = send(
        &r,
        Request::get("/flux/direct")
            .header("host", "app.test")
            .header("cookie", &admin)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{stream}");
    assert!(kind.unwrap().contains("text/event-stream"));
    assert!(stream.contains("\"pending\":2"));
    assert!(stream.contains("\"staffing\":1"));
}

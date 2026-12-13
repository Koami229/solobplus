//! Finance pages. The engine is not required to read the form or the empty settings.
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
    let name = format!("solob_fin_{}", crypto::random_hex(4));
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

async fn finance_user(r: &Router, pool: &PgPool) -> String {
    let (st, body, _) = send(r, Request::post("/api/auth").header("host", "app.test").header("content-type", "application/json")
        .body(Body::from(json!({"action":"register","email":"compta.ui@example.org","password":"Password123!","fullName":"Compta","role":"student"}).to_string())).unwrap()).await;
    assert_eq!(st, StatusCode::CREATED, "{body}");
    sqlx::query(
        "UPDATE users SET role='finance', pillar='core' WHERE email='compta.ui@example.org'",
    )
    .execute(pool)
    .await
    .unwrap();
    let res = r.clone().oneshot(Request::post("/api/auth").header("host", "app.test").header("content-type", "application/json")
        .body(Body::from(json!({"action":"login","email":"compta.ui@example.org","password":"Password123!"}).to_string())).unwrap()).await.unwrap();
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
async fn finance_page_states_simulated_payment_and_empty_settings() {
    let Some(pool) = fresh_db().await else { return };
    let nulls: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM flow_config WHERE value_text IS NULL AND key LIKE 'finance.%'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    assert_eq!(nulls, 5);
    let r = router(&pool);
    let (st, anon, _) = send(
        &r,
        Request::get("/finance")
            .header("host", "app.test")
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::UNAUTHORIZED);
    assert!(anon.contains("Connectez-vous"));

    let ck = finance_user(&r, &pool).await;
    let csrf = ck.split("solob_csrf=").nth(1).unwrap();
    let (st, page, csp) = send(
        &r,
        Request::get("/finance")
            .header("host", "app.test")
            .header("cookie", &ck)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{page}");
    assert!(page.contains("Paiement simulé"));
    assert!(page.contains("Délai de relance"));
    assert!(page.contains("Écart toléré"));
    assert!(page.contains("à définir par l"));
    assert!(page.contains("Aucune passerelle"));
    assert!(!page.contains("<script"));
    assert!(csp.unwrap().contains("script-src 'self'"));

    let body = format!(
        "csrf={csrf}&form=document&kind=payable&source_text=direction%3A%20payable%0Amontant_cents%3A%20100"
    );
    let (st, stored, _) = send(
        &r,
        Request::post("/finance")
            .header("host", "app.test")
            .header("cookie", &ck)
            .header("content-type", "application/x-www-form-urlencoded")
            .body(Body::from(body))
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{stored}");
    assert!(
        stored.contains("moteur")
            || stored.contains("démarré")
            || stored.contains("pas démarré")
            || stored.contains("ne répond")
    );
    let n: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM finance_documents WHERE source_text LIKE '%montant_cents%'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    assert_eq!(n, 1);
    let kind: String = sqlx::query_scalar("SELECT kind FROM finance_documents LIMIT 1")
        .fetch_one(&pool)
        .await
        .unwrap();
    assert_eq!(kind, "payable");
}

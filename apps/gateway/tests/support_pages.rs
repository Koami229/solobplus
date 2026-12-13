//! Support and purchasing pages. The engine is not required to read the forms.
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
    let name = format!("solob_ops_{}", crypto::random_hex(4));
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

async fn send(r: &Router, req: Request<Body>) -> (StatusCode, String) {
    let res = r.clone().oneshot(req).await.unwrap();
    let status = res.status();
    let bytes = res.into_body().collect().await.unwrap().to_bytes();
    (status, String::from_utf8(bytes.to_vec()).unwrap())
}

#[tokio::test]
async fn support_and_purchasing_pages_keep_settings_empty() {
    let Some(pool) = fresh_db().await else { return };
    let nulls: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM flow_config WHERE value_text IS NULL AND key IN ('support.sla.hours','support.reply.transport','purchasing.reminder.days','purchasing.budget.default_usd')"
    ).fetch_one(&pool).await.unwrap();
    assert_eq!(nulls, 4);
    let r = router(&pool);
    let (st, created) = send(&r, Request::post("/api/auth").header("host", "app.test").header("content-type", "application/json")
        .body(Body::from(json!({"action":"register","email":"ops.ui@example.org","password":"Password123!","fullName":"Ops","role":"student"}).to_string())).unwrap()).await;
    assert_eq!(st, StatusCode::CREATED, "{created}");
    sqlx::query(
        "UPDATE users SET role='operator', pillar='business' WHERE email='ops.ui@example.org'",
    )
    .execute(&pool)
    .await
    .unwrap();
    let res = r.clone().oneshot(Request::post("/api/auth").header("host", "app.test").header("content-type", "application/json")
        .body(Body::from(json!({"action":"login","email":"ops.ui@example.org","password":"Password123!"}).to_string())).unwrap()).await.unwrap();
    let cookies: Vec<String> = res
        .headers()
        .get_all("set-cookie")
        .iter()
        .map(|v| v.to_str().unwrap().split(';').next().unwrap().to_string())
        .collect();
    let session = cookies
        .iter()
        .find_map(|c| c.strip_prefix("solob_session="))
        .unwrap();
    let csrf = cookies
        .iter()
        .find_map(|c| c.strip_prefix("solob_csrf="))
        .unwrap();
    let ck = format!("solob_session={session}; solob_csrf={csrf}");
    let (st, page) = send(
        &r,
        Request::get("/support")
            .header("host", "app.test")
            .header("cookie", &ck)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{page}");
    assert!(page.contains("Aucun message"));
    assert!(page.contains("Délai de réponse"));
    assert!(page.contains("à définir par l"));
    assert!(!page.contains("<script"));
    let (st, achats) = send(
        &r,
        Request::get("/achats")
            .header("host", "app.test")
            .header("cookie", &ck)
            .body(Body::empty())
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{achats}");
    assert!(achats.contains("Délai de relance"));
    assert!(achats.contains("à définir par l"));
    assert!(achats.contains("Aucun fournisseur"));
    let body = format!("csrf={csrf}&source_text=categorie%3A%20materiel");
    let (st, stored) = send(
        &r,
        Request::post("/achats")
            .header("host", "app.test")
            .header("cookie", &ck)
            .header("content-type", "application/x-www-form-urlencoded")
            .body(Body::from(body))
            .unwrap(),
    )
    .await;
    assert_eq!(st, StatusCode::OK, "{stored}");
    let n: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM purchase_requests")
        .fetch_one(&pool)
        .await
        .unwrap();
    assert_eq!(n, 1);
}

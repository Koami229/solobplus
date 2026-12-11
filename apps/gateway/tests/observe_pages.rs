//! Health, readiness and metrics. No address and no secret in the payload.
use axum::{body::Body, http::Request};
use http_body_util::BodyExt;
use solob_gateway::{app, config::Config, crypto, db};
use sqlx::PgPool;
use std::sync::Arc;
use tower::ServiceExt;

async fn fresh_db() -> Option<PgPool> {
    let Ok(admin) = std::env::var("TEST_DATABASE_ADMIN_URL") else {
        eprintln!("SKIP: TEST_DATABASE_ADMIN_URL unset");
        return None;
    };
    let name = format!("solob_obs_{}", crypto::random_hex(4));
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

#[tokio::test]
async fn health_and_metrics_carry_a_correlation_id_and_no_cost() {
    let Some(pool) = fresh_db().await else { return };
    let r = app::router(app::AppState {
        pool,
        cfg: Arc::new(Config::test_default()),
        http: reqwest::Client::new(),
    });
    let res = r
        .clone()
        .oneshot(
            Request::get("/healthz")
                .header("host", "app.test")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let id = res
        .headers()
        .get("x-solob-request-id")
        .unwrap()
        .to_str()
        .unwrap()
        .to_string();
    assert_eq!(id.len(), 16);
    let echoed = r
        .clone()
        .oneshot(
            Request::get("/api/healthz")
                .header("host", "app.test")
                .header("x-solob-request-id", "abcdef0123456789")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(
        echoed
            .headers()
            .get("x-solob-request-id")
            .unwrap()
            .to_str()
            .unwrap(),
        "abcdef0123456789"
    );
    let ignored = r
        .clone()
        .oneshot(
            Request::get("/healthz")
                .header("host", "app.test")
                .header("x-solob-request-id", "this-is-not-a-16-hex-id")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_ne!(
        ignored
            .headers()
            .get("x-solob-request-id")
            .unwrap()
            .to_str()
            .unwrap(),
        "this-is-not-a-16-hex-id"
    );
    let ready = r
        .clone()
        .oneshot(
            Request::get("/readyz")
                .header("host", "app.test")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let ready_body = String::from_utf8(
        ready
            .into_body()
            .collect()
            .await
            .unwrap()
            .to_bytes()
            .to_vec(),
    )
    .unwrap();
    assert!(ready_body.contains("\"database\":\"up\""));
    let metrics = r
        .clone()
        .oneshot(
            Request::get("/metrics")
                .header("host", "app.test")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let text = String::from_utf8(
        metrics
            .into_body()
            .collect()
            .await
            .unwrap()
            .to_bytes()
            .to_vec(),
    )
    .unwrap();
    assert!(text.contains("solob_gateway_up 1"));
    assert!(text.contains("solob_human_wait_oldest_seconds"));
    assert!(text.contains("solob_step_jobs_dead"));
    assert!(text.contains("No token count and no cost"));
    assert!(!text.contains('@'));
    assert!(!text.contains("solob_ai_cost"));
}

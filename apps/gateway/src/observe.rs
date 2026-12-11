//! Request correlation and process metrics. No secret and no personal field is recorded.
use std::sync::atomic::{AtomicU64, Ordering};

pub const HEADER: &str = "x-solob-request-id";

pub static HTTP_REQUESTS: AtomicU64 = AtomicU64::new(0);
pub static HTTP_LATENCY_MS: AtomicU64 = AtomicU64::new(0);

tokio::task_local! {
    pub static REQUEST_ID: String;
}

pub fn current_request_id() -> Option<String> {
    REQUEST_ID.try_with(|id| id.clone()).ok()
}

/// Accept only an id this process would mint. A longer value is ignored so a secret is not logged.
pub fn accept_request_id(raw: Option<&str>) -> String {
    if let Some(value) = raw.map(str::trim) {
        if value.len() == 16 && value.chars().all(|c| c.is_ascii_hexdigit()) {
            return value.to_ascii_lowercase();
        }
    }
    crate::crypto::random_hex(8)
}

/// Drop a query string and any address that landed in the path.
pub fn safe_path(path: &str) -> String {
    let path = path.split('?').next().unwrap_or("/");
    if path.contains('@') {
        "/".to_string()
    } else {
        path.to_string()
    }
}

pub fn note_request(latency_ms: u64) {
    HTTP_REQUESTS.fetch_add(1, Ordering::Relaxed);
    HTTP_LATENCY_MS.fetch_add(latency_ms, Ordering::Relaxed);
}

pub fn gateway_counters() -> (u64, u64) {
    (
        HTTP_REQUESTS.load(Ordering::Relaxed),
        HTTP_LATENCY_MS.load(Ordering::Relaxed),
    )
}

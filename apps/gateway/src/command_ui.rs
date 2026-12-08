//! Command centre: runs, failed steps, AI calls. Counts only, no dossier text.
use crate::{app::AppState, error::AppError, site, ui};
use axum::{extract::State, http::{HeaderMap, StatusCode}, response::Response};

const ROLES: &[&str] = &["reviewer", "operator", "admin", "finance"];

pub async fn page(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    let allowed = user.as_ref().map(|u| u.is_active && ROLES.contains(&u.role.as_str())).unwrap_or(false);
    if !allowed {
        let msg = if user.is_none() { "Connectez-vous pour le centre de commande." } else { "Ce compte ne peut pas ouvrir le centre de commande." };
        let status = if user.is_none() { StatusCode::UNAUTHORIZED } else { StatusCode::FORBIDDEN };
        let main = format!("<article class=\"sheet\"><div class=\"wrap\"><h1>Centre de commande</h1><p class=\"err\">{}</p></div></article>", ui::esc(msg));
        return Ok(render(&s, status, &issued, user.as_ref(), &main));
    }
    let mut tx = crate::db::staff_tx(&s.pool).await?;
    let runs: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM workflow_runs").fetch_one(&mut *tx).await.unwrap_or(0);
    let dead: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM step_jobs WHERE status='dead'").fetch_one(&mut *tx).await.unwrap_or(0);
    let calls: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM ai_calls").fetch_one(&mut *tx).await.unwrap_or(0);
    tx.commit().await?;
    let main = format!(
        "<article class=\"sheet\"><div class=\"wrap\"><p class=\"eyebrow\">Plateforme</p><h1>Centre de commande</h1>\
<p>Exécutions : <strong>{runs}</strong>.</p>\
<p>Étapes en échec : <strong>{dead}</strong>.</p>\
<p>Appels d'écriture : <strong>{calls}</strong>.</p>\
<p class=\"note\">Les métriques brutes sont sur le service flow, chemin /metrics. Cette page ne montre pas le contenu des dossiers.</p></div></article>"
    );
    Ok(render(&s, StatusCode::OK, &issued, user.as_ref(), &main))
}

fn render(s: &AppState, status: StatusCode, issued: &site::Issued, user: Option<&crate::rbac::AuthUser>, main: &str) -> Response {
    let mut res = site::page(status, &s.cfg, site::document("Centre de commande — SOLOB", "core", &issued.token, user, main), issued);
    res.headers_mut().insert(axum::http::header::CACHE_CONTROL, axum::http::HeaderValue::from_static("no-store"));
    res
}

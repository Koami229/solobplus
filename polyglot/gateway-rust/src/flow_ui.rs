//! Approval inbox and staffing-flow status. HTML is rendered here; decisions go to the Python engine.
use crate::{app::AppState, crypto, error::AppError, http as h, rate_limit, site, ui};
use axum::{
    extract::{Path, State},
    http::{header, HeaderMap, StatusCode},
    response::{IntoResponse, Redirect, Response},
    Form, Json,
};
use serde_json::{json, Value};
use sqlx::Row;
use std::collections::HashMap;
use std::time::Duration;

const FLOW_JS: &str = include_str!("assets/flow.js");
const FLOW_COOKIE: &str = "solob_flow";
const REVIEW_ROLES: &[&str] = &["reviewer", "operator", "admin"];

struct CallError {
    status: u16,
    message: String,
}

pub async fn after_talent_application(s: &AppState, inquiry_id: &str) -> Option<Response> {
    let base = s.cfg.flow_url.as_ref()?;
    if inquiry_id.is_empty() || !inquiry_id.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
        return None;
    }
    let token = crypto::random_hex(32);
    let url = format!("{}/v1/inquiries/{inquiry_id}/start", base.trim_end_matches('/'));
    let sent = s.http.post(url)
        .header("x-solob-service-secret", &s.cfg.service_secret)
        .timeout(Duration::from_secs(20))
        .json(&json!({"accessToken": token}))
        .send()
        .await;
    match sent {
        Ok(res) if res.status().is_success() => {
            let mut response = Redirect::to("/staffing/suivi").into_response();
            if let Ok(cookie) = flow_cookie(&s.cfg, &token) {
                response.headers_mut().insert(header::SET_COOKIE, cookie);
            }
            Some(response)
        }
        Ok(res) => {
            tracing::warn!(status = res.status().as_u16(), "flow start rejected");
            None
        }
        Err(e) => {
            tracing::warn!(error = %e, "flow start unreachable");
            None
        }
    }
}

pub async fn flow_js() -> Response {
    (
        [
            (header::CONTENT_TYPE, "application/javascript; charset=utf-8"),
            (header::CACHE_CONTROL, "public, max-age=3600"),
        ],
        FLOW_JS,
    )
        .into_response()
}

pub async fn suivi_get(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    if !flow_ready(&s).await? {
        return Ok(render(&s.cfg, StatusCode::SERVICE_UNAVAILABLE, &issued, user.as_ref(), "Suivi — SOLOB", &missing(), None));
    }
    let token = flow_token(&hm);
    let main = match token.as_deref().and_then(|t| if token_ok(t) { Some(t) } else { None }) {
        Some(t) => match load_by_token(&s, t).await? {
            Some(row) => status_main(&issued.token, &row, None),
            None => code_main(&issued.token, Some("Ce code ne correspond à aucune candidature en cours.")),
        },
        None => code_main(&issued.token, None),
    };
    Ok(render(&s.cfg, StatusCode::OK, &issued, user.as_ref(), "Suivi — SOLOB", &main, None))
}

pub async fn suivi_json(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    if !flow_ready(&s).await? {
        return Ok(json_response(StatusCode::SERVICE_UNAVAILABLE, json!({"ok": false, "message": "SOLOB Flow n'est pas migré."})));
    }
    let Some(token) = flow_token(&hm).filter(|t| token_ok(t)) else {
        return Ok(json_response(StatusCode::UNAUTHORIZED, json!({"ok": false, "message": "Code de suivi manquant."})));
    };
    let Some(row) = load_by_token(&s, &token).await? else {
        return Ok(json_response(StatusCode::NOT_FOUND, json!({"ok": false, "message": "Dossier introuvable."})));
    };
    Ok(json_response(StatusCode::OK, json!({"ok": true, "status": row.status, "step": row.step, "summary": summary(&row)})))
}

struct SuiviForm {
    csrf: String,
    command: Option<String>,
    code: Option<String>,
    idempotency_key: Option<String>,
}

pub async fn suivi_post(
    State(s): State<AppState>,
    hm: HeaderMap,
    Form(f): Form<HashMap<String, String>>,
) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let parsed: SuiviForm = serde_urlencoded_from(&f);
    if let Err(e) = site::check_csrf(&s.cfg, &hm, &parsed.csrf) {
        return Ok(render(&s.cfg, StatusCode::from_u16(e.status).unwrap_or(StatusCode::FORBIDDEN), &issued, None, "Suivi — SOLOB",
            &format!("<article class=\"sheet\"><div class=\"wrap\"><p class=\"err\">{}</p></div></article>", ui::esc(&e.message)), None));
    }
    if parsed.command.as_deref() != Some("submit_test") {
        let code = parsed.code.unwrap_or_default();
        if !token_ok(&code) {
            let user = site::viewer(&s, &hm).await?;
            return Ok(render(&s.cfg, StatusCode::BAD_REQUEST, &issued, user.as_ref(), "Suivi — SOLOB",
                &code_main(&issued.token, Some("Le code n'est pas valide.")), None));
        }
        let mut res = Redirect::to("/staffing/suivi").into_response();
        if let Ok(cookie) = flow_cookie(&s.cfg, &code) {
            res.headers_mut().insert(header::SET_COOKIE, cookie);
        }
        return Ok(res);
    }
    let Some(token) = flow_token(&hm).filter(|t| token_ok(t)) else {
        return Ok(render(&s.cfg, StatusCode::UNAUTHORIZED, &issued, None, "Suivi — SOLOB", &code_main(&issued.token, Some("Ouvrez le suivi avec votre code.")), None));
    };
    rate_limit::enforce(&s.pool, &format!("flow:test:{}", &crypto::sha256_hex(&token)[..16]), 8, 3_600_000).await?;
    let mut answers = serde_json::Map::new();
    for (k, v) in &f {
        if let Some(id) = k.strip_prefix("a_") {
            if !id.is_empty() && id.len() <= 32 && id.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
                answers.insert(id.to_string(), json!(v));
            }
        }
    }
    let idem = parsed.idempotency_key.filter(|s| s.len() <= 80).unwrap_or_else(|| crypto::random_hex(16));
    let call = call_flow(&s, "/v1/commands", None, json!({
        "command": "submit_test",
        "accessToken": token,
        "answers": answers,
        "idempotencyKey": format!("test:{idem}"),
    })).await;
    finish_call(&s, &hm, &issued, wants_json(&hm), call, None).await
}

pub async fn inbox_get(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    if let Some(res) = refuse(&s, &issued, user.as_ref()) {
        return Ok(res);
    }
    if !flow_ready(&s).await? {
        return Ok(render(&s.cfg, StatusCode::SERVICE_UNAVAILABLE, &issued, user.as_ref(), "Approbations — SOLOB", &missing(), None));
    }
    let rows = load_inbox(&s).await?;
    Ok(render(&s.cfg, StatusCode::OK, &issued, user.as_ref(), "Approbations — SOLOB", &inbox_main(&issued.token, &rows, None), None))
}

pub async fn inbox_json(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    let user = site::viewer(&s, &hm).await?;
    if user.as_ref().map(|u| REVIEW_ROLES.contains(&u.role.as_str()) && u.is_active) != Some(true) {
        return Ok(json_response(StatusCode::FORBIDDEN, json!({"ok": false, "message": "Accès refusé."})));
    }
    if !flow_ready(&s).await? {
        return Ok(json_response(StatusCode::SERVICE_UNAVAILABLE, json!({"ok": false})));
    }
    let rows = load_inbox(&s).await?;
    let pending = rows.iter().filter(|r| r.status == "waiting_human").count();
    Ok(json_response(StatusCode::OK, json!({"ok": true, "pending": pending})))
}

pub async fn inbox_item(State(s): State<AppState>, hm: HeaderMap, Path(id): Path<String>) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    if let Some(res) = refuse(&s, &issued, user.as_ref()) {
        return Ok(res);
    }
    if !id_ok(&id) || !flow_ready(&s).await? {
        return Ok(render(&s.cfg, StatusCode::NOT_FOUND, &issued, user.as_ref(), "Approbation — SOLOB", &missing_item(), None));
    }
    let Some(row) = load_instance(&s, &id).await? else {
        return Ok(render(&s.cfg, StatusCode::NOT_FOUND, &issued, user.as_ref(), "Approbation — SOLOB", &missing_item(), None));
    };
    Ok(render(&s.cfg, StatusCode::OK, &issued, user.as_ref(), "Approbation — SOLOB", &detail_main(&issued.token, &row, None), None))
}

pub async fn inbox_decision(
    State(s): State<AppState>,
    hm: HeaderMap,
    Path(id): Path<String>,
    Form(f): Form<HashMap<String, String>>,
) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    let Some(u) = user.as_ref() else {
        return Ok(refuse(&s, &issued, None).unwrap());
    };
    if !u.is_active || !REVIEW_ROLES.contains(&u.role.as_str()) {
        return Ok(refuse(&s, &issued, Some(u)).unwrap());
    }
    let csrf = f.get("csrf").map(String::as_str).unwrap_or("");
    if let Err(e) = site::check_csrf(&s.cfg, &hm, csrf) {
        return Ok((StatusCode::from_u16(e.status).unwrap_or(StatusCode::FORBIDDEN), e.message).into_response());
    }
    if !id_ok(&id) {
        return Ok(render(&s.cfg, StatusCode::NOT_FOUND, &issued, Some(u), "Approbation — SOLOB", &missing_item(), None));
    }
    let decision = f.get("decision").map(String::as_str).unwrap_or("");
    if decision != "approve" && decision != "reject" {
        return Ok(render(&s.cfg, StatusCode::BAD_REQUEST, &issued, Some(u), "Approbation — SOLOB",
            &detail_or_error(&s, &issued.token, &id, Some("Choisissez approuver ou refuser.")).await?, None));
    }
    rate_limit::enforce(&s.pool, &format!("flow:decision:{}", u.id), 30, 60_000).await?;
    let reason = f.get("reason").cloned().unwrap_or_default();
    let idem = f.get("idempotency_key").cloned().filter(|s| s.len() <= 80).unwrap_or_else(|| crypto::random_hex(16));
    let call = call_flow(&s, "/v1/commands", Some(u), json!({
        "command": decision,
        "instanceId": id,
        "reason": reason,
        "idempotencyKey": format!("decision:{id}:{idem}"),
    })).await;
    finish_call(&s, &hm, &issued, wants_json(&hm), call, Some(&id)).await
}

async fn finish_call(
    s: &AppState,
    hm: &HeaderMap,
    issued: &site::Issued,
    json_mode: bool,
    call: Result<Value, CallError>,
    item_id: Option<&str>,
) -> Result<Response, AppError> {
    let user = site::viewer(s, hm).await?;
    match call {
        Ok(_) => {
            let (summary, status_name) = match item_id {
                Some(id) => load_instance(s, id).await?.map(|r| (summary(&r), r.status)).unwrap_or_else(|| (String::new(), String::new())),
                None => match flow_token(hm).as_deref() {
                    Some(t) if token_ok(t) => load_by_token(s, t).await?.map(|r| (summary(&r), r.status)).unwrap_or_default(),
                    _ => (String::new(), String::new()),
                },
            };
            if json_mode {
                return Ok(json_response(StatusCode::OK, json!({"ok": true, "summary": summary, "status": status_name, "message": summary})));
            }
            let target = item_id.map(|id| format!("/staffing/approbations/{id}")).unwrap_or_else(|| "/staffing/suivi".into());
            Ok(Redirect::to(&target).into_response())
        }
        Err(e) => {
            let status = StatusCode::from_u16(e.status).unwrap_or(StatusCode::BAD_GATEWAY);
            if json_mode {
                return Ok(json_response(status, json!({"ok": false, "message": e.message})));
            }
            let main = if let Some(id) = item_id {
                detail_or_error(s, &issued.token, id, Some(&e.message)).await?
            } else {
                match flow_token(hm).as_deref().filter(|t| token_ok(t)) {
                    Some(t) => match load_by_token(s, t).await? {
                        Some(row) => status_main(&issued.token, &row, Some(&e.message)),
                        None => code_main(&issued.token, Some(&e.message)),
                    },
                    None => code_main(&issued.token, Some(&e.message)),
                }
            };
            Ok(render(&s.cfg, status, issued, user.as_ref(), "SOLOB Flow", &main, None))
        }
    }
}

fn serde_urlencoded_from(f: &HashMap<String, String>) -> SuiviForm {
    SuiviForm {
        csrf: f.get("csrf").cloned().unwrap_or_default(),
        command: f.get("command").cloned(),
        code: f.get("code").cloned(),
        idempotency_key: f.get("idempotency_key").cloned(),
    }
}

async fn call_flow(s: &AppState, path: &str, user: Option<&crate::rbac::AuthUser>, body: Value) -> Result<Value, CallError> {
    let Some(base) = s.cfg.flow_url.as_ref() else {
        return Err(CallError { status: 503, message: "Le moteur SOLOB Flow n'est pas démarré.".into() });
    };
    let url = format!("{}/{}", base.trim_end_matches('/'), path.trim_start_matches('/'));
    let mut req = s.http.post(url)
        .header("x-solob-service-secret", &s.cfg.service_secret)
        .timeout(Duration::from_secs(20))
        .json(&body);
    if let Some(u) = user {
        req = req.header("x-solob-user-id", &u.id).header("x-solob-user-role", &u.role).header("x-solob-user-email", &u.email);
    }
    let res = match req.send().await {
        Ok(r) => r,
        Err(_) => return Err(CallError { status: 502, message: "Le moteur SOLOB Flow ne répond pas.".into() }),
    };
    let status = res.status().as_u16();
    let text = res.text().await.unwrap_or_default();
    let v: Value = serde_json::from_str(&text).unwrap_or(json!({"ok": false}));
    if !(200..300).contains(&status) {
        let message = v["error"]["message"].as_str().unwrap_or("L'opération n'a pas abouti.").to_string();
        return Err(CallError { status, message });
    }
    Ok(v)
}

fn refuse(s: &AppState, issued: &site::Issued, user: Option<&crate::rbac::AuthUser>) -> Option<Response> {
    let ok = user.map(|u| u.is_active && REVIEW_ROLES.contains(&u.role.as_str())).unwrap_or(false);
    if ok {
        return None;
    }
    let (status, msg) = if user.is_none() {
        (StatusCode::UNAUTHORIZED, "Connectez-vous avec un compte relecteur, opérateur ou administrateur.")
    } else {
        (StatusCode::FORBIDDEN, "Ce compte ne peut pas ouvrir la file d'approbation.")
    };
    let main = format!(
        "<article class=\"sheet\"><div class=\"wrap\"><h1>Approbations</h1><p class=\"err\">{}</p><p><a class=\"btn\" href=\"/login\">Connexion</a></p></div></article>",
        ui::esc(msg)
    );
    Some(render(&s.cfg, status, issued, user, "Approbations — SOLOB", &main, None))
}

fn render(
    cfg: &crate::config::Config,
    status: StatusCode,
    issued: &site::Issued,
    user: Option<&crate::rbac::AuthUser>,
    title: &str,
    main: &str,
    extra: Option<axum::http::HeaderValue>,
) -> Response {
    let body = site::document(title, "staffing", &issued.token, user, main)
        .replace("</body>", "<script src=\"/static/flow.js\" defer></script></body>");
    let mut res = site::page(status, cfg, body, issued);
    res.headers_mut().insert(header::CACHE_CONTROL, axum::http::HeaderValue::from_static("no-store"));
    if let Some(c) = extra {
        res.headers_mut().append(header::SET_COOKIE, c);
    }
    res
}

fn json_response(status: StatusCode, v: Value) -> Response {
    let mut res = (status, Json(v)).into_response();
    res.headers_mut().insert(header::CACHE_CONTROL, axum::http::HeaderValue::from_static("no-store"));
    res
}

fn flow_cookie(cfg: &crate::config::Config, token: &str) -> Result<axum::http::HeaderValue, ()> {
    let sec = if cfg.production || cfg.https { "; Secure" } else { "" };
    axum::http::HeaderValue::from_str(&format!("{FLOW_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000{sec}")).map_err(|_| ())
}

fn flow_token(hm: &HeaderMap) -> Option<String> {
    h::parse_cookies(hm).get(FLOW_COOKIE).cloned().filter(|t| token_ok(t))
}

fn token_ok(token: &str) -> bool {
    (20..=200).contains(&token.len()) && token.chars().all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
}

fn id_ok(id: &str) -> bool {
    (4..=80).contains(&id.len()) && id.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')
}

fn wants_json(hm: &HeaderMap) -> bool {
    hm.get(header::ACCEPT).and_then(|v| v.to_str().ok()).map(|s| s.contains("application/json")).unwrap_or(false)
}

async fn flow_ready(s: &AppState) -> Result<bool, AppError> {
    let ok: bool = sqlx::query_scalar("SELECT to_regclass('public.flow_instances') IS NOT NULL")
        .fetch_one(&s.pool).await?;
    Ok(ok)
}

struct FlowRow {
    id: String,
    status: String,
    step: String,
    context: Value,
    name: String,
    email: String,
    languages: String,
    skills: String,
    message: String,
}

fn score_text(row: &FlowRow) -> String {
    row.context.get("score_percent").and_then(|v| v.as_f64()).map(|n| format!("{n:.2} %")).unwrap_or_else(|| "—".into())
}

fn summary(row: &FlowRow) -> String {
    let ctx = &row.context;
    match row.step.as_str() {
        "intake" | "assign_test" => "Candidature reçue. Le contrôle de langue est en préparation.".into(),
        "await_test" => "Le contrôle de langue School est prêt.".into(),
        "record_result" => "La correction du contrôle est en cours.".into(),
        "human_review" => {
            if ctx.get("language_verified").and_then(|v| v.as_bool()).unwrap_or(false) {
                "En attente d'une approbation humaine. La langue est vérifiée par le contrôle School.".into()
            } else if ctx.get("account_conflict").and_then(|v| v.as_bool()).unwrap_or(false) {
                "En attente d'une revue. Ce courriel est déjà un compte d'un autre rôle : la langue ne peut pas être vérifiée sur ce dossier.".into()
            } else {
                "En attente d'une revue. La langue n'est pas vérifiée : une approbation ne peut pas créer d'affectation.".into()
            }
        }
        "assign_mission" => "L'affectation à la mission est en cours.".into(),
        "done" => "Approuvée. La personne est affectée à une mission interne. Aucun montant n'est configuré.".into(),
        "rejected" => {
            let reason = ctx.get("decision_reason").and_then(|v| v.as_str()).unwrap_or("");
            format!("Refusée. Motif : {reason}")
        }
        "failed" => "Le dossier s'est arrêté sur une erreur. Il n'a pas été affecté.".into(),
        _ => "Dossier en cours.".into(),
    }
}

fn row_from(r: &sqlx::postgres::PgRow) -> FlowRow {
    let raw: String = r.try_get("context_text").unwrap_or_else(|_| "{}".into());
    FlowRow {
        id: r.try_get("id").unwrap_or_default(),
        status: r.try_get("status").unwrap_or_default(),
        step: r.try_get("step").unwrap_or_default(),
        context: serde_json::from_str(&raw).unwrap_or_else(|_| json!({})),
        name: r.try_get("full_name").unwrap_or_else(|_| "—".into()),
        email: r.try_get("email").unwrap_or_default(),
        languages: r.try_get("languages").unwrap_or_default(),
        skills: r.try_get("skills").unwrap_or_default(),
        message: r.try_get("message").unwrap_or_default(),
    }
}

async fn load_by_token(s: &AppState, token: &str) -> Result<Option<FlowRow>, AppError> {
    let hash = crypto::sha256_hex(token);
    let row = sqlx::query(
        "SELECT i.id, i.status, i.current_step AS step, i.context::text AS context_text, \
         COALESCE(q.full_name, '') AS full_name, COALESCE(q.email, '') AS email, \
         COALESCE(q.languages, '') AS languages, COALESCE(q.skills, '') AS skills, COALESCE(q.message, '') AS message \
         FROM flow_instances i JOIN flow_access_tokens t ON t.instance_id = i.id \
         LEFT JOIN public_inquiries q ON q.id = i.subject_id \
         WHERE t.token_hash = $1 AND t.expires_at > now()",
    )
    .bind(hash)
    .fetch_optional(&s.pool)
    .await?;
    Ok(row.as_ref().map(row_from))
}

async fn load_instance(s: &AppState, id: &str) -> Result<Option<FlowRow>, AppError> {
    let row = sqlx::query(
        "SELECT i.id, i.status, i.current_step AS step, i.context::text AS context_text, \
         COALESCE(q.full_name, '') AS full_name, COALESCE(q.email, '') AS email, \
         COALESCE(q.languages, '') AS languages, COALESCE(q.skills, '') AS skills, COALESCE(q.message, '') AS message \
         FROM flow_instances i LEFT JOIN public_inquiries q ON q.id = i.subject_id \
         WHERE i.id = $1 AND i.definition_key = 'staffing_language_mission'",
    )
    .bind(id)
    .fetch_optional(&s.pool)
    .await?;
    Ok(row.as_ref().map(row_from))
}

async fn load_inbox(s: &AppState) -> Result<Vec<FlowRow>, AppError> {
    let rows = sqlx::query(
        "SELECT i.id, i.status, i.current_step AS step, i.context::text AS context_text, \
         COALESCE(q.full_name, '') AS full_name, COALESCE(q.email, '') AS email, \
         COALESCE(q.languages, '') AS languages, COALESCE(q.skills, '') AS skills, COALESCE(q.message, '') AS message \
         FROM flow_instances i LEFT JOIN public_inquiries q ON q.id = i.subject_id \
         WHERE i.definition_key = 'staffing_language_mission' \
         ORDER BY CASE WHEN i.status = 'waiting_human' THEN 0 ELSE 1 END, i.updated_at DESC LIMIT 100",
    )
    .fetch_all(&s.pool)
    .await?;
    Ok(rows.iter().map(row_from).collect())
}

fn missing() -> String {
    "<article class=\"sheet\"><div class=\"wrap\"><h1>SOLOB Flow</h1><p>Le moteur n'est pas migré sur cette base.</p></div></article>".into()
}
fn missing_item() -> String {
    "<article class=\"sheet\"><div class=\"wrap\"><h1>Dossier introuvable</h1><p><a href=\"/staffing/approbations\">Retour à la file</a></p></div></article>".into()
}

fn code_main(csrf: &str, err: Option<&str>) -> String {
    let err = err.map(|m| format!("<p class=\"err\" role=\"alert\">{}</p>", ui::esc(m))).unwrap_or_default();
    format!(
        "<article class=\"sheet\"><div class=\"wrap\" id=\"flow-status\"><p class=\"eyebrow\">Staffing</p>\
<h1>Suivi de candidature</h1>\
<p class=\"lede\">Le code a été remis au moment de l'envoi. Il ne circule pas dans l'adresse de la page.</p>{err}\
<form class=\"form\" method=\"post\" action=\"/staffing/suivi\" data-flow>\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<label>Code de suivi<input name=\"code\" required maxlength=\"200\" autocomplete=\"off\"></label>\
<button class=\"btn\" type=\"submit\">Ouvrir le dossier</button>\
<p data-flow-result></p></form></div></article>",
        ui::esc(csrf)
    )
}

fn status_main(csrf: &str, row: &FlowRow, err: Option<&str>) -> String {
    let err = err.map(|m| format!("<p class=\"err\" role=\"alert\">{}</p>", ui::esc(m))).unwrap_or_default();
    let verified = if row.context.get("language_verified").and_then(|v| v.as_bool()).unwrap_or(false) { "oui" } else { "non" };
    let score = score_text(row);
    let code = row.context.get("language_code").and_then(|v| v.as_str()).unwrap_or("—");
    let task = row.context.get("task_id").and_then(|v| v.as_str()).unwrap_or("");
    let task_line = if task.is_empty() {
        String::new()
    } else {
        format!("<p>Tâche : <code>{}</code></p>", ui::esc(task))
    };
    let gate = if row.step == "done" {
        "<p>Le seuil d'approbation en francs CFA n'est pas configuré. Aucun montant n'est appliqué.</p>"
    } else {
        ""
    };
    let form = if row.step == "await_test" { test_form(csrf, row) } else { String::new() };
    format!(
        "<article class=\"sheet\"><div class=\"wrap\" id=\"flow-status\"><p class=\"eyebrow\">Staffing</p>\
<h1>Votre candidature</h1>{err}\
<p id=\"flow-live\">{}</p>\
<p>Langue retenue pour le contrôle : <strong>{}</strong>. Vérifiée : <strong>{}</strong>. Note : {}.</p>\
{task_line}{gate}\
<p class=\"note\">Le contrôle est corrigé par le moteur School. Ce n'est pas une certification externe. Une mission n'est ouverte qu'après une approbation humaine, et seulement si la langue est vérifiée.</p>\
{form}</div></article>",
        ui::esc(&summary(row)),
        ui::esc(code),
        verified,
        ui::esc(&score)
    )
}

fn test_form(csrf: &str, row: &FlowRow) -> String {
    let mut fields = String::new();
    if let Some(prompts) = row.context.get("prompts").and_then(|v| v.as_array()) {
        for p in prompts {
            let id = p.get("id").and_then(|v| v.as_str()).unwrap_or("");
            if !id.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') || id.is_empty() {
                continue;
            }
            let prompt = p.get("prompt").and_then(|v| v.as_str()).unwrap_or("");
            fields.push_str(&format!(
                "<label>{}<textarea name=\"a_{}\" required minlength=\"1\" maxlength=\"4000\"></textarea></label>",
                ui::esc(prompt),
                ui::esc(id)
            ));
        }
    }
    if fields.is_empty() {
        return "<p>Le contrôle n'a pas encore de questions.</p>".into();
    }
    format!(
        "<form class=\"form\" method=\"post\" action=\"/staffing/suivi\" data-flow>\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<input type=\"hidden\" name=\"command\" value=\"submit_test\">\
<input type=\"hidden\" name=\"idempotency_key\" value=\"{}\">\
{fields}<button class=\"btn\" type=\"submit\">Envoyer le contrôle</button>\
<p data-flow-result></p></form>",
        ui::esc(csrf),
        ui::esc(&crypto::random_hex(16))
    )
}

fn inbox_main(csrf: &str, rows: &[FlowRow], err: Option<&str>) -> String {
    let err = err.map(|m| format!("<p class=\"err\">{}</p>", ui::esc(m))).unwrap_or_default();
    let pending = rows.iter().filter(|r| r.status == "waiting_human").count();
    let mut cards = String::new();
    if rows.is_empty() {
        cards.push_str("<p>Aucune candidature dans le flux.</p>");
    }
    for row in rows {
        cards.push_str(&card(csrf, row));
    }
    format!(
        "<article class=\"sheet\"><div class=\"wrap\" id=\"flow-inbox\"><p class=\"eyebrow\">Staffing</p>\
<h1>File d'approbation</h1>{err}\
<p>En attente : <strong id=\"flow-inbox-count\">{pending}</strong>.</p>\
<p class=\"lede\">Une affectation n'est créée que si la langue a été vérifiée par le contrôle School et qu'une personne approuve. Le seuil en francs CFA n'est pas configuré.</p>\
{cards}</div></article>"
    )
}

fn card(csrf: &str, row: &FlowRow) -> String {
    let verified = if row.context.get("language_verified").and_then(|v| v.as_bool()).unwrap_or(false) { "oui" } else { "non" };
    let code = row.context.get("language_code").and_then(|v| v.as_str()).unwrap_or("—");
    let score = score_text(row);
    let form = if row.step == "human_review" { decision_form(csrf, &row.id) } else { String::new() };
    format!(
        "<section class=\"sheet\" data-flow-card data-state=\"{}\">\
<h2><a href=\"/staffing/approbations/{}\">{}</a></h2>\
<p>{}</p><p>Langue : <strong>{}</strong>. Vérifiée : <strong>{}</strong>. Note : {}.</p>\
<p>Compétences indiquées : {}</p>{form}</section>",
        ui::esc(&row.status),
        ui::esc(&row.id),
        ui::esc(&row.name),
        ui::esc(&summary(row)),
        ui::esc(code),
        verified,
        ui::esc(&score),
        ui::esc(&row.skills)
    )
}

fn decision_form(csrf: &str, id: &str) -> String {
    format!(
        "<form class=\"form\" method=\"post\" action=\"/staffing/approbations/{}/decision\" data-flow>\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<input type=\"hidden\" name=\"idempotency_key\" value=\"{}\">\
<label>Motif, obligatoire en cas de refus<textarea name=\"reason\" maxlength=\"2000\"></textarea></label>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"approve\">Approuver</button>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"reject\">Refuser</button>\
<p data-flow-result></p></form>",
        ui::esc(id),
        ui::esc(csrf),
        ui::esc(&crypto::random_hex(16))
    )
}

fn detail_main(csrf: &str, row: &FlowRow, err: Option<&str>) -> String {
    let err = err.map(|m| format!("<p class=\"err\" role=\"alert\">{}</p>", ui::esc(m))).unwrap_or_default();
    let form = if row.step == "human_review" { decision_form(csrf, &row.id) } else { String::new() };
    format!(
        "<article class=\"sheet\"><div class=\"wrap\"><p class=\"eyebrow\">Staffing</p>\
<h1>{}</h1>{err}<p id=\"flow-live\">{}</p>\
<p>Courriel : {}</p><p>Langues indiquées : {}</p><p>Message : {}</p>\
{form}<p><a href=\"/staffing/approbations\">Retour à la file</a></p></div></article>",
        ui::esc(&row.name),
        ui::esc(&summary(row)),
        ui::esc(&row.email),
        ui::esc(&row.languages),
        ui::esc(&row.message)
    )
}

async fn detail_or_error(s: &AppState, csrf: &str, id: &str, err: Option<&str>) -> Result<String, AppError> {
    Ok(match load_instance(s, id).await? {
        Some(row) => detail_main(csrf, &row, err),
        None => missing_item(),
    })
}

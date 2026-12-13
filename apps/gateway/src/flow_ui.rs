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
const FLOW_COOKIE: &str = "solob_flow_session";
const REVIEW_ROLES: &[&str] = &["reviewer", "operator", "admin", "recruiter"];
const INBOX_ROLES: &[&str] = &["reviewer", "operator", "admin", "finance", "recruiter"];

pub(crate) struct CallError {
    pub status: u16,
    pub message: String,
}

pub async fn after_talent_application(s: &AppState, inquiry_id: &str) -> Option<Response> {
    let base = s.cfg.flow_url.as_ref()?;
    if inquiry_id.is_empty()
        || !inquiry_id
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_')
    {
        return None;
    }
    let url = format!(
        "{}/v1/inquiries/{inquiry_id}/start",
        base.trim_end_matches('/')
    );
    let mut req = s
        .http
        .post(url)
        .header("x-solob-service-secret", &s.cfg.service_secret)
        .timeout(Duration::from_secs(20));
    if let Some(rid) = crate::observe::current_request_id() {
        req = req.header(crate::observe::HEADER, rid);
    }
    let sent = req.json(&json!({})).send().await;
    match sent {
        Ok(res) if res.status().is_success() => {
            Some(Redirect::to("/staffing/suivi").into_response())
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

pub async fn after_quote(s: &AppState, inquiry_id: &str) {
    let Some(base) = s.cfg.flow_url.as_ref() else {
        return;
    };
    if inquiry_id.is_empty()
        || !inquiry_id
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_')
    {
        return;
    }
    let url = format!(
        "{}/v1/quotes/{inquiry_id}/start",
        base.trim_end_matches('/')
    );
    let mut req = s
        .http
        .post(url)
        .header("x-solob-service-secret", &s.cfg.service_secret)
        .timeout(Duration::from_secs(20));
    if let Some(rid) = crate::observe::current_request_id() {
        req = req.header(crate::observe::HEADER, rid);
    }
    let sent = req.json(&json!({})).send().await;
    if let Err(e) = sent {
        tracing::warn!(error = %e, "sales flow start unreachable");
    }
}

pub async fn flow_js() -> Response {
    (
        [
            (
                header::CONTENT_TYPE,
                "application/javascript; charset=utf-8",
            ),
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
        return Ok(render(
            &s.cfg,
            StatusCode::SERVICE_UNAVAILABLE,
            &issued,
            user.as_ref(),
            "Suivi — SOLOB",
            &missing(),
            None,
        ));
    }
    let token = flow_token(&hm);
    let main = match token.as_deref().filter(|t| token_ok(t)) {
        Some(t) => match load_by_token(&s, t).await? {
            Some(row) => status_main(&issued.token, &row, None),
            None => email_main(
                &issued.token,
                Some("Cette session ne correspond à aucune candidature en cours."),
            ),
        },
        None => match user.as_ref() {
            Some(u) if INBOX_ROLES.contains(&u.role.as_str()) => "<article class=\"sheet\"><div class=\"wrap\"><h1>Candidatures de l'équipe</h1>\
<p>Le formulaire public, avec un code à usage unique, est réservé à la personne qui a candidaté. Ici, la file est la vôtre.</p>\
<p><a class=\"btn\" href=\"/staffing/approbations\">Ouvrir les candidatures</a></p></div></article>".to_string(),
            Some(u) if u.role == "contributor" => format!(
                "<article class=\"sheet\"><div class=\"wrap\"><h1>Ton suivi</h1>\
<p>Ton parcours d'intégration est dans le hub. Le code à usage unique ne sert que si la candidature a été déposée sans compte.</p>\
<p><a class=\"btn\" href=\"/talent\">Ouvrir le hub talent</a></p></div></article>{}",
                email_main(&issued.token, None)
            ),
            Some(u) => format!(
                "<article class=\"sheet\"><div class=\"wrap\"><h1>Suivi d'une candidature</h1>\
<p>Cette page sert à une personne qui a déposé une candidature. Ton espace est ailleurs.</p>\
<p><a class=\"btn\" href=\"{}\">Retour à mon espace</a></p></div></article>",
                crate::shell::home_for(&u.role)
            ),
            None => email_main(&issued.token, None),
        },
    };
    Ok(render(
        &s.cfg,
        StatusCode::OK,
        &issued,
        user.as_ref(),
        "Suivi — SOLOB",
        &main,
        None,
    ))
}

pub async fn suivi_json(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    if !flow_ready(&s).await? {
        return Ok(json_response(
            StatusCode::SERVICE_UNAVAILABLE,
            json!({"ok": false, "message": "SOLOB Flow n'est pas migré."}),
        ));
    }
    let Some(token) = flow_token(&hm).filter(|t| token_ok(t)) else {
        return Ok(json_response(
            StatusCode::UNAUTHORIZED,
            json!({"ok": false, "message": "Code de suivi manquant."}),
        ));
    };
    let Some(row) = load_by_token(&s, &token).await? else {
        return Ok(json_response(
            StatusCode::NOT_FOUND,
            json!({"ok": false, "message": "Dossier introuvable."}),
        ));
    };
    Ok(json_response(
        StatusCode::OK,
        json!({"ok": true, "status": row.status, "step": row.step, "summary": summary(&row)}),
    ))
}

struct SuiviForm {
    csrf: String,
    command: Option<String>,
    code: Option<String>,
    email: Option<String>,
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
    let client_key = h::client_key(&s.cfg, &hm);
    if parsed.command.as_deref() == Some("request_code") {
        let email = parsed.email.clone().unwrap_or_default();
        rate_limit::enforce(
            &s.pool,
            &format!("flow:code:{}", &crypto::sha256_hex(email.trim())[..16]),
            5,
            900_000,
        )
        .await?;
        rate_limit::enforce(
            &s.pool,
            &format!("flow:codeip:{}", &crypto::sha256_hex(&client_key)[..16]),
            5,
            900_000,
        )
        .await?;
        let call = call_flow(
            &s,
            "/v1/access/request",
            None,
            json!({"email": email, "clientKey": client_key}),
        )
        .await;
        let user = site::viewer(&s, &hm).await?;
        let message = match &call {
            Ok(v) => v["message"]
                .as_str()
                .unwrap_or("Si un dossier correspond à cette adresse, un code a été envoyé."),
            Err(e) => e.message.as_str(),
        };
        return Ok(render(
            &s.cfg,
            StatusCode::OK,
            &issued,
            user.as_ref(),
            "Suivi — SOLOB",
            &code_main(&issued.token, &email, Some(message)),
            None,
        ));
    }
    if parsed.command.as_deref() == Some("redeem") {
        let email = parsed.email.clone().unwrap_or_default();
        let code = parsed.code.clone().unwrap_or_default();
        rate_limit::enforce(
            &s.pool,
            &format!("flow:redeem:{}", &crypto::sha256_hex(email.trim())[..16]),
            5,
            900_000,
        )
        .await?;
        let call = call_flow(
            &s,
            "/v1/access/redeem",
            None,
            json!({"email": email, "code": code, "clientKey": client_key}),
        )
        .await;
        return finish_redeem(&s, &hm, &issued, wants_json(&hm), call, &email).await;
    }
    if parsed.command.as_deref() != Some("submit_test") {
        let user = site::viewer(&s, &hm).await?;
        return Ok(render(
            &s.cfg,
            StatusCode::BAD_REQUEST,
            &issued,
            user.as_ref(),
            "Suivi — SOLOB",
            &email_main(&issued.token, Some("Indiquez l'adresse de la candidature.")),
            None,
        ));
    }
    let Some(token) = flow_token(&hm).filter(|t| token_ok(t)) else {
        return Ok(render(
            &s.cfg,
            StatusCode::UNAUTHORIZED,
            &issued,
            None,
            "Suivi — SOLOB",
            &email_main(
                &issued.token,
                Some("Ouvrez le suivi avec le code reçu par courriel."),
            ),
            None,
        ));
    };
    rate_limit::enforce(
        &s.pool,
        &format!("flow:test:{}", &crypto::sha256_hex(&token)[..16]),
        8,
        3_600_000,
    )
    .await?;
    let mut answers = serde_json::Map::new();
    for (k, v) in &f {
        if let Some(id) = k.strip_prefix("a_") {
            if !id.is_empty()
                && id.len() <= 32
                && id.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')
            {
                answers.insert(id.to_string(), json!(v));
            }
        }
    }
    let idem = parsed
        .idempotency_key
        .filter(|s| s.len() <= 80)
        .unwrap_or_else(|| crypto::random_hex(16));
    let call = call_flow(
        &s,
        "/v1/commands",
        None,
        json!({
            "command": "submit_test",
            "accessToken": token,
            "answers": answers,
            "idempotencyKey": format!("test:{idem}"),
        }),
    )
    .await;
    finish_call(&s, &hm, &issued, wants_json(&hm), call, None, false).await
}

pub async fn inbox_get(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    if let Some(res) = refuse(&s, &issued, user.as_ref()) {
        return Ok(res);
    }
    if !flow_ready(&s).await? {
        return Ok(render(
            &s.cfg,
            StatusCode::SERVICE_UNAVAILABLE,
            &issued,
            user.as_ref(),
            "Approbations — SOLOB",
            &missing(),
            None,
        ));
    }
    let rows = load_inbox(&s).await?;
    let role = user.as_ref().map(|u| u.role.as_str()).unwrap_or("");
    Ok(render(
        &s.cfg,
        StatusCode::OK,
        &issued,
        user.as_ref(),
        "Approbations — SOLOB",
        &inbox_main(&issued.token, &rows, None, role),
        None,
    ))
}

pub async fn inbox_json(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    let user = site::viewer(&s, &hm).await?;
    if user
        .as_ref()
        .map(|u| INBOX_ROLES.contains(&u.role.as_str()) && u.is_active)
        != Some(true)
    {
        return Ok(json_response(
            StatusCode::FORBIDDEN,
            json!({"ok": false, "message": "Accès refusé."}),
        ));
    }
    if !flow_ready(&s).await? {
        return Ok(json_response(
            StatusCode::SERVICE_UNAVAILABLE,
            json!({"ok": false}),
        ));
    }
    let rows = load_inbox(&s).await?;
    let pending = rows.iter().filter(|r| r.status == "waiting_human").count();
    Ok(json_response(
        StatusCode::OK,
        json!({"ok": true, "pending": pending}),
    ))
}

pub async fn inbox_item(
    State(s): State<AppState>,
    hm: HeaderMap,
    Path(id): Path<String>,
) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    if let Some(res) = refuse(&s, &issued, user.as_ref()) {
        return Ok(res);
    }
    if !id_ok(&id) || !flow_ready(&s).await? {
        return Ok(render(
            &s.cfg,
            StatusCode::NOT_FOUND,
            &issued,
            user.as_ref(),
            "Approbation — SOLOB",
            &missing_item(),
            None,
        ));
    }
    let Some(row) = load_instance(&s, &id).await? else {
        return Ok(render(
            &s.cfg,
            StatusCode::NOT_FOUND,
            &issued,
            user.as_ref(),
            "Approbation — SOLOB",
            &missing_item(),
            None,
        ));
    };
    let role = user.as_ref().map(|u| u.role.as_str()).unwrap_or("");
    Ok(render(
        &s.cfg,
        StatusCode::OK,
        &issued,
        user.as_ref(),
        "Approbation — SOLOB",
        &detail_main(&issued.token, &row, None, role),
        None,
    ))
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
    if !u.is_active || !INBOX_ROLES.contains(&u.role.as_str()) {
        return Ok(refuse(&s, &issued, Some(u)).unwrap());
    }
    let csrf = f.get("csrf").map(String::as_str).unwrap_or("");
    if let Err(e) = site::check_csrf(&s.cfg, &hm, csrf) {
        return Ok((
            StatusCode::from_u16(e.status).unwrap_or(StatusCode::FORBIDDEN),
            e.message,
        )
            .into_response());
    }
    if !id_ok(&id) {
        return Ok(render(
            &s.cfg,
            StatusCode::NOT_FOUND,
            &issued,
            Some(u),
            "Approbation — SOLOB",
            &missing_item(),
            None,
        ));
    }
    let decision = f.get("decision").map(String::as_str).unwrap_or("");
    let Some(row) = load_instance(&s, &id).await? else {
        return Ok(render(
            &s.cfg,
            StatusCode::NOT_FOUND,
            &issued,
            Some(u),
            "Approbation — SOLOB",
            &missing_item(),
            None,
        ));
    };
    rate_limit::enforce(&s.pool, &format!("flow:decision:{}", u.id), 30, 60_000).await?;
    let reason = f.get("reason").cloned().unwrap_or_default();
    let idem = f
        .get("idempotency_key")
        .cloned()
        .filter(|s| s.len() <= 80)
        .unwrap_or_else(|| crypto::random_hex(16));
    if decision == "modify_amount" {
        if u.role != "finance" {
            return Ok(render(
                &s.cfg,
                StatusCode::FORBIDDEN,
                &issued,
                Some(u),
                "Approbation — SOLOB",
                &detail_main(
                    &issued.token,
                    &row,
                    Some("Seul le rôle Comptabilité et Finance peut modifier un montant."),
                    u.role.as_str(),
                ),
                None,
            ));
        }
        let raw = f.get("amount_cents").map(|v| v.trim()).unwrap_or("");
        if raw.is_empty() {
            return Ok(render(
                &s.cfg,
                StatusCode::BAD_REQUEST,
                &issued,
                Some(u),
                "Approbation — SOLOB",
                &detail_main(
                    &issued.token,
                    &row,
                    Some("Indiquez le nouveau montant."),
                    u.role.as_str(),
                ),
                None,
            ));
        }
        let Ok(cents) = raw.parse::<i64>() else {
            return Ok(render(
                &s.cfg,
                StatusCode::BAD_REQUEST,
                &issued,
                Some(u),
                "Approbation — SOLOB",
                &detail_main(
                    &issued.token,
                    &row,
                    Some("Le montant est un entier de cents, saisi par une personne."),
                    u.role.as_str(),
                ),
                None,
            ));
        };
        if cents < 0 {
            return Ok(render(
                &s.cfg,
                StatusCode::BAD_REQUEST,
                &issued,
                Some(u),
                "Approbation — SOLOB",
                &detail_main(
                    &issued.token,
                    &row,
                    Some("Le montant est un entier de cents, saisi par une personne."),
                    u.role.as_str(),
                ),
                None,
            ));
        }
        if reason.trim().is_empty() {
            return Ok(render(
                &s.cfg,
                StatusCode::BAD_REQUEST,
                &issued,
                Some(u),
                "Approbation — SOLOB",
                &detail_main(
                    &issued.token,
                    &row,
                    Some("Indiquez le motif de la modification du montant."),
                    u.role.as_str(),
                ),
                None,
            ));
        }
        let call = call_flow(
            &s,
            "/v1/commands",
            Some(u),
            json!({
                "command": "modify_amount",
                "instanceId": id,
                "amountCents": cents,
                "reason": reason.trim(),
                "idempotencyKey": format!("modify:{id}:{idem}"),
            }),
        )
        .await;
        return finish_call(&s, &hm, &issued, wants_json(&hm), call, Some(&id), true).await;
    }
    if decision != "approve"
        && decision != "reject"
        && decision != "save_amount"
        && decision != "pool"
    {
        return Ok(render(&s.cfg, StatusCode::BAD_REQUEST, &issued, Some(u), "Approbation — SOLOB",
            &detail_or_error(&s, &issued.token, &id, Some("Choisissez approuver, refuser, enregistrer le montant, ou modifier le montant."), u.role.as_str()).await?, None));
    }
    if row.step == "finance_amount" {
        if u.role != "finance" && !(u.role == "admin" && decision == "save_amount") {
            return Ok(render(
                &s.cfg,
                StatusCode::FORBIDDEN,
                &issued,
                Some(u),
                "Approbation — SOLOB",
                &detail_main(
                    &issued.token,
                    &row,
                    Some("Seul le rôle Comptabilité et Finance approuve un montant."),
                    u.role.as_str(),
                ),
                None,
            ));
        }
        if let Some(raw) = f
            .get("amount_cents")
            .map(|v| v.trim())
            .filter(|v| !v.is_empty())
        {
            let Ok(cents) = raw.parse::<i64>() else {
                return Ok(render(
                    &s.cfg,
                    StatusCode::BAD_REQUEST,
                    &issued,
                    Some(u),
                    "Approbation — SOLOB",
                    &detail_main(
                        &issued.token,
                        &row,
                        Some("Le montant est un entier de cents, saisi par une personne."),
                        u.role.as_str(),
                    ),
                    None,
                ));
            };
            if cents < 0 {
                return Ok(render(
                    &s.cfg,
                    StatusCode::BAD_REQUEST,
                    &issued,
                    Some(u),
                    "Approbation — SOLOB",
                    &detail_main(
                        &issued.token,
                        &row,
                        Some("Le montant est un entier de cents, saisi par une personne."),
                        u.role.as_str(),
                    ),
                    None,
                ));
            }
            let saved = call_flow(
                &s,
                "/v1/commands",
                Some(u),
                json!({
                    "command": "set_amount",
                    "instanceId": id,
                    "amountCents": cents,
                    "idempotencyKey": format!("amount:{id}:{idem}"),
                }),
            )
            .await;
            if let Err(e) = saved {
                return finish_call(&s, &hm, &issued, wants_json(&hm), Err(e), Some(&id), false)
                    .await;
            }
        }
        if decision == "save_amount" {
            return finish_call(
                &s,
                &hm,
                &issued,
                wants_json(&hm),
                Ok(json!({"ok": true})),
                Some(&id),
                false,
            )
            .await;
        }
    } else if !REVIEW_ROLES.contains(&u.role.as_str()) || decision == "save_amount" {
        return Ok(render(
            &s.cfg,
            StatusCode::FORBIDDEN,
            &issued,
            Some(u),
            "Approbation — SOLOB",
            &detail_main(
                &issued.token,
                &row,
                Some("Cette décision n'est pas ouverte pour ce rôle."),
                u.role.as_str(),
            ),
            None,
        ));
    }
    let mut answers = serde_json::Map::new();
    if row.step == "onboarding" {
        for key in [
            "checklist_contract",
            "checklist_consent",
            "checklist_payment",
        ] {
            let on = f.get(key).map(|v| v == "yes" || v == "on").unwrap_or(false);
            answers.insert(key.to_string(), json!(on));
        }
    }
    let call = call_flow(
        &s,
        "/v1/commands",
        Some(u),
        json!({
            "command": decision,
            "instanceId": id,
            "reason": reason,
            "answers": answers,
            "idempotencyKey": format!("decision:{id}:{idem}"),
        }),
    )
    .await;
    finish_call(&s, &hm, &issued, wants_json(&hm), call, Some(&id), false).await
}

async fn finish_call(
    s: &AppState,
    hm: &HeaderMap,
    issued: &site::Issued,
    json_mode: bool,
    call: Result<Value, CallError>,
    item_id: Option<&str>,
    reload: bool,
) -> Result<Response, AppError> {
    let user = site::viewer(s, hm).await?;
    match call {
        Ok(_) => {
            let (summary, status_name) = match item_id {
                Some(id) => load_instance(s, id)
                    .await?
                    .map(|r| (summary(&r), r.status))
                    .unwrap_or_else(|| (String::new(), String::new())),
                None => match flow_token(hm).as_deref() {
                    Some(t) if token_ok(t) => load_by_token(s, t)
                        .await?
                        .map(|r| (summary(&r), r.status))
                        .unwrap_or_default(),
                    _ => (String::new(), String::new()),
                },
            };
            if json_mode {
                return Ok(json_response(
                    StatusCode::OK,
                    json!({"ok": true, "summary": summary, "status": status_name, "message": summary, "reload": reload}),
                ));
            }
            let target = item_id
                .map(|id| format!("/staffing/approbations/{id}"))
                .unwrap_or_else(|| "/staffing/suivi".into());
            Ok(Redirect::to(&target).into_response())
        }
        Err(e) => {
            let status = StatusCode::from_u16(e.status).unwrap_or(StatusCode::BAD_GATEWAY);
            if json_mode {
                return Ok(json_response(
                    status,
                    json!({"ok": false, "message": e.message}),
                ));
            }
            let role = user.as_ref().map(|u| u.role.as_str()).unwrap_or("");
            let main = if let Some(id) = item_id {
                detail_or_error(s, &issued.token, id, Some(&e.message), role).await?
            } else {
                match flow_token(hm).as_deref().filter(|t| token_ok(t)) {
                    Some(t) => match load_by_token(s, t).await? {
                        Some(row) => status_main(&issued.token, &row, Some(&e.message)),
                        None => email_main(&issued.token, Some(&e.message)),
                    },
                    None => email_main(&issued.token, Some(&e.message)),
                }
            };
            Ok(render(
                &s.cfg,
                status,
                issued,
                user.as_ref(),
                "SOLOB Flow",
                &main,
                None,
            ))
        }
    }
}

fn serde_urlencoded_from(f: &HashMap<String, String>) -> SuiviForm {
    SuiviForm {
        csrf: f.get("csrf").cloned().unwrap_or_default(),
        command: f.get("command").cloned(),
        code: f.get("code").cloned(),
        email: f.get("email").cloned(),
        idempotency_key: f.get("idempotency_key").cloned(),
    }
}

pub(crate) async fn call_flow(
    s: &AppState,
    path: &str,
    user: Option<&crate::rbac::AuthUser>,
    body: Value,
) -> Result<Value, CallError> {
    let Some(base) = s.cfg.flow_url.as_ref() else {
        return Err(CallError {
            status: 503,
            message: "Le moteur SOLOB Flow n'est pas démarré.".into(),
        });
    };
    let url = format!(
        "{}/{}",
        base.trim_end_matches('/'),
        path.trim_start_matches('/')
    );
    let mut req = s
        .http
        .post(url)
        .header("x-solob-service-secret", &s.cfg.service_secret)
        .timeout(Duration::from_secs(20))
        .json(&body);
    if let Some(rid) = crate::observe::current_request_id() {
        req = req.header(crate::observe::HEADER, rid);
    }
    if let Some(u) = user {
        req = req
            .header("x-solob-user-id", &u.id)
            .header("x-solob-user-role", &u.role)
            .header("x-solob-user-email", &u.email);
    }
    let res = match req.send().await {
        Ok(r) => r,
        Err(_) => {
            return Err(CallError {
                status: 502,
                message: "Le moteur SOLOB Flow ne répond pas.".into(),
            })
        }
    };
    let status = res.status().as_u16();
    let text = res.text().await.unwrap_or_default();
    let v: Value = serde_json::from_str(&text).unwrap_or(json!({"ok": false}));
    if !(200..300).contains(&status) {
        let message = v["error"]["message"]
            .as_str()
            .unwrap_or("L'opération n'a pas abouti.")
            .to_string();
        return Err(CallError { status, message });
    }
    Ok(v)
}

fn refuse(
    s: &AppState,
    issued: &site::Issued,
    user: Option<&crate::rbac::AuthUser>,
) -> Option<Response> {
    let ok = user
        .map(|u| u.is_active && INBOX_ROLES.contains(&u.role.as_str()))
        .unwrap_or(false);
    if ok {
        return None;
    }
    let (status, msg) = if user.is_none() {
        (
            StatusCode::UNAUTHORIZED,
            "Connectez-vous avec un compte relecteur, opérateur, administrateur ou comptabilité.",
        )
    } else {
        (
            StatusCode::FORBIDDEN,
            "Ce compte ne peut pas ouvrir la file d'approbation.",
        )
    };
    let back = user
        .map(|u| crate::shell::home_for(&u.role))
        .unwrap_or("/login");
    let label = if user.is_some() {
        "Retour à mon espace"
    } else {
        "Connexion"
    };
    let main = format!(
        "<article class=\"sheet\"><div class=\"wrap\"><h1>Approbations</h1><p class=\"err\">{}</p><p><a class=\"btn\" href=\"{back}\">{label}</a></p></div></article>",
        ui::esc(msg)
    );
    Some(render(
        &s.cfg,
        status,
        issued,
        user,
        "Approbations — SOLOB",
        &main,
        None,
    ))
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
    let body = site::document(title, "staffing", &issued.token, user, main).replace(
        "</body>",
        "<script src=\"/static/flow.js\" defer></script></body>",
    );
    let mut res = site::page(status, cfg, body, issued);
    res.headers_mut().insert(
        header::CACHE_CONTROL,
        axum::http::HeaderValue::from_static("no-store"),
    );
    if let Some(c) = extra {
        res.headers_mut().append(header::SET_COOKIE, c);
    }
    res
}

fn json_response(status: StatusCode, v: Value) -> Response {
    let mut res = (status, Json(v)).into_response();
    res.headers_mut().insert(
        header::CACHE_CONTROL,
        axum::http::HeaderValue::from_static("no-store"),
    );
    res
}

fn flow_cookie(_cfg: &crate::config::Config, token: &str) -> Result<axum::http::HeaderValue, ()> {
    axum::http::HeaderValue::from_str(&format!(
        "{FLOW_COOKIE}={token}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=43200"
    ))
    .map_err(|_| ())
}

fn flow_token(hm: &HeaderMap) -> Option<String> {
    h::parse_cookies(hm)
        .get(FLOW_COOKIE)
        .cloned()
        .filter(|t| token_ok(t))
}

fn token_ok(token: &str) -> bool {
    (20..=200).contains(&token.len())
        && token
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
}

fn id_ok(id: &str) -> bool {
    (4..=80).contains(&id.len()) && id.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')
}

fn wants_json(hm: &HeaderMap) -> bool {
    hm.get(header::ACCEPT)
        .and_then(|v| v.to_str().ok())
        .map(|s| s.contains("application/json"))
        .unwrap_or(false)
}

async fn flow_ready(s: &AppState) -> Result<bool, AppError> {
    let ok: bool =
        sqlx::query_scalar("SELECT to_regclass('public.flow_access_sessions') IS NOT NULL")
            .fetch_one(&s.pool)
            .await?;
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
    if let Some(n) = crate::present::ctx_i64(&row.context, "score_percent") {
        return format!("{n} %");
    }
    for token in row.message.split_whitespace() {
        let bare = token.trim_end_matches(['%', '.', ',']);
        if let Ok(n) = bare.parse::<i64>() {
            if (1..=100).contains(&n) && row.message.contains('%') {
                return format!("{n} %");
            }
        }
    }
    "non noté".into()
}

fn summary(row: &FlowRow) -> String {
    let ctx = &row.context;
    match row.step.as_str() {
        "intake" | "assign_test" => "Candidature reçue. Le contrôle de langue est en préparation.".into(),
        "await_test" => "Le contrôle de langue School est prêt.".into(),
        "record_result" => "La correction du contrôle est en cours.".into(),
        "offer_review" => "Offre rédigée à partir de la candidature, sans tarif. Une personne doit la valider.".into(),
        "test_review" => "La notation automatique est faite. Une personne doit relire la copie avant la suite.".into(),
        "interview" => "Indiquez le créneau. Aucun agenda n'est relié, et le rappel n'est pas planifié.".into(),
        "onboarding" => "Confirmez le contrat, le consentement et l'absence de virement. Aucun paiement n'est lancé.".into(),
        "vivier" => "La candidature est mise en vivier. Aucune mission n'est ouverte.".into(),
        "human_review" => {
            if ctx.get("language_verified").and_then(|v| v.as_bool()).unwrap_or(false) {
                "En attente d'une approbation humaine. La langue est vérifiée par le contrôle School.".into()
            } else if ctx.get("account_conflict").and_then(|v| v.as_bool()).unwrap_or(false) {
                "En attente d'une revue. Ce courriel est déjà un compte d'un autre rôle : la langue ne peut pas être vérifiée sur ce dossier.".into()
            } else {
                "En attente d'une revue. La langue n'est pas vérifiée : une approbation ne peut pas créer d'affectation.".into()
            }
        }
        "finance_amount" => "En attente de la comptabilité. Une personne saisit le montant, puis le rôle Comptabilité et Finance l'approuve. Aucun seuil de montant n'est appliqué. Après approbation, seule la comptabilité peut modifier le montant, avec un motif.".into(),
        "assign_mission" => "L'affectation à la mission est en cours.".into(),
        "done" => {
            let cents = crate::present::ctx_i64(ctx, "amount_minor")
                .map(crate::present::usd_cents)
                .unwrap_or_else(|| "non saisi".into());
            format!("Approuvée. Mission interne affectée. Montant approuvé par la comptabilité : {cents}. Aucun virement n'est lancé. La comptabilité peut encore modifier ce montant tant que le paiement est en attente.")
        }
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
    let mut tx = crate::db::staff_tx(&s.pool).await?;
    let row = sqlx::query(
        "SELECT i.id, i.status, i.current_step AS step, i.context::text AS context_text, \
         COALESCE(q.full_name, '') AS full_name, COALESCE(q.email, '') AS email, \
         COALESCE(q.languages, '') AS languages, COALESCE(q.skills, '') AS skills, COALESCE(q.message, '') AS message \
         FROM workflow_runs i JOIN flow_access_sessions t ON t.instance_id = i.id \
         LEFT JOIN public_inquiries q ON q.id = i.subject_id \
         WHERE t.token_hash = $1 AND t.revoked_at IS NULL AND t.expires_at > now()",
    )
    .bind(hash)
    .fetch_optional(&mut *tx)
    .await?;
    tx.commit().await?;
    Ok(row.as_ref().map(row_from))
}

async fn load_instance(s: &AppState, id: &str) -> Result<Option<FlowRow>, AppError> {
    let mut tx = crate::db::staff_tx(&s.pool).await?;
    let row = sqlx::query(
        "SELECT i.id, i.status, i.current_step AS step, i.context::text AS context_text, \
         COALESCE(q.full_name, '') AS full_name, COALESCE(q.email, '') AS email, \
         COALESCE(q.languages, '') AS languages, COALESCE(q.skills, '') AS skills, COALESCE(q.message, '') AS message \
         FROM workflow_runs i LEFT JOIN public_inquiries q ON q.id = i.subject_id \
         WHERE i.id = $1 AND i.definition_key = 'staffing_language_mission'",
    )
    .bind(id)
    .fetch_optional(&mut *tx)
    .await?;
    tx.commit().await?;
    Ok(row.as_ref().map(row_from))
}

async fn load_inbox(s: &AppState) -> Result<Vec<FlowRow>, AppError> {
    let mut tx = crate::db::staff_tx(&s.pool).await?;
    let rows = sqlx::query(
        "SELECT i.id, i.status, i.current_step AS step, i.context::text AS context_text, \
         COALESCE(q.full_name, '') AS full_name, COALESCE(q.email, '') AS email, \
         COALESCE(q.languages, '') AS languages, COALESCE(q.skills, '') AS skills, COALESCE(q.message, '') AS message \
         FROM workflow_runs i LEFT JOIN public_inquiries q ON q.id = i.subject_id \
         WHERE i.definition_key = 'staffing_language_mission' \
         ORDER BY CASE WHEN i.status = 'waiting_human' THEN 0 ELSE 1 END, i.updated_at DESC LIMIT 100",
    )
    .fetch_all(&mut *tx)
    .await?;
    tx.commit().await?;
    Ok(rows.iter().map(row_from).collect())
}

fn missing() -> String {
    "<article class=\"sheet\"><div class=\"wrap\"><h1>SOLOB Flow</h1><p>Le moteur n'est pas migré sur cette base.</p></div></article>".into()
}
fn missing_item() -> String {
    "<article class=\"sheet\"><div class=\"wrap\"><h1>Dossier introuvable</h1><p><a href=\"/staffing/approbations\">Retour à la file</a></p></div></article>".into()
}

fn email_main(csrf: &str, err: Option<&str>) -> String {
    let err = err
        .map(|m| format!("<p class=\"err\" role=\"alert\">{}</p>", ui::esc(m)))
        .unwrap_or_default();
    format!(
        "<article class=\"sheet\"><div class=\"wrap\" id=\"flow-status\"><p class=\"eyebrow\">Staffing</p>\
<h1>Suivi de candidature</h1>\
<p class=\"lede\">Aucun mot de passe. Indiquez l'adresse de la candidature. Si un dossier correspond, un code à usage unique est envoyé. Il expire dans 15 minutes.</p>{err}\
<form class=\"form\" method=\"post\" action=\"/staffing/suivi\" data-flow>\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<input type=\"hidden\" name=\"command\" value=\"request_code\">\
<label>Adresse de la candidature<input name=\"email\" type=\"email\" required maxlength=\"200\" autocomplete=\"email\"></label>\
<button class=\"btn\" type=\"submit\">Recevoir un code</button>\
<p data-flow-result></p></form></div></article>",
        ui::esc(csrf)
    )
}

fn code_main(csrf: &str, email: &str, err: Option<&str>) -> String {
    let err = err
        .map(|m| format!("<p class=\"note\" role=\"status\">{}</p>", ui::esc(m)))
        .unwrap_or_default();
    format!(
        "<article class=\"sheet\"><div class=\"wrap\" id=\"flow-status\"><p class=\"eyebrow\">Staffing</p>\
<h1>Code à usage unique</h1>{err}\
<form class=\"form\" method=\"post\" action=\"/staffing/suivi\" data-flow>\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<input type=\"hidden\" name=\"command\" value=\"redeem\">\
<input type=\"hidden\" name=\"email\" value=\"{}\">\
<label>Code reçu par courriel<input name=\"code\" required maxlength=\"32\" autocomplete=\"one-time-code\" inputmode=\"text\"></label>\
<button class=\"btn\" type=\"submit\">Ouvrir le dossier</button>\
<p data-flow-result></p></form></div></article>",
        ui::esc(csrf),
        ui::esc(email.trim())
    )
}

fn status_main(csrf: &str, row: &FlowRow, err: Option<&str>) -> String {
    let err = err
        .map(|m| format!("<p class=\"err\" role=\"alert\">{}</p>", ui::esc(m)))
        .unwrap_or_default();
    let verified = if row
        .context
        .get("language_verified")
        .and_then(|v| v.as_bool())
        .unwrap_or(false)
    {
        "oui"
    } else {
        "non"
    };
    let score = score_text(row);
    let code = row
        .context
        .get("language_code")
        .and_then(|v| v.as_str())
        .unwrap_or("—");
    let task = row
        .context
        .get("task_id")
        .and_then(|v| v.as_str())
        .unwrap_or("");
    let task_line = if task.is_empty() {
        String::new()
    } else {
        format!("<p>Tâche : <code>{}</code></p>", ui::esc(task))
    };
    let remaining = row
        .context
        .get("attempts_remaining")
        .and_then(|v| v.as_i64());
    let attempts = match remaining {
        Some(n) => format!("<p>Tentatives restantes : <strong>{n}</strong> sur 2.</p>"),
        None => "<p>Deux tentatives au plus. Le refus automatique n'intervient qu'après le second échec.</p>".into(),
    };
    let form = if row.step == "await_test" {
        test_form(csrf, row)
    } else {
        String::new()
    };
    format!(
        "<article class=\"sheet\"><div class=\"wrap\" id=\"flow-status\"><p class=\"eyebrow\">Staffing</p>\
<h1>Votre candidature</h1>{err}\
<p id=\"flow-live\">{}</p>\
<p>Langue retenue pour le contrôle : <strong>{}</strong>. Vérifiée : <strong>{}</strong>. Note : {}.</p>\
{attempts}\
{task_line}\
<p class=\"note\">Le contrôle est corrigé par le moteur School. Ce n'est pas une certification externe. Une mission n'est ouverte que si la langue est vérifiée, qu'une personne approuve la candidature, puis que la comptabilité approuve le montant en dollars.</p>\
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

fn inbox_main(csrf: &str, rows: &[FlowRow], err: Option<&str>, role: &str) -> String {
    let err = err
        .map(|m| format!("<p class=\"err\">{}</p>", ui::esc(m)))
        .unwrap_or_default();
    let pending = rows.iter().filter(|r| r.status == "waiting_human").count();
    let mut table = String::from("<table class=\"tbl\"><thead><tr><th>Candidat</th><th>Mission</th><th>Score</th><th>Montant</th><th>Statut</th></tr></thead><tbody>");
    if rows.is_empty() {
        table.push_str("<tr><td colspan=\"5\">Aucune candidature dans le flux.</td></tr>");
    }
    let mut amount_sum = 0i64;
    for row in rows {
        let who = crate::present::display_title(
            row.context
                .get("name")
                .and_then(|v| v.as_str())
                .unwrap_or(&row.name),
            "Candidat",
        );
        let mission = crate::present::display_title(
            row.context
                .get("mission")
                .and_then(|v| v.as_str())
                .unwrap_or(""),
            "Mission linguistique",
        );
        let score = score_text(row);
        if let Some(n) = crate::present::ctx_i64(&row.context, "amount_minor") {
            amount_sum += n;
        }
        let money = crate::present::ctx_i64(&row.context, "amount_minor")
            .map(crate::present::usd_cents)
            .unwrap_or_else(|| "non saisi".into());
        table.push_str(&format!(
            "<tr><td><a href=\"/staffing/approbations/{}\"><b>{}</b></a></td><td>{}</td><td class=\"num\">{}</td><td class=\"num\">{}</td><td>{}</td></tr>",
            ui::esc(&row.id),
            ui::esc(&who),
            ui::esc(&mission),
            ui::esc(&score),
            ui::esc(&money),
            crate::present::status_pill(&row.status)
        ));
    }
    table.push_str("</tbody></table>");
    let mut short = String::new();
    for row in rows.iter().take(6) {
        let score = score_text(row);
        let who = crate::present::display_title(
            row.context
                .get("name")
                .and_then(|v| v.as_str())
                .unwrap_or(&row.name),
            "Candidat",
        );
        short.push_str(&format!(
            "<div class=\"row\"><span class=\"avatar\">{}</span><span>{}</span><span class=\"sp\"></span><b class=\"num\">{}</b></div>",
            ui::esc(&crate::present::clean(&who).chars().take(2).collect::<String>()),
            ui::esc(&who),
            ui::esc(&score)
        ));
    }
    if short.is_empty() {
        short.push_str("<p>Aucune présélection. Les noms et les scores apparaissent quand une candidature est dans le flux.</p>");
    }
    let kpis = format!(
        "<div class=\"grid g4\">{}{}{}{}</div>",
        crate::present::kpi("En attente", &pending.to_string(), "décisions humaines"),
        crate::present::kpi("Candidatures", &rows.len().to_string(), "dans le flux"),
        crate::present::kpi(
            "Présélection",
            &rows.iter().take(6).count().to_string(),
            "scores connus"
        ),
        crate::present::kpi(
            "Montants",
            &if amount_sum == 0 {
                "0 USD".into()
            } else {
                crate::present::usd_cents(amount_sum)
            },
            "proposés dans la file"
        )
    );
    let mut forms = String::new();
    for row in rows {
        let form = action_form(csrf, row, role);
        if form.is_empty() {
            continue;
        }
        let who = crate::present::display_title(
            row.context
                .get("name")
                .and_then(|v| v.as_str())
                .unwrap_or(&row.name),
            "Candidature",
        );
        forms.push_str(&format!(
            "<details class=\"fold\"><summary>Décision · {}</summary><div class=\"fold-b\">{form}</div></details>",
            ui::esc(&who)
        ));
    }
    format!(
        "<article class=\"sheet\"><div class=\"wrap\" id=\"flow-inbox\"><p class=\"eyebrow\">Staffing</p>\
<h1>File d'approbation</h1>{err}\
<p>En attente : <strong id=\"flow-inbox-count\">{pending}</strong>.</p>\
<p class=\"lede\">Une affectation n'est créée que si la langue a été vérifiée, qu'une personne approuve la candidature, puis que Comptabilité et Finance valide le montant. Aucun seuil de montant n'est appliqué. La décision se prend dans le dossier.</p>\
{kpis}\
<p><a href=\"/flux\">Boîte commune</a></p>\
<div class=\"card\"><h3>Candidatures</h3>{table}</div>\
<div class=\"ai\"><div class=\"ai-h\"><span class=\"spark\"></span>Présélection de l'IA</div><div class=\"col\">{short}</div></div>\
{forms}</div></article>"
    )
}

fn amount_cents(row: &FlowRow) -> Option<i64> {
    row.context.get("amount_minor").and_then(|v| v.as_i64())
}

fn action_form(csrf: &str, row: &FlowRow, role: &str) -> String {
    if REVIEW_ROLES.contains(&role) && matches!(row.step.as_str(), "offer_review" | "test_review") {
        return decision_form(csrf, &row.id);
    }
    if row.step == "interview" && REVIEW_ROLES.contains(&role) {
        return interview_form(csrf, &row.id);
    }
    if row.step == "human_review" && REVIEW_ROLES.contains(&role) {
        return hire_form(csrf, &row.id);
    }
    if row.step == "onboarding" && REVIEW_ROLES.contains(&role) {
        return onboarding_form(csrf, &row.id);
    }
    if row.step == "finance_amount" && role == "finance" {
        return finance_form(csrf, &row.id, true, amount_cents(row));
    }
    if row.step == "finance_amount" && role == "admin" {
        return finance_form(csrf, &row.id, false, amount_cents(row));
    }
    if row.step == "done" && role == "finance" {
        if let Some(cents) = amount_cents(row) {
            return modify_amount_form(csrf, &row.id, cents);
        }
    }
    String::new()
}

fn finance_form(csrf: &str, id: &str, can_approve: bool, current: Option<i64>) -> String {
    let shown = current
        .map(|n| {
            format!(
                "<p>Montant actuel : <strong>{}</strong>.</p>",
                crate::present::usd_cents(n)
            )
        })
        .unwrap_or_default();
    let buttons = if can_approve {
        let modify = if current.is_some() {
            "<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"modify_amount\">Modifier le montant</button>\
<p class=\"note\">Modifier un montant déjà saisi demande un motif. Si ce montant était approuvé, l'approbation est annulée et la comptabilité doit le valider à nouveau.</p>"
        } else {
            ""
        };
        format!(
            "<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"approve\">Approuver le montant</button>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"reject\">Refuser</button>{modify}"
        )
    } else {
        "<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"save_amount\">Enregistrer le montant</button>\
<p class=\"note\">L'enregistrement ne vaut pas approbation. Seul le rôle Comptabilité et Finance approuve un montant. Après approbation, seule la comptabilité peut le modifier, avec un motif.</p>".into()
    };
    let reason_label = if can_approve {
        "Motif, obligatoire pour un refus ou une modification"
    } else {
        "Motif, obligatoire en cas de refus"
    };
    format!(
        "<form class=\"form\" method=\"post\" action=\"/staffing/approbations/{}/decision\" data-flow>\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<input type=\"hidden\" name=\"idempotency_key\" value=\"{}\">\
{shown}\
<label>Montant (USD)<input name=\"amount_cents\" inputmode=\"numeric\" maxlength=\"12\"></label>\
<label>{reason_label}<textarea name=\"reason\" maxlength=\"2000\"></textarea></label>\
{buttons}\
<p data-flow-result></p></form>",
        ui::esc(id),
        ui::esc(csrf),
        ui::esc(&crypto::random_hex(16))
    )
}

fn modify_amount_form(csrf: &str, id: &str, cents: i64) -> String {
    format!(
        "<form class=\"form\" method=\"post\" action=\"/staffing/approbations/{}/decision\" data-flow>\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<input type=\"hidden\" name=\"idempotency_key\" value=\"{}\">\
<p>Montant actuel : <strong>{}</strong>.</p>\
<label>Nouveau montant (USD)<input name=\"amount_cents\" inputmode=\"numeric\" maxlength=\"12\" required></label>\
<label>Motif de la modification<textarea name=\"reason\" required maxlength=\"2000\"></textarea></label>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"modify_amount\">Modifier le montant</button>\
<p class=\"note\">La modification annule l'approbation du montant. La comptabilité doit le valider à nouveau. Le paiement lié, s'il est encore en attente, est mis à jour.</p>\
<p data-flow-result></p></form>",
        ui::esc(id),
        ui::esc(csrf),
        ui::esc(&crypto::random_hex(16)),
        ui::esc(&crate::present::usd_cents(cents))
    )
}

fn interview_form(csrf: &str, id: &str) -> String {
    format!(
        "<form class=\"form\" method=\"post\" action=\"/staffing/approbations/{}/decision\" data-flow>\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<input type=\"hidden\" name=\"idempotency_key\" value=\"{}\">\
<label>Créneau proposé, saisi par une personne<textarea name=\"reason\" required maxlength=\"2000\"></textarea></label>\
<p class=\"note\">Aucun agenda n'est relié. Le rappel automatique n'est pas planifié.</p>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"approve\">Retenir le créneau</button>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"reject\">Refuser</button>\
<p data-flow-result></p></form>",
        ui::esc(id),
        ui::esc(csrf),
        ui::esc(&crypto::random_hex(16))
    )
}

fn hire_form(csrf: &str, id: &str) -> String {
    format!(
        "<form class=\"form\" method=\"post\" action=\"/staffing/approbations/{}/decision\" data-flow>\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<input type=\"hidden\" name=\"idempotency_key\" value=\"{}\">\
<label>Motif, obligatoire pour un refus ou une mise en vivier<textarea name=\"reason\" maxlength=\"2000\"></textarea></label>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"approve\">Approuver</button>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"pool\">Mettre en vivier</button>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"reject\">Refuser</button>\
<p data-flow-result></p></form>",
        ui::esc(id),
        ui::esc(csrf),
        ui::esc(&crypto::random_hex(16))
    )
}

fn onboarding_form(csrf: &str, id: &str) -> String {
    format!(
        "<form class=\"form\" method=\"post\" action=\"/staffing/approbations/{}/decision\" data-flow>\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<input type=\"hidden\" name=\"idempotency_key\" value=\"{}\">\
<label><input type=\"checkbox\" name=\"checklist_contract\" value=\"yes\"> Contrat confirmé par une personne. Aucun modèle n'est configuré.</label>\
<label><input type=\"checkbox\" name=\"checklist_consent\" value=\"yes\"> Consentement des données confirmé.</label>\
<label><input type=\"checkbox\" name=\"checklist_payment\" value=\"yes\"> Aucun virement. Le paiement mobile n'est pas configuré.</label>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"approve\">Ouvrir la mission</button>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"reject\">Refuser</button>\
<p data-flow-result></p></form>",
        ui::esc(id),
        ui::esc(csrf),
        ui::esc(&crypto::random_hex(16))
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

fn detail_main(csrf: &str, row: &FlowRow, err: Option<&str>, role: &str) -> String {
    let err = err
        .map(|m| format!("<p class=\"err\" role=\"alert\">{}</p>", ui::esc(m)))
        .unwrap_or_default();
    let form = action_form(csrf, row, role);
    format!(
        "<article class=\"sheet\"><div class=\"wrap\"><p class=\"eyebrow\">Staffing</p>\
<h1>{}</h1>{err}<p id=\"flow-live\">{}</p>\
<p>Courriel : {}</p><p>Langues indiquées : {}</p><p>Compétences : {}</p><p>Message : {}</p>\
{form}{}<p><a href=\"/staffing/approbations\">Retour à la file</a></p></div></article>",
        ui::esc(&crate::present::display_title(
            row.context
                .get("name")
                .and_then(|v| v.as_str())
                .unwrap_or(&row.name),
            "Candidature",
        )),
        ui::esc(&summary(row)),
        ui::esc(&crate::present::public_text(&row.email)),
        ui::esc(&crate::present::public_text(&row.languages)),
        ui::esc(&crate::present::public_text(&row.skills)),
        ui::esc(&crate::present::public_text(&row.message)),
        crate::screens_ui::why_from_value(&row.context)
    )
}

async fn detail_or_error(
    s: &AppState,
    csrf: &str,
    id: &str,
    err: Option<&str>,
    role: &str,
) -> Result<String, AppError> {
    Ok(match load_instance(s, id).await? {
        Some(row) => detail_main(csrf, &row, err, role),
        None => missing_item(),
    })
}

async fn finish_redeem(
    s: &AppState,
    hm: &HeaderMap,
    issued: &site::Issued,
    json_mode: bool,
    call: Result<Value, CallError>,
    email: &str,
) -> Result<Response, AppError> {
    let user = site::viewer(s, hm).await?;
    match call {
        Ok(v) => {
            let token = v["sessionToken"].as_str().unwrap_or("");
            let cookie = flow_cookie(&s.cfg, token).ok();
            if json_mode {
                let mut res = json_response(
                    StatusCode::OK,
                    json!({"ok": true, "reload": true, "message": "Dossier ouvert."}),
                );
                if let Some(c) = cookie {
                    res.headers_mut().insert(header::SET_COOKIE, c);
                }
                return Ok(res);
            }
            let mut res = Redirect::to("/staffing/suivi").into_response();
            if let Some(c) = cookie {
                res.headers_mut().insert(header::SET_COOKIE, c);
            }
            Ok(res)
        }
        Err(e) => {
            let status = StatusCode::from_u16(e.status).unwrap_or(StatusCode::BAD_GATEWAY);
            if json_mode {
                return Ok(json_response(
                    status,
                    json!({"ok": false, "message": e.message}),
                ));
            }
            Ok(render(
                &s.cfg,
                status,
                issued,
                user.as_ref(),
                "Suivi — SOLOB",
                &code_main(&issued.token, email, Some(&e.message)),
                None,
            ))
        }
    }
}

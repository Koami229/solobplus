//! Support tickets and purchase requests. Pages post decisions; nothing is sent.
use crate::{app::AppState, crypto, error::AppError, flow_ui, rate_limit, site, ui};
use axum::{
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Redirect, Response},
    Form,
};
use serde_json::{json, Value};
use std::collections::HashMap;

const ROLES: &[&str] = &["support_agent", "buyer", "operator", "admin", "finance"];

#[derive(Clone, Copy)]
struct Desk {
    key: &'static str,
    title: &'static str,
    table: &'static str,
    start: &'static str,
    blurb: &'static str,
}

const SUPPORT: Desk = Desk {
    key: "support",
    title: "Support — SOLOB",
    table: "support_tickets",
    start: "/v1/support/tickets",
    blurb: "Ticket lu dans le texte collé. Aucun message n'est envoyé. support.sla.hours et support.reply.transport restent vides tant qu'ils ne sont pas configurés.",
};
const PURCHASE: Desk = Desk {
    key: "achats",
    title: "Achats — SOLOB",
    table: "purchase_requests",
    start: "/v1/purchasing/requests",
    blurb: "Demande lue dans le texte collé. Aucun fournisseur, prix ou client n'est ajouté. Aucun message n'est envoyé. purchasing.reminder.days et purchasing.budget.default_usd restent vides.",
};

pub async fn support_get(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    desk_get(&s, &hm, SUPPORT).await
}
pub async fn support_post(
    State(s): State<AppState>,
    hm: HeaderMap,
    Form(f): Form<HashMap<String, String>>,
) -> Result<Response, AppError> {
    desk_post(&s, &hm, SUPPORT, f).await
}
pub async fn support_item_get(
    State(s): State<AppState>,
    hm: HeaderMap,
    Path(id): Path<String>,
) -> Result<Response, AppError> {
    item_get(&s, &hm, SUPPORT, &id).await
}
pub async fn support_item_post(
    State(s): State<AppState>,
    hm: HeaderMap,
    Path(id): Path<String>,
    Form(f): Form<HashMap<String, String>>,
) -> Result<Response, AppError> {
    item_post(&s, &hm, SUPPORT, &id, f).await
}
pub async fn purchase_get(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    desk_get(&s, &hm, PURCHASE).await
}
pub async fn purchase_post(
    State(s): State<AppState>,
    hm: HeaderMap,
    Form(f): Form<HashMap<String, String>>,
) -> Result<Response, AppError> {
    desk_post(&s, &hm, PURCHASE, f).await
}
pub async fn purchase_item_get(
    State(s): State<AppState>,
    hm: HeaderMap,
    Path(id): Path<String>,
) -> Result<Response, AppError> {
    item_get(&s, &hm, PURCHASE, &id).await
}
pub async fn purchase_item_post(
    State(s): State<AppState>,
    hm: HeaderMap,
    Path(id): Path<String>,
    Form(f): Form<HashMap<String, String>>,
) -> Result<Response, AppError> {
    item_post(&s, &hm, PURCHASE, &id, f).await
}

async fn desk_get(s: &AppState, hm: &HeaderMap, desk: Desk) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, hm);
    let user = site::viewer(s, hm).await?;
    if let Some(res) = refuse(s, &issued, user.as_ref(), desk) {
        return Ok(res);
    }
    let rows = load(s, desk).await?;
    Ok(render(
        &s.cfg,
        StatusCode::OK,
        &issued,
        user.as_ref(),
        desk.title,
        &list_main(&issued.token, desk, &rows, None),
    ))
}

async fn desk_post(
    s: &AppState,
    hm: &HeaderMap,
    desk: Desk,
    f: HashMap<String, String>,
) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, hm);
    let user = site::viewer(s, hm).await?;
    let Some(u) = user.as_ref() else {
        return Ok(refuse(s, &issued, None, desk).unwrap());
    };
    if !u.is_active || !ROLES.contains(&u.role.as_str()) {
        return Ok(refuse(s, &issued, Some(u), desk).unwrap());
    }
    if let Err(e) = site::check_csrf(&s.cfg, hm, f.get("csrf").map(String::as_str).unwrap_or("")) {
        return Ok((
            StatusCode::from_u16(e.status).unwrap_or(StatusCode::FORBIDDEN),
            e.message,
        )
            .into_response());
    }
    let source = f
        .get("source_text")
        .map(String::as_str)
        .unwrap_or("")
        .trim();
    if source.is_empty() || source.len() > 20_000 {
        let rows = load(s, desk).await?;
        return Ok(render(
            &s.cfg,
            StatusCode::BAD_REQUEST,
            &issued,
            Some(u),
            desk.title,
            &list_main(
                &issued.token,
                desk,
                &rows,
                Some("Collez le texte. Aucun fait n'est ajouté."),
            ),
        ));
    }
    rate_limit::enforce(&s.pool, &format!("{}:new:{}", desk.key, u.id), 20, 60_000).await?;
    let id = crypto::create_id(if desk.key == "support" { "sup" } else { "ach" });
    let sql = format!(
        "INSERT INTO {} (id, source_text, submitted_by) VALUES ($1,$2,$3)",
        desk.table
    );
    sqlx::query(&sql)
        .bind(&id)
        .bind(source)
        .bind(&u.id)
        .execute(&s.pool)
        .await?;
    let started =
        flow_ui::call_flow(s, &format!("{}/{id}/start", desk.start), Some(u), json!({})).await;
    if let Err(e) = started {
        let rows = load(s, desk).await?;
        return Ok(render(
            &s.cfg,
            StatusCode::OK,
            &issued,
            Some(u),
            desk.title,
            &list_main(&issued.token, desk, &rows, Some(&e.message)),
        ));
    }
    Ok(Redirect::to(&format!("/{}/{}", desk.key, id)).into_response())
}

async fn item_get(
    s: &AppState,
    hm: &HeaderMap,
    desk: Desk,
    id: &str,
) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, hm);
    let user = site::viewer(s, hm).await?;
    if let Some(res) = refuse(s, &issued, user.as_ref(), desk) {
        return Ok(res);
    }
    let role = user.as_ref().map(|u| u.role.as_str()).unwrap_or("");
    let Some(body) = detail(s, &issued.token, desk, id, role, None).await? else {
        return Ok(render(&s.cfg, StatusCode::NOT_FOUND, &issued, user.as_ref(), desk.title, "<article class=\"sheet\"><div class=\"wrap\"><h1>Dossier introuvable</h1></div></article>"));
    };
    Ok(render(
        &s.cfg,
        StatusCode::OK,
        &issued,
        user.as_ref(),
        desk.title,
        &body,
    ))
}

async fn item_post(
    s: &AppState,
    hm: &HeaderMap,
    desk: Desk,
    id: &str,
    f: HashMap<String, String>,
) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, hm);
    let user = site::viewer(s, hm).await?;
    let Some(u) = user.as_ref() else {
        return Ok(refuse(s, &issued, None, desk).unwrap());
    };
    if !u.is_active || !ROLES.contains(&u.role.as_str()) {
        return Ok(refuse(s, &issued, Some(u), desk).unwrap());
    }
    if let Err(e) = site::check_csrf(&s.cfg, hm, f.get("csrf").map(String::as_str).unwrap_or("")) {
        return Ok((
            StatusCode::from_u16(e.status).unwrap_or(StatusCode::FORBIDDEN),
            e.message,
        )
            .into_response());
    }
    let sql = format!(
        "SELECT instance_id FROM {} WHERE id=$1 AND instance_id IS NOT NULL",
        desk.table
    );
    let Some(instance_id) = sqlx::query_scalar::<_, String>(&sql)
        .bind(id)
        .fetch_optional(&s.pool)
        .await?
    else {
        return Ok(render(&s.cfg, StatusCode::NOT_FOUND, &issued, Some(u), desk.title, "<article class=\"sheet\"><div class=\"wrap\"><h1>Dossier introuvable</h1></div></article>"));
    };
    let decision = f.get("decision").map(String::as_str).unwrap_or("");
    let idem = crypto::random_hex(8);
    let call = if decision == "save_amount" || decision == "modify_amount" {
        let raw = f.get("amount_cents").map(|v| v.trim()).unwrap_or("");
        let Ok(cents) = raw.parse::<i64>() else {
            return show(
                s,
                &issued,
                u,
                desk,
                id,
                "Le montant est un entier de centimes, saisi par une personne.",
            )
            .await;
        };
        if decision == "modify_amount" && u.role != "finance" {
            return show(
                s,
                &issued,
                u,
                desk,
                id,
                "Seul le rôle Comptabilité et Finance modifie un montant.",
            )
            .await;
        }
        let command = if decision == "modify_amount" {
            "modify_amount"
        } else {
            "set_amount"
        };
        flow_ui::call_flow(
            s,
            "/v1/commands",
            Some(u),
            json!({
                "command": command, "instanceId": instance_id, "amountCents": cents,
                "reason": f.get("reason").cloned().unwrap_or_default(),
                "idempotencyKey": format!("ops-amount:{instance_id}:{idem}"),
            }),
        )
        .await
    } else if matches!(decision, "approve" | "reject") {
        let step: Option<String> =
            sqlx::query_scalar("SELECT current_step FROM workflow_runs WHERE id=$1")
                .bind(&instance_id)
                .fetch_optional(&s.pool)
                .await?;
        if step.as_deref() == Some("finance_amount") && u.role != "finance" {
            return show(
                s,
                &issued,
                u,
                desk,
                id,
                "Seul le rôle Comptabilité et Finance valide ce montant.",
            )
            .await;
        }
        flow_ui::call_flow(
            s,
            "/v1/commands",
            Some(u),
            json!({
                "command": decision, "instanceId": instance_id,
                "reason": f.get("reason").cloned().unwrap_or_default(),
                "idempotencyKey": format!("ops:{instance_id}:{decision}:{idem}"),
            }),
        )
        .await
    } else {
        return show(s, &issued, u, desk, id, "Décision inconnue.").await;
    };
    match call {
        Ok(_) => Ok(Redirect::to(&format!("/{}/{}", desk.key, id)).into_response()),
        Err(e) => show(s, &issued, u, desk, id, &e.message).await,
    }
}

async fn show(
    s: &AppState,
    issued: &site::Issued,
    u: &crate::rbac::AuthUser,
    desk: Desk,
    id: &str,
    message: &str,
) -> Result<Response, AppError> {
    let body = detail(s, &issued.token, desk, id, &u.role, Some(message))
        .await?
        .unwrap_or_else(|| format!("<p>{}</p>", ui::esc(message)));
    Ok(render(
        &s.cfg,
        StatusCode::BAD_REQUEST,
        issued,
        Some(u),
        desk.title,
        &body,
    ))
}

async fn load(s: &AppState, desk: Desk) -> Result<Vec<(String, String, String)>, AppError> {
    let sql = format!(
        "SELECT d.id, d.status, COALESCE(r.current_step, 'en attente du moteur') FROM {} d LEFT JOIN workflow_runs r ON r.id=d.instance_id ORDER BY d.created_at DESC LIMIT 100",
        desk.table
    );
    let rows = sqlx::query_as::<_, (String, String, String)>(&sql)
        .fetch_all(&s.pool)
        .await?;
    Ok(rows)
}

fn list_main(
    csrf: &str,
    desk: Desk,
    rows: &[(String, String, String)],
    notice: Option<&str>,
) -> String {
    let mut list = String::new();
    for (id, status, step) in rows {
        list.push_str(&format!(
            "<li><a href=\"/{}/{}\">{}</a> — {} — {}</li>",
            desk.key,
            ui::esc(id),
            ui::esc(id),
            ui::esc(status),
            ui::esc(step)
        ));
    }
    if list.is_empty() {
        list.push_str("<li>Aucun dossier.</li>");
    }
    let alert = notice
        .map(|m| format!("<p class=\"alert\">{}</p>", ui::esc(m)))
        .unwrap_or_default();
    format!(
        "<article class=\"sheet\"><div class=\"wrap\"><h1>{}</h1><p>{}</p>{alert}\
<form class=\"form\" method=\"post\" action=\"/{}\">\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<label>Texte<textarea name=\"source_text\" required maxlength=\"20000\"></textarea></label>\
<button>Enregistrer</button></form>\
<div class=\"card fill-sm\"><h3>File</h3><ul>{list}</ul></div></div></article>",
        if desk.key == "support" {
            "Support"
        } else {
            "Achats"
        },
        ui::esc(desk.blurb),
        desk.key,
        ui::esc(csrf),
    )
}

async fn detail(
    s: &AppState,
    csrf: &str,
    desk: Desk,
    id: &str,
    role: &str,
    notice: Option<&str>,
) -> Result<Option<String>, AppError> {
    let sql = format!(
        "SELECT d.id, d.status, d.source_text, r.current_step, COALESCE(r.context, '{{}}'::jsonb) FROM {} d LEFT JOIN workflow_runs r ON r.id=d.instance_id WHERE d.id=$1",
        desk.table
    );
    let row = sqlx::query_as::<_, (String, String, String, Option<String>, Value)>(&sql)
        .bind(id)
        .fetch_optional(&s.pool)
        .await?;
    let Some((doc_id, status, source, step, ctx)) = row else {
        return Ok(None);
    };
    let step = step.unwrap_or_else(|| "en attente du moteur".into());
    let alert = notice
        .map(|m| format!("<p class=\"alert\">{}</p>", ui::esc(m)))
        .unwrap_or_default();
    let note = ctx["triage_note"]
        .as_str()
        .or(ctx["comparison_text"].as_str())
        .or(ctx["rfq_text"].as_str())
        .unwrap_or("Lecture pas encore enregistrée.");
    let draft = ctx["draft_text"].as_str().unwrap_or("");
    Ok(Some(format!(
        "<article class=\"sheet\"><div class=\"wrap\"><h1>{}</h1><p>{} — {}</p>{alert}\
<pre>{}</pre><pre>{}</pre><h2>Texte reçu</h2><pre>{}</pre>{}{}<p><a href=\"/{}\">Retour</a></p></div></article>",
        ui::esc(&doc_id), ui::esc(&status), ui::esc(&step), ui::esc(note), ui::esc(draft), ui::esc(&source),
        crate::screens_ui::why_from_value(&ctx),
        forms(csrf, desk, &doc_id, &step, role), desk.key,
    )))
}

fn forms(csrf: &str, desk: Desk, id: &str, step: &str, role: &str) -> String {
    let human = matches!(step, "finance_amount" | "reply_review" | "delay_review");
    let mut out = String::new();
    let money = step == "finance_amount";
    let may_decide = if money {
        role == "finance"
    } else {
        human && !role.is_empty()
    };
    if human && may_decide {
        out.push_str(&format!(
            "<form class=\"form\" method=\"post\" action=\"/{}/{id}\">\
<input type=\"hidden\" name=\"csrf\" value=\"{csrf}\">\
<label>Motif<textarea name=\"reason\"></textarea></label>\
<button name=\"decision\" value=\"approve\">Approuver</button>\
<button name=\"decision\" value=\"reject\">Refuser</button></form>",
            desk.key,
            id = ui::esc(id),
            csrf = ui::esc(csrf),
        ));
    } else if money {
        out.push_str("<p>Seul le rôle Comptabilité et Finance valide ce montant. L'administrateur peut le saisir, pas l'approuver.</p>");
    }
    if step == "finance_amount" && (role == "finance" || role == "admin") {
        out.push_str(&format!(
            "<form class=\"form\" method=\"post\" action=\"/{}/{id}\">\
<input type=\"hidden\" name=\"csrf\" value=\"{csrf}\">\
<label>Centimes<input name=\"amount_cents\" inputmode=\"numeric\"></label>\
<button name=\"decision\" value=\"save_amount\">Enregistrer le montant</button></form>",
            desk.key,
            id = ui::esc(id),
            csrf = ui::esc(csrf),
        ));
    }
    if role == "finance"
        && matches!(
            step,
            "finance_amount" | "reply_review" | "resolved" | "delay_review" | "ordered"
        )
    {
        out.push_str(&format!(
            "<form class=\"form\" method=\"post\" action=\"/{}/{id}\">\
<input type=\"hidden\" name=\"csrf\" value=\"{csrf}\">\
<label>Nouveau montant (centimes)<input name=\"amount_cents\" inputmode=\"numeric\"></label>\
<label>Motif<textarea name=\"reason\" required></textarea></label>\
<button name=\"decision\" value=\"modify_amount\">Modifier le montant</button></form>",
            desk.key,
            id = ui::esc(id),
            csrf = ui::esc(csrf),
        ));
    }
    out
}

fn refuse(
    s: &AppState,
    issued: &site::Issued,
    user: Option<&crate::rbac::AuthUser>,
    desk: Desk,
) -> Option<Response> {
    let ok = user
        .map(|u| u.is_active && ROLES.contains(&u.role.as_str()))
        .unwrap_or(false);
    if ok {
        return None;
    }
    let (status, msg) = if user.is_none() {
        (
            StatusCode::UNAUTHORIZED,
            "Connectez-vous pour ouvrir ce dossier.",
        )
    } else {
        (StatusCode::FORBIDDEN, "Ce compte n'ouvre pas ce dossier.")
    };
    Some(render(
        &s.cfg,
        status,
        issued,
        user,
        desk.title,
        &format!("<article class=\"sheet\"><div class=\"wrap\"><h1>{msg}</h1></div></article>"),
    ))
}

fn render(
    cfg: &crate::config::Config,
    status: StatusCode,
    issued: &site::Issued,
    user: Option<&crate::rbac::AuthUser>,
    title: &str,
    main: &str,
) -> Response {
    let mut res = site::page(
        status,
        cfg,
        site::document(title, "business", &issued.token, user, main),
        issued,
    );
    res.headers_mut().insert(
        axum::http::header::CACHE_CONTROL,
        axum::http::HeaderValue::from_static("no-store"),
    );
    res
}

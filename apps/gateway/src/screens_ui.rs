//! Shared screens for the flows already delivered. Finance steps are not approved here.
use crate::{app::AppState, error::AppError, site, ui};
use axum::{
    extract::State,
    http::{header, HeaderMap, StatusCode},
    response::{IntoResponse, Response},
};
use serde_json::Value;

const ROLES: &[&str] = &[
    "operator",
    "admin",
    "finance",
    "commercial",
    "recruiter",
    "support_agent",
];

pub async fn inbox(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    if let Some(res) = refuse(&s, &issued, user.as_ref(), "Boîte d'approbation") {
        return Ok(res);
    }
    let rows = waiting(&s).await?;
    let mut list = String::new();
    if rows.is_empty() {
        list.push_str("<p>Aucune validation en attente.</p>");
    }
    for row in &rows {
        let finance = is_finance_step(&row.step);
        let who = if finance {
            "Comptabilité et Finance"
        } else {
            "Une personne, pas le demandeur"
        };
        list.push_str(&format!(
            "<li><a href=\"{}\">{}</a> — {} — {}. {}</li>",
            ui::esc(&row.href),
            ui::esc(&row.domain),
            ui::esc(&row.step),
            ui::esc(&row.label),
            who
        ));
    }
    let main = format!(
        "<article class=\"sheet\"><div class=\"wrap\" id=\"flow-inbox\"><p class=\"eyebrow\" id=\"flux-all\">Flux</p>\
<h1>Boîte d'approbation</h1>\
<p class=\"sub\">Ce qui attend une décision humaine. Ouvrez un dossier pour la proposition, les règles et l'historique.</p>\
<p>En attente : <strong id=\"flow-inbox-count\">{}</strong>.</p>\
<p>Les étapes de montant s'ouvrent dans le dossier. Seul le rôle Comptabilité et Finance peut les valider. L'administrateur peut saisir un montant initial, pas l'approuver.</p>\
<p><a href=\"/flux/domaines\">Dossiers par domaine</a> · <a href=\"/flux/regles\">Règles, en lecture</a></p>\
<ul>{list}</ul></div></article>",
        rows.len()
    );
    Ok(page(
        &s,
        &issued,
        user.as_ref(),
        "Boîte d'approbation — SOLOB",
        &main,
    ))
}

pub async fn domains(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    if let Some(res) = refuse(&s, &issued, user.as_ref(), "Dossiers") {
        return Ok(res);
    }
    let mut tx = crate::db::staff_tx(&s.pool).await?;
    let rows = sqlx::query_as::<_, (String, i64, i64)>(
        "SELECT definition_key, COUNT(*)::bigint, COUNT(*) FILTER (WHERE status='waiting_human')::bigint \
         FROM workflow_runs GROUP BY definition_key ORDER BY definition_key",
    )
    .fetch_all(&mut *tx)
    .await
    .unwrap_or_default();
    tx.commit().await.ok();
    let mut list = String::new();
    if rows.is_empty() {
        list.push_str("<p>Aucun dossier.</p>");
    }
    for (key, total, waiting) in rows {
        list.push_str(&format!(
            "<li>{} — {} dossier(s), {} en attente d'une personne. <a href=\"{}\">Ouvrir</a></li>",
            ui::esc(domain_label(&key)),
            total,
            waiting,
            ui::esc(domain_href(&key))
        ));
    }
    let main = format!(
        "<article class=\"sheet\"><div class=\"wrap\"><h1>Dossiers par domaine</h1>\
<p>Comptage des exécutions. Le contenu des dossiers n'est pas recopié ici.</p><ul>{list}</ul>\
<p><a href=\"/flux\">Boîte d'approbation</a></p></div></article>"
    );
    Ok(page(&s, &issued, user.as_ref(), "Dossiers — SOLOB", &main))
}

pub async fn rules(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    if let Some(res) = refuse(&s, &issued, user.as_ref(), "Règles") {
        return Ok(res);
    }
    let mut tx = crate::db::staff_tx(&s.pool).await?;
    let rows = sqlx::query_as::<_, (String, i32, String)>(
        "SELECT rule_key, version, body FROM rules_versions ORDER BY rule_key, version",
    )
    .fetch_all(&mut *tx)
    .await
    .unwrap_or_default();
    tx.commit().await.ok();
    let mut list = String::new();
    if rows.is_empty() {
        list.push_str("<p>Aucune règle enregistrée. Le moteur les écrit au prochain démarrage d'un dossier.</p>");
    }
    for (key, version, body) in rows {
        list.push_str(&format!(
            "<li><strong>{}</strong> v{} — {}</li>",
            ui::esc(&key),
            version,
            ui::esc(&body)
        ));
    }
    let main = format!(
        "<article class=\"sheet\"><div class=\"wrap\"><h1>Règles</h1>\
<p>Lecture seule. Cette page n'enregistre ni ne modifie une règle. Aucun seuil de montant n'y est saisi.</p>\
<ul>{list}</ul><p><a href=\"/flux\">Boîte d'approbation</a></p></div></article>"
    );
    Ok(page(&s, &issued, user.as_ref(), "Règles — SOLOB", &main))
}

pub async fn direct(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    let user = site::viewer(&s, &hm).await?;
    let allowed = user
        .as_ref()
        .map(|u| u.is_active && ROLES.contains(&u.role.as_str()))
        .unwrap_or(false);
    if !allowed {
        return Ok(StatusCode::UNAUTHORIZED.into_response());
    }
    let pending = waiting(&s).await?.len();
    let staffing = waiting(&s)
        .await?
        .into_iter()
        .filter(|row| row.domain == "Staffing")
        .count();
    let body = format!("retry: 8000\ndata: {{\"pending\":{pending},\"staffing\":{staffing}}}\n\n");
    Ok((
        [
            (header::CONTENT_TYPE, "text/event-stream; charset=utf-8"),
            (header::CACHE_CONTROL, "no-store"),
        ],
        body,
    )
        .into_response())
}

struct Wait {
    domain: String,
    step: String,
    label: String,
    href: String,
}

async fn waiting(s: &AppState) -> Result<Vec<Wait>, AppError> {
    let mut tx = crate::db::staff_tx(&s.pool).await?;
    let rows = sqlx::query_as::<
        _,
        (
            String,
            String,
            String,
            String,
            Option<String>,
            Option<String>,
            Option<String>,
        ),
    >(
        "SELECT i.id, i.definition_key, i.current_step, \
         COALESCE(q.full_name, '') , d.id, t.id, p.id \
         FROM workflow_runs i \
         LEFT JOIN public_inquiries q ON q.id = i.subject_id \
         LEFT JOIN finance_documents d ON d.instance_id = i.id \
         LEFT JOIN support_tickets t ON t.instance_id = i.id \
         LEFT JOIN purchase_requests p ON p.instance_id = i.id \
         WHERE i.status = 'waiting_human' \
         ORDER BY i.updated_at DESC LIMIT 100",
    )
    .fetch_all(&mut *tx)
    .await
    .unwrap_or_default();
    tx.commit().await.ok();
    Ok(rows
        .into_iter()
        .map(|(id, key, step, name, doc, ticket, purchase)| {
            let href = match key.as_str() {
                "staffing_language_mission" => format!("/staffing/approbations/{id}"),
                "business_sales_quote" => format!("/ventes/{id}"),
                "finance_document" | "finance_payout_batch" => {
                    format!("/finance/{}", doc.unwrap_or_else(|| id.clone()))
                }
                "support_ticket" => format!("/support/{}", ticket.unwrap_or_else(|| id.clone())),
                "purchase_request" => format!("/achats/{}", purchase.unwrap_or_else(|| id.clone())),
                _ => "/flux".into(),
            };
            let label = if name.trim().is_empty() {
                id.clone()
            } else {
                name
            };
            Wait {
                domain: domain_label(&key).into(),
                step,
                label,
                href,
            }
        })
        .collect())
}

fn is_finance_step(step: &str) -> bool {
    matches!(
        step,
        "finance_amount" | "finance_review" | "first_approval" | "second_approval"
    )
}

fn domain_label(key: &str) -> &str {
    match key {
        "staffing_language_mission" => "Staffing",
        "business_sales_quote" => "Ventes",
        "finance_document" | "finance_payout_batch" => "Finance",
        "support_ticket" => "Support",
        "purchase_request" => "Achats",
        _ => "Autre",
    }
}

fn domain_href(key: &str) -> &str {
    match key {
        "staffing_language_mission" => "/staffing/approbations",
        "business_sales_quote" => "/ventes",
        "finance_document" | "finance_payout_batch" => "/finance",
        "support_ticket" => "/support",
        "purchase_request" => "/achats",
        _ => "/flux",
    }
}

pub(crate) fn why_from_value(ctx: &Value) -> String {
    let mut bits = String::new();
    for key in [
        "triage_note",
        "extraction_note",
        "comparison_text",
        "rfq_text",
        "research_note",
        "offer_text",
        "draft_text",
        "match_detail",
        "risk",
        "interview_slot",
    ] {
        if let Some(text) = ctx.get(key).and_then(|v| v.as_str()) {
            if !text.is_empty() {
                bits.push_str(&format!("<p>{}</p>", ui::esc(text)));
            }
        }
    }
    if let Some(codes) = ctx.get("anomaly_codes").and_then(|v| v.as_array()) {
        let joined: Vec<&str> = codes.iter().filter_map(|v| v.as_str()).collect();
        if !joined.is_empty() {
            bits.push_str(&format!(
                "<p>Règles signalées : {}</p>",
                ui::esc(&joined.join(", "))
            ));
        }
    }
    if bits.is_empty() {
        bits.push_str(
            "<p>Aucune trace d'écriture ni de règle n'est encore enregistrée sur ce dossier.</p>",
        );
    }
    format!("<section><h2>Pourquoi ?</h2><p>Ce que la lecture a retenu et ce que les règles ont signalé. Une personne valide. Aucun envoi n'est fait depuis ce panneau.</p>{bits}</section>")
}

fn refuse(
    s: &AppState,
    issued: &site::Issued,
    user: Option<&crate::rbac::AuthUser>,
    title: &str,
) -> Option<Response> {
    let ok = user
        .map(|u| u.is_active && ROLES.contains(&u.role.as_str()))
        .unwrap_or(false);
    if ok {
        return None;
    }
    let (_status, msg) = if user.is_none() {
        (
            StatusCode::UNAUTHORIZED,
            "Connectez-vous pour ouvrir les flux.",
        )
    } else {
        (StatusCode::FORBIDDEN, "Ce compte n'ouvre pas les flux.")
    };
    Some(page(
        s,
        issued,
        user,
        title,
        &format!("<article class=\"sheet\"><div class=\"wrap\"><h1>{msg}</h1></div></article>"),
    ))
}

fn page(
    s: &AppState,
    issued: &site::Issued,
    user: Option<&crate::rbac::AuthUser>,
    title: &str,
    main: &str,
) -> Response {
    let mut res = site::page(
        StatusCode::OK,
        &s.cfg,
        site::document(title, "core", &issued.token, user, main),
        issued,
    );
    if !user
        .map(|u| u.is_active && ROLES.contains(&u.role.as_str()))
        .unwrap_or(false)
    {
        *res.status_mut() = if user.is_none() {
            StatusCode::UNAUTHORIZED
        } else {
            StatusCode::FORBIDDEN
        };
    }
    res.headers_mut().insert(
        header::CACHE_CONTROL,
        header::HeaderValue::from_static("no-store"),
    );
    res
}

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
    let mut rows = waiting(&s).await?;
    prefer_rich(&mut rows);
    let board = flux_board(&rows);
    let main = format!(
        "<article class=\"sheet\"><div class=\"wrap\" id=\"flow-inbox\"><p class=\"eyebrow\" id=\"flux-all\">Flux</p>\
<h1>Boîte d'approbation</h1>\
<p class=\"sub\">Ce qui attend une décision humaine. En attente : <strong id=\"flow-inbox-count\">{}</strong>. \
<a href=\"/flux/domaines\">Dossiers par domaine</a> · <a href=\"/flux/regles\">Règles, en lecture</a></p>\
{board}</div></article>",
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
<p>Comptage des exécutions. Le contenu des dossiers n'est pas recopié ici.</p>\
<div class=\"grid g2 fill\"><div class=\"card\"><h3>Domaines</h3><ul>{list}</ul></div>\
<div class=\"card\"><h3>Lecture</h3><p>Chaque domaine ouvre son écran. Les montants restent dans le dossier de Finance.</p>\
<p><a class=\"btn\" href=\"/flux\">Boîte d'approbation</a></p></div></div></div></article>"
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
<div class=\"card fill\"><ul>{list}</ul><p><a class=\"btn\" href=\"/flux\">Boîte d'approbation</a></p></div></div></article>"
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

fn flux_board(rows: &[Wait]) -> String {
    use crate::present::{self, ctx_i64, ctx_str};
    if rows.is_empty() {
        return "<div class=\"cols3 fill\"><div class=\"lst\"><p class=\"empty\">Aucune validation en attente.</p></div>\
<div class=\"det\"><div class=\"ai\"><div class=\"ai-h\"><span class=\"spark\"></span>Proposition de l'IA</div>\
<p>Quand un dossier attendra, la proposition, les règles et l'historique s'afficheront ici.</p></div>\
<p><a class=\"btn\" href=\"/flux/regles\">Voir les règles</a></p></div>\
<div class=\"aud\"><h3>Historique d'audit</h3><p class=\"empty\">Aucune entrée.</p></div></div>"
            .into();
    }
    let mut list = String::new();
    for (i, row) in rows.iter().enumerate() {
        let finance = is_finance_step(&row.step);
        let who = if finance {
            "Comptabilité et Finance"
        } else {
            "Une personne, pas le demandeur"
        };
        let title = flux_title(row);
        let reference = flux_ref(row, &title);
        let amt = ctx_i64(&row.context, "amount_minor")
            .map(present::usd_cents)
            .unwrap_or_default();
        let risk = ctx_str(&row.context, "risk");
        let words = present::risk_words(risk);
        let risk_pill = if words.is_empty() {
            String::new()
        } else {
            present::pill(&words, present::risk_kind(risk))
        };
        list.push_str(&format!(
            "<a class=\"li{}\" href=\"{}\"><div class=\"t\">{}</div><div class=\"m\">{}<span>{}</span><span>{}</span><span class=\"sp\"></span><b class=\"num\">{}</b></div><span class=\"muted\">{who}</span>{risk_pill}</a>",
            if i == 0 { " sel" } else { "" },
            ui::esc(&row.href),
            ui::esc(&title),
            present::pill(&row.domain, "ac"),
            ui::esc(&reference),
            present::step_fr(&row.step),
            ui::esc(&amt)
        ));
    }
    let row = &rows[0];
    let title = flux_title(row);
    let reference = flux_ref(row, &title);
    let ai = {
        let text = present::clean(ctx_str(&row.context, "ai"));
        if text.is_empty() {
            "La proposition sera affichée ici dès que le dossier l'aura enregistrée.".into()
        } else {
            text
        }
    };
    let conf = ctx_i64(&row.context, "confidence");
    let ai_title = match conf {
        Some(n) => format!("Proposition de l'IA · confiance {n} %"),
        None => "Proposition de l'IA".into(),
    };
    let summary = present::clean(ctx_str(&row.context, "summary"));
    let by = present::clean(ctx_str(&row.context, "by"));
    let mut rules = String::new();
    if let Some(items) = row.context.get("rules").and_then(|v| v.as_array()) {
        for item in items {
            let ok = item.get("ok").and_then(|v| v.as_bool()).unwrap_or(false);
            let text = item.get("text").and_then(|v| v.as_str()).unwrap_or("");
            rules.push_str(&format!(
                "<div class=\"rule\"><b class=\"k {}\">{}</b><span>{}</span></div>",
                if ok { "ok" } else { "w" },
                if ok { "✓" } else { "!" },
                ui::esc(&present::clean(text))
            ));
        }
    }
    if rules.is_empty() {
        rules.push_str("<p class=\"empty\">Aucune règle évaluée pour ce dossier.</p>");
    }
    let mut audit = String::new();
    if let Some(items) = row.context.get("audit").and_then(|v| v.as_array()) {
        for item in items {
            let text = item.get("text").and_then(|v| v.as_str()).unwrap_or("");
            let when = item.get("when").and_then(|v| v.as_str()).unwrap_or("");
            let ai_ev = item.get("ai").and_then(|v| v.as_bool()).unwrap_or(false);
            audit.push_str(&format!(
                "<div class=\"ev{}\"><i></i><div><div class=\"t\">{}</div><div class=\"m\">{}</div></div></div>",
                if ai_ev { " evai" } else { "" },
                ui::esc(&present::clean(text)),
                ui::esc(when)
            ));
        }
    }
    if audit.is_empty() {
        audit.push_str("<p class=\"empty\">Aucune entrée pour l'instant. Chaque décision est conservée dans le dossier.</p>");
    }
    let risk = ctx_str(&row.context, "risk");
    let words = present::risk_words(risk);
    let risk_pill = if words.is_empty() {
        String::new()
    } else {
        present::pill(&words, present::risk_kind(risk))
    };
    format!(
        "<div class=\"cols3 fill\"><div class=\"lst\"><div class=\"tabs\"><span class=\"on\">À traiter · {}</span></div>{list}</div>\
<div class=\"det\"><div class=\"row\"><div><div class=\"faint\">{} · {}</div><h2>{}</h2></div><span class=\"sp\"></span>{risk_pill}</div>\
<p>{}</p>\
<div class=\"ai\"><div class=\"ai-h\"><span class=\"spark\"></span>{}</div><p>{}</p></div>\
<div class=\"act\"><a class=\"btn primary\" href=\"{}\">Approuver</a><a class=\"btn\" href=\"{}\">Précisions</a><a class=\"btn danger ghost\" href=\"{}\">Refuser</a></div>\
<div><div class=\"faint\">Les règles décident</div>{rules}</div></div>\
<div class=\"aud\"><h3>Historique d'audit</h3><div class=\"tl\">{audit}</div></div></div>",
        rows.len(),
        ui::esc(&reference),
        ui::esc(&by),
        ui::esc(&title),
        ui::esc(&summary),
        ui::esc(&ai_title),
        ui::esc(&ai),
        ui::esc(&row.href),
        ui::esc(&row.href),
        ui::esc(&row.href)
    )
}

fn flux_title(row: &Wait) -> String {
    let titled =
        crate::present::display_title(crate::present::ctx_str(&row.context, "title"), &row.label);
    if titled != "Dossier" {
        return titled;
    }
    let kind = crate::present::ctx_str(&row.context, "kind");
    if !kind.is_empty() {
        return crate::present::display_title(kind, &row.domain);
    }
    crate::present::display_title(&row.domain, "Dossier à traiter")
}

fn flux_ref(row: &Wait, title: &str) -> String {
    let r = crate::present::ctx_str(&row.context, "ref");
    if !r.is_empty() && !r.contains('_') {
        return r.to_string();
    }
    let found = crate::present::human_ref(title);
    if found.is_empty() {
        String::new()
    } else {
        found
    }
}

struct Wait {
    domain: String,
    step: String,
    label: String,
    href: String,
    context: serde_json::Value,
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
            String,
            Option<String>,
            Option<String>,
            Option<String>,
            String,
            String,
            String,
        ),
    >(
        "SELECT i.id, i.definition_key, i.current_step, \
         COALESCE(q.full_name, ''), COALESCE(q.message, ''), \
         d.id, t.id, p.id, \
         COALESCE(t.source_text, ''), COALESCE(d.extracted->>'title', ''), \
         i.context::text \
         FROM workflow_runs i \
         LEFT JOIN public_inquiries q ON q.id = i.subject_id \
         LEFT JOIN finance_documents d ON d.instance_id = i.id \
         LEFT JOIN support_tickets t ON t.instance_id = i.id OR t.id = i.subject_id \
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
        .map(
            |(
                id,
                key,
                step,
                name,
                message,
                doc,
                ticket,
                purchase,
                ticket_text,
                doc_title,
                context,
            )| {
                let href = match key.as_str() {
                    "staffing_language_mission" => format!("/staffing/approbations/{id}"),
                    "business_sales_quote" => format!("/ventes/{id}"),
                    "finance_document" | "finance_payout_batch" => {
                        format!("/finance/{}", doc.unwrap_or_else(|| id.clone()))
                    }
                    "support_ticket" => {
                        format!("/support/{}", ticket.unwrap_or_else(|| id.clone()))
                    }
                    "purchase_request" => {
                        format!("/achats/{}", purchase.unwrap_or_else(|| id.clone()))
                    }
                    _ => "/flux".into(),
                };
                let label = if name.trim().is_empty() {
                    id.clone()
                } else {
                    name.clone()
                };
                let mut context: serde_json::Value =
                    serde_json::from_str(&context).unwrap_or_else(|_| serde_json::json!({}));
                fill_context(&mut context, &message, &ticket_text, &doc_title, &name);
                Wait {
                    domain: domain_label(&key).into(),
                    step,
                    label,
                    href,
                    context,
                }
            },
        )
        .collect())
}

fn fill_context(
    ctx: &mut serde_json::Value,
    message: &str,
    ticket: &str,
    doc_title: &str,
    name: &str,
) {
    let parts: Vec<&str> = message.split(" | ").map(str::trim).collect();
    let dollars = parts.get(2).and_then(|p| p.parse::<i64>().ok());
    let Some(obj) = ctx.as_object_mut() else {
        return;
    };
    if obj
        .get("title")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .is_empty()
    {
        let title = if parts.len() >= 2 && !parts[1].is_empty() {
            parts[1].to_string()
        } else if let Some((_, rest)) = ticket.split_once(" — ") {
            rest.trim().to_string()
        } else if !doc_title.is_empty() {
            doc_title.to_string()
        } else if !name.trim().is_empty() {
            name.trim().to_string()
        } else {
            String::new()
        };
        if !title.is_empty() {
            obj.insert("title".into(), serde_json::Value::String(title));
        }
    }
    if obj
        .get("ref")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .is_empty()
    {
        let reference = if parts.first().is_some_and(|p| p.contains('-')) {
            parts[0].to_string()
        } else {
            crate::present::human_ref(ticket)
        };
        if !reference.is_empty() {
            obj.insert("ref".into(), serde_json::Value::String(reference));
        }
    }
    if obj.get("amount_minor").is_none() {
        if let Some(dollars) = dollars {
            obj.insert("amount_minor".into(), serde_json::json!(dollars * 100));
        }
    }
    if obj
        .get("by")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .is_empty()
        && !name.trim().is_empty()
    {
        obj.insert(
            "by".into(),
            serde_json::Value::String(name.trim().to_string()),
        );
    }
}

fn prefer_rich(rows: &mut Vec<Wait>) {
    rows.sort_by_key(|row| {
        let rules = row
            .context
            .get("rules")
            .and_then(|v| v.as_array())
            .map(|v| v.len())
            .unwrap_or(0);
        std::cmp::Reverse(rules)
    });
    let mut seen = std::collections::HashSet::new();
    rows.retain(|row| {
        let key = crate::present::ctx_str(&row.context, "ref").to_string();
        let key = if key.is_empty() {
            crate::present::ctx_str(&row.context, "title").to_string()
        } else {
            key
        };
        if key.is_empty() {
            return true;
        }
        seen.insert(key)
    });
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
        if key == "risk" {
            let words =
                crate::present::risk_words(ctx.get(key).and_then(|v| v.as_str()).unwrap_or(""));
            if !words.is_empty() {
                bits.push_str(&format!("<p>{}</p>", ui::esc(&words)));
            }
            continue;
        }
        if let Some(text) = ctx.get(key).and_then(|v| v.as_str()) {
            let shown = crate::present::public_text(text);
            if !shown.is_empty() {
                bits.push_str(&format!("<p>{}</p>", ui::esc(&shown)));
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

//! Sales pipeline. Server-rendered. The engine decides; these pages only display and post decisions.
use crate::{app::AppState, crypto, error::AppError, flow_ui, rate_limit, site, ui};
use axum::{
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Redirect, Response},
    Form,
};
use serde_json::json;
use std::collections::HashMap;

const ROLES: &[&str] = &["commercial", "operator", "admin", "finance"];
const CATEGORIES: &[&str] = &[
    "AFRICAN_LANG_TRANSCRIPTION_ANNOTATION",
    "TRANSLATION_LINGUISTIC_VALIDATION",
    "MULTILINGUAL_DATA_PREP",
    "AI_EVALUATION_MODEL_TESTING",
    "EXPERT_DATA_ANNOTATION_QA",
    "SPECIALIZED_AI_PROJECT_TEAM",
];

pub async fn pipeline_get(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    if let Some(res) = refuse(&s, &issued, user.as_ref()) {
        return Ok(res);
    }
    let rows = load_rows(&s).await?;
    Ok(render(
        &s.cfg,
        StatusCode::OK,
        &issued,
        user.as_ref(),
        "Ventes — SOLOB",
        &list_main(&issued.token, &rows, None),
    ))
}

pub async fn pipeline_post(
    State(s): State<AppState>,
    hm: HeaderMap,
    Form(f): Form<HashMap<String, String>>,
) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    let Some(u) = user.as_ref() else {
        return Ok(refuse(&s, &issued, None).unwrap());
    };
    if !u.is_active || !ROLES.contains(&u.role.as_str()) || u.role == "finance" {
        return Ok(refuse(&s, &issued, Some(u)).unwrap());
    }
    if let Err(e) = site::check_csrf(&s.cfg, &hm, f.get("csrf").map(String::as_str).unwrap_or("")) {
        return Ok((
            StatusCode::from_u16(e.status).unwrap_or(StatusCode::FORBIDDEN),
            e.message,
        )
            .into_response());
    }
    let name = f.get("full_name").map(String::as_str).unwrap_or("").trim();
    let email = f
        .get("email")
        .map(String::as_str)
        .unwrap_or("")
        .trim()
        .to_lowercase();
    let message = f.get("message").map(String::as_str).unwrap_or("").trim();
    let category = f.get("category").map(String::as_str).unwrap_or("");
    if name.len() < 2
        || !email.contains('@')
        || message.len() < 8
        || !CATEGORIES.contains(&category)
    {
        let rows = load_rows(&s).await?;
        return Ok(render(
            &s.cfg,
            StatusCode::BAD_REQUEST,
            &issued,
            Some(u),
            "Ventes — SOLOB",
            &list_main(
                &issued.token,
                &rows,
                Some("Nom, adresse, message et une catégorie de la liste sont requis."),
            ),
        ));
    }
    rate_limit::enforce(&s.pool, &format!("sales:new:{}", u.id), 20, 60_000).await?;
    let id = crypto::create_id("inq");
    let org = f.get("organization").cloned().unwrap_or_default();
    let languages = f.get("languages").cloned().unwrap_or_default();
    let country = f.get("country").cloned().unwrap_or_default();
    let volume = f.get("volume").cloned().unwrap_or_default();
    sqlx::query("INSERT INTO public_inquiries (id, kind, service, full_name, email, organization, availability, skills, languages, message, origin, country, volume_text) VALUES ($1,'quote',$2,$3,$4,$5,'', '', $6, $7, 'closer', $8, $9)")
        .bind(&id).bind(category).bind(name).bind(&email).bind(&org).bind(&languages).bind(message).bind(&country).bind(&volume)
        .execute(&s.pool).await?;
    flow_ui::after_quote(&s, &id).await;
    Ok(Redirect::to("/ventes").into_response())
}

pub async fn item_get(
    State(s): State<AppState>,
    hm: HeaderMap,
    Path(id): Path<String>,
) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    if let Some(res) = refuse(&s, &issued, user.as_ref()) {
        return Ok(res);
    }
    let Some(row) = load_one(&s, &id).await? else {
        return Ok(render(&s.cfg, StatusCode::NOT_FOUND, &issued, user.as_ref(), "Vente — SOLOB", "<article class=\"sheet\"><div class=\"wrap\"><h1>Dossier introuvable</h1></div></article>"));
    };
    let role = user.as_ref().map(|u| u.role.as_str()).unwrap_or("");
    Ok(render(
        &s.cfg,
        StatusCode::OK,
        &issued,
        user.as_ref(),
        "Vente — SOLOB",
        &detail(&issued.token, &row, role, None),
    ))
}

pub async fn item_post(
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
    if !u.is_active || !ROLES.contains(&u.role.as_str()) {
        return Ok(refuse(&s, &issued, Some(u)).unwrap());
    }
    if let Err(e) = site::check_csrf(&s.cfg, &hm, f.get("csrf").map(String::as_str).unwrap_or("")) {
        return Ok((
            StatusCode::from_u16(e.status).unwrap_or(StatusCode::FORBIDDEN),
            e.message,
        )
            .into_response());
    }
    let Some(row) = load_one(&s, &id).await? else {
        return Ok(render(&s.cfg, StatusCode::NOT_FOUND, &issued, Some(u), "Vente — SOLOB", "<article class=\"sheet\"><div class=\"wrap\"><h1>Dossier introuvable</h1></div></article>"));
    };
    rate_limit::enforce(&s.pool, &format!("sales:decision:{}", u.id), 30, 60_000).await?;
    let decision = f.get("decision").map(String::as_str).unwrap_or("");
    let idem = crypto::random_hex(8);
    if decision == "modify_amount" {
        if u.role != "finance" {
            return Ok(render(
                &s.cfg,
                StatusCode::FORBIDDEN,
                &issued,
                Some(u),
                "Vente — SOLOB",
                &detail(
                    &issued.token,
                    &row,
                    &u.role,
                    Some("Seul le rôle Comptabilité et Finance peut modifier un montant."),
                ),
            ));
        }
        let raw = f.get("amount_cents").map(|v| v.trim()).unwrap_or("");
        let Ok(cents) = raw.parse::<i64>() else {
            return Ok(render(
                &s.cfg,
                StatusCode::BAD_REQUEST,
                &issued,
                Some(u),
                "Vente — SOLOB",
                &detail(
                    &issued.token,
                    &row,
                    &u.role,
                    Some("Indiquez le nouveau montant."),
                ),
            ));
        };
        if cents < 0 {
            return Ok(render(
                &s.cfg,
                StatusCode::BAD_REQUEST,
                &issued,
                Some(u),
                "Vente — SOLOB",
                &detail(
                    &issued.token,
                    &row,
                    &u.role,
                    Some("Le montant est un entier de cents, saisi par une personne."),
                ),
            ));
        }
        let reason = f.get("reason").map(|v| v.trim()).unwrap_or("");
        if reason.is_empty() {
            return Ok(render(
                &s.cfg,
                StatusCode::BAD_REQUEST,
                &issued,
                Some(u),
                "Vente — SOLOB",
                &detail(
                    &issued.token,
                    &row,
                    &u.role,
                    Some("Indiquez le motif de la modification du montant."),
                ),
            ));
        }
        let call = flow_ui::call_flow(
            &s,
            "/v1/commands",
            Some(u),
            json!({
                "command": "modify_amount",
                "instanceId": id,
                "amountCents": cents,
                "reason": reason,
                "idempotencyKey": format!("modify:{id}:{idem}"),
            }),
        )
        .await;
        return finish(&s, &issued, u, &id, call).await;
    }
    if decision == "save_draft" {
        if u.role == "finance" {
            return Ok(render(
                &s.cfg,
                StatusCode::FORBIDDEN,
                &issued,
                Some(u),
                "Vente — SOLOB",
                &detail(
                    &issued.token,
                    &row,
                    &u.role,
                    Some("La comptabilité approuve le montant. Elle ne réécrit pas le brouillon."),
                ),
            ));
        }
        let call = flow_ui::call_flow(&s, "/v1/commands", Some(u), json!({
            "command": "edit_proposal",
            "instanceId": id,
            "answers": {"draft": f.get("draft").cloned().unwrap_or_default(), "category": f.get("category").cloned().unwrap_or_default()},
            "idempotencyKey": format!("draft:{id}:{idem}"),
        })).await;
        return finish(&s, &issued, u, &id, call).await;
    }
    if decision == "save_amount"
        || (row.step == "finance_amount"
            && f.get("amount_cents")
                .map(|v| !v.trim().is_empty())
                .unwrap_or(false))
    {
        if u.role != "finance" && u.role != "admin" {
            return Ok(render(
                &s.cfg,
                StatusCode::FORBIDDEN,
                &issued,
                Some(u),
                "Vente — SOLOB",
                &detail(
                    &issued.token,
                    &row,
                    &u.role,
                    Some("Seuls la comptabilité et l'administrateur saisissent le montant."),
                ),
            ));
        }
        let raw = f.get("amount_cents").map(|v| v.trim()).unwrap_or("");
        let Ok(cents) = raw.parse::<i64>() else {
            return Ok(render(
                &s.cfg,
                StatusCode::BAD_REQUEST,
                &issued,
                Some(u),
                "Vente — SOLOB",
                &detail(
                    &issued.token,
                    &row,
                    &u.role,
                    Some("Le montant est un entier de cents, saisi par une personne."),
                ),
            ));
        };
        let saved = flow_ui::call_flow(&s, "/v1/commands", Some(u), json!({
            "command": "set_amount", "instanceId": id, "amountCents": cents, "idempotencyKey": format!("amount:{id}:{idem}"),
        })).await;
        if let Err(e) = saved {
            return Ok(render(
                &s.cfg,
                StatusCode::from_u16(e.status).unwrap_or(StatusCode::BAD_GATEWAY),
                &issued,
                Some(u),
                "Vente — SOLOB",
                &detail(&issued.token, &row, &u.role, Some(&e.message)),
            ));
        }
        if decision == "save_amount" {
            return Ok(Redirect::to(&format!("/ventes/{id}")).into_response());
        }
    }
    if decision == "approve" && row.step == "finance_amount" && u.role != "finance" {
        return Ok(render(
            &s.cfg,
            StatusCode::FORBIDDEN,
            &issued,
            Some(u),
            "Vente — SOLOB",
            &detail(
                &issued.token,
                &row,
                &u.role,
                Some("Seul le rôle Comptabilité et Finance approuve un montant."),
            ),
        ));
    }
    if decision == "approve" && row.step == "proposal_review" && u.role != "finance" {
        let edited = flow_ui::call_flow(&s, "/v1/commands", Some(u), json!({
            "command": "edit_proposal",
            "instanceId": id,
            "answers": {"draft": f.get("draft").cloned().unwrap_or_default(), "category": f.get("category").cloned().unwrap_or_default()},
            "idempotencyKey": format!("draft:{id}:{idem}:approve"),
        })).await;
        if let Err(e) = edited {
            return Ok(render(
                &s.cfg,
                StatusCode::from_u16(e.status).unwrap_or(StatusCode::BAD_GATEWAY),
                &issued,
                Some(u),
                "Vente — SOLOB",
                &detail(&issued.token, &row, &u.role, Some(&e.message)),
            ));
        }
    }
    if decision == "record_reply" {
        if u.role == "finance" {
            return Ok(render(
                &s.cfg,
                StatusCode::FORBIDDEN,
                &issued,
                Some(u),
                "Vente — SOLOB",
                &detail(
                    &issued.token,
                    &row,
                    &u.role,
                    Some("La comptabilité n'enregistre pas la réponse du prospect."),
                ),
            ));
        }
        let call = flow_ui::call_flow(
            &s,
            "/v1/commands",
            Some(u),
            json!({
                "command": "record_reply",
                "instanceId": id,
                "reason": f.get("reason").cloned().unwrap_or_default(),
                "idempotencyKey": format!("reply:{id}:{idem}"),
            }),
        )
        .await;
        return finish(&s, &issued, u, &id, call).await;
    }
    if !matches!(decision, "approve" | "reject" | "send" | "won" | "lost") {
        return Ok(render(
            &s.cfg,
            StatusCode::BAD_REQUEST,
            &issued,
            Some(u),
            "Vente — SOLOB",
            &detail(&issued.token, &row, &u.role, Some("Décision inconnue.")),
        ));
    }
    let call = flow_ui::call_flow(
        &s,
        "/v1/commands",
        Some(u),
        json!({
            "command": decision,
            "instanceId": id,
            "reason": f.get("reason").cloned().unwrap_or_default(),
            "idempotencyKey": format!("sales:{id}:{decision}:{idem}"),
        }),
    )
    .await;
    finish(&s, &issued, u, &id, call).await
}

async fn finish(
    s: &AppState,
    issued: &site::Issued,
    u: &crate::rbac::AuthUser,
    id: &str,
    call: Result<serde_json::Value, flow_ui::CallError>,
) -> Result<Response, AppError> {
    match call {
        Ok(_) => Ok(Redirect::to(&format!("/ventes/{id}")).into_response()),
        Err(e) => {
            let row = load_one(s, id).await?.unwrap_or(Row {
                id: id.into(),
                step: String::new(),
                status: String::new(),
                name: String::new(),
                organization: String::new(),
                message: String::new(),
                context: json!({}),
                draft: String::new(),
                questions: String::new(),
                completeness: 0,
            });
            Ok(render(
                &s.cfg,
                StatusCode::from_u16(e.status).unwrap_or(StatusCode::BAD_GATEWAY),
                issued,
                Some(u),
                "Vente — SOLOB",
                &detail(&issued.token, &row, &u.role, Some(&e.message)),
            ))
        }
    }
}

struct Row {
    id: String,
    step: String,
    status: String,
    name: String,
    organization: String,
    message: String,
    context: serde_json::Value,
    draft: String,
    questions: String,
    completeness: i32,
}

async fn load_rows(s: &AppState) -> Result<Vec<Row>, AppError> {
    let mut tx = crate::db::staff_tx(&s.pool).await?;
    let rows = sqlx::query(
        "SELECT i.id, i.current_step AS step, i.status, i.context::text AS context_text, COALESCE(q.full_name,'') AS full_name, \
         COALESCE(q.organization,'') AS organization, COALESCE(q.message,'') AS message, \
         COALESCE(p.draft_text,'') AS draft_text, COALESCE(p.questions_json::text,'[]') AS questions, COALESCE(p.completeness,0) AS completeness \
         FROM workflow_runs i LEFT JOIN public_inquiries q ON q.id=i.subject_id \
         LEFT JOIN flow_proposals p ON p.instance_id=i.id \
         WHERE i.definition_key='business_sales_quote' ORDER BY i.updated_at DESC LIMIT 100",
    ).fetch_all(&mut *tx).await?;
    tx.commit().await?;
    Ok(rows.iter().map(row_from).collect())
}

async fn load_one(s: &AppState, id: &str) -> Result<Option<Row>, AppError> {
    if !(4..=80).contains(&id.len()) || !id.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
        return Ok(None);
    }
    let mut tx = crate::db::staff_tx(&s.pool).await?;
    let row = sqlx::query(
        "SELECT i.id, i.current_step AS step, i.status, i.context::text AS context_text, COALESCE(q.full_name,'') AS full_name, \
         COALESCE(q.organization,'') AS organization, COALESCE(q.message,'') AS message, \
         COALESCE(p.draft_text,'') AS draft_text, COALESCE(p.questions_json::text,'[]') AS questions, COALESCE(p.completeness,0) AS completeness \
         FROM workflow_runs i LEFT JOIN public_inquiries q ON q.id=i.subject_id \
         LEFT JOIN flow_proposals p ON p.instance_id=i.id \
         WHERE i.id=$1 AND i.definition_key='business_sales_quote'",
    ).bind(id).fetch_optional(&mut *tx).await?;
    tx.commit().await?;
    Ok(row.as_ref().map(row_from))
}

fn row_from(r: &sqlx::postgres::PgRow) -> Row {
    use sqlx::Row as _;
    let raw: String = r.try_get("context_text").unwrap_or_else(|_| "{}".into());
    Row {
        id: r.try_get("id").unwrap_or_default(),
        step: r.try_get("step").unwrap_or_default(),
        status: r.try_get("status").unwrap_or_default(),
        name: r.try_get("full_name").unwrap_or_default(),
        organization: r.try_get("organization").unwrap_or_default(),
        message: r.try_get("message").unwrap_or_default(),
        context: serde_json::from_str(&raw).unwrap_or_else(|_| json!({})),
        draft: r.try_get("draft_text").unwrap_or_default(),
        questions: r.try_get("questions").unwrap_or_default(),
        completeness: r.try_get("completeness").unwrap_or(0),
    }
}

fn deal_cents(row: &Row) -> Option<i64> {
    if let Some(n) = crate::present::ctx_i64(&row.context, "amount_minor") {
        return Some(n);
    }
    let message = if row.message.trim().is_empty() {
        crate::present::ctx_str(&row.context, "message")
    } else {
        row.message.as_str()
    };
    let parts: Vec<&str> = message.split(" | ").map(str::trim).collect();
    parts
        .get(2)
        .and_then(|p| p.parse::<i64>().ok())
        .map(|dollars| dollars * 100)
}

fn deal_lines(row: &Row, who: &str, title: &str) -> (String, String) {
    let message = if row.message.trim().is_empty() {
        crate::present::ctx_str(&row.context, "message").to_string()
    } else {
        row.message.clone()
    };
    let subject = message
        .split(" | ")
        .nth(1)
        .map(crate::present::clean)
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| crate::present::display_title(title, "Opportunité"));
    let contact = {
        let by = crate::present::clean(crate::present::ctx_str(&row.context, "by"));
        if by.is_empty() {
            crate::present::clean(who)
        } else {
            by
        }
    };
    let org = {
        let party = crate::present::clean(crate::present::ctx_str(&row.context, "party"));
        if !party.is_empty() {
            party
        } else {
            crate::present::clean(&row.organization)
        }
    };
    let org_line = if org.is_empty() { subject.clone() } else { org };
    let contact_line = if !contact.is_empty() && contact != org_line {
        contact
    } else if subject != org_line {
        subject
    } else {
        org_line.clone()
    };
    (org_line, contact_line)
}

fn list_main(csrf: &str, rows: &[Row], err: Option<&str>) -> String {
    let err = err
        .map(|m| format!("<p class=\"err\">{}</p>", ui::esc(m)))
        .unwrap_or_default();
    let cols = ["Qualifié", "Proposition", "Négociation", "Gagné"];
    let mut buckets = [String::new(), String::new(), String::new(), String::new()];
    let mut counts = [0, 0, 0, 0];
    let mut sums = [0i64, 0, 0, 0];
    let mut picked = String::new();
    for row in rows {
        let key = format!("{} {}", row.step, row.status);
        let i = if key.contains("sent") || key.contains("won") || row.status == "completed" {
            3
        } else if key.contains("negot") || key.contains("human") || key.contains("finance") {
            2
        } else if key.contains("draft") || key.contains("propos") || key.contains("quote") {
            1
        } else {
            0
        };
        let who = if row.name.trim().is_empty() {
            row.id.as_str()
        } else {
            row.name.as_str()
        };
        let title = row
            .context
            .get("title")
            .and_then(|v| v.as_str())
            .filter(|s| !s.is_empty())
            .unwrap_or(who);
        let stage = row
            .context
            .get("stage")
            .and_then(|v| v.as_str())
            .unwrap_or("");
        let i = match stage {
            "gagne" => 3,
            "negociation" => 2,
            "proposition" => 1,
            "qualifie" => 0,
            _ => i,
        };
        counts[i] += 1;
        let cents = deal_cents(row);
        if let Some(n) = cents {
            sums[i] += n;
        }
        let money = cents.map(crate::present::usd_cents).unwrap_or_default();
        let (org_line, contact_line) = deal_lines(row, who, title);
        let money_html = if money.is_empty() {
            String::new()
        } else {
            format!("<span class=\"num\">{}</span>", ui::esc(&money))
        };
        if picked.is_empty() {
            let ai = crate::present::public_text(crate::present::ctx_str(&row.context, "ai"));
            let ai = if ai.is_empty() {
                "La proposition s'affichera quand le dossier l'aura enregistrée.".into()
            } else {
                ai
            };
            picked = format!(
                "<div class=\"card\"><div class=\"faint\">Opportunité sélectionnée</div><h3>{}</h3><p>{}</p><p class=\"num\"><b>{}</b></p><div class=\"ai\"><div class=\"ai-h\"><span class=\"spark\"></span>Proposition de l'IA</div><p>{}</p></div><p><a class=\"btn sm\" href=\"/ventes/{}\">Ouvrir le dossier</a></p></div>",
                ui::esc(&org_line),
                ui::esc(&contact_line),
                ui::esc(&money),
                ui::esc(&ai),
                ui::esc(&row.id)
            );
        }
        buckets[i].push_str(&format!(
            "<a class=\"deal\" href=\"/ventes/{}\"><div><strong>{}</strong></div><div class=\"muted\">{}</div><div class=\"row\">{money_html}<span class=\"sp\"></span>{}</div></a>",
            ui::esc(&row.id),
            ui::esc(&org_line),
            ui::esc(&contact_line),
            crate::present::status_pill(if stage.is_empty() { row.status.as_str() } else { stage })
        ));
    }
    let mut items = String::from("<div class=\"kan\">");
    for (i, name) in cols.iter().enumerate() {
        let body = if counts[i] == 0 {
            "<p class=\"empty\">Aucun dossier.</p>".to_string()
        } else {
            buckets[i].clone()
        };
        items.push_str(&format!(
            "<div class=\"c\"><h4><span>{name}</span><span>{}</span></h4>{body}</div>",
            counts[i]
        ));
    }
    items.push_str("</div>");
    if rows.is_empty() {
        items.push_str("<p>Aucun dossier de vente.</p>");
    }
    let options: String = CATEGORIES
        .iter()
        .map(|c| format!("<option>{}</option>", ui::esc(c)))
        .collect();
    let pipeline = crate::present::usd_cents(sums.iter().sum());
    let qualified = crate::present::usd_cents(sums[0]);
    let proposed = crate::present::usd_cents(sums[1]);
    let won = crate::present::usd_cents(sums[3]);
    let head = format!(
        "<article class=\"sheet\"><div class=\"wrap\"><p class=\"eyebrow\">Ventes</p><h1>Pipeline commercial</h1>{err}\
<p class=\"lede\">L'écriture propose. Une personne approuve le brouillon, puis la comptabilité valide le montant. L'envoi est un clic séparé.</p>\
<div class=\"grid g4\">{}{}{}{}</div>\
{picked}\
{items}\
",
        crate::present::kpi("Pipeline", &pipeline, "montant ouvert et clos"),
        crate::present::kpi("Qualifié", &qualified, "premier contact"),
        crate::present::kpi("Proposition", &proposed, "devis à préparer"),
        crate::present::kpi("Gagné", &won, "clos")
    );
    format!(
        "{head}<details class=\"fold\"><summary>Nouvelle opportunité</summary><div class=\"fold-b\">\
<h2>Saisie SOLOB+ Closer</h2>\
<p class=\"note\">Un prospect saisi ici ouvre le même parcours qu'une demande de contact. Aucun client n'est inventé.</p>\
<form class=\"form\" method=\"post\" action=\"/ventes\">\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<label>Nom<input name=\"full_name\" required maxlength=\"120\"></label>\
<label>Adresse<input name=\"email\" type=\"email\" required maxlength=\"180\"></label>\
<label>Organisation<input name=\"organization\" maxlength=\"180\"></label>\
<label>Langues<input name=\"languages\" maxlength=\"180\"></label>\
<label>Pays, si indiqué<input name=\"country\" maxlength=\"80\"></label>\
<label>Volume déclaré, si indiqué<input name=\"volume\" maxlength=\"120\"></label>\
<label>Catégorie<select name=\"category\">{options}</select></label>\
<label>Message<textarea name=\"message\" required minlength=\"8\" maxlength=\"4000\"></textarea></label>\
<button class=\"btn\" type=\"submit\">Ouvrir le dossier</button></form></div></details></div></article>",
        ui::esc(csrf)
    )
}

fn detail(csrf: &str, row: &Row, role: &str, err: Option<&str>) -> String {
    let err = err
        .map(|m| format!("<p class=\"err\" role=\"alert\">{}</p>", ui::esc(m)))
        .unwrap_or_default();
    let research = row
        .context
        .get("research_note")
        .and_then(|v| v.as_str())
        .unwrap_or("");
    let options: String = CATEGORIES
        .iter()
        .map(|c| format!("<option>{}</option>", ui::esc(c)))
        .collect();
    let mut form = String::new();
    if row.step == "proposal_review" && role != "finance" {
        form = format!(
            "<form class=\"form\" method=\"post\" action=\"/ventes/{}\">\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<label>Catégorie<select name=\"category\">{options}</select></label>\
<label>Brouillon<textarea name=\"draft\" maxlength=\"8000\">{}</textarea></label>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"save_draft\">Enregistrer la relecture</button>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"approve\">Approuver le brouillon</button>\
<label>Motif de refus<textarea name=\"reason\" maxlength=\"2000\"></textarea></label>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"reject\">Refuser</button></form>",
            ui::esc(&row.id), ui::esc(csrf), ui::esc(&row.draft)
        );
    } else if row.step == "finance_amount" && (role == "finance" || role == "admin") {
        let current = row.context.get("amount_minor").and_then(|v| v.as_i64());
        let shown = current
            .map(|n| {
                format!(
                    "<p>Montant actuel : <strong>{}</strong>.</p>",
                    crate::present::usd_cents(n)
                )
            })
            .unwrap_or_default();
        let buttons = if role == "finance" {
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
        form = format!(
            "<form class=\"form\" method=\"post\" action=\"/ventes/{}\">\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
{shown}\
<label>Montant (USD)<input name=\"amount_cents\" inputmode=\"numeric\" maxlength=\"12\"></label>\
<label>Motif, obligatoire pour un refus ou une modification<textarea name=\"reason\" maxlength=\"2000\"></textarea></label>{buttons}</form>",
            ui::esc(&row.id), ui::esc(csrf)
        );
    } else if row.step == "await_send" && role == "finance" {
        if let Some(cents) = row.context.get("amount_minor").and_then(|v| v.as_i64()) {
            form = format!(
                "<form class=\"form\" method=\"post\" action=\"/ventes/{}\">\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<p>Montant actuel : <strong>{}</strong>.</p>\
<label>Nouveau montant (USD)<input name=\"amount_cents\" inputmode=\"numeric\" maxlength=\"12\" required></label>\
<label>Motif de la modification<textarea name=\"reason\" required maxlength=\"2000\"></textarea></label>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"modify_amount\">Modifier le montant</button>\
<p class=\"note\">La modification annule l'approbation du montant. La comptabilité doit le valider à nouveau. Elle reste possible jusqu'à l'enregistrement de l'envoi.</p></form>",
                ui::esc(&row.id),
                ui::esc(csrf),
                ui::esc(&crate::present::usd_cents(cents))
            );
        }
    } else if row.step == "await_send" && role != "finance" {
        form = format!(
            "<form class=\"form\" method=\"post\" action=\"/ventes/{}\">\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"send\">Marquer comme envoyé</button>\
<label>Motif du refus, ou contenu de la réponse reçue<textarea name=\"reason\" maxlength=\"2000\"></textarea></label>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"lost\">Marquer perdu</button>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"record_reply\">Enregistrer la réponse et arrêter les relances</button></form>",
            ui::esc(&row.id), ui::esc(csrf)
        );
    } else if row.step == "await_outcome" && role != "finance" {
        form = format!(
            "<form class=\"form\" method=\"post\" action=\"/ventes/{}\">\
<input type=\"hidden\" name=\"csrf\" value=\"{}\">\
<label>Motif<textarea name=\"reason\" required maxlength=\"2000\"></textarea></label>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"won\">Marquer gagné</button>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"lost\">Marquer perdu</button>\
<button class=\"btn\" type=\"submit\" name=\"decision\" value=\"record_reply\">Enregistrer la réponse et arrêter les relances</button></form>",
            ui::esc(&row.id), ui::esc(csrf)
        );
    }
    format!(
        "<article class=\"sheet\"><div class=\"wrap\"><p class=\"eyebrow\">Ventes</p><h1>{}</h1>{err}\
<p>Étape : <strong>{}</strong>. Complétude du formulaire : {} / 100. Score de qualification : {}.</p>\
<p>{}</p><p>Questions : {}</p><pre>{}</pre>{form}{}\
<p><a href=\"/ventes\">Retour</a></p></div></article>",
        ui::esc(&crate::present::display_title(&row.name, "Opportunité")),
        ui::esc(crate::present::step_fr(&row.step)),
        row.completeness,
        row.context.get("qualification_score").and_then(|v| v.as_i64()).map(|n| n.to_string()).unwrap_or_else(|| "—".into()),
        ui::esc(&crate::present::public_text(research)),
        ui::esc(&crate::present::public_text(&row.questions)),
        ui::esc(&crate::present::public_text(&row.draft)),
        crate::screens_ui::why_from_value(&row.context)
    )
}

fn refuse(
    s: &AppState,
    issued: &site::Issued,
    user: Option<&crate::rbac::AuthUser>,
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
            "Connectez-vous pour ouvrir les ventes.",
        )
    } else {
        (
            StatusCode::FORBIDDEN,
            "Ce compte ne peut pas ouvrir les ventes.",
        )
    };
    Some(render(&s.cfg, status, issued, user, "Ventes — SOLOB",
        &format!("<article class=\"sheet\"><div class=\"wrap\"><h1>Ventes</h1><p class=\"err\">{}</p></div></article>", ui::esc(msg))))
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

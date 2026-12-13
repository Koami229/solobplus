//! Finance documents and simulated payouts. The page posts decisions; the engine decides.
use crate::{app::AppState, crypto, error::AppError, flow_ui, rate_limit, site, ui};
use axum::{
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Redirect, Response},
    Form,
};
use serde_json::{json, Value};
use std::collections::HashMap;

const ROLES: &[&str] = &["finance", "admin", "operator", "buyer"];
const KINDS: &[(&str, &str)] = &[
    ("payable", "Facture fournisseur"),
    ("receivable", "Facture client"),
    ("statement", "Relevé"),
    ("purchase_order", "Bon de commande"),
    ("receipt", "Réception"),
];

pub async fn page_get(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    if let Some(res) = refuse(&s, &issued, user.as_ref()) {
        return Ok(res);
    }
    let rows = load_documents(&s).await?;
    let batches = load_batches(&s).await?;
    Ok(render(
        &s.cfg,
        StatusCode::OK,
        &issued,
        user.as_ref(),
        "Finance — SOLOB",
        &list_main(&issued.token, &rows, &batches, None),
    ))
}

pub async fn page_post(
    State(s): State<AppState>,
    hm: HeaderMap,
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
    rate_limit::enforce(&s.pool, &format!("finance:new:{}", u.id), 20, 60_000).await?;
    if f.get("form").map(String::as_str) == Some("batch") {
        return post_batch(&s, &issued, u, &f).await;
    }
    let kind = f.get("kind").map(String::as_str).unwrap_or("");
    let source = f
        .get("source_text")
        .map(String::as_str)
        .unwrap_or("")
        .trim();
    if !KINDS.iter().any(|(key, _)| *key == kind) || source.is_empty() || source.len() > 20_000 {
        let rows = load_documents(&s).await?;
        let batches = load_batches(&s).await?;
        return Ok(render(
            &s.cfg,
            StatusCode::BAD_REQUEST,
            &issued,
            Some(u),
            "Finance — SOLOB",
            &list_main(
                &issued.token,
                &rows,
                &batches,
                Some("Choisissez un type et collez le texte du document. Aucun montant n'est inventé."),
            ),
        ));
    }
    let id = crypto::create_id("fin");
    let filename = f
        .get("filename")
        .map(|v| v.trim())
        .filter(|v| !v.is_empty());
    sqlx::query(
        "INSERT INTO finance_documents (id, kind, source_text, filename, submitted_by) VALUES ($1,$2,$3,$4,$5)",
    )
    .bind(&id)
    .bind(kind)
    .bind(source)
    .bind(filename)
    .bind(&u.id)
    .execute(&s.pool)
    .await?;
    let started = flow_ui::call_flow(
        &s,
        &format!("/v1/finance/documents/{id}/start"),
        Some(u),
        json!({}),
    )
    .await;
    if let Err(e) = started {
        let rows = load_documents(&s).await?;
        let batches = load_batches(&s).await?;
        return Ok(render(
            &s.cfg,
            StatusCode::OK,
            &issued,
            Some(u),
            "Finance — SOLOB",
            &list_main(&issued.token, &rows, &batches, Some(&e.message)),
        ));
    }
    Ok(Redirect::to(&format!("/finance/{id}")).into_response())
}

async fn post_batch(
    s: &AppState,
    issued: &site::Issued,
    u: &crate::rbac::AuthUser,
    f: &HashMap<String, String>,
) -> Result<Response, AppError> {
    let ids: Vec<String> = f
        .get("compensation_ids")
        .map(String::as_str)
        .unwrap_or("")
        .split(|c: char| c == ',' || c.is_whitespace())
        .map(str::trim)
        .filter(|v| !v.is_empty())
        .map(str::to_string)
        .collect();
    let started = flow_ui::call_flow(
        s,
        "/v1/finance/payouts/start",
        Some(u),
        json!({"compensationIds": ids}),
    )
    .await;
    match started {
        Ok(v) => {
            let id = v["instanceId"].as_str().unwrap_or("");
            Ok(Redirect::to(&format!("/finance/{id}")).into_response())
        }
        Err(e) => {
            let rows = load_documents(s).await?;
            let batches = load_batches(s).await?;
            Ok(render(
                s.cfg.as_ref(),
                StatusCode::from_u16(e.status).unwrap_or(StatusCode::BAD_GATEWAY),
                issued,
                Some(u),
                "Finance — SOLOB",
                &list_main(&issued.token, &rows, &batches, Some(&e.message)),
            ))
        }
    }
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
    let Some(body) = detail_html(
        &s,
        &issued.token,
        &id,
        user.as_ref().map(|u| u.role.as_str()).unwrap_or(""),
        None,
    )
    .await?
    else {
        return Ok(render(
            &s.cfg,
            StatusCode::NOT_FOUND,
            &issued,
            user.as_ref(),
            "Finance — SOLOB",
            "<article class=\"sheet\"><div class=\"wrap\"><h1>Dossier introuvable</h1><p><a href=\"/finance\">Retour</a></p></div></article>",
        ));
    };
    Ok(render(
        &s.cfg,
        StatusCode::OK,
        &issued,
        user.as_ref(),
        "Finance — SOLOB",
        &body,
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
    let Some(instance_id) = instance_for(&s, &id).await? else {
        return Ok(render(
            &s.cfg,
            StatusCode::NOT_FOUND,
            &issued,
            Some(u),
            "Finance — SOLOB",
            "<article class=\"sheet\"><div class=\"wrap\"><h1>Dossier introuvable</h1></div></article>",
        ));
    };
    let decision = f.get("decision").map(String::as_str).unwrap_or("");
    let idem = crypto::random_hex(8);
    let call = if decision == "save_amount" || decision == "modify_amount" {
        let raw = f.get("amount_cents").map(|v| v.trim()).unwrap_or("");
        let Ok(cents) = raw.parse::<i64>() else {
            return show_error(
                &s,
                &issued,
                u,
                &id,
                "Le montant est un entier de centimes, saisi par une personne.",
            )
            .await;
        };
        if decision == "modify_amount" && u.role != "finance" {
            return show_error(
                &s,
                &issued,
                u,
                &id,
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
            &s,
            "/v1/commands",
            Some(u),
            json!({
                "command": command,
                "instanceId": instance_id,
                "amountCents": cents,
                "reason": f.get("reason").cloned().unwrap_or_default(),
                "idempotencyKey": format!("fin-amount:{instance_id}:{idem}"),
            }),
        )
        .await
    } else if matches!(decision, "approve" | "reject") {
        if u.role != "finance" {
            return show_error(
                &s,
                &issued,
                u,
                &id,
                "Seul le rôle Comptabilité et Finance valide cette étape.",
            )
            .await;
        }
        flow_ui::call_flow(
            &s,
            "/v1/commands",
            Some(u),
            json!({
                "command": decision,
                "instanceId": instance_id,
                "reason": f.get("reason").cloned().unwrap_or_default(),
                "idempotencyKey": format!("fin:{instance_id}:{decision}:{idem}"),
            }),
        )
        .await
    } else {
        return show_error(&s, &issued, u, &id, "Décision inconnue.").await;
    };
    match call {
        Ok(_) => Ok(Redirect::to(&format!("/finance/{id}")).into_response()),
        Err(e) => show_error(&s, &issued, u, &id, &e.message).await,
    }
}

async fn show_error(
    s: &AppState,
    issued: &site::Issued,
    u: &crate::rbac::AuthUser,
    id: &str,
    message: &str,
) -> Result<Response, AppError> {
    let body = detail_html(s, &issued.token, id, &u.role, Some(message))
        .await?
        .unwrap_or_else(|| format!("<p>{}</p>", ui::esc(message)));
    Ok(render(
        &s.cfg,
        StatusCode::BAD_REQUEST,
        issued,
        Some(u),
        "Finance — SOLOB",
        &body,
    ))
}

struct DocRow {
    id: String,
    kind: String,
    status: String,
    step: String,
    label: String,
    extracted: serde_json::Value,
}

async fn load_documents(s: &AppState) -> Result<Vec<DocRow>, AppError> {
    let rows = sqlx::query_as::<_, (String, String, String, Option<String>, String, String)>(
        "SELECT d.id, d.kind, d.status, r.current_step, left(d.source_text, 120), d.extracted::text FROM finance_documents d \
         LEFT JOIN workflow_runs r ON r.id = d.instance_id ORDER BY d.created_at DESC LIMIT 100",
    )
    .fetch_all(&s.pool)
    .await?;
    Ok(rows
        .into_iter()
        .map(|(id, kind, status, step, label, extracted)| DocRow {
            id,
            kind,
            status,
            step: step.unwrap_or_else(|| "en attente du moteur".into()),
            label,
            extracted: serde_json::from_str(&extracted).unwrap_or_else(|_| serde_json::json!({})),
        })
        .collect())
}

async fn load_batches(s: &AppState) -> Result<Vec<(String, String, i64)>, AppError> {
    let rows = sqlx::query_as::<_, (String, String, i64)>(
        "SELECT instance_id, status, amount_minor FROM finance_payout_batches ORDER BY created_at DESC LIMIT 50",
    )
    .fetch_all(&s.pool)
    .await?;
    Ok(rows)
}

async fn instance_for(s: &AppState, id: &str) -> Result<Option<String>, AppError> {
    if let Some(found) = sqlx::query_scalar::<_, String>(
        "SELECT instance_id FROM finance_documents WHERE id=$1 AND instance_id IS NOT NULL",
    )
    .bind(id)
    .fetch_optional(&s.pool)
    .await?
    {
        return Ok(Some(found));
    }
    let batch = sqlx::query_scalar::<_, String>(
        "SELECT instance_id FROM finance_payout_batches WHERE instance_id=$1",
    )
    .bind(id)
    .fetch_optional(&s.pool)
    .await?;
    Ok(batch)
}

fn doc_cents(row: &DocRow) -> i64 {
    if let Some(total) = crate::present::ctx_i64(&row.extracted, "total_minor") {
        if total != 0 {
            return total;
        }
    }
    if let Some(amount) = crate::present::ctx_i64(&row.extracted, "extracted_amount_minor") {
        if amount != 0 {
            return amount;
        }
    }
    row.extracted
        .get("lines")
        .and_then(|v| v.as_array())
        .map(|lines| {
            lines
                .iter()
                .filter_map(|line| {
                    line.as_array()
                        .and_then(|pair| pair.get(1))
                        .and_then(crate::present::value_i64)
                })
                .sum()
        })
        .unwrap_or(0)
}

fn doc_title(row: &DocRow) -> String {
    let from_json = crate::present::ctx_str(&row.extracted, "title");
    if !from_json.is_empty() {
        return crate::present::clean(from_json);
    }
    let who = {
        let party = crate::present::ctx_str(&row.extracted, "counterparty");
        if party.is_empty() {
            crate::present::ctx_str(&row.extracted, "who")
        } else {
            party
        }
    };
    if !who.is_empty() {
        return format!("Facture · {}", crate::present::clean(who));
    }
    crate::present::display_title(
        &crate::present::public_text(&row.label),
        "Montant à valider",
    )
}

fn finance_side(row: &DocRow) -> String {
    let mut lines = String::new();
    if let Some(items) = row.extracted.get("lines").and_then(|v| v.as_array()) {
        for line in items {
            let Some(pair) = line.as_array() else {
                continue;
            };
            let name = pair.first().and_then(|v| v.as_str()).unwrap_or("");
            let cents = pair.get(1).and_then(crate::present::value_i64).unwrap_or(0);
            lines.push_str(&format!(
                "<div class=\"row\"><span class=\"muted\">{}</span><span class=\"sp\"></span><b class=\"num\">{}</b></div>",
                ui::esc(&crate::present::clean(name)),
                ui::esc(&crate::present::usd_cents(cents))
            ));
        }
    }
    let note = crate::present::clean(crate::present::ctx_str(&row.extracted, "note"));
    let note = if note.is_empty() {
        "Ouvrez le dossier pour enregistrer ou valider le montant. Le paiement reste simulé.".into()
    } else {
        note
    };
    format!(
        "<div class=\"card\"><div class=\"faint\">{}</div><h3>{}</h3>{lines}\
<div class=\"row\"><b>Montant à valider (USD)</b><span class=\"sp\"></span><span class=\"num\">{}</span></div></div>\
<div class=\"ai\"><div class=\"ai-h\"><span class=\"spark\"></span>Contrôle de l'IA</div><p>{note}</p></div>\
<p><a class=\"btn primary\" href=\"/finance/{}\">Valider le montant</a></p>",
        ui::esc(crate::present::ctx_str(&row.extracted, "ref")),
        ui::esc(&doc_title(row)),
        ui::esc(&crate::present::usd_cents(doc_cents(row))),
        ui::esc(&row.id)
    )
}

fn list_main(
    csrf: &str,
    rows: &[DocRow],
    batches: &[(String, String, i64)],
    notice: Option<&str>,
) -> String {
    let mut kinds = String::new();
    for (key, label) in KINDS {
        kinds.push_str(&format!("<option value=\"{key}\">{label}</option>"));
    }
    let mut list = String::from(
        "<table class=\"tbl\"><thead><tr><th>Élément</th><th>Montant (USD)</th><th>Contrôle</th><th>Statut</th></tr></thead><tbody>",
    );
    let mut open_cents: i64 = 0;
    let mut open_n = 0i64;
    let mut gaps = 0i64;
    for row in rows {
        let cents = doc_cents(row);
        if row.status == "open" {
            open_cents += cents;
            open_n += 1;
        }
        let ai = crate::present::ctx_str(&row.extracted, "ai");
        if ai == "warn" {
            gaps += 1;
        }
        let control = if ai == "ok" {
            crate::present::pill("Conforme", "ok")
        } else if ai == "warn" {
            crate::present::pill("Écart", "warn")
        } else {
            crate::present::pill("À examiner", "")
        };
        let who = crate::present::clean(crate::present::ctx_str(&row.extracted, "who"));
        let _kind = &row.kind;
        let title = doc_title(row);
        let reference = {
            let r = crate::present::ctx_str(&row.extracted, "ref");
            if r.is_empty() {
                crate::present::human_ref(&title)
            } else {
                r.to_string()
            }
        };
        list.push_str(&format!(
            "<tr><td><a href=\"/finance/{}\"><b>{}</b></a><div class=\"faint\">{}</div></td><td class=\"num\"><b>{}</b></td><td>{}</td><td>{}</td></tr>",
            ui::esc(&row.id),
            ui::esc(&title),
            ui::esc(&format!(
                "{} · {}",
                if who.is_empty() { reference } else { who },
                crate::present::step_fr(&row.step)
            )),
            ui::esc(&crate::present::usd_cents(cents)),
            control,
            crate::present::status_pill(&row.status)
        ));
    }
    if rows.is_empty() {
        list.push_str("<tr><td colspan=\"4\">Aucun document.</td></tr>");
    }
    list.push_str("</tbody></table>");
    let first = rows.first();
    let detail = match first {
        Some(row) => finance_side(row),
        None => "<div class=\"card\"><h3>Valider le montant</h3><p class=\"empty\">Aucun montant n'est proposé tant qu'un document n'est pas ouvert.</p></div>".into(),
    };
    let kpis = format!(
        "<div class=\"grid g4\">{}{}{}{}</div>",
        crate::present::kpi(
            "À valider",
            &crate::present::usd_cents(open_cents),
            &format!("{open_n} éléments")
        ),
        crate::present::kpi("Documents ouverts", &open_n.to_string(), "en attente"),
        crate::present::kpi("Écarts signalés", &gaps.to_string(), "à examiner"),
        crate::present::kpi("Délai de relance", "à définir", "par l'administration")
    );
    let mut lots = String::new();
    for (id, status, amount) in batches {
        lots.push_str(&format!(
            "<li><a href=\"/finance/{}\">Lot</a> — {} — {}</li>",
            ui::esc(id),
            crate::present::status_pill(status),
            ui::esc(&crate::present::usd_cents(*amount)),
        ));
    }
    if lots.is_empty() {
        lots.push_str("<li>Aucun lot.</li>");
    }
    let alert = notice
        .map(|m| format!("<p class=\"alert\">{}</p>", ui::esc(m)))
        .unwrap_or_default();
    format!(
        "<article class=\"sheet\"><div class=\"wrap\"><div class=\"ph\"><div><h1>Validation des montants</h1><div class=\"sub\">Comptabilité et Finance valide chaque montant en USD. Le paiement reste simulé.</div></div></div>\
<p>Paiement simulé uniquement. Aucune passerelle n'est branchée.</p>\
<p>{}</p><p>{}</p><p>{}</p><p>{}</p><p>{}</p>\
{alert}\
{kpis}\
<div class=\"grid g-split\"><div class=\"card\">{list}</div><div class=\"col\">{detail}</div></div>\
<details class=\"fold\"><summary>Déposer un document</summary><div class=\"fold-b\">\
<form class=\"form\" method=\"post\" action=\"/finance\">\
<input type=\"hidden\" name=\"csrf\" value=\"{}\"><input type=\"hidden\" name=\"form\" value=\"document\">\
<label>Type<select name=\"kind\">{kinds}</select></label>\
<label>Nom de fichier (facultatif)<input name=\"filename\" maxlength=\"200\"></label>\
<label>Texte du document<textarea name=\"source_text\" required maxlength=\"20000\"></textarea></label>\
<button>Enregistrer</button></form></div></details>\
<h2>Documents</h2>\
<h2>Lot de rémunération</h2>\
<p>Indiquez des rémunérations déjà enregistrées, en dollars, approuvées. Le total est leur somme. Deux personnes de la comptabilité, autres que le demandeur, valident. Le virement reste simulé.</p>\
<form class=\"form\" method=\"post\" action=\"/finance\">\
<input type=\"hidden\" name=\"csrf\" value=\"{}\"><input type=\"hidden\" name=\"form\" value=\"batch\">\
<label>Identifiants<textarea name=\"compensation_ids\"></textarea></label>\
<button>Ouvrir le lot</button></form>\
<h2>Lots</h2><ul>{lots}</ul></div></article>",
        ui::esc(&crate::present::setting_line("Écart toléré", None)),
        ui::esc(&crate::present::setting_line("Délai de relance", None)),
        ui::esc(&crate::present::setting_line("Prestataire de paiement", None)),
        ui::esc(&crate::present::setting_line("Paiement mobile", None)),
        ui::esc(&crate::present::setting_line("Lecture automatique", None)),
        ui::esc(csrf),
        ui::esc(csrf),
    )
}

async fn detail_html(
    s: &AppState,
    csrf: &str,
    id: &str,
    role: &str,
    notice: Option<&str>,
) -> Result<Option<String>, AppError> {
    let doc = sqlx::query_as::<_, (String, String, String, String, Option<String>, Value)>(
        "SELECT d.id, d.kind, d.status, d.source_text, r.current_step, COALESCE(r.context, '{}'::jsonb) \
         FROM finance_documents d LEFT JOIN workflow_runs r ON r.id=d.instance_id WHERE d.id=$1",
    )
    .bind(id)
    .fetch_optional(&s.pool)
    .await?;
    if let Some((doc_id, kind, status, source, step, ctx)) = doc {
        let step = step.unwrap_or_else(|| "en attente du moteur".into());
        let instance = instance_for(s, &doc_id).await?;
        let anomalies = anomalies_html(s, instance.as_deref()).await?;
        let alert = notice
            .map(|m| format!("<p class=\"alert\">{}</p>", ui::esc(m)))
            .unwrap_or_default();
        let forms = action_forms(csrf, &doc_id, &step, role, &ctx);
        let note = ctx["extraction_note"]
            .as_str()
            .unwrap_or("Lecture pas encore enregistrée.");
        let amount = crate::present::ctx_i64(&ctx, "extracted_amount_minor");
        let amount_txt = match amount {
            Some(n) => crate::present::usd_cents(n),
            None => "absent du document".into(),
        };
        return Ok(Some(format!(
            "<article class=\"sheet\"><div class=\"wrap\"><h1>Document financier</h1>\
<p>{} — {} — {}</p>{alert}\
<h2>Lecture</h2><pre>{}</pre>\
<p>Montant lu : {}</p>\
<p>Rapprochement : {}</p>\
<h2>Anomalies</h2>{}{}<h2>Texte reçu</h2><pre>{}</pre>\
{forms}<p><a href=\"/finance\">Retour</a></p></div></article>",
            crate::present::status_pill(&kind),
            crate::present::status_pill(&status),
            ui::esc(crate::present::step_fr(&step)),
            ui::esc(&crate::present::public_text(note)),
            ui::esc(&amount_txt),
            ui::esc(
                ctx["match_status"]
                    .as_str()
                    .unwrap_or("pas encore rapproché")
            ),
            anomalies,
            crate::screens_ui::why_from_value(&ctx),
            ui::esc(&crate::present::public_text(&source)),
        )));
    }
    let batch = sqlx::query_as::<_, (String, String, i64, Option<String>)>(
        "SELECT b.instance_id, b.status, b.amount_minor, r.current_step FROM finance_payout_batches b \
         LEFT JOIN workflow_runs r ON r.id=b.instance_id WHERE b.instance_id=$1",
    )
    .bind(id)
    .fetch_optional(&s.pool)
    .await?;
    let Some((bid, status, amount, step)) = batch else {
        return Ok(None);
    };
    let step = step.unwrap_or_default();
    let alert = notice
        .map(|m| format!("<p class=\"alert\">{}</p>", ui::esc(m)))
        .unwrap_or_default();
    let forms = action_forms(csrf, &bid, &step, role, &json!({}));
    Ok(Some(format!(
        "<article class=\"sheet\"><div class=\"wrap\"><h1>Lot</h1>\
<p>{} — {} — {} centimes, somme des lignes. Paiement simulé.</p>{alert}{forms}\
<p><a href=\"/finance\">Retour</a></p></div></article>",
        ui::esc(&bid),
        ui::esc(&status),
        amount,
    )))
}

async fn anomalies_html(s: &AppState, instance_id: Option<&str>) -> Result<String, AppError> {
    let Some(id) = instance_id else {
        return Ok("<p>Aucune anomalie tant que le moteur n'a pas lu le document.</p>".into());
    };
    let rows = sqlx::query_as::<_, (String, String)>(
        "SELECT code, detail FROM finance_anomalies WHERE instance_id=$1 ORDER BY code",
    )
    .bind(id)
    .fetch_all(&s.pool)
    .await?;
    if rows.is_empty() {
        return Ok("<p>Aucune anomalie enregistrée.</p>".into());
    }
    let mut html = String::from("<ul>");
    for (code, detail) in rows {
        html.push_str(&format!(
            "<li>{} — {}</li>",
            ui::esc(&code),
            ui::esc(&detail)
        ));
    }
    html.push_str("</ul>");
    Ok(html)
}

fn action_forms(csrf: &str, id: &str, step: &str, role: &str, ctx: &Value) -> String {
    let human = matches!(
        step,
        "finance_review" | "finance_amount" | "first_approval" | "second_approval"
    );
    let mut out = String::new();
    if human && role == "finance" {
        out.push_str(&format!(
            "<form class=\"form\" method=\"post\" action=\"/finance/{id}\">\
<input type=\"hidden\" name=\"csrf\" value=\"{csrf}\">\
<label>Motif<textarea name=\"reason\"></textarea></label>\
<button name=\"decision\" value=\"approve\">Approuver</button>\
<button name=\"decision\" value=\"reject\">Refuser</button></form>",
            id = ui::esc(id),
            csrf = ui::esc(csrf),
        ));
    } else if human {
        out.push_str("<p>Seul le rôle Comptabilité et Finance valide cette étape. L'administrateur peut saisir le montant initial, pas l'approuver.</p>");
    }
    if step == "finance_amount" && (role == "finance" || role == "admin") {
        let read = ctx["extracted_amount_minor"]
            .as_i64()
            .map(|n| n.to_string())
            .unwrap_or_else(|| "absent".into());
        out.push_str(&format!(
            "<form class=\"form\" method=\"post\" action=\"/finance/{id}\">\
<input type=\"hidden\" name=\"csrf\" value=\"{csrf}\">\
<p>Montant lu : {read} centimes. La saisie initiale doit être ce nombre.</p>\
<label>Centimes<input name=\"amount_cents\" inputmode=\"numeric\"></label>\
<button name=\"decision\" value=\"save_amount\">Enregistrer le montant</button></form>",
            id = ui::esc(id),
            csrf = ui::esc(csrf),
            read = ui::esc(&read),
        ));
    }
    if role == "finance" && matches!(step, "finance_amount" | "paid_simulated" | "reminder_held") {
        out.push_str(&format!(
            "<form class=\"form\" method=\"post\" action=\"/finance/{id}\">\
<input type=\"hidden\" name=\"csrf\" value=\"{csrf}\">\
<label>Nouveau montant (centimes)<input name=\"amount_cents\" inputmode=\"numeric\"></label>\
<label>Motif de la modification<textarea name=\"reason\" required></textarea></label>\
<button name=\"decision\" value=\"modify_amount\">Modifier le montant</button></form>",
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
            "Connectez-vous pour ouvrir la finance.",
        )
    } else {
        (
            StatusCode::FORBIDDEN,
            "Ce compte n'ouvre pas les dossiers de finance.",
        )
    };
    Some(render(
        &s.cfg,
        status,
        issued,
        user,
        "Finance — SOLOB",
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

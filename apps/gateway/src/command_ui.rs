//! Command centre: runs, failed steps, AI calls. Counts and retry handles, no dossier text.
use crate::{app::AppState, crypto, error::AppError, flow_ui, site, ui};
use axum::{
    extract::State,
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Redirect, Response},
    Form,
};
use serde_json::json;
use std::collections::HashMap;
use std::time::Duration;

const ROLES: &[&str] = &["admin"];

pub async fn page(State(s): State<AppState>, hm: HeaderMap) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    let allowed = user
        .as_ref()
        .map(|u| u.is_active && ROLES.contains(&u.role.as_str()))
        .unwrap_or(false);
    if !allowed {
        let msg = if user.is_none() {
            "Connectez-vous pour le centre de commande."
        } else {
            "Ce compte ne peut pas ouvrir le centre de commande."
        };
        let status = if user.is_none() {
            StatusCode::UNAUTHORIZED
        } else {
            StatusCode::FORBIDDEN
        };
        let main = format!("<article class=\"sheet\"><div class=\"wrap\"><h1>Centre de commande</h1><p class=\"err\">{}</p></div></article>", ui::esc(msg));
        return Ok(render(&s, status, &issued, user.as_ref(), &main));
    }
    let role = user.as_ref().map(|u| u.role.as_str()).unwrap_or("");
    let main = centre(&s, &issued.token, role, None).await?;
    Ok(render(&s, StatusCode::OK, &issued, user.as_ref(), &main))
}

pub async fn retry_post(
    State(s): State<AppState>,
    hm: HeaderMap,
    Form(f): Form<HashMap<String, String>>,
) -> Result<Response, AppError> {
    let issued = site::issue_csrf(&s.cfg, &hm);
    let user = site::viewer(&s, &hm).await?;
    let Some(u) = user.as_ref() else {
        return Ok(render(&s, StatusCode::UNAUTHORIZED, &issued, None, "<article class=\"sheet\"><div class=\"wrap\"><h1>Centre de commande</h1><p class=\"err\">Connectez-vous pour le centre de commande.</p></div></article>"));
    };
    if !u.is_active || u.role != "admin" {
        return Ok(render(
            &s,
            StatusCode::FORBIDDEN,
            &issued,
            Some(u),
            &centre(
                &s,
                &issued.token,
                &u.role,
                Some("Seul un administrateur peut relancer une étape en échec."),
            )
            .await?,
        ));
    }
    if let Err(e) = site::check_csrf(&s.cfg, &hm, f.get("csrf").map(String::as_str).unwrap_or("")) {
        return Ok((
            StatusCode::from_u16(e.status).unwrap_or(StatusCode::FORBIDDEN),
            e.message,
        )
            .into_response());
    }
    let raw = f.get("job_id").map(|v| v.trim()).unwrap_or("");
    let Ok(job_id) = raw.parse::<i64>() else {
        return Ok(render(
            &s,
            StatusCode::BAD_REQUEST,
            &issued,
            Some(u),
            &centre(
                &s,
                &issued.token,
                "admin",
                Some("L'étape à relancer est requise."),
            )
            .await?,
        ));
    };
    if job_id < 1 {
        return Ok(render(
            &s,
            StatusCode::BAD_REQUEST,
            &issued,
            Some(u),
            &centre(
                &s,
                &issued.token,
                "admin",
                Some("L'étape à relancer est requise."),
            )
            .await?,
        ));
    }
    let idem = crypto::random_hex(8);
    let call = flow_ui::call_flow(
        &s,
        "/v1/commands",
        Some(u),
        json!({
            "command": "retry_step",
            "answers": {"jobId": job_id},
            "idempotencyKey": format!("retry:{job_id}:{idem}"),
        }),
    )
    .await;
    match call {
        Ok(_) => Ok(Redirect::to("/commande").into_response()),
        Err(e) => Ok(render(
            &s,
            StatusCode::from_u16(e.status).unwrap_or(StatusCode::BAD_GATEWAY),
            &issued,
            Some(u),
            &centre(&s, &issued.token, "admin", Some(&e.message)).await?,
        )),
    }
}

async fn centre(
    s: &AppState,
    csrf: &str,
    role: &str,
    err: Option<&str>,
) -> Result<String, AppError> {
    let mut tx = crate::db::staff_tx(&s.pool).await?;
    let runs: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM workflow_runs")
        .fetch_one(&mut *tx)
        .await
        .unwrap_or(0);
    let dead: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM step_jobs WHERE status='dead'")
        .fetch_one(&mut *tx)
        .await
        .unwrap_or(0);
    let calls: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM ai_calls")
        .fetch_one(&mut *tx)
        .await
        .unwrap_or(0);
    let duration: i64 = sqlx::query_scalar("SELECT COALESCE(SUM(duration_ms), 0) FROM ai_calls")
        .fetch_one(&mut *tx)
        .await
        .unwrap_or(0);
    let pending: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM workflow_runs WHERE status='waiting_human'")
            .fetch_one(&mut *tx)
            .await
            .unwrap_or(0);
    let talents: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM users WHERE role='contributor'")
        .fetch_one(&mut *tx)
        .await
        .unwrap_or(0);
    let role_rows = sqlx::query_as::<_, (String, i64)>(
        "SELECT role, COUNT(*)::bigint FROM users GROUP BY role ORDER BY role",
    )
    .fetch_all(&mut *tx)
    .await
    .unwrap_or_default();
    let day_rows = sqlx::query_as::<_, (i32, i64)>(
        "SELECT EXTRACT(DOW FROM created_at)::int, COUNT(*)::bigint FROM workflow_runs WHERE created_at > now() - interval '7 days' GROUP BY 1",
    )
    .fetch_all(&mut *tx)
    .await
    .unwrap_or_default();
    let recent = sqlx::query_as::<_, (String, String, String)>(
        "SELECT definition_key, current_step, status FROM workflow_runs ORDER BY updated_at DESC LIMIT 15",
    )
    .fetch_all(&mut *tx)
    .await
    .unwrap_or_default();
    let mut timeline = String::new();
    if recent.is_empty() {
        timeline.push_str("<p>Aucune exécution.</p>");
    }
    for (key, step, status) in recent {
        timeline.push_str(&format!(
            "<li>{} — {} — {}</li>",
            ui::esc(&crate::present::workflow_fr(&key)),
            crate::present::step_fr(&step),
            crate::present::status_pill(&status)
        ));
    }
    let mut failed = String::new();
    if role == "admin" {
        let rows = sqlx::query("SELECT id, step, COALESCE(last_error,'') AS last_error FROM step_jobs WHERE status='dead' ORDER BY updated_at DESC LIMIT 20")
            .fetch_all(&mut *tx).await.unwrap_or_default();
        if rows.is_empty() {
            failed.push_str("<p>Aucune étape en échec à relancer.</p>");
        }
        for row in rows {
            use sqlx::Row;
            let id: i64 = row.try_get("id").unwrap_or(0);
            let step: String = row.try_get("step").unwrap_or_default();
            let error: String = row.try_get("last_error").unwrap_or_default();
            let short: String = error.chars().take(180).collect();
            failed.push_str(&format!(
                "<form method=\"post\" action=\"/commande\"><input type=\"hidden\" name=\"csrf\" value=\"{}\"><input type=\"hidden\" name=\"job_id\" value=\"{id}\"><p>Étape {} — {}</p><button class=\"btn\" type=\"submit\">Relancer</button></form>",
                ui::esc(csrf), ui::esc(crate::present::step_fr(&step)), ui::esc(&crate::present::public_text(&short))
            ));
        }
    }
    tx.commit().await?;
    let school = service_state(&s.http, &s.cfg.school_url).await;
    let business = service_state(&s.http, &s.cfg.business_url).await;
    let flux = match s.cfg.flow_url.as_deref() {
        Some(url) => service_state(&s.http, url).await,
        None => ("Non démarré", "warn"),
    };
    let err = err
        .map(|m| format!("<p class=\"err\" role=\"alert\">{}</p>", ui::esc(m)))
        .unwrap_or_default();
    let mut role_table = String::new();
    if role_rows.is_empty() {
        role_table.push_str("<p class=\"empty\">Aucun compte.</p>");
    } else {
        role_table.push_str("<table class=\"tbl\"><thead><tr><th>Rôle</th><th>Comptes</th><th>Accueil</th></tr></thead><tbody>");
        for (role_name, n) in &role_rows {
            role_table.push_str(&format!(
                "<tr><td>{}</td><td class=\"num\">{}</td><td><code>{}</code></td></tr>",
                ui::esc(crate::present::role_fr(role_name)),
                n,
                ui::esc(crate::shell::home_for(role_name))
            ));
        }
        role_table.push_str("</tbody></table>");
    }
    let max_day = day_rows.iter().map(|(_, n)| *n).max().unwrap_or(0).max(1);
    let mut bars = String::from("<div class=\"bars tall\">");
    for dow in 0..7 {
        let n = day_rows
            .iter()
            .find(|(d, _)| *d == dow)
            .map(|(_, n)| *n)
            .unwrap_or(0);
        let h = ((n as f64 / max_day as f64) * 100.0).round() as i64;
        let cls = match h {
            0..=8 => "h0",
            9..=24 => "h1",
            25..=44 => "h2",
            45..=64 => "h3",
            65..=84 => "h4",
            _ => "h5",
        };
        bars.push_str(&format!("<i class=\"{cls}\"></i>"));
    }
    bars.push_str("</div>");
    Ok(format!(
        "<article class=\"sheet\"><div class=\"wrap\"><p class=\"eyebrow\">Plateforme</p><h1>Centre de commande</h1>{err}\
<div class=\"grid g4\">\
<div class=\"card kpi\"><div class=\"l\">Approbations en attente</div><div class=\"v num\">{pending}</div><div class=\"d\">dossiers ouverts</div></div>\
<div class=\"card kpi\"><div class=\"l\">Exécutions</div><div class=\"v num\">{runs}</div><div class=\"d\">tous statuts</div></div>\
<div class=\"card kpi\"><div class=\"l\">Talents</div><div class=\"v num\">{talents}</div><div class=\"d\">comptes contributeur</div></div>\
<div class=\"card kpi\"><div class=\"l\">Étapes en échec</div><div class=\"v num\">{dead}</div><div class=\"d\">à relancer par un admin</div></div>\
</div>\
<div class=\"grid g-cmd\">\
<div class=\"card\"><div class=\"card-h\"><h3>Décisions sur 7 jours</h3></div>{bars}<p class=\"muted\">Chaque barre est un jour réel. Une base vide reste plate.</p></div>\
<div class=\"card\"><div class=\"card-h\"><h3>Services</h3></div>\
<div class=\"row\"><span class=\"sp\">Passerelle</span><span class=\"pill ok\">Opérationnel</span></div>\
<div class=\"row\"><span class=\"sp\">Base</span><span class=\"pill ok\">Opérationnel</span></div>\
<div class=\"row\"><span class=\"sp\">School</span><span class=\"pill {school_kind}\">{school_label}</span></div>\
<div class=\"row\"><span class=\"sp\">Business</span><span class=\"pill {business_kind}\">{business_label}</span></div>\
<div class=\"row\"><span class=\"sp\">Flux</span><span class=\"pill {flux_kind}\">{flux_label}</span></div>\
</div>\
<div class=\"ai\"><div class=\"ai-h\"><span class=\"spark\"></span>Ce que l'IA a remarqué</div>\
<p>{pending} dossier(s) attendent une personne. Aucun coût n'est enregistré.</p>\
<a class=\"btn primary sm\" href=\"/flux\">Ouvrir la boîte</a></div>\
</div>\
<div class=\"card\"><div class=\"card-h\"><h3>Rôles et accueils</h3></div>{role_table}</div>\
<p>Exécutions : <strong>{runs}</strong>.</p>\
<h2>Chronologie</h2><ul>{timeline}</ul>\
<p>Étapes en échec : <strong>{dead}</strong>. Seul un administrateur peut les relancer. Relancer ne valide aucun montant.</p>\
{failed}\
<p>Appels d'écriture : <strong>{calls}</strong>. Durée cumulée enregistrée : <strong>{duration}</strong> ms.</p>\
<p>Aucun coût n'est enregistré. Aucun prix n'est affiché.</p>\
<p class=\"note\">Cette page ne montre pas le contenu des dossiers. Aucun message retenu n'est envoyé.</p>\
<p><a href=\"/flux\">Boîte d'approbation</a></p></div></article>",
        school_label = school.0,
        school_kind = school.1,
        business_label = business.0,
        business_kind = business.1,
        flux_label = flux.0,
        flux_kind = flux.1,
    ))
}

async fn service_state(http: &reqwest::Client, base: &str) -> (&'static str, &'static str) {
    let url = format!("{}/health", base.trim_end_matches('/'));
    match http
        .get(url)
        .timeout(Duration::from_millis(400))
        .send()
        .await
    {
        Ok(res) if res.status().is_success() => ("Opérationnel", "ok"),
        _ => ("Indisponible", "bad"),
    }
}

fn render(
    s: &AppState,
    status: StatusCode,
    issued: &site::Issued,
    user: Option<&crate::rbac::AuthUser>,
    main: &str,
) -> Response {
    let mut res = site::page(
        status,
        &s.cfg,
        site::document(
            "Centre de commande — SOLOB",
            "core",
            &issued.token,
            user,
            main,
        ),
        issued,
    );
    res.headers_mut().insert(
        axum::http::header::CACHE_CONTROL,
        axum::http::HeaderValue::from_static("no-store"),
    );
    res
}

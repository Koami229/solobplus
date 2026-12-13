//! Shared presentation for the role homes. Labels, money and pills only.
//! Internal identifiers stay in links, never in the visible text.
use crate::ui;

pub fn clean(raw: &str) -> String {
    raw.replace("[SYNTHETIC]", "")
        .replace("[synthetic]", "")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .trim()
        .to_string()
}

pub fn esc_clean(raw: &str) -> String {
    ui::esc(&clean(raw))
}

/// Whole dollars, grouped: `$ 12 650`. `cents` is the stored minor unit.
pub fn usd_cents(cents: i64) -> String {
    let sign = if cents < 0 { "− " } else { "" };
    format!("{sign}$ {}", grouped(cents.abs() / 100))
}

pub fn usd_major(dollars: i64) -> String {
    let sign = if dollars < 0 { "− " } else { "" };
    format!("{sign}$ {}", grouped(dollars.abs()))
}

fn grouped(n: i64) -> String {
    let s = n.to_string();
    let mut out = String::new();
    for (i, c) in s.chars().rev().enumerate() {
        if i > 0 && i % 3 == 0 {
            out.push(' ');
        }
        out.push(c);
    }
    out.chars().rev().collect()
}

pub fn pill(text: &str, kind: &str) -> String {
    let kind = if kind.is_empty() {
        String::new()
    } else {
        format!(" {kind}")
    };
    format!("<span class=\"pill{kind}\">{}</span>", ui::esc(text))
}

pub fn kpi(label: &str, value: &str, detail: &str) -> String {
    format!(
        "<div class=\"card kpi\"><div class=\"l\">{}</div><div class=\"v num\">{value}</div><div class=\"d\">{}</div></div>",
        ui::esc(label),
        ui::esc(detail)
    )
}

pub fn avatar(name: &str) -> String {
    let ini = initials(&clean(name));
    format!("<span class=\"avatar\">{}</span>", ui::esc(&ini))
}

fn initials(name: &str) -> String {
    let mut out = String::new();
    for w in name.split_whitespace() {
        if let Some(c) = w.chars().next() {
            if c.is_alphabetic() {
                out.push(c);
            }
        }
        if out.chars().count() == 2 {
            break;
        }
    }
    if out.is_empty() {
        "SO".into()
    } else {
        out.to_uppercase()
    }
}

pub fn role_fr(role: &str) -> &'static str {
    match role {
        "org_client" => "Client",
        "contributor" => "Talent",
        "student" => "Élève",
        "teacher" => "Enseignant",
        "operator" => "Opérations",
        "commercial" => "Commercial",
        "recruiter" => "Recrutement",
        "project_lead" => "Chef de projet",
        "finance" => "Comptabilité",
        "support_agent" => "Support",
        "buyer" => "Achats",
        "reviewer" => "Relecture",
        "admin" => "Administration",
        _ => "Compte",
    }
}

pub fn step_fr(step: &str) -> &'static str {
    match step {
        "human_review" => "Décision humaine",
        "finance_amount" | "finance_review" | "first_approval" | "second_approval" => "Montant",
        "proposal_review" => "Proposition",
        "reply_review" => "Réponse",
        "draft" => "Brouillon",
        "sent" => "Envoyé",
        "language_check" | "language_verified" => "Langue",
        "en attente du moteur" => "En préparation",
        _ => "En cours",
    }
}

pub fn status_pill(status: &str) -> String {
    let (label, kind) =
        match status {
            "waiting_human" | "pending" | "open" | "OPEN" | "À valider" | "À approuver" => {
                ("À traiter", "warn")
            }
            "running" | "in_review" | "ASSIGNED" | "SUBMITTED" | "IN_EXECUTION"
            | "UNDER_REVIEW" => ("En cours", "ac"),
            "QA_REVIEW" | "QUALITY_REVIEW" => ("Contrôle qualité", "ac"),
            "completed" | "approved" | "APPROVED" | "validated" | "DELIVERED" | "CLOSED"
            | "closed" => ("Terminé", "ok"),
            "rejected" | "REJECTED" | "failed" | "CANCELLED" => ("Refusé", "bad"),
            "Accepté" | "accepted" => ("Accepté", "ok"),
            "payable" => ("À payer", "warn"),
            "receivable" => ("À encaisser", "ac"),
            "DRAFT" | "draft" => ("Brouillon", ""),
            "gagne" => ("Gagné", "ok"),
            "qualifie" => ("Qualifié", ""),
            "proposition" => ("Proposition", "ac"),
            "negociation" => ("Négociation", "warn"),
            other => {
                let shown = clean(other);
                if looks_internal(&shown) {
                    return pill("En cours", "ac");
                }
                return pill(&shown, "");
            }
        };
    pill(label, kind)
}

fn looks_internal(s: &str) -> bool {
    let lower = s.to_ascii_lowercase();
    lower.contains('_')
        || lower.starts_with("flw")
        || lower.starts_with("tkt")
        || lower.starts_with("fin_")
        || lower.starts_with("pur_")
        || lower.starts_with("prj_")
        || lower.starts_with("tsk_")
        || lower.starts_with("po_")
}

pub fn bar(pct: i64) -> String {
    let pct = pct.clamp(0, 100);
    let cls = match pct {
        0..=4 => "w0",
        5..=14 => "w10",
        15..=24 => "w20",
        25..=34 => "w30",
        35..=44 => "w40",
        45..=54 => "w50",
        55..=64 => "w60",
        65..=74 => "w70",
        75..=84 => "w80",
        85..=94 => "w90",
        _ => "w100",
    };
    format!("<div class=\"bar\"><i class=\"{cls}\"></i></div>")
}

pub fn fold(title: &str, body: &str) -> String {
    format!(
        "<details class=\"fold\"><summary>{}</summary><div class=\"fold-b\">{body}</div></details>",
        ui::esc(title)
    )
}

pub fn ctx_str<'a>(v: &'a serde_json::Value, key: &str) -> &'a str {
    v.get(key).and_then(|x| x.as_str()).unwrap_or("")
}

pub fn ctx_i64(v: &serde_json::Value, key: &str) -> Option<i64> {
    v.get(key).and_then(|x| x.as_i64())
}

/// A short human reference such as `DV-0142`, or an empty string.
pub fn human_ref(text: &str) -> String {
    for token in clean(text).split(|c: char| !c.is_ascii_alphanumeric() && c != '-') {
        let up = token.to_ascii_uppercase();
        if up.len() >= 5
            && up.contains('-')
            && up.chars().next().is_some_and(|c| c.is_ascii_alphabetic())
        {
            return up;
        }
    }
    String::new()
}

pub fn display_title(title: &str, fallback: &str) -> String {
    let t = clean(title);
    if t.is_empty() || looks_internal(&t) {
        clean(fallback)
    } else {
        t
    }
}

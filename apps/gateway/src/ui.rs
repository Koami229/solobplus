//! Minimal server-rendered pages. All dynamic values are HTML-escaped.
use crate::rbac::AuthUser;

pub const CSS: &str = "body{font-family:system-ui,sans-serif;margin:0;background:#f6f7fb;color:#1c2333}header{background:#0b3d2e;color:#fff;padding:1rem 2rem;display:flex;gap:1.5rem;align-items:center}header a{color:#fff}main{max-width:960px;margin:2rem auto;padding:0 1rem}.card{background:#fff;border-radius:12px;padding:1.5rem;margin-bottom:1rem;box-shadow:0 1px 3px #0002}.err{color:#a40000}input{display:block;margin:.4rem 0 1rem;padding:.5rem;width:100%;max-width:360px}button{padding:.5rem 1rem}textarea,select{display:block;margin:.4rem 0 1rem;padding:.5rem;width:100%;max-width:640px}textarea{min-height:5rem}pre{white-space:pre-wrap}.ok{color:#0b5d2e}";

pub fn esc(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#39;")
}

pub fn page(title: &str, body: &str) -> String {
    crate::shell::render(&crate::shell::Doc {
        title,
        pole: "",
        csrf: "",
        user: None,
        main: body,
        head_extra: "",
        intro: false,
        login: false,
    })
}

pub fn app_page(user: &AuthUser, csrf: &str, title: &str, body: &str) -> String {
    crate::shell::render(&crate::shell::Doc {
        title,
        pole: "",
        csrf,
        user: Some(user),
        main: body,
        head_extra: "",
        intro: false,
        login: false,
    })
}

#[allow(dead_code)] // Maison publique : site.rs. Conservé pour les écrans qui s'appuient encore sur cette coquille.
pub fn home(user: Option<&AuthUser>, csrf: Option<&str>) -> String {
    let who = match (user, csrf) {
        (Some(u), Some(c)) => format!("<p>Connecté : <strong>{}</strong> ({}, pilier {})</p><form method=\"post\" action=\"/logout\"><input type=\"hidden\" name=\"csrf\" value=\"{}\"><button>Se déconnecter</button></form>",
            esc(&u.full_name), esc(&u.role), esc(&u.pillar), esc(c)),
        _ => "<p><a href=\"/login\">Se connecter</a></p>".into(),
    };
    page("SOLOB+", &format!("<div class=\"card\"><h1>SOLOB+ — One Leg on School, One Leg on Business</h1><p>SOLOB School (académique), SOLOB Business (talents et livraison de projets), SOLOB Core (identité, sécurité, audit).</p>{who}</div>"))
}

pub fn login(error: Option<&str>) -> String {
    crate::shell::login_document(error)
}

pub fn pillar(title: &str, user: Option<&AuthUser>, denied: Option<String>) -> String {
    let body = match (user, denied) {
        (_, Some(m)) => {
            let next = user
                .map(|u| crate::shell::home_for(&u.role))
                .unwrap_or("/login");
            let label = if user.is_some() {
                "Retour à mon espace"
            } else {
                "Se connecter"
            };
            format!(
                "<p class=\"err\">Accès refusé : {}</p><p><a class=\"btn\" href=\"{next}\">{label}</a></p>",
                esc(&m)
            )
        }
        (Some(u), None) => format!("<p>Bienvenue {} ({}).</p>", esc(&u.full_name), esc(&u.role)),
        (None, None) => String::new(),
    };
    match user {
        Some(u) => app_page(
            u,
            "",
            title,
            &format!("<div class=\"card\"><h1>{}</h1>{body}</div>", esc(title)),
        ),
        None => page(
            title,
            &format!("<div class=\"card\"><h1>{}</h1>{body}</div>", esc(title)),
        ),
    }
}

/// Signed-in strip shown on the public homepage (escaped values, CSRF-protected logout form).
pub fn account_strip(u: &AuthUser, csrf: &str) -> String {
    format!("<span>Connecté : <strong>{}</strong> ({}, pilier {})</span><a href=\"/school\">School</a><a href=\"/business\">Business</a><a href=\"/account\">Mon compte</a><form method=\"post\" action=\"/logout\" class=\"demo-logout\"><input type=\"hidden\" name=\"csrf\" value=\"{}\"><button>Se déconnecter</button></form>",
        esc(&u.full_name), esc(&u.role), esc(&u.pillar), esc(csrf))
}

//! Chrome commun : thèmes Jour/Nuit, menu par rôle, logo, intro.
use crate::rbac::AuthUser;
use crate::ui::esc;

pub struct Doc<'a> {
    pub title: &'a str,
    pub pole: &'a str,
    pub csrf: &'a str,
    pub user: Option<&'a AuthUser>,
    pub main: &'a str,
    pub head_extra: &'a str,
    pub intro: bool,
    pub login: bool,
}

struct Item {
    href: &'static str,
    label: &'static str,
    icon: &'static str,
}

pub fn home_for(role: &str) -> &'static str {
    match role {
        "org_client" => "/client",
        "contributor" => "/talent",
        "student" | "teacher" => "/school",
        "operator" => "/flux",
        "finance" => "/finance",
        "commercial" => "/ventes",
        "recruiter" => "/staffing/approbations",
        "project_lead" => "/business",
        "support_agent" => "/support",
        "buyer" => "/achats",
        "reviewer" => "/review",
        "admin" => "/commande",
        _ => "/account",
    }
}

fn theme_accent(role: &str) -> (&'static str, &'static str) {
    match role {
        "student" | "teacher" => ("day", "amber"),
        "contributor" => ("day", "violet"),
        "recruiter" | "reviewer" => ("night", "violet"),
        "org_client" | "" => ("day", "indigo"),
        _ => ("night", "indigo"),
    }
}

fn space_name(role: &str) -> &'static str {
    match role {
        "org_client" | "project_lead" | "commercial" => "Business",
        "contributor" => "Talent",
        "student" | "teacher" => "School",
        _ => "Core",
    }
}

fn menu_for(role: &str) -> Vec<Item> {
    let i = |href, label, icon| Item { href, label, icon };
    match role {
        "org_client" => vec![
            i("/client", "Accueil", "home"),
            i("/enterprise/quotes", "Devis", "file"),
            i("/business", "Projets", "cube"),
            i("/account", "Consentements", "shield"),
        ],
        "contributor" => vec![
            i("/talent", "Hub", "home"),
            i("/business", "Missions", "bolt"),
            i("/annotation", "Annotation", "check"),
            i("/school", "School", "cap"),
            i("/account", "Profil", "user"),
        ],
        "student" => vec![
            i("/school", "Accueil", "home"),
            i("/school/exams", "Examens", "clock"),
            i("/search", "Recherche", "search"),
            i("/account", "Profil", "user"),
        ],
        "teacher" => vec![
            i("/school", "Tableau de bord", "home"),
            i("/school/exams", "Examens", "clock"),
            i("/review", "Relectures", "check"),
            i("/account", "Profil", "user"),
        ],
        "operator" => vec![
            i("/flux", "Boîte d'approbation", "inbox"),
            i("/flux/domaines", "Dossiers", "list"),
            i("/flux/regles", "Règles actives", "shield"),
            i("/staffing/approbations", "Approbations", "users"),
            i("/support", "Support", "ticket"),
            i("/achats", "Achats", "cart"),
        ],
        "commercial" => vec![
            i("/ventes", "Pipeline", "chart"),
            i("/enterprise/quotes", "Devis", "file"),
            i("/flux", "Approbations", "inbox"),
        ],
        "recruiter" => vec![
            i("/staffing/approbations", "Candidatures", "users"),
            i("/talent", "Parcours", "check"),
            i("/flux", "Approbations", "inbox"),
        ],
        "project_lead" => vec![
            i("/business", "Projets", "cube"),
            i("/client", "Demandes clients", "brief"),
            i("/annotation", "Annotation", "check"),
        ],
        "finance" => vec![
            i("/finance", "Validation des montants", "dollar"),
            i("/flux", "Boîte d'approbation", "inbox"),
            i("/ventes", "Ventes", "chart"),
            i("/staffing/approbations", "Rémunérations", "users"),
        ],
        "support_agent" => vec![
            i("/support", "Support", "ticket"),
            i("/achats", "Bons de commande", "cart"),
            i("/flux", "Approbations", "inbox"),
        ],
        "buyer" => vec![
            i("/achats", "Achats", "cart"),
            i("/support", "Tickets", "ticket"),
            i("/finance", "Montants", "dollar"),
        ],
        "reviewer" => vec![
            i("/review", "File de revue", "check"),
            i("/staffing/approbations", "Approbations", "users"),
            i("/annotation", "Annotation", "file"),
            i("/talent", "Parcours talent", "bolt"),
        ],
        "admin" => vec![
            i("/commande", "Centre de commande", "cmd"),
            i("/flux", "Approbations", "inbox"),
            i("/ventes", "Ventes", "chart"),
            i("/finance", "Finance", "dollar"),
            i("/support", "Support", "ticket"),
            i("/achats", "Achats", "cart"),
            i("/staffing/approbations", "Staffing", "users"),
            i("/admin", "Utilisateurs et rôles", "shield"),
            i("/account", "Compte", "user"),
        ],
        _ => vec![i("/account", "Mon compte", "user")],
    }
}

fn icon(name: &str) -> &'static str {
    match name {
        "home" => r#"<path d="M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>"#,
        "inbox" => r#"<path d="M3 13l3-8h12l3 8v6H3z"/><path d="M3 13h5l1 3h6l1-3h5"/>"#,
        "check" => r#"<path d="M5 12l5 5 9-10"/>"#,
        "file" => r#"<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5"/>"#,
        "users" => {
            r#"<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.6-3.6 3-5.5 6.5-5.5s5.9 1.9 6.5 5.5"/>"#
        }
        "dollar" => {
            r#"<path d="M12 3v18M16.5 7.5C15.8 6.4 14.1 5.7 12 5.7c-2.5 0-4 1.1-4 2.8 0 4 8.5 1.6 8.5 5.8 0 1.8-1.7 3-4.5 3-2.3 0-4.1-.8-4.8-2"/>"#
        }
        "chart" => r#"<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>"#,
        "ticket" => r#"<path d="M3 9a2 2 0 0 0 0 6v3h18v-3a2 2 0 0 1 0-6V6H3z"/>"#,
        "cart" => {
            r#"<circle cx="9" cy="20" r="1.5"/><circle cx="18" cy="20" r="1.5"/><path d="M2 3h3l2.5 12h11l2-8H6"/>"#
        }
        "shield" => r#"<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>"#,
        "cmd" => {
            r#"<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>"#
        }
        "book" => {
            r#"<path d="M4 4h6a3 3 0 0 1 3 3v13a2 2 0 0 0-2-2H4zM20 4h-6a3 3 0 0 0-3 3v13a2 2 0 0 1 2-2h7z"/>"#
        }
        "cap" => {
            r#"<path d="M2 9l10-5 10 5-10 5z"/><path d="M6 11v5c0 1.5 3 3 6 3s6-1.5 6-3v-5"/>"#
        }
        "star" => {
            r#"<path d="M12 3l2.6 5.6 6.1.7-4.5 4.2 1.2 6L12 16.5 6.6 19.5l1.2-6L3.3 9.3l6.1-.7z"/>"#
        }
        "bolt" => r#"<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>"#,
        "brief" => {
            r#"<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M9 7V5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2"/>"#
        }
        "clock" => r#"<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>"#,
        "search" => r#"<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>"#,
        "list" => r#"<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>"#,
        "cube" => {
            r#"<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M12 12l8-4.5M12 12v9M12 12L4 7.5"/>"#
        }
        "user" => r#"<circle cx="12" cy="8" r="4"/><path d="M4 21c.8-4 3.8-6 8-6s7.2 2 8 6"/>"#,
        "arrow" => r#"<path d="M5 12h14M13 6l6 6-6 6"/>"#,
        _ => "",
    }
}

pub fn ic(name: &str) -> String {
    format!(
        "<svg class=\"i\" viewBox=\"0 0 24 24\" aria-hidden=\"true\">{}</svg>",
        icon(name)
    )
}

fn initials(name: &str) -> String {
    let mut out = String::new();
    for w in name.split_whitespace() {
        if let Some(c) = w.chars().next() {
            out.push(c);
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

fn current_href(d: &Doc) -> String {
    let t = d.title.to_lowercase();
    let path = if t.contains("finance") {
        "/finance"
    } else if t.contains("vente") {
        "/ventes"
    } else if t.contains("support") {
        "/support"
    } else if t.contains("achat") {
        "/achats"
    } else if t.contains("commande") || t.contains("administration") {
        if t.contains("administration") {
            "/admin"
        } else {
            "/commande"
        }
    } else if t.contains("approbation")
        || t.contains("règle")
        || t.contains("dossier")
        || t.contains("flux")
    {
        "/flux"
    } else if t.contains("talent") || t.contains("parcours") {
        "/talent"
    } else if t.contains("client") {
        "/client"
    } else if t.contains("school") || t.contains("examen") {
        "/school"
    } else if t.contains("revue") || t.contains("relecture") {
        "/review"
    } else {
        match d.pole {
            "maison" => "/",
            "school" => "/school",
            "staffing" => "/staffing",
            "contact" => "/contact",
            "studio" => "/studio",
            "trading" => "/trading",
            "telegram" => "/telegram",
            "core" => "/core",
            _ => "",
        }
    };
    path.into()
}

fn on(href: &str, current: &str) -> &'static str {
    if current == href || (href != "/" && current.starts_with(href)) {
        " on"
    } else {
        ""
    }
}

fn brand(night: bool) -> String {
    let src = if night {
        "/static/logo-dark.svg"
    } else {
        "/static/logo-light.svg"
    };
    format!(
        "<a class=\"brandlock\" href=\"/\"><img class=\"mark\" src=\"{src}\" alt=\"δθρ SOLOB+\" width=\"72\" height=\"44\"><span class=\"wm\">SOLOB<b>+</b></span></a>"
    )
}

fn logout(csrf: &str) -> String {
    if csrf.is_empty() {
        String::new()
    } else {
        format!(
            "<form method=\"post\" action=\"/logout\"><input type=\"hidden\" name=\"csrf\" value=\"{}\"><button type=\"submit\" class=\"btn sm ghost\">Sortir</button></form>",
            esc(csrf)
        )
    }
}

pub fn render(d: &Doc) -> String {
    let role = d.user.map(|u| u.role.as_str()).unwrap_or("");
    let (mut theme, accent) = theme_accent(role);
    if d.user.is_none() {
        theme = "day";
    }
    if d.login {
        theme = "day";
    }
    let current = current_href(d);
    let intro = if d.intro {
        "<div id=\"intro\" hidden></div>"
    } else {
        ""
    };
    let scripts = if d.intro {
        "<script src=\"/static/logo_paths.js\" defer></script><script src=\"/static/logo.js\" defer></script><script src=\"/static/intro.js\" defer></script>"
    } else {
        ""
    };
    let body = if d.login {
        d.main.to_string()
    } else if let Some(u) = d.user {
        let items = menu_for(&u.role);
        let nav: String = items
            .iter()
            .map(|m| {
                format!(
                    "<a class=\"nav{}\" href=\"{}\">{}<span>{}</span></a>",
                    on(m.href, &current),
                    m.href,
                    ic(m.icon),
                    esc(m.label)
                )
            })
            .collect();
        let night = theme == "night";
        let theme_label = if night { "Thème Nuit" } else { "Thème Jour" };
        let crumb = format!("{} / <b>{}</b>", space_name(&u.role), esc(d.title));
        format!(
            "<div class=\"shell\"><aside class=\"side\">{brand}\
<div class=\"grp\">{role_label}</div>{nav}\
<div class=\"me\"><span class=\"avatar\">{ini}</span><div><div class=\"n\">{name}</div><div class=\"r\">{role}</div></div></div>\
</aside><div class=\"main\"><div class=\"top\"><div class=\"crumb\">{crumb}</div><span class=\"sp\"></span>\
<form class=\"search\" method=\"get\" action=\"/search\">{ic}<span>Rechercher…</span></form>\
<span class=\"pill ac\">{theme_label}</span><span class=\"avatar\">{ini}</span>{logout}</div>\
<div class=\"page\" id=\"contenu\">{main}<div class=\"rule-note\">{shield}<span><b>L'IA propose, les règles décident, un humain valide.</b> Chaque action est inscrite dans l'historique d'audit.</span></div></div></div></div>",
            brand = brand(night),
            role_label = esc(role_label(&u.role)),
            nav = nav,
            ini = esc(&initials(&crate::present::clean(&u.full_name))),
            name = crate::present::esc_clean(&u.full_name),
            role = esc(crate::present::role_fr(&u.role)),
            crumb = crumb,
            ic = ic("search"),
            theme_label = theme_label,
            logout = logout(d.csrf),
            main = d.main,
            shield = ic("shield"),
        )
    } else {
        let links = [
            ("/", "Accueil", "maison"),
            ("/core", "Pour les entreprises", "core"),
            ("/staffing", "Pour les talents", "staffing"),
            ("/school", "School", "school"),
        ];
        let nav: String = links
            .iter()
            .map(|(href, label, key)| {
                let cur = if *key == d.pole { " class=\"on\"" } else { "" };
                format!("<a href=\"{href}\"{cur}>{}</a>", esc(label))
            })
            .collect();
        format!(
            "<a class=\"skip-link\" href=\"#contenu\">Aller au contenu</a>\
<header class=\"pub-nav\">{brand}<div class=\"links\">{nav}</div><span class=\"sp\"></span>\
<a class=\"btn\" href=\"/login\">Connexion</a><a class=\"btn primary\" href=\"/contact\">Commencer</a></header>\
<main id=\"contenu\">{main}</main>\
<footer class=\"foot\"><span>© SOLOB+</span><a href=\"/confidentialite\">Confidentialité</a><a href=\"/contact\">Contact</a><span class=\"sp\"></span><span>Aucun prix n'est publié ici.</span></footer>",
            brand = brand(false),
            nav = nav,
            main = d.main,
        )
    };
    format!(
        "<!doctype html><html lang=\"fr\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\
<meta name=\"theme-color\" content=\"#0F172A\"><link rel=\"icon\" href=\"/static/logo-dark.svg\" type=\"image/svg+xml\">\
<title>{}</title>{extra}<link rel=\"stylesheet\" href=\"/static/site.css\"></head>\
<body data-theme=\"{theme}\" data-accent=\"{accent}\">{intro}{body}{scripts}</body></html>",
        esc(d.title),
        extra = d.head_extra,
        theme = theme,
        accent = accent,
        intro = intro,
        body = body,
        scripts = scripts,
    )
}

fn role_label(role: &str) -> &'static str {
    match role {
        "org_client" => "Client entreprise",
        "contributor" => "Talent",
        "student" => "Étudiant School",
        "teacher" => "Enseignant School",
        "operator" => "Flux et approbations",
        "commercial" => "Ventes",
        "recruiter" => "Staffing et RH",
        "project_lead" => "Chef de projet",
        "finance" => "Comptabilité et Finance",
        "support_agent" => "Support et achats",
        "buyer" => "Achats",
        "reviewer" => "Relecture",
        "admin" => "Administration",
        _ => "Compte",
    }
}

pub fn login_document(error: Option<&str>) -> String {
    let err = error
        .map(|m| format!("<p class=\"err\" role=\"alert\">{}</p>", esc(m)))
        .unwrap_or_default();
    let main = format!(
        "<div class=\"login\"><div class=\"l\"><div><img src=\"/static/logo-dark.svg\" alt=\"SOLOB+\" width=\"300\" height=\"220\"></div>\
<div><h2>Chaque profil arrive directement sur son propre espace.</h2>\
<p class=\"muted\">Les menus ne montrent que ce que le rôle peut ouvrir.</p></div>\
<div class=\"faint\">Aucun paiement réel n'est lancé depuis cette page.</div></div>\
<div class=\"r\"><form method=\"post\" action=\"/login\"><h1>Connexion</h1><p class=\"muted\">Heureux de te revoir.</p>{err}\
<div class=\"fld\"><label>Adresse e-mail</label><input name=\"email\" type=\"email\" required autocomplete=\"username\"></div>\
<div class=\"fld\"><label>Mot de passe</label><input name=\"password\" type=\"password\" required autocomplete=\"current-password\"></div>\
<button class=\"btn primary lg\" type=\"submit\">Se connecter</button></form></div></div>"
    );
    render(&Doc {
        title: "Connexion — SOLOB+",
        pole: "login",
        csrf: "",
        user: None,
        main: &main,
        head_extra: "",
        intro: false,
        login: true,
    })
}

/// Barre d'étapes. `done` = nombre d'étapes terminées (0…labels.len()).
pub fn steps(labels: &[(&str, &str)], done: usize) -> String {
    let mut html = String::from("<div class=\"steps\">");
    for (i, (name, state)) in labels.iter().enumerate() {
        let cls = if i < done {
            "done"
        } else if i == done {
            "cur"
        } else {
            ""
        };
        html.push_str(&format!(
            "<div class=\"step {cls}\"><i></i><b>{}</b>{}</div>",
            esc(name),
            esc(state)
        ));
    }
    html.push_str("</div>");
    html
}

pub fn allowed(role: &str, href: &str) -> bool {
    menu_for(role).iter().any(|m| m.href == href)
        || href == home_for(role)
        || href == "/account"
        || href == "/notifications"
        || href == "/search"
        || href == "/logout"
}

#[cfg(test)]
mod tests {
    use super::*;

    fn user(role: &str) -> AuthUser {
        AuthUser {
            id: "u".into(),
            email: "a@b.c".into(),
            full_name: "Awa K".into(),
            role: role.into(),
            pillar: crate::rbac::pillar_for_role(role).into(),
            preferred_ui_lang: "fr".into(),
            country_code: "BJ".into(),
            is_active: true,
        }
    }

    #[test]
    fn signed_in_menu_has_no_login_and_no_foreign_admin() {
        let u = user("contributor");
        let html = render(&Doc {
            title: "Hub",
            pole: "business",
            csrf: "tok",
            user: Some(&u),
            main: "<p>ok</p>",
            head_extra: "",
            intro: false,
            login: false,
        });
        assert!(html.contains("data-theme=\"day\""));
        assert!(html.contains("data-accent=\"violet\""));
        assert!(html.contains("href=\"/talent\""));
        assert!(html.contains("href=\"/school\""));
        assert!(!html.contains("href=\"/login\""));
        assert!(!html.contains("href=\"/admin\""));
        assert!(!html.contains("href=\"/finance\""));
        assert!(html.contains("Sortir"));
    }

    #[test]
    fn public_home_can_show_the_intro_once() {
        let html = render(&Doc {
            title: "SOLOB+",
            pole: "maison",
            csrf: "",
            user: None,
            main: "<p>accueil</p>",
            head_extra: "",
            intro: true,
            login: false,
        });
        assert!(html.contains("id=\"intro\""));
        assert!(html.contains("/static/intro.js"));
        assert!(html.contains("href=\"/login\""));
        assert!(html.contains("data-theme=\"day\""));
    }

    #[test]
    fn homes_differ_by_role() {
        assert_eq!(home_for("student"), "/school");
        assert_eq!(home_for("teacher"), "/school");
        assert_eq!(home_for("org_client"), "/client");
        assert_eq!(home_for("contributor"), "/talent");
        assert_eq!(home_for("finance"), "/finance");
        assert_eq!(home_for("commercial"), "/ventes");
        assert_eq!(home_for("recruiter"), "/staffing/approbations");
        assert_eq!(home_for("admin"), "/commande");
        assert_eq!(home_for("operator"), "/flux");
        assert!(allowed("student", "/school"));
        assert!(!allowed("student", "/admin"));
        assert!(!allowed("reviewer", "/finance"));
        assert!(!allowed("operator", "/admin"));
        assert!(allowed("admin", "/admin"));
    }
}

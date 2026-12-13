//! Fictional records for the synthetic demo. Idempotent. Never runs in production.
//! Every name is marked as a demonstration. Amounts are illustrative USD cents.
use sqlx::PgPool;

pub async fn seed(pool: &PgPool) -> Result<(), sqlx::Error> {
    let mut tx = crate::db::staff_tx(pool).await?;
    exec(&mut tx, SEED).await?;
    if present(&mut tx, "public.school_exercises").await? {
        exec(&mut tx, SCHOOL).await?;
    }
    if present(&mut tx, "public.talent_journeys").await? {
        // The journey policy accepts app.staff = 'on'. The rest of the seed uses '1'.
        staff_on(&mut tx).await?;
        exec(&mut tx, JOURNEY).await?;
    }
    exec(&mut tx, ENRICH).await?;
    if present(&mut tx, "public.ai_review_items").await? {
        exec(&mut tx, REVIEW).await?;
    }
    tx.commit().await?;
    Ok(())
}

async fn exec(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    sql: &str,
) -> Result<(), sqlx::Error> {
    for stmt in sql.split(';') {
        let stmt = stmt.trim();
        if stmt.is_empty() {
            continue;
        }
        sqlx::query(stmt).execute(&mut **tx).await?;
    }
    Ok(())
}

async fn present(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    name: &str,
) -> Result<bool, sqlx::Error> {
    sqlx::query_scalar("SELECT to_regclass($1::text) IS NOT NULL")
        .bind(name)
        .fetch_one(&mut **tx)
        .await
}

async fn staff_on(tx: &mut sqlx::Transaction<'_, sqlx::Postgres>) -> Result<(), sqlx::Error> {
    sqlx::query("SELECT set_config('app.staff', 'on', true)")
        .execute(&mut **tx)
        .await?;
    Ok(())
}

const SEED: &str = r#"
INSERT INTO organizations (id, owner_user_id, name, country, industry, contact_email, billing_currency, verified)
SELECT 'org_demo_a', id, 'Entreprise Démo A', 'BJ', 'Démonstration', 'client.waxangari@synthetic.solob.local', 'USD', FALSE
FROM users WHERE email = 'client.waxangari@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

INSERT INTO business_projects (
  id, organization_id, client_user_id, title, service_mode, service_category, status,
  description, deliverables_spec, acceptance_criteria, target_languages_json,
  amount_minor, estimated_amount_minor, currency
)
SELECT 'prj_demo_juridique', 'org_demo_a', u.id, 'Annotation de documents juridiques',
  'MANAGED_PROJECT', 'AFRICAN_LANG_TRANSCRIPTION_ANNOTATION', 'QA_REVIEW',
  '[SYNTHETIC] Projet de démonstration. Lot 2 sur 3, contrôle qualité.',
  '[SYNTHETIC] Transcriptions horodatées.',
  '[SYNTHETIC] Relecture par une autre personne.',
  '["fon"]'::jsonb, 840000, 840000, 'USD'
FROM users u WHERE u.email = 'client.waxangari@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

INSERT INTO business_tasks (
  id, project_id, assigned_contributor_id, title, instructions, language_code,
  status, amount_minor, currency, created_by_user_id
)
SELECT 'tsk_demo_fon', 'prj_demo_juridique', t.id, 'Annotation de textes en fon',
  '[SYNTHETIC] Mission de démonstration. Environ 2 h par lot.', 'fon', 'OPEN', 18450, 'USD', c.id
FROM users t, users c
WHERE t.email = 'talent.fifame@synthetic.solob.local'
  AND c.email = 'client.waxangari@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

INSERT INTO public_inquiries (
  id, kind, service, full_name, email, organization, message, origin, country, volume_text, languages, skills
) VALUES
('inq_demo_remise', 'quote', 'core', 'Entreprise Démo A', 'demo.remise@synthetic.solob.local', 'Entreprise Démo A',
 '[SYNTHETIC] Demande de remise de 12 % sur le devis DV-0142.', 'closer', 'BJ', '3000 tâches', 'français', ''),
('inq_demo_hire', 'talent', 'staffing', 'Talent Démo 12', 'demo.hire@synthetic.solob.local', 'Cotonou',
 '[SYNTHETIC] Candidature de démonstration pour l''annotation juridique.', 'talent', 'BJ', '', 'français, fon', 'annotation'),
('inq_demo_cand', 'talent', 'staffing', 'Candidat Démo 21', 'demo.cand21@synthetic.solob.local', 'Cotonou',
 '[SYNTHETIC] Candidature de démonstration, test à 87 %.', 'talent', 'BJ', '', 'français, fon', 'annotation')
ON CONFLICT (id) DO NOTHING;

INSERT INTO workflow_runs (
  id, definition_key, definition_version, subject_type, subject_id, status, current_step, context, idempotency_key
) VALUES
('flw_demo_remise', 'business_sales_quote', 1, 'public_inquiry', 'inq_demo_remise', 'waiting_human', 'human_review',
 '{"title":"Remise de 12 % sur le devis DV-0142","summary":"Le client Entreprise Démo A demande une remise de 12 % sur un lot d''annotation. Démonstration.","ai":"Remise dans le plafond de 15 %. Je propose d''approuver. Démonstration.","confidence":94,"risk":"Faible","amount_minor":840000,"kind":"Devis","by":"Commercial Démo","rules":[{"ok":true,"text":"R-12 · Remise ≤ 15 % du tarif catalogue"},{"ok":true,"text":"R-07 · Marge brute au-dessus du seuil"},{"ok":false,"text":"R-21 · Montant élevé : validation humaine obligatoire"}]}'::jsonb,
 'demo:remise'),
('flw_demo_pay', 'finance_document', 1, 'finance_document', 'fin_demo_pay', 'waiting_human', 'finance_amount',
 '{"title":"Paiement du lot talents — semaine 50","summary":"Lot de démonstration pour 24 contributeurs.","ai":"Un écart de démonstration est signalé. Je propose d''approuver après correction.","confidence":88,"risk":"Moyen","amount_minor":1265000,"kind":"Paiement","by":"Comptable Démo","rules":[{"ok":true,"text":"R-30 · Tâches relues"},{"ok":false,"text":"R-33 · 1 écart à corriger"}]}'::jsonb,
 'demo:pay'),
('flw_demo_hire', 'staffing_language_mission', 1, 'public_inquiry', 'inq_demo_hire', 'waiting_human', 'human_review',
 '{"title":"Embauche — Talent Démo 12","summary":"Candidature de démonstration.","ai":"Profil cohérent avec la mission. Je propose d''activer le compte.","confidence":91,"risk":"Faible","kind":"Embauche","by":"Recruteuse Démo","language_code":"fon","language_verified":true,"score_percent":87,"rules":[{"ok":true,"text":"R-40 · Test au-dessus du seuil"},{"ok":true,"text":"R-42 · Aucun conflit déclaré"}]}'::jsonb,
 'demo:hire'),
('flw_demo_po', 'purchase_request', 1, 'purchase_request', 'pur_demo_po', 'waiting_human', 'human_review',
 '{"title":"Bon de commande — licences d''outils internes","summary":"Renouvellement de démonstration.","ai":"Fournisseur déjà référencé. Je propose d''approuver.","confidence":86,"risk":"Faible","amount_minor":235000,"kind":"Achat","by":"Agent Démo","rules":[{"ok":true,"text":"R-50 · Fournisseur référencé"},{"ok":true,"text":"R-52 · Budget disponible"}]}'::jsonb,
 'demo:po'),
('flw_demo_deal_b', 'business_sales_quote', 1, 'public_inquiry', 'inq_demo_deal_b', 'running', 'draft',
 '{"title":"Données vocales — fon","amount_minor":2280000,"stage":"proposition"}'::jsonb, 'demo:deal_b'),
('flw_demo_deal_f', 'business_sales_quote', 1, 'public_inquiry', 'inq_demo_deal_f', 'completed', 'sent',
 '{"title":"Pilote 2 semaines","amount_minor":420000,"stage":"gagne"}'::jsonb, 'demo:deal_f')
ON CONFLICT (id) DO NOTHING;

INSERT INTO human_tasks (id, instance_id, step, status) VALUES
('apr_demo_remise', 'flw_demo_remise', 'human_review', 'pending'),
('apr_demo_pay', 'flw_demo_pay', 'finance_amount', 'pending'),
('apr_demo_hire', 'flw_demo_hire', 'human_review', 'pending'),
('apr_demo_po', 'flw_demo_po', 'human_review', 'pending')
ON CONFLICT (id) DO NOTHING;

INSERT INTO step_runs (instance_id, step, event_type, actor_role, payload) 
SELECT 'flw_demo_remise', 'human_review', 'ai_proposal', 'ia', '{"note":"Proposition générée par l''IA"}'::jsonb
WHERE NOT EXISTS (SELECT 1 FROM step_runs WHERE instance_id = 'flw_demo_remise' AND event_type = 'ai_proposal');

INSERT INTO crm_accounts (id, name, country) VALUES
('crm_demo_a', 'Entreprise Démo A', 'BJ'),
('crm_demo_b', 'Entreprise Démo B', 'BJ'),
('crm_demo_f', 'Entreprise Démo F', 'BJ')
ON CONFLICT (id) DO NOTHING;

INSERT INTO crm_contacts (id, account_id, full_name, email) VALUES
('ctc_demo_a', 'crm_demo_a', 'Responsable achats Démo', 'demo.a@synthetic.solob.local'),
('ctc_demo_b', 'crm_demo_b', 'Contact Démo B', 'demo.b@synthetic.solob.local'),
('ctc_demo_f', 'crm_demo_f', 'Contact Démo F', 'demo.f@synthetic.solob.local')
ON CONFLICT (id) DO NOTHING;

INSERT INTO crm_opportunities (id, account_id, contact_id, instance_id, title, stage) VALUES
('opp_demo_a', 'crm_demo_a', 'ctc_demo_a', 'flw_demo_remise', 'Lot annotation 3 000 tâches', 'qualifie'),
('opp_demo_b', 'crm_demo_b', 'ctc_demo_b', 'flw_demo_deal_b', 'Données vocales — fon', 'proposition'),
('opp_demo_f', 'crm_demo_f', 'ctc_demo_f', 'flw_demo_deal_f', 'Pilote 2 semaines', 'gagne')
ON CONFLICT (id) DO NOTHING;

INSERT INTO finance_documents (id, kind, source_text, submitted_by, status, extracted, instance_id)
SELECT 'fin_demo_pay', 'payable', '[SYNTHETIC] Lot talents semaine 50. montant_cents: 1265000', u.id, 'open',
 '{"lines":[["Tâches validées",1269500],["Correction doublon",-4500]],"note":"1 écart de démonstration"}'::jsonb,
 'flw_demo_pay'
FROM users u WHERE u.email = 'finance.aya@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

INSERT INTO support_tickets (id, submitted_by, source_text, status)
SELECT 'tkt_demo_0381', u.id, '[SYNTHETIC] Retard de livraison sur un lot. Entreprise Démo B. Priorité haute.', 'open'
FROM users u WHERE u.email = 'support.mawuli@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

INSERT INTO purchase_requests (id, submitted_by, source_text, status, instance_id)
SELECT 'pur_demo_po', u.id, '[SYNTHETIC] Licences d''outils internes. Fournisseur Démo X.', 'open', 'flw_demo_po'
FROM users u WHERE u.email = 'achats.ama@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

INSERT INTO purchase_orders (id, request_id, instance_id, supplier, amount_minor, currency, reference, status)
SELECT 'po_demo_0071', 'pur_demo_po', 'flw_demo_po', 'Fournisseur Démo X', 235000, 'USD', 'BC-0071', 'À approuver'
WHERE EXISTS (SELECT 1 FROM purchase_requests WHERE id = 'pur_demo_po')
ON CONFLICT (id) DO NOTHING;
"#;

const SCHOOL: &str = r#"
INSERT INTO school_exercises (
  id, creator_user_id, title, difficulty, questions_json, marking_criteria_json, max_score, ai_mode
)
SELECT 'ex_demo_algo', u.id, 'Algorithmique', 'INTERMEDIATE', '[]'::jsonb, '[]'::jsonb, 20, 'MOCK_DEMO'
FROM users u WHERE u.email = 'teacher.mensah@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

INSERT INTO school_exercises (
  id, creator_user_id, title, difficulty, questions_json, marking_criteria_json, max_score, ai_mode
)
SELECT 'ex_demo_stats', u.id, 'Statistiques', 'INTERMEDIATE', '[]'::jsonb, '[]'::jsonb, 20, 'MOCK_DEMO'
FROM users u WHERE u.email = 'teacher.mensah@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

INSERT INTO school_learning_activities (
  id, user_id, activity_type, summary, duration_seconds, progress_delta, metadata_json
)
SELECT 'act_demo_algo', u.id, 'COURSE', '[SYNTHETIC] Algorithmique — module 6 / 10', 0, 60, '{"progress":60}'::jsonb
FROM users u WHERE u.email = 'student.amina@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

INSERT INTO school_learning_activities (
  id, user_id, activity_type, summary, duration_seconds, progress_delta, metadata_json
)
SELECT 'act_demo_stats', u.id, 'COURSE', '[SYNTHETIC] Statistiques — module 7 / 9', 0, 78, '{"progress":78}'::jsonb
FROM users u WHERE u.email = 'student.amina@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

INSERT INTO school_exercise_submissions (
  id, exercise_id, student_user_id, answers_json, score, max_score, percentage,
  corrections_json, overall_feedback, uncertainty_note, ai_mode
)
SELECT 'sub_demo_stats', 'ex_demo_stats', u.id, '[]'::jsonb, 13, 20, 65,
 '[]'::jsonb, '[SYNTHETIC] Copie de démonstration, pré-corrigée.', 'Démonstration.', 'MOCK_DEMO'
FROM users u
WHERE u.email = 'student.amina@synthetic.solob.local'
  AND EXISTS (SELECT 1 FROM school_exercises WHERE id = 'ex_demo_stats')
ON CONFLICT (id) DO NOTHING;
"#;

const JOURNEY: &str = r#"
INSERT INTO talent_journeys (user_id, skills)
SELECT id, 'annotation texte'
FROM users WHERE email = 'talent.fifame@synthetic.solob.local'
ON CONFLICT (user_id) DO NOTHING;

UPDATE talent_journeys SET test_score = NULL
WHERE test_score = 12 AND test_passed_at IS NULL
  AND user_id IN (SELECT id FROM users WHERE email = 'talent.fifame@synthetic.solob.local');
"#;

const ENRICH: &str = r#"
UPDATE workflow_runs SET created_at = now() - interval '0 days' WHERE id = 'flw_demo_remise';
UPDATE workflow_runs SET created_at = now() - interval '1 day' WHERE id = 'flw_demo_pay';
UPDATE workflow_runs SET created_at = now() - interval '2 days' WHERE id = 'flw_demo_hire';
UPDATE workflow_runs SET created_at = now() - interval '3 days' WHERE id = 'flw_demo_po';
UPDATE workflow_runs SET created_at = now() - interval '4 days' WHERE id = 'flw_demo_deal_b';
UPDATE workflow_runs SET created_at = now() - interval '5 days' WHERE id = 'flw_demo_deal_f';

UPDATE workflow_runs SET context = '{"ref":"APR-0142","title":"Remise de 12 % sur le devis DV-0142","summary":"Entreprise Démo A demande une remise de 12 % sur un lot d''annotation de 3 000 tâches.","ai":"Remise dans le plafond de 15 %. Marge restante estimée à 31 %, au-dessus du seuil de 25 %. Je propose d''approuver.","confidence":94,"risk":"Faible","amount_minor":840000,"kind":"Devis","by":"Commercial Démo","stage":"negociation","rules":[{"ok":true,"text":"R-12 · Remise inférieure ou égale à 15 % du tarif"},{"ok":true,"text":"R-07 · Marge brute au-dessus du seuil"},{"ok":false,"text":"R-21 · Montant élevé : validation humaine obligatoire"}],"audit":[{"text":"Proposition générée par l''IA","when":"il y a 12 min","ai":true},{"text":"Règles évaluées","when":"il y a 12 min","ai":false},{"text":"Demande créée par Commercial Démo","when":"il y a 35 min","ai":false}]}'::jsonb WHERE id = 'flw_demo_remise';

UPDATE workflow_runs SET context = '{"ref":"PAY-3101","title":"Paiement du lot talents — semaine 50","summary":"Lot de 24 paiements pour les tâches validées de la semaine 50.","ai":"23 paiements conformes. 1 écart détecté (tâches comptées en double). Je propose d''approuver le lot après correction.","confidence":88,"risk":"Moyen","amount_minor":1265000,"kind":"Paiement","by":"Comptable Démo","rules":[{"ok":true,"text":"R-30 · Tâches relues"},{"ok":false,"text":"R-33 · 1 écart à corriger"}],"audit":[{"text":"Contrôle de l''IA","when":"il y a 20 min","ai":true},{"text":"Lot ouvert par Comptable Démo","when":"il y a 1 h","ai":false}]}'::jsonb WHERE id = 'flw_demo_pay';

UPDATE workflow_runs SET context = '{"ref":"APR-0144","title":"Embauche — Talent Démo 12","summary":"Candidature pour l''annotation juridique. Test à 87 %.","ai":"Profil cohérent avec la mission. Je propose d''activer le compte.","confidence":91,"risk":"Faible","kind":"Embauche","by":"Recruteuse Démo","language_code":"fon","language_verified":true,"score_percent":87,"name":"Talent Démo 12","mission":"Annotation texte — fon / français","stage_label":"Entretien","rules":[{"ok":true,"text":"R-40 · Test au-dessus du seuil"},{"ok":true,"text":"R-42 · Aucun conflit déclaré"}],"audit":[{"text":"Présélection proposée","when":"il y a 1 h","ai":true}]}'::jsonb WHERE id = 'flw_demo_hire';

UPDATE workflow_runs SET context = '{"ref":"BC-0071","title":"Bon de commande — licences d''outils internes","summary":"Renouvellement de licences pour l''équipe interne.","ai":"Fournisseur déjà référencé. Je propose d''approuver.","confidence":86,"risk":"Faible","amount_minor":235000,"kind":"Achat","by":"Agent Démo","rules":[{"ok":true,"text":"R-50 · Fournisseur référencé"},{"ok":true,"text":"R-52 · Budget disponible"}],"audit":[{"text":"Demande enregistrée","when":"hier","ai":false}]}'::jsonb WHERE id = 'flw_demo_po';

UPDATE workflow_runs SET context = '{"ref":"DV-0140","title":"Données vocales — fon","summary":"Opportunité Entreprise Démo B.","ai":"Envoyer le devis détaillé cette semaine.","confidence":82,"risk":"Faible","amount_minor":2280000,"kind":"Devis","by":"Commercial Démo","stage":"proposition","party":"Entreprise Démo B"}'::jsonb WHERE id = 'flw_demo_deal_b';

UPDATE workflow_runs SET context = '{"ref":"DV-0139","title":"Pilote 2 semaines","summary":"Opportunité gagnée, Entreprise Démo F.","ai":"Dossier clos. Le devis a été accepté.","confidence":96,"risk":"Faible","amount_minor":420000,"kind":"Devis","by":"Commercial Démo","stage":"gagne","party":"Entreprise Démo F"}'::jsonb WHERE id = 'flw_demo_deal_f';

UPDATE finance_documents SET source_text = 'Lot talents, semaine 50',
  extracted = '{"title":"Lot talents · semaine 50","ref":"PAY-3101","who":"24 talents","lines":[["Tâches validées (24 talents)",1269500],["Correction doublon",-4500]],"note":"1 écart (doublon de tâches)","ai":"warn"}'::jsonb
WHERE id = 'fin_demo_pay';

INSERT INTO finance_documents (id, kind, source_text, submitted_by, status, extracted)
SELECT 'fin_demo_fac_a', 'receivable', 'Facture Entreprise Démo A', u.id, 'open',
 '{"title":"Facture · Entreprise Démo A","ref":"FAC-2208","who":"Entreprise Démo A","lines":[["Annotation, 3 000 tâches",954500],["Remise 12 %",-114500]],"note":"Conforme au devis DV-0142","ai":"ok"}'::jsonb
FROM users u WHERE u.email = 'finance.aya@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

INSERT INTO finance_documents (id, kind, source_text, submitted_by, status, extracted)
SELECT 'fin_demo_fac_f', 'receivable', 'Facture Entreprise Démo F', u.id, 'open',
 '{"title":"Facture · Entreprise Démo F","ref":"FAC-2209","who":"Entreprise Démo F","lines":[["Pilote 2 semaines",420000]],"note":"Conforme au devis DV-0139","ai":"ok"}'::jsonb
FROM users u WHERE u.email = 'finance.aya@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

UPDATE support_tickets SET source_text = 'TK-0381 — Retard de livraison sur un lot. Entreprise Démo B. Priorité haute.'
WHERE id = 'tkt_demo_0381';

INSERT INTO support_tickets (id, submitted_by, source_text, status)
SELECT 'tkt_demo_0380', u.id, 'TK-0380 — Accès au portail client. Entreprise Démo A. Priorité moyenne.', 'open'
FROM users u WHERE u.email = 'support.mawuli@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

INSERT INTO support_tickets (id, submitted_by, source_text, status)
SELECT 'tkt_demo_0375', u.id, 'TK-0375 — Export des données annotées. Entreprise Démo D. Priorité basse.', 'closed'
FROM users u WHERE u.email = 'support.mawuli@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

UPDATE purchase_requests SET source_text = 'BC-0071 — Licences d''outils internes. Fournisseur Démo X.'
WHERE id = 'pur_demo_po';

INSERT INTO public_inquiries (id, kind, service, full_name, email, organization, message, origin, country, volume_text, languages, skills)
VALUES
('inq_demo_q139', 'quote', 'core', 'Entreprise Démo F', 'demo.f@synthetic.solob.local', 'Entreprise Démo F',
 'DV-0139 | Pilote 2 semaines | 4200 | Accepté', 'closer', 'BJ', '', 'français', ''),
('inq_demo_q142', 'quote', 'core', 'Entreprise Démo A', 'demo.a@synthetic.solob.local', 'Entreprise Démo A',
 'DV-0142 | Lot annotation 3 000 tâches | 8400 | À valider', 'closer', 'BJ', '3000 tâches', 'français', ''),
('inq_demo_c22', 'talent', 'staffing', 'Candidat Démo 22', 'demo.c22@synthetic.solob.local', 'Cotonou',
 'Candidature de démonstration, relecture juridique, test à 92 %.', 'talent', 'BJ', '', 'français', 'relecture')
ON CONFLICT (id) DO NOTHING;

UPDATE public_inquiries SET message = 'DV-0142 | Lot annotation 3 000 tâches | 8400 | À valider', organization = 'Entreprise Démo A' WHERE id = 'inq_demo_remise';

UPDATE school_learning_activities SET summary = 'Algorithmique · Module 6 / 10 · 60 %' WHERE id = 'act_demo_algo';
UPDATE school_learning_activities SET summary = 'Statistiques · Module 7 / 9 · 78 %' WHERE id = 'act_demo_stats';
UPDATE school_exercise_submissions SET overall_feedback = 'Copie pré-corrigée. À valider par l''enseignant.' WHERE id = 'sub_demo_stats';

INSERT INTO school_learning_activities (id, user_id, activity_type, summary, duration_seconds, progress_delta, metadata_json)
SELECT 'act_demo_net', u.id, 'COURSE', 'Réseaux et infrastructures · Module 4 / 8 · 50 %', 0, 50, '{}'::jsonb
FROM users u WHERE u.email = 'student.amina@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;

INSERT INTO school_learning_activities (id, user_id, activity_type, summary, duration_seconds, progress_delta, metadata_json)
SELECT 'act_demo_en', u.id, 'COURSE', 'Anglais technique · Module 2 / 6 · 33 %', 0, 33, '{}'::jsonb
FROM users u WHERE u.email = 'student.amina@synthetic.solob.local'
ON CONFLICT (id) DO NOTHING;
"#;

const REVIEW: &str = r#"
INSERT INTO ai_reviewer_profiles (user_id, languages, is_active)
SELECT id, ARRAY['fr','fon'], TRUE FROM users WHERE email = 'reviewer.kossi@synthetic.solob.local'
ON CONFLICT (user_id) DO NOTHING;

INSERT INTO ai_review_items (item_id, kind, language, source_ref, payload, status) VALUES
('rev_demo_q1', 'question', 'fr', 'demo:arbres', '{"title":"Arbres binaires — question 3","question":"Combien de fils maximum a un nœud ?"}'::jsonb, 'pending'),
('rev_demo_q2', 'explanation', 'fr', 'demo:infixe', '{"title":"Parcours infixe","explanation":"Gauche, nœud, droite."}'::jsonb, 'pending'),
('rev_demo_q3', 'correction', 'fon', 'demo:annotation', '{"title":"Annotation fon — extrait 12","correction":"À relire."}'::jsonb, 'in_review')
ON CONFLICT (item_id) DO NOTHING;
"#;

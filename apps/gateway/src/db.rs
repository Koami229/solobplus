//! Applies the existing SQL migrations (db/migrations/*.sql, unchanged) with the same
//! bookkeeping as the TS app: schema_migrations.version = file name. Serialized by an advisory lock.
use sqlx::PgPool;

pub const MIGRATIONS: &[(&str, &str)] = &[
    (
        "001_initial_schema.sql",
        include_str!("../../../db/migrations/001_initial_schema.sql"),
    ),
    (
        "002_security_hardening.sql",
        include_str!("../../../db/migrations/002_security_hardening.sql"),
    ),
    (
        "003_bootstrap_singleton.sql",
        include_str!("../../../db/migrations/003_bootstrap_singleton.sql"),
    ),
    (
        "004_public_inquiries.sql",
        include_str!("../../../db/migrations/004_public_inquiries.sql"),
    ),
    (
        "012_flow_engine.sql",
        include_str!("../../../db/migrations/012_flow_engine.sql"),
    ),
    (
        "013_staffing_finance_access.sql",
        include_str!("../../../db/migrations/013_staffing_finance_access.sql"),
    ),
    (
        "014_sales_flow.sql",
        include_str!("../../../db/migrations/014_sales_flow.sql"),
    ),
    (
        "015_architecture_names.sql",
        include_str!("../../../db/migrations/015_architecture_names.sql"),
    ),
    (
        "016_org_rls_roles.sql",
        include_str!("../../../db/migrations/016_org_rls_roles.sql"),
    ),
    (
        "017_ai_calls.sql",
        include_str!("../../../db/migrations/017_ai_calls.sql"),
    ),
    (
        "018_force_rls_runtime_roles.sql",
        include_str!("../../../db/migrations/018_force_rls_runtime_roles.sql"),
    ),
    (
        "019_flow_amount_revisions.sql",
        include_str!("../../../db/migrations/019_flow_amount_revisions.sql"),
    ),
    (
        "020_audit_append_only.sql",
        include_str!("../../../db/migrations/020_audit_append_only.sql"),
    ),
    (
        "021_sales_crm.sql",
        include_str!("../../../db/migrations/021_sales_crm.sql"),
    ),
    (
        "022_staffing_complete.sql",
        include_str!("../../../db/migrations/022_staffing_complete.sql"),
    ),
    (
        "023_finance_flows.sql",
        include_str!("../../../db/migrations/023_finance_flows.sql"),
    ),
    (
        "024_support_purchasing.sql",
        include_str!("../../../db/migrations/024_support_purchasing.sql"),
    ),
    (
        "025_org_isolation.sql",
        include_str!("../../../db/migrations/025_org_isolation.sql"),
    ),
    (
        "026_notifications.sql",
        include_str!("../../../db/migrations/026_notifications.sql"),
    ),
    (
        "027_architecture_roles.sql",
        include_str!("../../../db/migrations/027_architecture_roles.sql"),
    ),
];

async fn migrator(conn: &mut sqlx::PgConnection) -> Result<(), sqlx::Error> {
    let ready: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'solob_migrator')",
    )
    .fetch_one(&mut *conn)
    .await
    .unwrap_or(false);
    if !ready {
        return Ok(());
    }
    // PostgreSQL 15+ does not grant CREATE on schema public. Later migrations run as this role.
    sqlx::query("GRANT USAGE, CREATE ON SCHEMA public TO solob_migrator")
        .execute(&mut *conn)
        .await?;
    sqlx::query("SET ROLE solob_migrator")
        .execute(&mut *conn)
        .await?;
    sqlx::query("SELECT set_config('app.staff', '1', false)")
        .execute(&mut *conn)
        .await?;
    Ok(())
}

pub async fn migrate(pool: &PgPool) -> Result<Vec<String>, sqlx::Error> {
    let mut conn = pool.acquire().await?;
    sqlx::query("SELECT pg_advisory_lock(hashtext('solob_plus_migrations'))")
        .execute(&mut *conn)
        .await?;
    let result = async {
        let mut applied = vec![];
        // 018 transfers ownership. It has to run as the login user who still owns the tables.
        // Everything after it runs as solob_migrator.
        let has_book: bool = sqlx::query_scalar("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
            .fetch_one(&mut *conn).await.unwrap_or(false);
        let pending_owner_transfer = if !has_book { true } else {
            let applied: bool = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM schema_migrations WHERE version = '018_force_rls_runtime_roles.sql')")
                .fetch_one(&mut *conn).await.unwrap_or(false);
            !applied
        };
        if !pending_owner_transfer { migrator(&mut conn).await?; }
        for (name, sql) in MIGRATIONS {
            let exists: bool = sqlx::query_scalar(
                "SELECT to_regclass('public.schema_migrations') IS NOT NULL AND EXISTS (SELECT 1 FROM schema_migrations WHERE version = $1)")
                .bind(name).fetch_one(&mut *conn).await
                .or_else(|_| Ok::<bool, sqlx::Error>(false))?;
            if exists { continue; }
            if *name == "018_force_rls_runtime_roles.sql" {
                sqlx::query("RESET ROLE").execute(&mut *conn).await?;
            }
            sqlx::raw_sql(sql).execute(&mut *conn).await?;
            sqlx::query("INSERT INTO schema_migrations (version, applied_at) VALUES ($1, NOW()) ON CONFLICT (version) DO NOTHING")
                .bind(name).execute(&mut *conn).await?;
            applied.push(name.to_string());
            if *name == "018_force_rls_runtime_roles.sql" { migrator(&mut conn).await?; }
        }
        Ok(applied)
    }.await;
    let _ = sqlx::query("RESET ROLE").execute(&mut *conn).await;
    let _ = sqlx::query("SELECT pg_advisory_unlock(hashtext('solob_plus_migrations'))")
        .execute(&mut *conn)
        .await;
    result
}

/// Live gateway pool. Every connection is solob_app and starts as non-staff, with no organisation.
pub async fn app_pool(url: &str) -> Result<PgPool, sqlx::Error> {
    sqlx::postgres::PgPoolOptions::new()
        .max_connections(10)
        .after_connect(|conn, _| Box::pin(async move {
            sqlx::query("SET ROLE solob_app").execute(&mut *conn).await?;
            sqlx::query("SELECT set_config('app.staff', '0', false), set_config('app.org_id', '', false)").execute(&mut *conn).await?;
            Ok(())
        }))
        .connect(url)
        .await
}

/// One transaction as solob_app with app.staff = 1. Platform pages use this to read every organisation.
pub async fn staff_tx(pool: &PgPool) -> Result<sqlx::Transaction<'_, sqlx::Postgres>, sqlx::Error> {
    let mut tx = pool.begin().await?;
    sqlx::query("SET LOCAL ROLE solob_app")
        .execute(&mut *tx)
        .await?;
    sqlx::query("SELECT set_config('app.staff', '1', true), set_config('app.org_id', '', true)")
        .execute(&mut *tx)
        .await?;
    Ok(tx)
}

/// One transaction as solob_app limited to a single organisation.
pub async fn org_tx<'p>(
    pool: &'p PgPool,
    org_id: &str,
) -> Result<sqlx::Transaction<'p, sqlx::Postgres>, sqlx::Error> {
    let mut tx = pool.begin().await?;
    sqlx::query("SET LOCAL ROLE solob_app")
        .execute(&mut *tx)
        .await?;
    sqlx::query("SELECT set_config('app.staff', '0', true), set_config('app.org_id', $1, true)")
        .bind(org_id)
        .execute(&mut *tx)
        .await?;
    Ok(tx)
}

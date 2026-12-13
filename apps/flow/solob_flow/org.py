"""Point one connection at the organisation of a run. No organisation is invented."""
from __future__ import annotations


def bind_org(conn, instance_id: str, org_id: str) -> None:
    """Attach a run to an organisation that this step has just recorded."""
    if not org_id:
        return
    conn.execute("SELECT set_config('app.org_id', %s, false)", (org_id,))
    conn.execute(
        "UPDATE workflow_runs SET org_id=%s WHERE id=%s AND org_id IS DISTINCT FROM %s",
        (org_id, instance_id, org_id),
    )
    for table in ("step_jobs", "human_tasks", "timers"):
        conn.execute(
            f"UPDATE {table} SET org_id=%s WHERE instance_id=%s AND org_id IS DISTINCT FROM %s",
            (org_id, instance_id, org_id),
        )


def open_run(conn, instance_id: str) -> None:
    """See this run and hide every other organisation. The queue lookup is not org-scoped."""
    row = conn.execute(
        """SELECT org_id FROM (
             SELECT org_id FROM step_jobs WHERE instance_id=%s AND org_id IS NOT NULL
             UNION ALL
             SELECT org_id FROM human_tasks WHERE instance_id=%s AND org_id IS NOT NULL
             UNION ALL
             SELECT org_id FROM timers WHERE instance_id=%s AND org_id IS NOT NULL
           ) found LIMIT 1""",
        (instance_id, instance_id, instance_id),
    ).fetchone()
    org = row["org_id"] if row and row["org_id"] else ""
    if not org:
        conn.execute("SELECT set_config('app.org_id', '', false)")
        found = conn.execute("SELECT org_id FROM workflow_runs WHERE id=%s", (instance_id,)).fetchone()
        org = (found["org_id"] or "") if found and found["org_id"] else ""
    conn.execute("SELECT set_config('app.org_id', %s, false)", (org,))

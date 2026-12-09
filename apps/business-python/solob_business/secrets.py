"""SERVICE_SECRET rules shared with the gateway and the Java service."""

DEV_ONLY_SERVICE_SECRET = "solob-local-dev-only-service-secret-2026"


def resolve_service_secret(raw, app_env) -> str:
    s = "" if raw is None else str(raw).strip()
    dev = app_env is not None and str(app_env).strip().lower() in {"development", "test"}
    if s:
        low = s.lower()
        if len(s) < 32 or "changeme" in low or "replace_with" in low:
            raise RuntimeError("FATAL: SERVICE_SECRET must be a non-placeholder value of at least 32 characters.")
        return s
    if dev:
        return DEV_ONLY_SERVICE_SECRET
    raise RuntimeError("FATAL: SERVICE_SECRET (>= 32 chars) is required outside APP_ENV=development|test.")

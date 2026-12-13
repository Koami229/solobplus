import secrets


def new_id(prefix: str) -> str:
    return prefix + "_" + secrets.token_hex(12)

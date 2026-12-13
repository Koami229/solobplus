from dataclasses import dataclass


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class Actor:
    id: str
    role: str
    email: str


class Denied(AppError):
    """The business transaction rolls back, then this denial is audited and committed."""

    def __init__(self, status, code, message, actor: Actor, action, target_type, target_id, meta):
        super().__init__(status, code, message)
        self.actor = actor
        self.action = action
        self.target_type = target_type
        self.target_id = target_id
        self.meta = meta

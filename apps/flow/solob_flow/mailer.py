"""Outbound mail. Demo default is a log transport. Nothing is sent on the network unless SMTP is configured.

Environment:
  MAIL_TRANSPORT   log (default in development and test) or smtp
  MAIL_FROM        required for smtp
  SMTP_HOST        required for smtp
  SMTP_PORT        optional, default 587
  SMTP_USERNAME    optional, never invented
  SMTP_PASSWORD    optional, never invented
"""
from __future__ import annotations
import logging
import os
import smtplib
from email.message import EmailMessage

log = logging.getLogger("solob_flow.mail")


class Mailer:
    def send(self, to_email: str, subject: str, body: str) -> str:
        """Return the outbox status: logged or sent."""
        raise NotImplementedError


class LogMailer(Mailer):
    """Dev/test transport. The body is written to the log so a human can read a one-time code."""

    def send(self, to_email: str, subject: str, body: str) -> str:
        log.info("mail transport=log to=%s subject=%s body=%s", to_email, subject, body)
        return "logged"


class SimulateMailer(Mailer):
    """Production default. The message is recorded by the caller and never leaves the process."""

    def send(self, to_email: str, subject: str, body: str) -> str:
        return "simulated"


def smtp_ready() -> bool:
    host = (os.environ.get("SMTP_HOST") or "").strip()
    from_addr = (os.environ.get("MAIL_FROM") or "").strip()
    username = (os.environ.get("SMTP_USERNAME") or "").strip()
    password = (os.environ.get("SMTP_PASSWORD") or "").strip()
    transport = (os.environ.get("MAIL_TRANSPORT") or "").strip().lower()
    if transport not in {"", "smtp"}:
        return False
    return bool(host and from_addr and username and password)


class SmtpMailer(Mailer):
    def __init__(self, host: str, port: int, from_addr: str, username: str | None, password: str | None):
        self.host = host
        self.port = port
        self.from_addr = from_addr
        self.username = username or None
        self.password = password or None

    def send(self, to_email: str, subject: str, body: str) -> str:
        msg = EmailMessage()
        msg["From"] = self.from_addr
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.set_content(body)
        with smtplib.SMTP(self.host, self.port, timeout=10) as smtp:
            smtp.starttls()
            if self.username and self.password:
                smtp.login(self.username, self.password)
            smtp.send_message(msg)
        return "sent"


def mailer_from_env() -> Mailer:
    app_env = (os.environ.get("APP_ENV") or "").strip().lower()
    transport = (os.environ.get("MAIL_TRANSPORT") or "").strip().lower()
    if transport == "log":
        if app_env == "production":
            raise RuntimeError("MAIL_TRANSPORT=log is refused when APP_ENV=production.")
        return LogMailer()
    if smtp_ready():
        port = int(os.environ.get("SMTP_PORT") or "587")
        return SmtpMailer(
            os.environ["SMTP_HOST"].strip(),
            port,
            os.environ["MAIL_FROM"].strip(),
            os.environ.get("SMTP_USERNAME"),
            os.environ.get("SMTP_PASSWORD"),
        )
    if not transport:
        if app_env in {"development", "test", ""}:
            return LogMailer()
    elif transport not in {"simulate", "smtp"}:
        raise RuntimeError("MAIL_TRANSPORT must be log, simulate, or smtp.")
    return SimulateMailer()

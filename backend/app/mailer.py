"""Outgoing e-mail. No provider is built in: configure any SMTP service, or leave it off.

Messages hold links that work as credentials, so message bodies are never logged except by the
"log" backend, which is for development and refused in production.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

from . import metrics
from .config import get_settings

log = logging.getLogger("vidhi.mail")


@dataclass(frozen=True)
class Mail:
    to: str
    subject: str
    body: str


class Mailer(Protocol):
    def send(self, mail: Mail) -> None: ...


class LogMailer:
    def send(self, mail: Mail) -> None:
        log.warning("e-mail (development only, not sent) to %s: %s\n%s", mail.to, mail.subject, mail.body)


class SmtpMailer:
    def send(self, mail: Mail) -> None:
        s = get_settings()
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = s.mail_from, mail.to, mail.subject
        m.set_content(mail.body)
        context = ssl.create_default_context()
        if s.smtp_security == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=20, context=context)
        else:
            server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20)
        with server:
            if s.smtp_security == "starttls":
                server.starttls(context=context)
            if s.smtp_username:
                server.login(s.smtp_username, s.smtp_password)
            server.send_message(m)


_override: Mailer | None = None


def set_mailer(mailer: Mailer | None) -> None:
    """Tests inject a recording mailer here."""
    global _override
    _override = mailer


def get_mailer() -> Mailer | None:
    """None when e-mail is not configured."""
    if _override is not None:
        return _override
    s = get_settings()
    return {"smtp": SmtpMailer, "log": LogMailer}[s.mail_backend]() if s.mail_backend != "none" else None


def deliver(mail: Mail) -> bool:
    """Send now. Failures are logged without the address or the content, and counted."""
    mailer = get_mailer()
    if mailer is None:
        return False
    try:
        mailer.send(mail)
        return True
    except Exception as exc:  # noqa: BLE001 - any SMTP or network error
        metrics.mail_errors.inc()
        log.error("could not send e-mail: %s", type(exc).__name__)
        return False

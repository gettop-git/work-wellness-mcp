"""Send e-mail over SMTP (STARTTLS on 587, or SSL on 465).

The SMTP class is injected so tests can replace it with a fake and never
touch the network. The password is never logged or returned.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Callable

from ..models.result import ToolResult
from ..settings import Settings
from ..utils import errors

log = logging.getLogger(__name__)


class EmailService:
    def __init__(self, settings: Settings, smtp_factory: Callable | None = None,
                 smtp_ssl_factory: Callable | None = None):
        self.settings = settings
        self._smtp = smtp_factory or smtplib.SMTP
        self._smtp_ssl = smtp_ssl_factory or smtplib.SMTP_SSL

    def send(self, subject: str, text: str, html: str | None = None, to: str | None = None) -> ToolResult:
        s = self.settings
        recipient = to or s.report_to_email
        if not (s.email_configured and recipient):
            return ToolResult.failure(errors.EMAIL_NOT_CONFIGURED, "E-mail settings are missing.")
        sender = s.from_email or s.smtp_username
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, sender, recipient
        msg.set_content(text)
        if html:
            msg.add_alternative(html, subtype="html")
        try:
            context = ssl.create_default_context()
            if s.smtp_use_ssl:
                server = self._smtp_ssl(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_sec, context=context)
            else:
                server = self._smtp(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_sec)
            with server:
                if not s.smtp_use_ssl:
                    server.starttls(context=context)
                if s.smtp_username:
                    server.login(s.smtp_username, s.smtp_password)
                server.send_message(msg)
        except (smtplib.SMTPException, OSError) as exc:
            log.warning("e-mail failed: %s", exc)
            return ToolResult.failure(errors.EMAIL_SEND_FAILED, "Sending the e-mail failed.",
                                      {"exception": f"{type(exc).__name__}: {exc}",
                                       "smtp_host": s.smtp_host, "smtp_port": s.smtp_port})
        log.info("e-mail sent to %s", recipient)
        return ToolResult.success({"sent_to": recipient, "subject": subject})

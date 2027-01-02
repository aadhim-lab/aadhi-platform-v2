"""Outbound email over SMTP. Sending is best effort and never logs message bodies or credentials."""
from __future__ import annotations

import html as _html
import logging
import smtplib
import ssl
from email.message import EmailMessage

from .config import get_settings

log = logging.getLogger("asf.mail")


class MailNotConfigured(RuntimeError):
    pass


def send_mail(to: str, subject: str, text: str, html: str | None = None) -> None:
    s = get_settings()
    if not s.smtp_configured:
        raise MailNotConfigured("SMTP is not configured")
    msg = EmailMessage()
    msg["From"] = s.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    ctx = ssl.create_default_context()
    if s.smtp_port == 465:
        server: smtplib.SMTP = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=15, context=ctx)
    else:
        server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15)
    with server:
        if s.smtp_port != 465 and s.smtp_starttls:
            server.starttls(context=ctx)
        if s.smtp_username:
            server.login(s.smtp_username, s.smtp_password)
        server.send_message(msg)
    log.info("mail.sent", extra={"subject": subject})


def send_mail_safely(to: str, subject: str, text: str, html: str | None = None) -> None:
    try:
        send_mail(to, subject, text, html)
    except Exception as e:  # noqa: BLE001
        log.warning("mail.failed", extra={"error": type(e).__name__})


def verification_email(name: str, link: str) -> tuple[str, str, str]:
    subject = "Confirm your email for ASF"
    text = (f"Hi {name},\n\nConfirm your email address to activate your Autonomous Solutions Factory account:\n\n{link}\n\n"
            "The link expires in 48 hours. If you did not sign up, ignore this email.\n\nASF · intelliaadhi.io\n")
    safe = _html.escape(name)
    html = (f"<p>Hi {safe},</p><p>Confirm your email address to activate your Autonomous Solutions Factory account.</p>"
            f'<p><a href="{_html.escape(link)}" style="background:#f5b91a;color:#0b1426;padding:10px 18px;border-radius:8px;'
            f'text-decoration:none;font-weight:600">Confirm email</a></p>'
            f"<p style=\"color:#667\">The link expires in 48 hours. If you did not sign up, ignore this email.</p>")
    return subject, text, html

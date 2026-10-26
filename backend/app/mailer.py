"""Outgoing email (verification codes). SMTP in production; "log" keeps mail in memory for local runs and tests."""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import make_msgid

from .config import settings

log = logging.getLogger(__name__)

OUTBOX: list[EmailMessage] = []  # "log" mode only


class MailError(Exception):
    pass


def send(to: str, subject: str, text: str, html: str) -> None:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = settings.mail_from, to, subject
    msg["Message-ID"] = make_msgid(domain="sektvideo.com")
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    if settings.mail == "log":
        OUTBOX.append(msg)
        del OUTBOX[:-50]
        log.info("mail to %s: %s", to, subject)
        return
    if settings.mail != "smtp":
        raise MailError("Email sending isn't set up")
    try:
        if settings.smtp_port == 465:
            with smtplib.SMTP_SSL(settings.smtp_host, 465, context=ssl.create_default_context(), timeout=20) as s:
                s.login(settings.smtp_user, settings.smtp_password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(settings.smtp_user, settings.smtp_password)
                s.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:
        log.exception("smtp send failed")
        raise MailError("We couldn't send the email just now. Try again in a minute.") from e


def verification_email(code: str) -> tuple[str, str, str]:
    subject = f"{code} is your SEKT verification code"
    text = (f"Your SEKT verification code is {code}\n\n"
            "Enter it on the SEKT page that asked for it. It expires in 15 minutes.\n\n"
            "If you didn't create a SEKT account, you can ignore this email.\n\n"
            "SEKT, a brand of Techlinx Business Solutions (Pty) Ltd - sektvideo.com")
    html = f"""<!doctype html><html><body style="margin:0;background:#0b0d17;font-family:Segoe UI,Helvetica,Arial,sans-serif">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:32px 16px">
<table role="presentation" width="100%" style="max-width:460px;background:#151a2e;border-radius:16px;color:#e8ebf7">
<tr><td style="padding:28px 28px 8px;font-size:22px;font-weight:700;letter-spacing:.5px">SEKT</td></tr>
<tr><td style="padding:8px 28px;font-size:15px;line-height:1.5;color:#b9c0dc">Your verification code is:</td></tr>
<tr><td style="padding:8px 28px 4px"><div style="font-size:36px;font-weight:700;letter-spacing:10px;color:#ffffff;
font-family:Consolas,Menlo,monospace">{code}</div></td></tr>
<tr><td style="padding:12px 28px 24px;font-size:14px;line-height:1.5;color:#b9c0dc">Enter it on the SEKT page that asked
for it. It expires in 15 minutes. If you didn't create a SEKT account, you can ignore this email.</td></tr>
<tr><td style="padding:16px 28px 24px;border-top:1px solid #262c48;font-size:12px;color:#7c84a6">SEKT, a brand of
Techlinx Business Solutions (Pty) Ltd · <a href="https://sektvideo.com" style="color:#9aa6ff">sektvideo.com</a></td></tr>
</table></td></tr></table></body></html>"""
    return subject, text, html

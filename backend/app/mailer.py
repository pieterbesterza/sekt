"""Outgoing email (verification codes and lifecycle emails, lifecycle.py). SMTP in production; "log" keeps mail in memory for local runs and tests."""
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


def send(to: str, subject: str, text: str, html: str, headers: dict[str, str] | None = None) -> None:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = settings.mail_from, to, subject
    msg["Message-ID"] = make_msgid(domain="sektvideo.com")
    for k, v in (headers or {}).items():
        msg[k] = v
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


# DESIGN.md: flat true-neutral dark, one light-blue accent, near-white primary button with a black label, no
# gradients or glows. Email clients ignore web fonts often, so Hanken Grotesk falls back to the system sans.
GROUND, PANEL, LINE, TEXT, MUTED, FAINT, ACCENT = "#0b0b0c", "#141415", "#26262a", "#f2f2f3", "#b4b4ba", "#7d7d85", "#88C5EC"
FONT = "'Hanken Grotesk',-apple-system,Segoe UI,Helvetica,Arial,sans-serif"


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def layout(heading: str, paragraphs: list[str], button: tuple[str, str] | None = None, footer: str = "",
           extra: str = "") -> str:
    """One card on the dark ground: logo, heading, plain paragraphs, one primary button, a quiet footer.
    Paragraphs and labels are plain text (escaped here); `footer` and `extra` (rows after the heading) are trusted HTML."""
    body = "".join(f'<tr><td style="padding:0 28px 14px;font-size:15px;line-height:1.55;color:{MUTED}">{_esc(t)}</td></tr>'
                   for t in paragraphs)
    cta = ""
    if button:
        label, url = button
        cta = (f'<tr><td style="padding:8px 28px 26px"><a href="{_esc(url)}" style="display:inline-block;background:#f2f2f3;'
               f'color:#0b0b0c;font-weight:700;font-size:14px;text-decoration:none;padding:12px 20px;border-radius:6px">'
               f'{_esc(label)}</a></td></tr>')
    return f"""<!doctype html><html><head><meta name="color-scheme" content="dark"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;background:{GROUND};font-family:{FONT}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{GROUND}"><tr><td align="center" style="padding:32px 16px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px;background:{PANEL};border:1px solid {LINE};border-radius:10px;color:{TEXT}">
<tr><td style="padding:26px 28px 6px;font-size:20px;font-weight:800;letter-spacing:.5px"><span style="border-bottom:2px solid {ACCENT};color:{ACCENT}">S</span>EKT</td></tr>
<tr><td style="padding:12px 28px 12px;font-size:22px;line-height:1.3;font-weight:700;color:{TEXT}">{_esc(heading)}</td></tr>
{extra}{body}{cta}
<tr><td style="padding:16px 28px 22px;border-top:1px solid {LINE};font-size:12px;line-height:1.6;color:{FAINT}">{footer or 'SEKT'} · <a href="https://sektvideo.com" style="color:{ACCENT};text-decoration:none">sektvideo.com</a></td></tr>
</table></td></tr></table></body></html>"""


def verification_email(code: str) -> tuple[str, str, str]:
    subject = f"{code} is your SEKT verification code"
    text = (f"Your SEKT verification code is {code}\n\n"
            "Enter it on the SEKT page that asked for it. It expires in 15 minutes.\n\n"
            "If you didn't create a SEKT account, you can ignore this email.\n\n"
            "SEKT - sektvideo.com")
    code_row = (f'<tr><td style="padding:0 28px 6px"><div style="font-size:34px;font-weight:700;letter-spacing:10px;'
                f'color:{TEXT};font-family:Consolas,Menlo,monospace">{_esc(code)}</div></td></tr>'
                f'<tr><td style="padding:8px 28px 24px;font-size:14px;line-height:1.5;color:{MUTED}">Enter it on the SEKT '
                f'page that asked for it. It expires in 15 minutes.</td></tr>')
    html = layout("Your verification code", [], extra=code_row,
                  footer="If you didn't create a SEKT account, you can ignore this email.")
    return subject, text, html

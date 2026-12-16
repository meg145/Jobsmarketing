"""Optional Slack / email digests of newly found jobs. Configured by env vars only."""
from __future__ import annotations

import html
import os
import smtplib
from collections import Counter
from email.message import EmailMessage

from . import sources
from .models import Job

log = sources.log


def _summary(new: list[Job]) -> str:
    counts = Counter(c for j in new for c in j.categories)
    return ", ".join(f"{c}: {n}" for c, n in counts.most_common())


def slack(new: list[Job], report_url: str = "") -> None:
    url = os.getenv("SLACK_WEBHOOK_URL")
    if not url or not new:
        return
    lines = [f"*{len(new)} new US loan & mortgage jobs* ({_summary(new)})"]
    for j in new[:25]:
        lines.append(f"• <{j.url}|{j.title}> — {j.company} · {j.location}")
    if len(new) > 25:
        lines.append(f"…and {len(new) - 25} more" + (f": {report_url}" if report_url else ""))
    s = sources.make_session()
    s.post(url, json={"text": "\n".join(lines)}, timeout=30).raise_for_status()
    log.info("posted %d new jobs to Slack", len(new))


def email(new: list[Job], report_url: str = "") -> None:
    need = ["SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "EMAIL_FROM", "EMAIL_TO"]
    if not new or not all(os.getenv(k) for k in need):
        return
    msg = EmailMessage()
    msg["Subject"] = f"{len(new)} new US loan & mortgage jobs"
    msg["From"], msg["To"] = os.environ["EMAIL_FROM"], os.environ["EMAIL_TO"]
    rows = "".join(
        f"<tr><td><a href='{html.escape(j.url)}'>{html.escape(j.title)}</a></td>"
        f"<td>{html.escape(j.company)}</td><td>{html.escape(j.location)}</td>"
        f"<td>{html.escape(', '.join(j.categories))}</td></tr>" for j in new[:200])
    link = f"<p><a href='{html.escape(report_url)}'>Open the full dashboard</a></p>" if report_url else ""
    msg.set_content(f"{len(new)} new jobs. {_summary(new)}")
    msg.add_alternative(
        f"<p><b>{len(new)} new jobs</b> — {html.escape(_summary(new))}</p>{link}"
        f"<table border=1 cellpadding=4 cellspacing=0><tr><th>Title</th><th>Company</th>"
        f"<th>Location</th><th>Category</th></tr>{rows}</table>", subtype="html")
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "587"))) as smtp:
        smtp.starttls()
        smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        smtp.send_message(msg)
    log.info("emailed %d new jobs to %s", len(new), msg["To"])

"""Jobs from the Indeed job-alert emails in the user's Outlook folder "2026 to market to".

The daily run reads the new alert emails with the Microsoft 365 connector and writes the jobs it
finds to data/email_alerts/YYYY-MM-DD.json as [{"title", "company", "location", "jk", "received"}].
This source turns that file into Job records, which then go through the same filters as every
other source (US only, excluded titles and companies, lending classification, de-duplication).
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from ..models import Job
from . import log

DIR = Path(__file__).resolve().parent.parent.parent / "data" / "email_alerts"


def fetch(config: dict, session=None, day: str | None = None) -> list[Job]:
    path = DIR / f"{day or date.today().isoformat()}.json"
    if not path.exists():
        return []
    try:
        rows = json.loads(path.read_text())
    except ValueError as e:
        log.warning("email alerts skipped (%s: %s)", path.name, e)
        return []
    jobs = []
    for r in rows:
        title, company = (r.get("title") or "").strip(), (r.get("company") or "").strip()
        if not title or not company:
            continue
        jk = (r.get("jk") or "").strip()
        url = f"https://www.indeed.com/viewjob?jk={jk}" if jk else \
            "https://www.indeed.com/jobs?q=" + "+".join((title + " " + company).split())
        jobs.append(Job(source="Indeed alert (Outlook)", company=company, title=title,
                        location=(r.get("location") or "").strip(), url=url,
                        posted_at=(r.get("received") or "")[:10]))
    log.info("email alerts: %d jobs from %s", len(jobs), path.name)
    return jobs

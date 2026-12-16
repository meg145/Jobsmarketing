"""Workday career sites (banks, large mortgage lenders) via their public JSON search."""
from __future__ import annotations

from datetime import date, timedelta
import re

from ..models import Job
from . import get_json, log

PAGE = 20


def _posted(text: str) -> str:
    """Workday gives 'Posted Today', 'Posted Yesterday', 'Posted 3 Days Ago', 'Posted 30+ Days Ago'."""
    t = (text or "").lower()
    if "today" in t:
        return date.today().isoformat()
    if "yesterday" in t:
        return (date.today() - timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\+? days", t)
    return (date.today() - timedelta(days=int(m.group(1)))).isoformat() if m else ""


def fetch_site(site: dict, terms: list[str], session, max_pages: int = 5) -> list[Job]:
    host, tenant, name = site["host"], site["tenant"], site["site"]
    api = f"https://{host}/wday/cxs/{tenant}/{name}/jobs"
    jobs: dict[str, Job] = {}
    for term in terms:
        for page in range(max_pages):
            body = {"appliedFacets": {}, "limit": PAGE, "offset": page * PAGE, "searchText": term}
            data = get_json(session, api, method="POST", json=body)
            if not data:
                break
            postings = data.get("jobPostings") or []
            for p in postings:
                path = p.get("externalPath", "")
                if path in jobs:
                    continue
                jobs[path] = Job(
                    source="workday", company=site["company"], title=p.get("title", "").strip(),
                    location=p.get("locationsText", ""), url=f"https://{host}/{name}{path}",
                    posted_at=_posted(p.get("postedOn", "")),
                )
            if len(postings) < PAGE:
                break
    return list(jobs.values())


def fetch(config: dict, session) -> list[Job]:
    out: list[Job] = []
    for site in config.get("workday") or []:
        try:
            found = fetch_site(site, config.get("search_terms", []), session)
            log.info("%-10s %-22s %4d postings", "workday", site["company"], len(found))
            out.extend(found)
        except Exception as e:
            log.error("workday %s failed: %s", site.get("company"), e)
    return out

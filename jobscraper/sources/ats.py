"""Public company job boards: Greenhouse, Lever, Ashby. No API keys needed."""
from __future__ import annotations

from ..models import Job
from . import get_json, log, strip_html, to_date


def fetch_greenhouse(token: str, company: str, session) -> list[Job]:
    data = get_json(session, f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs",
                    params={"content": "true"})
    if data is None:
        log.warning("greenhouse board not found: %s", token)
        return []
    jobs = []
    for j in data.get("jobs", []):
        loc = (j.get("location") or {}).get("name", "")
        offices = ", ".join(o.get("name", "") for o in j.get("offices") or [] if o.get("name"))
        jobs.append(Job(
            source="greenhouse", company=company, title=j.get("title", "").strip(),
            location=loc or offices, url=j.get("absolute_url", ""),
            description=strip_html(j.get("content", "")),
            posted_at=to_date(j.get("first_published") or j.get("updated_at")),
        ))
    return jobs


def fetch_lever(token: str, company: str, session) -> list[Job]:
    data = get_json(session, f"https://api.lever.co/v0/postings/{token}", params={"mode": "json"})
    if data is None:
        log.warning("lever board not found: %s", token)
        return []
    jobs = []
    for j in data:
        cat = j.get("categories") or {}
        locs = cat.get("allLocations") or [cat.get("location", "")]
        loc = "; ".join(l for l in locs if l)
        if j.get("country") and j["country"] not in loc:
            loc = f"{loc} ({j['country']})" if loc else j["country"]
        sal = j.get("salaryRange") or {}
        salary = ""
        if sal.get("min"):
            salary = f"{sal.get('currency', '')} {sal['min']:,}-{sal.get('max', 0):,} {sal.get('interval', '')}".strip()
        jobs.append(Job(
            source="lever", company=company, title=j.get("text", "").strip(), location=loc,
            url=j.get("hostedUrl", ""), description=j.get("descriptionPlain", "") or "",
            posted_at=to_date(j.get("createdAt")), remote=j.get("workplaceType") == "remote",
            salary=salary,
        ))
    return jobs


def fetch_ashby(token: str, company: str, session) -> list[Job]:
    data = get_json(session, f"https://api.ashbyhq.com/posting-api/job-board/{token}",
                    params={"includeCompensation": "true"})
    if data is None:
        log.warning("ashby board not found: %s", token)
        return []
    jobs = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        locs = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        country = (((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or "")
        loc = "; ".join(dict.fromkeys(l for l in locs if l))
        if country and country not in loc:
            loc = f"{loc} ({country})"
        comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
        jobs.append(Job(
            source="ashby", company=company, title=j.get("title", "").strip(), location=loc,
            url=j.get("jobUrl", ""), description=j.get("descriptionPlain", "") or "",
            posted_at=to_date(j.get("publishedAt")), remote=bool(j.get("isRemote")), salary=comp,
        ))
    return jobs


FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby}


def fetch(config: dict, session) -> list[Job]:
    out: list[Job] = []
    for kind, fn in FETCHERS.items():
        for token, company in (config.get(kind) or {}).items():
            try:
                found = fn(token, company, session)
                log.info("%-10s %-22s %4d postings", kind, company, len(found))
                out.extend(found)
            except Exception as e:  # one bad board must not stop the run
                log.error("%s %s failed: %s", kind, token, e)
    return out

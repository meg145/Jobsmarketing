"""Direct pulls from ZipRecruiter, Glassdoor, Indeed, LinkedIn via the open-source JobSpy library.

These sites protect their pages against automated access. From cloud servers
(including GitHub Actions) they usually answer 403; from a home internet
connection they often work. A blocked site is logged and skipped after its
first search, so it never slows or breaks the run. For a source that works
from anywhere, use JSearch (Google for Jobs) in aggregators.py, which carries
the same boards' listings.
"""
from __future__ import annotations

import logging
import math
import os

from ..models import Job
from . import log, to_date, with_us

SITE_LABELS = {"zip_recruiter": "ZipRecruiter", "glassdoor": "Glassdoor",
               "indeed": "Indeed", "linkedin": "LinkedIn", "google": "Google Jobs"}


def _val(row, key):
    v = row.get(key)
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else v


def fetch(config: dict, session=None) -> list[Job]:
    opts = config.get("jobspy") or {}
    if not opts.get("enabled"):
        return []
    try:
        from jobspy import scrape_jobs
    except ImportError:
        log.warning("jobspy     skipped (pip install python-jobspy)")
        return []
    logging.getLogger("JobSpy").setLevel(logging.CRITICAL)
    for name in list(logging.root.manager.loggerDict):
        if name.lower().startswith("jobspy"):
            logging.getLogger(name).setLevel(logging.CRITICAL)

    ca = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("SSL_CERT_FILE")
    hours = int(config.get("max_age_days", 7)) * 24
    out: list[Job] = []
    for site in opts.get("sites", []):
        label = SITE_LABELS.get(site, site)
        count = 0
        for i, term in enumerate(config.get("search_terms", [])):
            try:
                df = scrape_jobs(site_name=[site], search_term=term, location="United States",
                                 results_wanted=int(opts.get("results_per_term", 50)), hours_old=hours,
                                 country_indeed="usa", ca_cert=ca, verbose=0)
            except Exception as e:
                log.warning("%-10s '%s' failed: %s", label, term, str(e)[:150])
                df = None
            if df is None or df.empty:
                if i == 0:
                    log.warning("%-10s returned nothing for the first search (likely blocked); skipping it", label)
                    break
                continue
            for row in df.to_dict("records"):
                lo, hi = _val(row, "min_amount"), _val(row, "max_amount")
                out.append(Job(
                    source=label, company=_val(row, "company") or "", title=_val(row, "title") or "",
                    location=with_us(_val(row, "location") or ""),
                    url=_val(row, "job_url_direct") or _val(row, "job_url") or "",
                    description=_val(row, "description") or "",
                    posted_at=to_date(str(_val(row, "date_posted") or "")),
                    remote=bool(_val(row, "is_remote")),
                    salary=f"${lo:,.0f}-${hi:,.0f} {_val(row, 'interval') or ''}".strip() if lo and hi else "",
                ))
                count += 1
        log.info("%-10s %-22s %4d postings", label, "(search)", count)
    return out

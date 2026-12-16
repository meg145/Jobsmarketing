"""Search aggregators covering the whole US job market. Need free API keys (env vars)."""
from __future__ import annotations

import os
from datetime import date

from ..location import STATES
from ..models import Job
from . import get_json, log, strip_html, to_date, with_us


def fetch_adzuna(config: dict, session) -> list[Job]:
    opts = config.get("adzuna") or {}
    app_id, app_key = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
    if not opts.get("enabled") or not (app_id and app_key):
        log.info("adzuna     skipped (set ADZUNA_APP_ID and ADZUNA_APP_KEY to enable)")
        return []
    per_term = int(opts.get("results_per_term", 100))
    out: list[Job] = []
    for term in config.get("search_terms", []):
        page, got = 1, 0
        while got < per_term:
            try:
                data = get_json(session, f"https://api.adzuna.com/v1/api/jobs/us/search/{page}", params={
                    "app_id": app_id, "app_key": app_key, "what_phrase": term,
                    "results_per_page": 50, "max_days_old": config.get("max_age_days", 7),
                    "sort_by": "date", "content-type": "application/json",
                })
            except Exception as e:
                log.error("adzuna '%s' failed: %s", term, e)
                break
            results = (data or {}).get("results") or []
            for r in results:
                lo, hi = r.get("salary_min"), r.get("salary_max")
                out.append(Job(
                    source="adzuna", company=(r.get("company") or {}).get("display_name", ""),
                    title=strip_html(r.get("title", "")),
                    location=with_us((r.get("location") or {}).get("display_name", "")),
                    url=r.get("redirect_url", ""), description=strip_html(r.get("description", "")),
                    posted_at=to_date(r.get("created")),
                    salary=f"${lo:,.0f}-${hi:,.0f}" if lo and hi else "",
                ))
            got += len(results)
            if len(results) < 50:
                break
            page += 1
    log.info("%-10s %-22s %4d postings", "adzuna", "(search)", len(out))
    return out


def states_for_today(states: list[str], rotate_days: int, today: date | None = None) -> list[str]:
    """Split the states into `rotate_days` groups and return today's group."""
    if rotate_days <= 1:
        return list(states)
    slot = (today or date.today()).toordinal() % rotate_days
    return [s for i, s in enumerate(states) if i % rotate_days == slot]


def jsearch_queries(config: dict, today: date | None = None) -> list[str]:
    """Every search_term nationwide, plus the core state_terms in today's share of the states.

    Nationwide Google for Jobs searches lean toward one region, so state searches
    are what give real national coverage; rotating keeps the daily request count low."""
    opts = config.get("jsearch") or {}
    queries = [f"{t} in USA" for t in config.get("search_terms", [])]
    states = states_for_today(opts.get("states") or list(STATES.values()),
                              int(opts.get("rotate_days", 7)), today)
    queries += [f"{t} in {st}" for st in states for t in opts.get("state_terms") or []]
    cap = opts.get("max_per_day")
    if cap and len(queries) > int(cap):
        log.warning("jsearch    %d searches planned, capped at max_per_day=%s", len(queries), cap)
        queries = queries[: int(cap)]
    return queries


def fetch_jsearch(config: dict, session) -> list[Job]:
    """JSearch = Google for Jobs, which indexes ZipRecruiter, Glassdoor, SimplyHired,
    LinkedIn, Indeed and company sites. Each job is labelled with the board it came from.

    Works with a key from either seller of JSearch:
      OPENWEBNINJA_API_KEY  (key starts with "ak_", from openwebninja.com)
      RAPIDAPI_KEY          (from rapidapi.com)
    """
    opts = config.get("jsearch") or {}
    own_key, rapid_key = os.getenv("OPENWEBNINJA_API_KEY"), os.getenv("RAPIDAPI_KEY")
    if not opts.get("enabled") or not (own_key or rapid_key):
        log.info("jsearch    skipped (set OPENWEBNINJA_API_KEY or RAPIDAPI_KEY to enable)")
        return []
    if own_key:
        url, headers = "https://api.openwebninja.com/jsearch/search", {"x-api-key": own_key}
    else:
        url = "https://jsearch.p.rapidapi.com/search"
        headers = {"X-RapidAPI-Key": rapid_key, "X-RapidAPI-Host": "jsearch.p.rapidapi.com"}
    days = config.get("max_age_days", 7)
    date_posted = "today" if days <= 1 else "3days" if days <= 3 else "week" if days <= 7 else "month"
    # e.g. ["ZipRecruiter", "Glassdoor", "SimplyHired"]; empty = keep every board
    only = [o.lower() for o in opts.get("only_publishers") or []]
    queries = jsearch_queries(config)
    log.info("jsearch    %d searches today (about %d a month)", len(queries), len(queries) * 30)
    out: list[Job] = []
    for query in queries:
        try:
            data = get_json(session, url, headers=headers, params={
                "query": query, "country": "us", "date_posted": date_posted,
                "num_pages": opts.get("pages_per_term", 1),
            })
        except Exception as e:
            log.error("jsearch '%s' failed: %s", query, e)
            if any(code in str(e) for code in ("401", "403", "429")):
                log.error("jsearch    stopping: the API refused further requests (key, plan or quota)")
                break
            continue
        for r in (data or {}).get("data") or []:
            publisher = (r.get("job_publisher") or "").strip()
            if only and not any(o in publisher.lower() for o in only):
                continue
            loc = ", ".join(x for x in [r.get("job_city"), r.get("job_state")] if x) or r.get("job_country", "")
            lo, hi = r.get("job_min_salary"), r.get("job_max_salary")
            out.append(Job(
                source=publisher or "Google Jobs", company=r.get("employer_name", ""), title=r.get("job_title", ""),
                location=f"{loc}, US" if r.get("job_country") == "US" else loc,
                url=r.get("job_apply_link") or r.get("job_google_link", ""),
                description=r.get("job_description", "") or "",
                posted_at=to_date(r.get("job_posted_at_datetime_utc")),
                remote=bool(r.get("job_is_remote")),
                salary=f"${lo:,.0f}-${hi:,.0f} {r.get('job_salary_period') or ''}".strip() if lo and hi else "",
            ))
    log.info("%-10s %-22s %4d postings", "jsearch", "(search)", len(out))
    return out


def fetch(config: dict, session) -> list[Job]:
    return fetch_adzuna(config, session) + fetch_jsearch(config, session)

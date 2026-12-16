from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field


@dataclass
class Job:
    source: str
    company: str
    title: str
    location: str
    url: str
    description: str = ""
    posted_at: str = ""  # ISO date (YYYY-MM-DD) when known
    remote: bool = False
    salary: str = ""
    categories: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        """Stable id used to de-duplicate the same opening across sources, cities and days."""
        return job_key(self.company, self.title)


def job_key(company: str, title: str) -> str:
    """Same company + same cleaned title = same opening, whichever site lists it and
    however the site decorates the title ('- Remote', req numbers, zip codes, '| Hiring now')."""
    from .marketing import clean_title, company_keys
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()
    co = company_keys(company or "")[0] if (company or "").strip() else ""
    raw = "|".join([co or norm(company), norm(clean_title(title)) or norm(title)])
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def is_city_spam(source: str, title: str) -> bool:
    """Jobilize copies one opening into dozens of city pages, adding the city's zip code
    to the title ('Underwriter 33012'). Those cities are not where the job is."""
    return (source or "").lower() == "jobilize" and bool(re.search(r"\s\d{5}$", (title or "").strip()))

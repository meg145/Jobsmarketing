"""Job sources. Each module exposes fetch(config, session) -> list[Job]."""
from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timezone

import requests

log = logging.getLogger("jobscraper")

USER_AGENT = "lending-jobs-scraper/1.0 (+https://github.com/)"


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def get_json(session: requests.Session, url: str, *, method: str = "GET", retries: int = 3, **kw):
    """HTTP JSON request with simple retry/backoff on 429 and 5xx. Returns None on 404."""
    import time

    kw.setdefault("timeout", 30)
    for attempt in range(retries):
        try:
            r = session.request(method, url, **kw)
        except requests.RequestException as e:
            if attempt == retries - 1:
                raise
            log.debug("retrying %s after %s", url, e)
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 404:
            return None
        if r.status_code == 429 or r.status_code >= 500:
            if attempt == retries - 1:
                r.raise_for_status()
            time.sleep(int(r.headers.get("Retry-After", 2 ** (attempt + 1))))
            continue
        r.raise_for_status()
        return r.json()


_tag = re.compile(r"<[^>]+>")


def strip_html(s: str) -> str:
    if not s:
        return ""
    s = html.unescape(html.unescape(s))  # Greenhouse double-escapes content
    return re.sub(r"\s+", " ", _tag.sub(" ", s)).strip()


def to_date(value) -> str:
    """Normalise epoch-ms / ISO strings to YYYY-MM-DD; '' if unknown."""
    if value in (None, ""):
        return ""
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date().isoformat()
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date().isoformat()
    except (ValueError, OSError):
        return str(value)[:10]


def with_us(location: str) -> str:
    """Append ', US' unless the location already names the country."""
    loc = (location or "").strip().rstrip(",")
    import re as _re
    return loc if _re.search(r"\b(US|USA|United States)\b", loc) else (f"{loc}, US" if loc else "US")

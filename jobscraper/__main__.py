"""CLI:  python -m jobscraper run | validate | report"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import yaml

from . import notify, report, sources
from .classify import classify
from .location import is_remote, is_us
from .models import is_city_spam, Job
from .sources import aggregators, ats, email_alerts, jobboards, workday
from .store import Store

log = sources.log
ROOT = Path(__file__).resolve().parent.parent


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def merge_locations(a: str, b: str, limit: int = 4) -> str:
    parts = [p for p in a.split("; ") if not p.startswith("+")] + [b]
    more = sum(int(p[1:].split()[0]) for p in a.split("; ") if p.startswith("+"))
    if len(parts) > limit:
        more += len(parts) - limit
        parts = parts[:limit]
    return "; ".join(parts + ([f"+{more} more"] if more else []))


def exclude_pattern(config: dict, field: str = "exclude_titles"):
    """One regex from a config list: `exclude_titles` (roles the user does not
    want) or `exclude_companies` (staffing agencies, recruiters, job boards)."""
    import re
    pats = config.get(field) or []
    return re.compile("|".join(f"(?:{p})" for p in pats), re.I) if pats else None


HOME_LENDING = __import__("re").compile(r"mortgage|home|heloc|equity|real estate|title|escrow|closing|closer|servicing", __import__("re").I)
UNDERWRITING = __import__("re").compile(r"underwrit|credit analyst|credit risk", __import__("re").I)


def collect(config: dict) -> list[Job]:
    session = sources.make_session()
    raw: list[Job] = []
    for mod in (ats, workday, aggregators, jobboards, email_alerts):
        raw.extend(mod.fetch(config, session))
    log.info("fetched %d postings in total", len(raw))

    excluded = exclude_pattern(config)
    excluded_co = exclude_pattern(config, "exclude_companies")
    mortgage_only = exclude_pattern(config, "mortgage_only_companies")
    underwriting_only = exclude_pattern(config, "underwriting_only_companies")
    days = config.get("posted_within_days")
    cutoff = (date.today() - timedelta(days=days)).isoformat() if days else ""
    kept: dict[str, Job] = {}
    for j in raw:
        if not j.title or not j.url or not is_us(j.location):
            continue
        if excluded and excluded.search(j.title):
            continue
        if excluded_co and excluded_co.search((j.company or "").strip()):
            continue
        if mortgage_only and mortgage_only.search((j.company or "").strip()) and not HOME_LENDING.search(j.title):
            continue
        # Consumer/personal-loan lenders: underwriting jobs only (user, Dec 18)
        if underwriting_only and underwriting_only.search((j.company or "").strip()) and not UNDERWRITING.search(j.title):
            continue
        if cutoff and j.posted_at and j.posted_at < cutoff:
            continue
        j.categories = classify(j)
        if not j.categories:
            continue
        j.remote = j.remote or is_remote(j.location)
        if is_city_spam(j.source, j.title):
            j.location = ""
        # The same opening is often posted once per city; show it once with all its cities.
        group = j.key
        if group in kept:
            first = kept[group]
            if j.location and not first.location:
                first.location = j.location
            elif j.location and j.location not in first.location:
                first.location = merge_locations(first.location, j.location)
            first.remote = first.remote or j.remote
        else:
            kept[group] = j  # first source wins; company boards are listed first
    log.info("kept %d US loan/mortgage/private lending postings after filtering and de-duplication", len(kept))
    return list(kept.values())


def marketing_window(config: dict, today: str) -> str | None:
    """First-seen date from which today's marketing takes jobs, or None if today is not a marketing day.
    Weekend jobs are held and marketed on Monday (user, Dec 18): Monday takes everything first seen
    since the day after the last marketing day (Friday)."""
    days = set((config or {}).get("marketing_weekdays", [0, 1, 2, 3, 4]))
    d = date.fromisoformat(today)
    if d.weekday() not in days:
        return None
    prev = d - timedelta(days=1)
    while prev.weekday() not in days:
        prev -= timedelta(days=1)
    return (prev + timedelta(days=1)).isoformat()


def cmd_run(args, config) -> int:
    today = date.today().isoformat()
    jobs = collect(config)
    if not jobs:
        log.error("no jobs collected; leaving history and reports untouched")
        return 1
    store = Store(args.db)
    new = store.upsert(jobs, today)
    rows = store.active(since=(date.today() - timedelta(days=args.keep_days)).isoformat())
    store.close()
    report.write_all(Path(args.out), rows, today, config.get("institution_types"))
    log.info("%d new today, %d active; reports written to %s/", len(new), len(rows), args.out)
    start = marketing_window(config, today)
    if start is None:
        log.info("weekend: %d new jobs pulled and held for the next marketing day (no marketing sheet today)", len(new))
    else:
        write_marketing_sheet(args, [r for r in rows if start <= r["first_seen"] <= today], today)

    url = os.getenv("REPORT_URL", "")
    for send in (notify.slack, notify.email):
        try:
            send(new, url)
        except Exception as e:
            log.error("%s notification failed: %s", send.__name__, e)
    return 0


def write_marketing_sheet(args, todays_jobs: list[dict], today: str) -> Path | None:
    """Today's new jobs matched to the master contact list, in the user's template."""
    from . import marketing
    data_dir = Path(args.db).parent
    compact, master = data_dir / "contacts.json", data_dir / "contacts.xlsx"
    if master.exists() and (not compact.exists() or master.stat().st_mtime > compact.stat().st_mtime):
        # A new master list was dropped in: refresh the compact copy from it.
        contacts, excluded = marketing.load_master(master)
        marketing.save_contacts(contacts, excluded, compact)
        log.info("contacts.json refreshed from %s (%d contacts)", master.name, len(contacts))
    if not compact.exists():
        log.info("marketing sheet skipped (no %s)", compact)
        return None
    contacts, excluded = marketing.load_contacts(compact)
    # Only openings posted in the last few days (older ones found today are reposts or newly
    # searched; they stay on the dashboard but are not marketed).
    days = int((getattr(args, "config_data", None) or {}).get("marketing_posted_within_days", 3))
    since = (date.fromisoformat(today) - timedelta(days=days)).isoformat()
    def _fresh(j):   # posted within `days` of when the app first saw it (weekend jobs stay fresh for Monday)
        seen = (j.get("first_seen") or today)[:10]
        return not j.get("posted_at") or j["posted_at"][:10] >= (date.fromisoformat(seen) - timedelta(days=days)).isoformat()
    todays_jobs = [j for j in todays_jobs if _fresh(j)]
    # Current clients (private: data/clients.json, never in config or the public backup)
    cf = Path(args.db).parent / "clients.json"
    clients = (exclude_pattern({"c": json.loads(cf.read_text()).get("companies", [])}, "c") if cf.exists() else None)
    if clients:   # current clients are never emailed automatically: their jobs are flagged for the user instead
        flagged = [j for j in todays_jobs if clients.search(j.get("company") or "")]
        todays_jobs = [j for j in todays_jobs if not clients.search(j.get("company") or "")]
        flag_file = Path(args.db).parent / "client_flags" / f"{today}.json"
        flag_file.parent.mkdir(parents=True, exist_ok=True)
        flag_file.write_text(json.dumps([{k: j.get(k, "") for k in ("company", "title", "location", "url", "posted_at")}
                                         for j in flagged], indent=1))
        if flagged:
            log.info("client jobs flagged for the user (not marketed): %d -> %s", len(flagged), flag_file)
    brevo_file = data_dir / "brevo_contacts.json"      # second source: Brevo, for companies not in the master list
    if brevo_file.exists():
        extra, _ = marketing.load_contacts(brevo_file)
        before = len(contacts)
        contacts = marketing.add_backup_contacts(contacts, extra)
        log.info("contacts: %d from master list, %d more from Brevo", before, len(contacts) - before)
    # Nobody emailed in the last COOLDOWN_DAYS gets today's sheet, whichever site the job came from.
    from .brevo import recently_contacted
    recent = recently_contacted(today)
    before = len(contacts)
    contacts = [c for c in contacts if (c.get("email") or "").lower() not in recent]
    # Nobody at a company emailed in the last company_cooldown_days either (user, Dec 18: "we don't want to
    # reach out to any that we have done this week"); the company is told apart by its email domain.
    cdays = int((getattr(args, "config_data", None) or {}).get("company_cooldown_days", 0))
    if cdays:
        free = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "aol.com", "icloud.com", "msn.com", "live.com"}
        hot = {e.rsplit("@", 1)[-1] for e in recently_contacted(today, cdays)} - free
        nb = len(contacts)
        contacts = [c for c in contacts if (c.get("email") or "").lower().rsplit("@", 1)[-1] not in hot]
        log.info("marketing: %d contacts skipped (their company was emailed in the last %d days)", nb - len(contacts), cdays)
    log.info("marketing: %d jobs posted since %s; %d contacts skipped (emailed in the last 30 days)",
             len(todays_jobs), since, before - len(contacts))
    rows = marketing.build_rows(todays_jobs, contacts, excluded, today)
    out = Path(args.out) / "marketing" / f"Marketing_List_{today}.xlsx"
    marketing.write_sheet(rows, out, Path(args.db).parent / "marketing_template.xlsx")
    log.info("marketing sheet: %d rows (%d with a contact) -> %s",
             len(rows), sum(1 for r in rows if r[6]), out)
    return out


def cmd_marketing(args, config) -> int:
    store = Store(args.db)
    today = date.today().isoformat()
    start = marketing_window(config, today)
    if start is None:
        store.close()
        log.info("weekend: no marketing sheet today; jobs are held for the next marketing day")
        return 0
    rows = [r for r in store.active(since=start) if start <= r["first_seen"] <= today]
    store.close()
    return 0 if write_marketing_sheet(args, rows, today) else 1


def cmd_report(args, config) -> int:
    store = Store(args.db)
    rows = store.active(since=(date.today() - timedelta(days=args.keep_days)).isoformat())
    store.close()
    report.write_all(Path(args.out), rows, date.today().isoformat(), config.get("institution_types"))
    log.info("rebuilt reports from history: %d active jobs", len(rows))
    return 0


def cmd_backup(args, config) -> int:
    from .backup import pack
    out = Path(args.out) / "backup" / "app-bundle.b64"
    size = pack(ROOT, out)
    log.info("backup written to %s (%d KB)", out, size // 1024)
    return 0


def cmd_validate(args, config) -> int:
    """Check every configured company board and Workday site, and report which respond."""
    session = sources.make_session()
    bad = 0
    for kind, fn in ats.FETCHERS.items():
        for token, company in (config.get(kind) or {}).items():
            try:
                jobs = fn(token, company, session)
                lending = [j for j in jobs if is_us(j.location) and classify(j)]
                status = f"{len(jobs):4d} postings, {len(lending):3d} US lending" if jobs else "EMPTY or NOT FOUND"
            except Exception as e:
                status = f"ERROR {e}"
            bad += status.startswith(("EMPTY", "ERROR"))
            print(f"{kind:10s} {token:22s} {status}")
    for site in config.get("workday") or []:
        try:
            jobs = workday.fetch_site(site, ["loan"], session, max_pages=1)
            status = f"{len(jobs):4d} postings for 'loan'"
        except Exception as e:
            status, bad = f"ERROR {e}", bad + 1
        print(f"{'workday':10s} {site.get('company', '?'):22s} {status}")
    for name, keys in {"adzuna": ["ADZUNA_APP_ID", "ADZUNA_APP_KEY"], "jsearch": ["RAPIDAPI_KEY"]}.items():
        print(f"{name:10s} {'(api key)':22s} {'configured' if all(os.getenv(k) for k in keys) else 'not configured'}")
    return 1 if bad else 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="jobscraper", description="Daily US lending jobs scraper")
    p.add_argument("command", choices=["run", "validate", "report", "backup", "marketing"], nargs="?", default="run")
    p.add_argument("--config", default=str(ROOT / "config.yaml"))
    p.add_argument("--db", default=str(ROOT / "data" / "jobs.db"))
    p.add_argument("--out", default=str(ROOT / "docs"), help="where CSVs and index.html go")
    p.add_argument("--keep-days", type=int, default=14,
                   help="show jobs seen within this many days (older ones are treated as filled)")
    p.add_argument("--days", type=int,
                   help="only keep jobs posted within this many days (overrides max_age_days)")
    p.add_argument("--all-states", action="store_true",
                   help="search every state today instead of rotating (uses many more API requests)")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    Path(args.db).parent.mkdir(parents=True, exist_ok=True)
    config = load_config(args.config)
    args.config_data = config
    if args.days:
        config["max_age_days"] = args.days
        config["posted_within_days"] = args.days
    if args.all_states:
        config.setdefault("jsearch", {})["rotate_days"] = 1
        config["jsearch"]["max_per_day"] = None  # a deliberate one-off pull, so no daily cap
    return {"run": cmd_run, "validate": cmd_validate, "report": cmd_report,
            "backup": cmd_backup, "marketing": cmd_marketing}[args.command](args, config)


if __name__ == "__main__":
    sys.exit(main())

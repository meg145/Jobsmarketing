"""Daily marketing sheet: today's new jobs, matched to contacts from the master list.

Rules (from the user):
- Only contacts on the master list's "Master List" tab (validated, in Brevo). Emails on
  "Do Not Contact" are never used, and companies excluded there for industry reasons
  ("Not a target industry", "standing exclusion") are left off the sheet entirely.
- One row per contact; an email never appears twice on a day's sheet. If a company has
  several new jobs, the contact's Position cell lists them all, comma-separated.
- Companies with branches (contacts in more than one state) are matched by location:
  contacts in the job's city, else in its state, else none.
- Jobs with no contact are still listed: one row per company and location.
"""
from __future__ import annotations

import re
from collections import OrderedDict, defaultdict
from datetime import date
from pathlib import Path

from .location import STATES

HEADERS = ["Company", "Location", "First Name", "Last Name", "Title", "Phone Number", "Email",
           "Position", "Date Added"]

_SUFFIX = re.compile(r"\b(llc|l l c|inc|incorporated|corp|corporation|company|co|ltd|lp|llp|na|n a|"
                     r"fsb|ssb|pllc|the|dba)\b")
# Words dropped to get a company's "core" name, so "Rocket Mortgage" matches "Rocket Companies".
_GENERIC = re.compile(r"\b(mortgage|mortgages|bank|banking|bancorp|credit union|federal credit union|fcu|"
                      r"financial|financial services|finance|funding|lending|lender|home loans?|loans?|"
                      r"group|companies|holdings|services|capital|of america|usa|us)\b")
# Core names too common to identify one company on their own.
_COMMON = {"first", "american", "national", "united", "community", "citizens", "peoples", "people",
           "home", "security", "federal", "state", "city", "county", "union", "first national",
           "first american", "new american", "mutual", "heritage", "pacific", "atlantic", "central",
           "southern", "northern", "western", "eastern", "liberty", "freedom", "guaranteed", "rate",
           "premier", "prime", "platinum", "summit", "pinnacle", "legacy", "alliance", "family",
           "farmers", "merchants", "commerce", "commercial", "trust", "savings", "global", "direct",
           "partners", "associates", "solutions", "resources", "advisors", "management", "enterprises",
           "investments", "investment", "equity", "consulting", "ventures", "network", "systems"}
_ABBR = {v.lower(): k for k, v in STATES.items()}


def _clean(name: str) -> str:
    s = re.sub(r"\(.*?\)", " ", str(name or "").lower())
    s = s.replace("&", " and ").replace("'", "")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", _SUFFIX.sub(" ", s)).strip()


def company_keys(name: str) -> tuple[str, str]:
    """(full key, core key). Spaces are dropped so 'Cross Country' == 'CrossCountry'."""
    full = _clean(name)
    core = re.sub(r"\s+", " ", _GENERIC.sub(" ", full)).strip()
    if len(core.replace(" ", "")) < 5 or core in _COMMON:
        core = ""
    return full.replace(" ", ""), core.replace(" ", "")


def parse_location(loc: str) -> tuple[str, str, bool]:
    """(city key, state abbreviation, is_remote) from 'Columbus, OH', 'San Diego CA', 'Plano, Texas, US'."""
    s = str(loc or "").strip()
    remote = bool(re.search(r"\bremote\b", s, re.I))
    parts = [p.strip() for p in re.split(r",", re.sub(r"\b(US|USA|United States)\b\.?", "", s)) if p.strip()]
    state, city = "", ""
    words = " ".join(parts).split()
    for i in range(len(parts) - 1, -1, -1):  # state: last part that is a state name or abbreviation
        p = parts[i]
        if p.upper() in STATES:
            state, city = p.upper(), parts[i - 1] if i else ""
            break
        if p.lower() in _ABBR:
            state, city = _ABBR[p.lower()], parts[i - 1] if i else ""
            break
        m = re.match(r"^(.*?)\s+([A-Z]{2})$", p)  # "Harrisburg PA"
        if m and m.group(2) in STATES:
            state, city = m.group(2), m.group(1)
            break
    if not state and words and words[-1].upper() in STATES and len(words[-1]) == 2:
        state = words[-1].upper()
    city_key = re.sub(r"[^a-z]", "", city.lower())
    return city_key, state, remote


def short_location(loc: str) -> str:
    city, state, remote = parse_location(loc)
    raw_city = ""
    for p in [p.strip() for p in str(loc or "").split(",")]:
        if re.sub(r"[^a-z]", "", p.lower()) == city and city:
            raw_city = p
            break
    if state:
        return f"{raw_city}, {state}" if raw_city else state
    return "Remote" if remote else str(loc or "").replace(", US", "").strip()


def load_master(path: Path) -> tuple[list[dict], set[str]]:
    """Contacts from the 'Master List' tab, and companies excluded on 'Do Not Contact'."""
    import pandas as pd
    m = pd.read_excel(path, sheet_name="Master List", dtype=str).fillna("")
    dnc = pd.read_excel(path, sheet_name="Do Not Contact", dtype=str).fillna("")
    blocked = {e.strip().lower() for e in dnc["Email Address"] if e.strip()}
    excluded = {company_keys(c)[0] for c, n in zip(dnc["Company"], dnc["Notes"])
                if re.search(r"not a target industry|standing exclusion", n, re.I)}
    contacts = []
    for r in m.to_dict("records"):
        email = r["Email Address"].strip()
        if not email or email.lower() in blocked:
            continue
        city, state, remote = parse_location(r["Location"])
        contacts.append({
            "company": r["Company"].strip(), "first": r["First Name"].strip(), "last": r["Last Name"].strip(),
            "title": r["Title"].strip(), "email": email,
            "phone": r["Direct Phone Number"].strip() or r["Mobile phone"].strip(),
            "city": city, "state": state, "remote": remote, "keys": company_keys(r["Company"]),
        })
    return contacts, excluded


def save_contacts(contacts: list[dict], excluded: set[str], path: Path) -> None:
    """Compact copy of the usable contacts (Do Not Contact already removed), so the
    daily run does not need the full master workbook."""
    import json
    keep = ("company", "first", "last", "title", "email", "phone", "city", "state", "remote")
    data = {"contacts": [{k: c[k] for k in keep} for c in contacts], "excluded": sorted(excluded)}
    Path(path).write_text(json.dumps(data, separators=(",", ":")))


def load_contacts(path: Path) -> tuple[list[dict], set[str]]:
    """Contacts from the compact JSON (contacts.json) or the master workbook (.xlsx)."""
    import json
    path = Path(path)
    if path.suffix.lower() != ".json":
        return load_master(path)
    data = json.loads(path.read_text())
    contacts = [dict(c, keys=company_keys(c["company"])) for c in data["contacts"]]
    return contacts, set(data["excluded"])


def add_backup_contacts(primary: list[dict], backup: list[dict]) -> list[dict]:
    """The master list first; a backup source (Brevo) only fills in companies the master list has no one for."""
    have_full = {c["keys"][0] for c in primary}
    have_core = {c["keys"][1] for c in primary if c["keys"][1]}
    emails = {c["email"].lower() for c in primary}
    out = list(primary)
    for c in backup:
        full, core = c["keys"]
        if full in have_full or (core and core in have_core) or c["email"].lower() in emails:
            continue
        emails.add(c["email"].lower())
        out.append(dict(c, source="brevo"))
    return out


_COMPANY_WIDE = re.compile(r"human resources|\bhr\b|talent|recruit|people (operations|officer)", re.I)


class ContactIndex:
    def __init__(self, contacts: list[dict]):
        self.by_full, self.by_core = defaultdict(list), defaultdict(list)
        for c in contacts:
            full, core = c["keys"]
            self.by_full[full].append(c)
            if core:
                self.by_core[core].append(c)

    def for_company(self, name: str) -> list[dict]:
        full, core = company_keys(name)
        return self.by_full.get(full) or (self.by_core.get(core, []) if core else [])

    @staticmethod
    def for_job(contacts: list[dict], job_location: str) -> list[dict]:
        states = {c["state"] for c in contacts if c["state"]}
        if len(states) <= 1:  # one office: everyone there covers every job
            return contacts
        city, state, remote = parse_location(job_location)
        if city and state:
            same_city = [c for c in contacts if c["city"] == city and c["state"] == state]
            if same_city:
                return same_city
        if state:
            found = [c for c in contacts if c["state"] == state]
        elif remote:
            found = [c for c in contacts if c["remote"]]
        else:
            found = []
        # Nobody at the job's location (or the job gives none): HR / talent acquisition / recruiters
        # hire for every office, so they cover it.
        return found or [c for c in contacts if _COMPANY_WIDE.search(c.get("title") or "")]


# ---------------------------------------------------------------------------
# Position / location text for mail merge: clean job titles and join them as an
# English list ("A", "A and B", "A, B, and C").

_ROLE_NOUN = re.compile(
    r"\b(processors?|underwriters?|underwriting|closers?|funders?|analysts?|specialists?|officers?|assistants?|"
    r"managers?|coordinators?|administrators?|directors?|associates?|representatives?|auditors?|clerks?|lead|"
    r"president|head|examiners?|agents?|bankers?|lenders?|controllers?|supervisors?|technicians?|liaisons?|"
    r"consultants?|executives?|trainees?|partners?|reviewers?|admin|accountants?|investigators?|collectors?|"
    r"servicers?|counselors?|advisors?|writers?|team member|generalists?|preparers?|negotiators?|"
    r"mitigators?|strategists?|engineers?|members?|leaders?|chief)\b", re.I)
_VP = r"(?:assistant vice president|senior vice president|executive vice president|vice president|avp|svp|evp|vp)"
_SMALL = {"a", "an", "and", "as", "at", "but", "by", "for", "in", "of", "on", "or", "the", "to", "with"}
_UPPER = {"sba", "cre", "qc", "vp", "svp", "avp", "evp", "fha", "va", "usda", "cra", "heloc", "dscr", "abl",
          "nmls", "hmda", "trid", "ii", "iii", "iv", "ceo", "cfo", "coo", "cco", "clo", "hr", "qm", "bsa", "aml",
          "reo", "ltv", "hoa", "cpa", "c&i", "ag", "llc", "us", "usa", "it", "cpace", "pace", "hud", "gse"}


def _case_word(w: str, first: bool) -> str:
    core = w.strip("()/,.-")
    if core.lower() in _UPPER:
        return w.replace(core, core.upper())
    if not first and core.lower() in _SMALL:
        return w.lower()
    return "-".join(p[:1].upper() + p[1:].lower() for p in w.split("-"))


def _smart_case(t: str) -> str:
    letters = [c for c in t if c.isalpha()]
    if letters and not (all(c.isupper() for c in letters) or all(c.islower() for c in letters)):
        return t  # mixed case already: trust it (keeps "iBuyer", "SBA" ...)
    return " ".join(_case_word(w, i == 0) for i, w in enumerate(t.split()))


_WORK_MODE = r"(?:100%\s*)?(?:remote|hybrid|on-?site|in[- ]office|in office[^)]*|full[- ]?time|part[- ]?time|contract|temporary|temp|wfh)"


def _split_outside_parens(t: str, sep: str) -> list[str]:
    parts, depth, last = [], 0, 0
    for m in re.finditer(r"[()]|" + sep, t):
        tok = m.group(0)
        if tok == "(":
            depth += 1
        elif tok == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            parts.append(t[last:m.start()])
            last = m.end()
    parts.append(t[last:])
    return [p.strip() for p in parts if p.strip()]


def _ends_in_role(p: str) -> bool:
    words = re.sub(r"\([^)]*\)", "", p).split()
    while words and re.fullmatch(r"(?i)(i{1,3}|iv|v|\d)", words[-1]):
        words.pop()
    return bool(words) and bool(_ROLE_NOUN.fullmatch(words[-1].strip(".,/")))


def _best_segment(parts: list[str]) -> str:
    for test in (_ends_in_role, lambda p: bool(_ROLE_NOUN.search(p))):
        for p in parts:
            if test(p):
                return p
    return parts[0] if parts else ""


_FLUFF_PARENS = re.compile(r"\((?=[^)]*\b(salary|benefits?|bonus|veteran|commission|sign-on|training|immediate|"
                           r"openings?|urgent|hiring|apply|w2|1099|nights?|weekends?|shift)\b)[^)]*\)", re.I)


def clean_title(title: str) -> str:
    """A job title as it should read in a sentence: no requisition numbers, zip
    codes, locations, work-mode tags or ad copy; ALL-CAPS fixed; 'Sr.' spelled out."""
    t = re.sub(r"[​‌‍﻿]", "", title or "")
    t = re.sub(r"\s+", " ", t.replace("\n", " ")).strip()
    t = re.sub(r"^(future opening|now hiring|hiring|urgent(ly hiring)?|new)\s*[:!\-–—]?\s+", "", t, flags=re.I)
    t = _best_segment(_split_outside_parens(t, r"\s*\|\s*"))
    t = re.sub(r"\s+(job\s+)?at\s+[A-Z0-9].*$", "", t)                     # "... at OneMain Financial - Denver"
    t = re.sub(r"\s+near\s+[A-Z].*$", "", t)
    t = re.sub(r"\s+job$", "", t, flags=re.I)
    segs = _split_outside_parens(t, r"\s+[-–—]\s+|(?<=\w)-\s+|\s*[–—]\s*|:\s+")
    if len(segs) == 2 and re.fullmatch(_VP, segs[0], re.I):
        segs = [f"{segs[0]} of {segs[1]}"]
    t = _best_segment(segs)
    t = re.sub(r"\s*/\s*[A-Z][a-z]+(?: [A-Z][a-z]+)*,\s*[A-Z]{2}\b.*$", "", t)   # "/ Oxford, MS / Call"
    t = re.sub(r"^apply for an?\s+", "", t, flags=re.I)
    t = re.sub(r"(?i)^underwriting role$", "Underwriter", t)
    t = re.sub(r"\(\s*" + _WORK_MODE + r"[^)]*\)", "", t, flags=re.I)       # "(Remote)", "(Hybrid - NYC)"
    t = _FLUFF_PARENS.sub("", t)
    t = re.sub(r"^" + _WORK_MODE + r"\s+", "", t, flags=re.I)              # "Remote Senior Underwriter"
    t = re.sub(r"[\s,/]*\b" + _WORK_MODE + r"\s*$", "", t, flags=re.I)     # "... Remote"
    t = re.sub(r"\breq(uisition)?\.?\s*(#|no\.?|id)?\s*:?\s*[\w-]*\d[\w-]*", "", t, flags=re.I)
    t = re.sub(r"#\s*[\w-]*\d[\w-]*", "", t)
    t = re.sub(r"\b[A-Z]{0,3}-?\d{4,}\b", "", t)                           # job ids, zip codes
    t = re.sub(r"\(\s*\)", "", t)
    t = re.sub(r"\s+", " ", t).strip(" ,:;-–—/")
    t = re.sub(r"^\d{1,4}\s+(?=[A-Za-z])", "", t)                          # "410 SR CREDIT ANALYST IV"
    t = re.sub(r"\s+US$", "", t)                                           # "Commercial Loan Admin III US"
    t = _smart_case(t)                     # before "Sr" -> "Senior", so an ALL-CAPS title is still fixed
    t = re.sub(r"(?i)\bsr\.?(?=\s|$)", "Senior", t)
    t = re.sub(r"(?i)\bjr\.?(?=\s|$)", "Junior", t)
    # Commas inside one title would break the list grammar: reword them.
    m = re.match(r"^(.*?),\s*(senior|junior)$", t, re.I)
    if m:
        t = f"{m.group(2).title()} {m.group(1)}"
    t = re.sub(r",\s*((?:i{1,3}|iv|v|\d))$", r" \1", t, flags=re.I)
    m = re.match(r"^(manager|director|supervisor|team lead|lead)\s*,\s*(.+)$", t, re.I)
    if m and not _ends_in_role(m.group(2)):
        t = f"{m.group(2)} {m.group(1)}"
    m = re.match(r"^(" + _VP + r")\s*,\s*(.+)$", t, re.I)
    if m:
        t = f"{m.group(2)} ({m.group(1)})" if _ROLE_NOUN.search(m.group(2)) else f"{m.group(1)} of {m.group(2)}"
    m = re.match(r"^([^,]+),\s*(.+)$", t)
    if m:   # "Mortgage Operations Leader, Closing to Servicing" -> drop the tail
        a, b = m.groups()
        if _ROLE_NOUN.fullmatch(b.strip()):
            t = f"{a} {b}"                       # "Bank Loans, Officer"
        elif _ROLE_NOUN.search(a) and not _ROLE_NOUN.search(b):
            t = a
        else:
            t = f"{a}/{b.replace(', ', '/')}"
    return re.sub(r"\s+", " ", t).strip()


def join_list(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 2:
        return " and ".join(items)
    return ", ".join(items[:-1]) + ", and " + items[-1]



def _state_code(tok: str) -> str | None:
    t = tok.strip().strip(".")
    if t.upper() in STATES and len(t) == 2:
        return t.upper()
    return _ABBR.get(t.lower())


def split_locations(text: str) -> list[tuple[str, str | None]]:
    """Read any Location cell ('A, ST, B, ST, and ST', 'A and B, ST; C, ST', 'Ithaca, NY (Hybrid)')
    back into (place, state) pairs; place is '' for a whole-state entry."""
    text = re.sub(r"\s*\((?:hybrid|remote|on-?site|in[- ]office)[^)]*\)", "", text or "", flags=re.I)
    toks = [t.strip() for t in re.split(r"\s*;\s*(?:and\s+)?|,\s+and\s+|\s+and\s+|,\s*", text) if t.strip()]
    out: list[tuple[str, str | None]] = []
    pending: list[str] = []
    for i, t in enumerate(toks):
        st = _state_code(t)
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if st and len(t.strip(".")) > 2 and nxt and _state_code(nxt) and len(nxt.strip(".")) == 2:
            st = None          # "New York, NY", "Washington, DC": a city named like a state
        if st:
            if pending:
                out += [(c, st) for c in pending]
                pending = []
            else:
                out.append(("", st))
        else:
            pending.append(re.sub(r"\s+", " ", t))
    out += [(c, None) for c in pending]
    return out


def format_locations(pairs) -> str:
    """Locations as one grammatical phrase for a mail merge:
    'Dallas, TX'; 'Allen Park and Belleville, MI'; 'Corona, CA and Gig Harbor, WA';
    'Jonesboro, AR; Nashville, TN; and Yuma, AZ'. A bare state is spelled out
    ('Missouri') and dropped when a city in it is already listed."""
    if isinstance(pairs, str):
        pairs = split_locations(pairs)
    groups: dict[str, list[str]] = {}
    for place, st in pairs:
        if not place and not st:
            continue
        key = st or f"~{place.lower()}"
        cities = groups.setdefault(key, [])
        if place:
            add_unique(cities, place)
    if any(k.startswith("~") and k[1:] in {"us", "usa", "united states"} for k in groups) and len(groups) > 1:
        groups = {k: v for k, v in groups.items() if k[1:] not in {"us", "usa", "united states"}}
    parts = []
    for key, cities in groups.items():
        if key.startswith("~"):
            name = cities[0] if cities else key[1:]
            parts.append("United States" if name.lower() in {"us", "usa", "u.s."} else name)
        elif cities:
            parts.append(f"{join_list(cities)}, {key}")
        else:
            parts.append(STATES.get(key, key))
    if len(parts) < 2 or not any("," in p for p in parts):
        return join_list(parts)
    if len(parts) == 2 and not any(" and " in p for p in parts):
        return " and ".join(parts)
    return "; ".join(parts[:-1]) + "; and " + parts[-1]


def add_unique(items: list[str], item: str) -> bool:
    if item and item.lower() not in {i.lower() for i in items}:
        items.append(item)
        return True
    return False


def split_positions(text: str) -> list[str]:
    """Undo join_list on a Position cell written by a person: 'A, B, and C' or 'A and B'.
    'and' or commas inside one title (e.g. 'SVP and Director of Loan Operations',
    'Payroll, Post-Closing & Funding Specialist') are kept together."""
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if not text:
        return []
    if re.search(r",\s+and\s+", text):
        head, last = re.split(r",\s+and\s+", text, maxsplit=1)
        pieces = re.split(r",\s+", head) + [last]
        items: list[str] = []
        for p in pieces:   # a piece without a role word belongs to the one before it
            if items and not _ROLE_NOUN.search(p):
                items[-1] += ", " + p
            else:
                items.append(p)
    else:
        items = [text]
    out = []
    for it in items:
        m = re.match(r"^(.+?)\s+and\s+(.+)$", it)
        if m and _ROLE_NOUN.search(m.group(2)) and (
                _ends_in_role(m.group(1)) or (re.match(_VP + r"\s*,", m.group(2), re.I) and "," in m.group(1))):
            out += [m.group(1), m.group(2)]
        else:
            out.append(it)
    return out


_EXCLUDED_TITLES = re.compile(r"merchant cash|\bmca\b|equipment financ|venture debt|film financ", re.I)


def build_rows(jobs: list[dict], contacts: list[dict], excluded: set[str], today: str) -> list[list]:
    """jobs: rows from the jobs table (company, title, location). Returns sheet rows."""
    index = ContactIndex(contacts)
    by_email: "OrderedDict[str, dict]" = OrderedDict()
    no_contact: "OrderedDict[tuple, dict]" = OrderedDict()
    for j in sorted(jobs, key=lambda j: (j["company"].lower(), j["location"], j["title"])):
        if company_keys(j["company"])[0] in excluded or _EXCLUDED_TITLES.search(j["title"]):
            continue
        loc = short_location(j["location"])
        matched = index.for_job(index.for_company(j["company"]), j["location"])
        if not matched:
            row = no_contact.setdefault(company_keys(j["company"])[0], {"company": j["company"], "locs": [], "titles": []})
            if loc:
                add_unique(row["locs"], loc)
            add_unique(row["titles"], clean_title(j["title"]))
            continue
        for c in matched:
            row = by_email.setdefault(c["email"].lower(), {"c": c, "locs": [], "titles": []})
            add_unique(row["locs"], loc)
            add_unique(row["titles"], clean_title(j["title"]))
    rows = []
    for r in by_email.values():
        c = r["c"]
        rows.append([c["company"], format_locations([p for l in r["locs"] for p in split_locations(l)]), c["first"], c["last"], c["title"], c["phone"],
                     c["email"], join_list(r["titles"]), today])
    for r in no_contact.values():
        rows.append([r["company"], format_locations([p for l in r["locs"] for p in split_locations(l)]), "", "", "", "", "", join_list(r["titles"]), today])
    rows.sort(key=lambda r: (r[6] == "", r[0].lower(), r[1], r[3].lower()))
    return rows


def write_sheet(rows: list[list], out: Path, template: Path | None = None) -> None:
    """Fill the user's template (keeps its header formatting) or a plain sheet with the same columns."""
    import openpyxl
    from openpyxl.styles import Font
    if template and template.exists():
        wb = openpyxl.load_workbook(template)
        ws = wb.worksheets[0]
        if ws.max_row > 1:
            ws.delete_rows(2, ws.max_row)
    else:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Jobs"
        ws.append(HEADERS)
        for cell in ws[1]:
            cell.font = Font(name="Arial", bold=True)
    for r in rows:
        r = list(r)
        r[8] = date.fromisoformat(r[8]) if isinstance(r[8], str) and r[8] else r[8]
        ws.append(r)
    font = Font(name="Arial", size=10)
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.font = font
        row[8].number_format = "mm/dd/yyyy"
    widths = [32, 24, 14, 16, 34, 18, 34, 70, 12]
    for i, w in enumerate(widths):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i + 1)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)

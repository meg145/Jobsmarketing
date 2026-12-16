"""Brevo: turn the daily marketing rows into DRAFT campaigns (first email + 7-day follow-up).

Nothing here ever sends or schedules a campaign: every campaign is created without
scheduledAt, so it stays a draft until a person presses Send in Brevo.
The API key comes from the environment's network proxy, so the header value is a placeholder.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, timedelta
from pathlib import Path

from .marketing import clean_title, join_list, split_positions

API = "https://api.brevo.com/v3"
STATE = Path(__file__).resolve().parent.parent / "data" / "brevo_state.json"
FOLLOW_UP_DAYS = 7
FIRST_TEMPLATE = "NMS daily jobs - first email"
FOLLOW_TEMPLATE = "NMS daily jobs - follow-up"
ATTRIBUTES = ("OPEN_POSITIONS", "POSITIONS_A", "JOB_LOCATION")

# --- wording -------------------------------------------------------------------------

_AN_LETTERS = set("AEFHILMNORSX")          # letters whose spoken name starts with a vowel sound
_A_PREFIXES = ("uni", "use", "usu", "uti", "eu", "one", "once")
_AN_PREFIXES = ("hour", "honest", "honor", "heir")


def with_article(title: str) -> str:
    """'Underwriter' -> 'an Underwriter', 'SVP of Credit' -> 'an SVP of Credit', 'Unit Lead' -> 'a Unit Lead'."""
    t = title.strip()
    if not t:
        return t
    first = re.split(r"[\s/,-]", t, maxsplit=1)[0]
    letters = re.sub(r"[^A-Za-z]", "", first)
    if letters.isupper() and 2 <= len(letters) <= 4:       # acronym: AVP, SVP, HR, QC, MLO
        an = letters[0] in _AN_LETTERS
    else:
        low = letters.lower()
        if low.startswith(_AN_PREFIXES):
            an = True
        elif low.startswith(_A_PREFIXES):
            an = False
        else:
            an = low[:1] in set("aeiou")
    return ("an " if an else "a ") + t


def position_fields(position: str) -> tuple[str, str]:
    """Sheet Position cell -> (plain list, list with a/an on each role)."""
    items = [clean_title(p) for p in split_positions(position or "")]
    items = [i for i in items if i]
    return join_list(items), join_list([with_article(i) for i in items])


# The signature (name, phone, links) lives in data/signature.html, which is kept out of git.
_SIG_FILE = Path(__file__).resolve().parent.parent / "data" / "signature.html"
SIGNATURE = _SIG_FILE.read_text() if _SIG_FILE.exists() else ""

_WRAP = '<html><body><div style="font-family:Arial,sans-serif;font-size:14px;color:#222;line-height:1.5;max-width:640px">{}</div></body></html>'
_HI = '<p>Hi {{ contact.FIRSTNAME | default : "there" }},</p>'

FIRST_SUBJECT = "Your {{ contact.OPEN_POSITIONS }} search"
FIRST_HTML = _WRAP.format(_HI + """
<p>I saw that you're hiring for {{ contact.POSITIONS_A }}. With how tight things are in lending right now, I know it's important to find the right person without the search dragging on.</p>
<p>National Mortgage Staffing focuses exclusively on lending and banking, and many of our candidates come to us through referrals and relationships we've built over the years.</p>
<p>Our searches are contingency-based, so there's no cost unless you hire someone we introduce. If you'd like help with this search, I'd be glad to send over our agreement.</p>
<p>Thank you,</p>""" + SIGNATURE)

FOLLOW_SUBJECT = "Following up on my last email"
FOLLOW_HTML = _WRAP.format(_HI + """
<p>I wanted to follow up and see how your search for {{ contact.POSITIONS_A }} is going and if you could use any help.</p>
<p>There's no cost to review or interview candidates. A fee only applies if you make a hire through us, and with every placement we offer a guarantee, so you can feel secure in your decision.</p>
<p>If you're still hiring and would like some help, I'm happy to send over our agreement so we can start getting resumes in front of you.</p>
<p>Hope to hear from you!</p>""" + SIGNATURE)


def rows_to_contacts(rows: list[list]) -> list[dict]:
    """Marketing sheet rows -> Brevo import records (rows without an email are skipped)."""
    out, seen = [], set()
    for r in rows:
        company, loc, first, last, title, _phone, email, position = (list(r) + [""] * 9)[:8]
        email = (email or "").strip().lower()
        if not email or "@" not in email or email in seen:
            continue
        seen.add(email)
        plain, with_a = position_fields(position or "")
        out.append({"email": email, "attributes": {
            "FIRSTNAME": (first or "").strip(), "LASTNAME": (last or "").strip(),
            "COMPANY_NAME": (company or "").strip(), "JOB_TITLE": (title or "").strip(),
            "OPEN_POSITIONS": plain, "POSITIONS_A": with_a, "JOB_LOCATION": (loc or "").strip()}})
    return out


# --- API -----------------------------------------------------------------------------

class Brevo:
    def __init__(self, session=None):
        import requests
        self.s = session or requests.Session()
        self.s.headers.update({"api-key": os.getenv("BREVO_API_KEY", "proxy-injected"),
                               "accept": "application/json", "content-type": "application/json"})

    def call(self, method: str, path: str, **kw):
        r = self.s.request(method, API + path, timeout=60, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"Brevo {method} {path}: {r.status_code} {r.text[:300]}")
        return r.json() if r.text.strip() else {}

    def sender(self, email: str, name: str = "Meg Reilly") -> dict:
        for s in self.call("GET", "/senders").get("senders", []):
            if s["email"].lower() == email.lower() and s.get("active", True):
                return {"name": name or s["name"], "email": s["email"]}
        raise RuntimeError(f"No active Brevo sender for {email}")

    def ensure_attributes(self) -> None:
        have = {a["name"] for a in self.call("GET", "/contacts/attributes").get("attributes", [])}
        for name in ATTRIBUTES:
            if name not in have:
                self.call("POST", f"/contacts/attributes/normal/{name}", json={"type": "text"})

    def ensure_template(self, name: str, subject: str, html: str, sender: dict) -> int:
        """Create the template once. Never overwrite it: edits made in Brevo's editor are kept."""
        off = 0
        while True:
            page = self.call("GET", f"/smtp/templates?limit=1000&offset={off}")
            for t in page.get("templates", []):
                if t["name"] == name:
                    return t["id"]
            off += 1000
            if off >= page.get("count", 0):
                break
        return self.call("POST", "/smtp/templates", json={
            "templateName": name, "subject": subject, "htmlContent": html,
            "sender": sender, "isActive": True})["id"]

    def template(self, tid: int) -> dict:
        return self.call("GET", f"/smtp/templates/{tid}")

    def folder(self, name: str = "Daily Jobs") -> int:
        for f in self.call("GET", "/contacts/folders?limit=50").get("folders", []):
            if f["name"] == name:
                return f["id"]
        return self.call("POST", "/contacts/folders", json={"name": name})["id"]

    def make_list(self, name: str, contacts: list[dict]) -> int:
        lid = self.list_id(name) or self.call("POST", "/contacts/lists", json={"name": name, "folderId": self.folder()})["id"]
        for i in range(0, len(contacts), 500):
            self.call("POST", "/contacts/import", json={
                "jsonBody": contacts[i:i + 500], "listIds": [lid],
                "updateExistingContacts": True, "emptyContactsAttributes": False})
        return lid

    def list_id(self, name: str) -> int | None:
        """An existing list with this name (so a re-run after an error does not make a second one)."""
        fid = self.folder()
        off = 0
        while True:
            page = self.call("GET", f"/contacts/folders/{fid}/lists?limit=50&offset={off}")
            for l in page.get("lists", []):
                if l["name"] == name:
                    return l["id"]
            off += 50
            if off >= page.get("count", 0):
                return None

    def list_emails(self, lid: int) -> set[str]:
        out, off = set(), 0
        while True:
            page = self.call("GET", f"/contacts/lists/{lid}/contacts?limit=500&offset={off}")
            out |= {c["email"].lower() for c in page.get("contacts", [])
                    if not c.get("emailBlacklisted")}
            off += 500
            if off >= page.get("count", 0):
                return out

    def draft_campaign(self, name: str, template_id: int, list_id: int, tag: str) -> int:
        t = self.template(template_id)            # current (possibly hand-edited) template
        sender = {"email": t["sender"]["email"], "name": t["sender"].get("name") or "Meg Reilly"}
        body = {"name": name, "subject": t["subject"], "htmlContent": t["htmlContent"],
                "sender": sender, "replyTo": t["replyTo"] if re.fullmatch(r"[^@\s\[\]]+@[^@\s]+\.[a-z]{2,}", t.get("replyTo") or "", re.I) else sender["email"],
                "recipients": {"listIds": [list_id]}, "inlineImageActivation": False}
        return self.call("POST", "/emailCampaigns", json=body)["id"]       # no scheduledAt -> draft

    def campaign(self, cid: int) -> dict:
        return self.call("GET", f"/emailCampaigns/{cid}")


# --- daily steps ---------------------------------------------------------------------

def _state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {"days": {}}


def _save(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1))


def setup(api: Brevo, sender_email: str) -> dict:
    sender = api.sender(sender_email)
    api.ensure_attributes()
    st = _state()
    st["first_template"] = api.ensure_template(FIRST_TEMPLATE, FIRST_SUBJECT, FIRST_HTML, sender)
    st["follow_template"] = api.ensure_template(FOLLOW_TEMPLATE, FOLLOW_SUBJECT, FOLLOW_HTML, sender)
    _save(st)
    return st


def first_email(api: Brevo, rows: list[list], day: str, sender_email: str) -> dict:
    """Make today's list and the first-email draft. Re-running the same day does nothing."""
    st = setup(api, sender_email)
    if day in st["days"]:
        return st["days"][day]
    contacts = rows_to_contacts(rows)
    if not contacts:
        return {}
    lid = api.make_list(f"Daily Jobs {day}", contacts)
    cid = api.draft_campaign(f"Daily Jobs {day} - first email", st["first_template"], lid, "daily-jobs")
    st["days"][day] = {"list": lid, "campaign": cid, "contacts": len(contacts)}
    _save(st)
    return st["days"][day]


def follow_up(api: Brevo, today: str, replied: set[str]) -> dict:
    """Follow-up draft for the first email sent FOLLOW_UP_DAYS ago.

    Skipped unless that campaign was actually sent. Leaves out people who replied (emails passed in,
    found in Outlook), unsubscribed/blocklisted contacts, and anyone on a newer daily list
    (they already got a fresher email, and their merge fields now describe newer jobs).
    """
    st = _state()
    day = (date.fromisoformat(today) - timedelta(days=FOLLOW_UP_DAYS)).isoformat()
    d = st["days"].get(day)
    if not d or "follow_campaign" in d:
        return {"skipped": "no first email that day" if not d else "already made"}
    camp = api.campaign(d["campaign"])
    if camp.get("status") != "sent":
        return {"skipped": f"first email from {day} was not sent (status {camp.get('status')})"}
    keep = api.list_emails(d["list"])
    newer = set()
    for other, od in st["days"].items():
        if other > day:
            newer |= api.list_emails(od["list"])
    keep -= newer | {e.lower() for e in replied}
    if not keep:
        d["follow_campaign"] = 0
        _save(st)
        return {"skipped": "nobody left to follow up with"}
    name = f"Daily Jobs {day} - follow-up"
    lid = api.list_id(name) or api.call("POST", "/contacts/lists", json={"name": name, "folderId": api.folder()})["id"]
    emails = sorted(keep)
    for i in range(0, len(emails), 150):
        api.call("POST", f"/contacts/lists/{lid}/contacts/add", json={"emails": emails[i:i + 150]})
    cid = api.draft_campaign(f"Daily Jobs {day} - follow-up", st["follow_template"], lid, "daily-jobs-follow-up")
    d.update({"follow_list": lid, "follow_campaign": cid, "follow_contacts": len(emails)})
    _save(st)
    return d


def due_follow_up(api: Brevo, today: str) -> dict:
    """What a follow-up today would cover: the day, whether it was sent, and its recipients (for the reply check)."""
    st = _state()
    day = (date.fromisoformat(today) - timedelta(days=FOLLOW_UP_DAYS)).isoformat()
    d = st["days"].get(day)
    if not d:
        return {"day": day, "due": False}
    status = api.campaign(d["campaign"]).get("status")
    due = status == "sent" and "follow_campaign" not in d
    return {"day": day, "due": due, "status": status,
            "emails": sorted(api.list_emails(d["list"])) if due else []}


def main(argv=None) -> None:
    import argparse
    import openpyxl
    p = argparse.ArgumentParser(prog="python -m jobscraper.brevo")
    p.add_argument("step", choices=["setup", "first", "due", "follow"])
    p.add_argument("--day", default=date.today().isoformat())
    p.add_argument("--sheet", help="marketing sheet .xlsx (for first)")
    p.add_argument("--sender", default=os.getenv("BREVO_SENDER", ""))
    p.add_argument("--replied", help="file with one email per line who replied (for follow)")
    p.add_argument("--out", help="write the due follow-up's recipients here, one per line (for due)")
    a = p.parse_args(argv)
    api = Brevo()
    if a.step == "setup":
        res = setup(api, a.sender)
    elif a.step == "first":
        ws = openpyxl.load_workbook(a.sheet, read_only=True).worksheets[0]
        rows = [list(r) for r in ws.iter_rows(min_row=2, values_only=True)]
        res = first_email(api, rows, a.day, a.sender)
    elif a.step == "due":
        res = due_follow_up(api, a.day)
        if a.out:
            Path(a.out).write_text("\n".join(res.get("emails", [])))
        res["emails"] = len(res.get("emails", []))
    else:
        replied = set(Path(a.replied).read_text().split()) if a.replied else set()
        res = follow_up(api, a.day, replied)
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()

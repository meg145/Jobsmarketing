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
FOLLOW_UP_DAYS = 6          # user, Dec 20: follow up 6 days after the first email ...
FOLLOW_UP_TIME = "12:30"    # ... at 12:30 PM Eastern, as one email, moved to the next business day if needed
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

    def schedule(self, cid: int, when: str) -> None:
        """Schedule a campaign (ISO time with offset). Only used when the user chose send times."""
        self.call("PUT", f"/emailCampaigns/{cid}", json={"scheduledAt": when})

    def campaign(self, cid: int) -> dict:
        return self.call("GET", f"/emailCampaigns/{cid}")


# --- daily steps ---------------------------------------------------------------------

BATCH_SIZE = 100


def _state() -> dict:
    st = json.loads(STATE.read_text()) if STATE.exists() else {}
    st.setdefault("days", {})
    st.setdefault("campaigns", [])
    return st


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


def _new_list(api: Brevo, name: str, emails: list[str]) -> int:
    lid = api.list_id(name) or api.call("POST", "/contacts/lists", json={"name": name, "folderId": api.folder()})["id"]
    for i in range(0, len(emails), 150):
        api.call("POST", f"/contacts/lists/{lid}/contacts/add", json={"emails": emails[i:i + 150]})
    return lid


def _wait_for_import(api: Brevo, lid: int, expected: int, sleep=None) -> list[str]:
    """Brevo imports in the background: wait until the list stops growing, then return sendable emails."""
    import time
    sleep = sleep or time.sleep
    last, still = -1, 0
    for _ in range(40):
        n = api.call("GET", f"/contacts/lists/{lid}").get("uniqueSubscribers", 0)
        if n >= expected:
            break
        still = still + 1 if n == last else 0
        if still >= 4:
            break
        last = n
        sleep(5)
    return api.list_emails(lid)


def bounce_risky(api: Brevo, emails: list[str]) -> set[str]:
    """Addresses not worth sending to: any past hard bounce, or 2+ soft bounces and never delivered.
    Mostly company mail servers that filter bulk email; sending to them only raises the bounce rate."""
    import urllib.parse
    from concurrent.futures import ThreadPoolExecutor

    def check(e):
        try:
            st = api.call("GET", f"/contacts/{urllib.parse.quote(e)}/campaignStats")
        except Exception:
            return None
        hard = len(st.get("hardBounces") or [])
        soft = len(st.get("softBounces") or [])
        dl = st.get("delivered")
        delivered = len(dl) if isinstance(dl, list) else 0
        return e if hard or (soft >= 2 and not delivered) else None

    with ThreadPoolExecutor(6) as ex:
        return {e for e in ex.map(check, emails) if e}


# --- send the strict companies from Outlook --------------------------------------------
# Some companies' mail servers (mostly banks) reject every email sent through Brevo, often with
# "Domain-IP blocklisted" because of Brevo's shared IPs. Those contacts get Outlook drafts instead.

BLOCKED = STATE.parent / "blocked_domains.json"
OUTLOOK_DIR = STATE.parent / "outlook_drafts"


def _domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower()


def _blocked_state() -> dict:
    b = json.loads(BLOCKED.read_text()) if BLOCKED.exists() else {}
    b.setdefault("domains", {})
    b.setdefault("learned", [])
    return b


def blocked_domains() -> set[str]:
    """Domains where nearly every Brevo email bounced (at least 2 sent)."""
    return {d for d, v in _blocked_state()["domains"].items() if v["sent"] >= 2 and v["bounced"] >= 0.8 * v["sent"]}


def learn_bounces(api: Brevo, min_age_hours: float = 6) -> dict:
    """Tally sent/bounced per domain for every sent first-email or follow-up campaign not yet counted."""
    import urllib.parse
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timezone
    st, b = _state(), _blocked_state()
    done = []
    pairs = [(c["campaign"], c["list"]) for c in st["campaigns"]]
    pairs += [(c["follow_campaign"], c["follow_list"]) for c in st["campaigns"] if c.get("follow_campaign")]
    for cid, lid in pairs:
        if cid in b["learned"]:
            continue
        camp = api.campaign(cid)
        sent_at = camp.get("sentDate") or ""
        if camp.get("status") != "sent" or not sent_at:
            continue
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(sent_at.replace("Z", "+00:00"))).total_seconds() / 3600
        if age < min_age_hours:
            continue
        emails = sorted(api.list_emails(lid) | set())

        def bounced(e):
            try:
                cs = api.call("GET", f"/contacts/{urllib.parse.quote(e)}/campaignStats")
            except Exception:
                return e, False
            return e, any(x.get("campaignId") == cid for x in (cs.get("softBounces") or []) + (cs.get("hardBounces") or []))

        with ThreadPoolExecutor(6) as ex:
            for e, bnc in ex.map(bounced, emails):
                d = b["domains"].setdefault(_domain(e), {"sent": 0, "bounced": 0})
                d["sent"] += 1
                d["bounced"] += int(bnc)
        b["learned"].append(cid)
        done.append(cid)
    BLOCKED.write_text(json.dumps(b, indent=1))
    return {"campaigns_counted": done, "blocked_domains": sorted(blocked_domains())}


def outlook_draft(contact: dict) -> dict:
    """The first email as a ready-to-create Outlook draft (same wording as the Brevo template)."""
    from html import escape
    a = contact["attributes"]
    first = (a.get("FIRSTNAME") or "").split(" ")[0] or "there"
    body = (f"<p>Hi {escape(first)},</p>"
            f"<p>I saw that you're hiring for {escape(a.get('POSITIONS_A') or 'this role')}. With how tight things are in "
            "lending right now, I know it's important to find the right person without the search dragging on.</p>"
            "<p>National Mortgage Staffing focuses exclusively on lending and banking, and many of our candidates come "
            "to us through referrals and relationships we've built over the years.</p>"
            "<p>Our searches are contingency-based, so there's no cost unless you hire someone we introduce. If you'd "
            "like help with this search, I'd be glad to send over our agreement.</p>"
            "<p>Thank you,</p><p>Meg Reilly<br><i>President</i><br>National Mortgage Staffing</p>")
    return {"to": contact["email"], "company": a.get("COMPANY_NAME", ""),
            "subject": f"Your {a.get('OPEN_POSITIONS') or 'open role'} search", "html": body}


def save_outlook_drafts(day: str, contacts: list[dict]) -> Path | None:
    if not contacts:
        return None
    OUTLOOK_DIR.mkdir(parents=True, exist_ok=True)
    out = OUTLOOK_DIR / f"{day}.json"
    out.write_text(json.dumps([outlook_draft(c) for c in contacts], indent=1))
    return out


# --- "not interested": pause the job emails, keep them for mass mailers ---------------
# Replies the user files in Outlook "remove from marketing list" pause that person's daily job
# emails and follow-ups for PAUSE_DAYS from the reply date. They stay in Brevo and on every other
# list, so mass mailers still reach them, and they come back automatically when the pause ends.

PAUSED = STATE.parent / "paused.json"
PAUSE_DAYS = 90

# --- never email the same person twice in a row -------------------------------------------
# Everyone who gets a first email (Brevo batch or Outlook draft) is recorded with the day.
# For COOLDOWN_DAYS nobody is emailed again, even if their job is found again on another site.
CONTACTED = None          # tests may point this at a temporary file
COOLDOWN_DAYS = 30


def _contacted_path() -> Path:
    return CONTACTED or STATE.parent / "contacted.json"


def _contacted_all() -> dict:
    p = _contacted_path()
    return json.loads(p.read_text()) if p.exists() else {}


def record_contacted(emails, day: str) -> None:
    c = _contacted_all()
    for e in emails:
        e = e.strip().lower()
        if e and day > c.get(e, ""):
            c[e] = day
    _contacted_path().write_text(json.dumps(c, indent=1, sort_keys=True))


def recently_contacted(day: str, days: int = COOLDOWN_DAYS) -> set[str]:
    """People emailed in the `days` before `day` (not counting `day` itself)."""
    start = (date.fromisoformat(day) - timedelta(days=days)).isoformat()
    return {e for e, d in _contacted_all().items() if start <= d < day}


def _paused_all() -> dict:
    return json.loads(PAUSED.read_text()) if PAUSED.exists() else {}


def pause(emails_with_dates: dict[str, str], days: int = PAUSE_DAYS) -> dict:
    """{email: reply date YYYY-MM-DD} -> recorded with an end date; a later reply extends the pause."""
    p = _paused_all()
    for e, d in emails_with_dates.items():
        until = (date.fromisoformat(d[:10]) + timedelta(days=days)).isoformat()
        e = e.strip().lower()
        if until > p.get(e, {}).get("until", ""):
            p[e] = {"since": d[:10], "until": until}
    PAUSED.write_text(json.dumps(p, indent=1))
    return p


def paused(today: str | None = None) -> set[str]:
    """Paused people; an entry "@domain" pauses everyone at that company."""
    today = today or date.today().isoformat()
    return {e for e, v in _paused_all().items() if v["until"] > today}


def is_paused(email: str, stop: set[str]) -> bool:
    email = email.lower()
    return email in stop or "@" + _domain(email) in stop


def unschedule_paused(api: Brevo, today: str | None = None) -> list[str]:
    """Take paused people out of any first-email or follow-up list that has not been sent yet."""
    st, gone = _state(), []
    stop = paused(today)
    if not stop:
        return gone
    lists = []
    for c in st["campaigns"]:
        lists.append((c["campaign"], c["list"]))
        if c.get("follow_campaign"):
            lists.append((c["follow_campaign"], c["follow_list"]))
    for cid, lid in lists:
        if api.campaign(cid).get("status") == "sent":
            continue
        hit = sorted(e for e in api.list_emails(lid) if is_paused(e, stop))
        if hit:
            api.call("POST", f"/contacts/lists/{lid}/contacts/remove", json={"emails": hit})
            gone += hit
    return gone


def first_email(api: Brevo, rows: list[list], day: str, sender_email: str, batch_size: int = BATCH_SIZE,
                sleep=None) -> list[dict]:
    """Import the day's contacts into "Daily Jobs <day>", then make one draft per batch of batch_size
    sendable contacts (blocklisted/unsubscribed ones are left out), so batches can be sent on different days.
    Re-running the same day does nothing."""
    st = setup(api, sender_email)
    if day in st["days"]:
        return [c for c in st["campaigns"] if c["day"] == day]
    stop, recent = paused(day), recently_contacted(day)
    never = never_contact()
    contacts = [c for c in rows_to_contacts(rows) if not is_paused(c["email"], stop) and c["email"] not in recent
                and not is_never_contact(c["email"], never)]
    if not contacts:
        return []
    master = api.make_list(f"Daily Jobs {day}", contacts)
    sendable = _wait_for_import(api, master, len(contacts), sleep)
    order = [c["email"] for c in contacts if c["email"] in sendable]          # keep sheet order (by company)
    risky = bounce_risky(api, order)
    strict = blocked_domains()
    to_outlook = [e for e in order if e in risky or _domain(e) in strict]      # these get Outlook drafts
    order = [e for e in order if e not in set(to_outlook)]
    by_email = {c["email"]: c for c in contacts}
    save_outlook_drafts(day, [by_email[e] for e in to_outlook])
    chunks = [order[i:i + batch_size] for i in range(0, len(order), batch_size)]
    made = []
    for n, chunk in enumerate(chunks, 1):
        label = f"Daily Jobs {day} - batch {n} of {len(chunks)}"
        lid = _new_list(api, label, chunk)
        cid = api.draft_campaign(f"{label} - first email", st["first_template"], lid, "daily-jobs")
        made.append({"day": day, "batch": n, "of": len(chunks), "list": lid, "campaign": cid, "contacts": len(chunk)})
        st["campaigns"].append(made[-1])
        _save(st)
    record_contacted(order + to_outlook, day)
    try:   # every day's contacts also go into the mass-marketing batches (user, Dec 18)
        mass = add_to_mass_batch(api, contacts)
    except Exception as e:      # never let this block the day's emails
        mass = {"error": str(e)}
    st["days"][day] = {"mass_batch": mass, "list": master, "contacts": len(contacts), "sendable": len(order), "batches": len(chunks),
                       "skipped_bouncers": len(risky), "outlook_drafts": len(to_outlook)}
    _save(st)
    return made


# --- never contact ------------------------------------------------------------------------
# Companies the user never wants contacted in any way, mass mailers included (user, Dec 20: Hunt).
# config.yaml never_contact_domains; checked by the daily emails, follow-ups and the holiday batches.

def never_contact() -> set[str]:
    import yaml
    f = Path(__file__).resolve().parent.parent / "config.yaml"
    cfg = (yaml.safe_load(f.read_text()) or {}) if f.exists() else {}
    return {d.lower().lstrip("@") for d in cfg.get("never_contact_domains") or []}


def is_never_contact(email: str, domains: set[str] | None = None) -> bool:
    domains = never_contact() if domains is None else domains
    return _domain(email) in domains


# --- mass-marketing batches ---------------------------------------------------------------
# Every new contact also goes into the user's mass-marketing lists ("Batch N 2027" in the
# "2027 Validated Marketing" folder): the newest batch is filled to BATCH_CAP, then the next
# one is created in the same folder (user, Dec 18).

MASS_FOLDER = "2027 Validated Marketing"
BATCH_CAP = 800
_BATCH_NAME = re.compile(r"^Batch (\d+)(?: (\d{4}))?$")


def _all_lists(api: "Brevo") -> list[dict]:
    out, off = [], 0
    while True:
        page = api.call("GET", f"/contacts/lists?limit=50&offset={off}").get("lists", [])
        out += page
        if len(page) < 50:
            return out
        off += 50


def _all_list_members(api: "Brevo", lid: int) -> set[str]:
    """Every address on a list, blocklisted ones included (list_emails skips those)."""
    out, off = set(), 0
    while True:
        page = api.call("GET", f"/contacts/lists/{lid}/contacts?limit=500&offset={off}").get("contacts", [])
        out |= {c["email"].lower() for c in page}
        if len(page) < 500:
            return out
        off += 500


def mass_batches(api: "Brevo") -> tuple[int, list[dict]]:
    """(folder id, the folder's "Batch N" lists sorted by N)."""
    folders = api.call("GET", "/contacts/folders?limit=50").get("folders", [])
    fid = next((f["id"] for f in folders if f["name"] == MASS_FOLDER), None)
    if fid is None:
        raise RuntimeError(f"Brevo folder {MASS_FOLDER!r} not found")
    lists = [l for l in _all_lists(api) if l.get("folderId") == fid and _BATCH_NAME.match(l["name"])]
    lists = [l for l in lists if l.get("uniqueSubscribers") or _BATCH_NAME.match(l["name"]).group(2)]   # skip empty unnamed-year strays
    return fid, sorted(lists, key=lambda l: int(_BATCH_NAME.match(l["name"]).group(1)))


def add_to_mass_batch(api: "Brevo", contacts: list[dict], cap: int = BATCH_CAP) -> dict:
    """Add contacts ({"email", "attributes"}) not already in any batch to the newest batch,
    starting "Batch N+1 <year>" in the same folder whenever the current one reaches cap."""
    fid, batches = mass_batches(api)
    have = set()
    for l in batches:
        have |= _all_list_members(api, l["id"])
    seen, todo = set(), []
    never = never_contact()     # only the never-contact companies are kept out of the holiday batches (user, Dec 20)
    for c in contacts:
        e = c["email"].strip().lower()
        if e and e not in have and e not in seen and not is_never_contact(e, never):
            seen.add(e)
            todo.append({"email": e, "attributes": {k: v for k, v in (c.get("attributes") or {}).items() if v}})
    added: dict[str, int] = {}
    cur = batches[-1]
    year = _BATCH_NAME.match(cur["name"]).group(2) or str(date.today().year + 1)
    size = len(_all_list_members(api, cur["id"]))
    while todo:
        if size >= cap:
            n = int(_BATCH_NAME.match(cur["name"]).group(1)) + 1
            name = f"Batch {n} {year}"
            cur = {"id": api.call("POST", "/contacts/lists", json={"name": name, "folderId": fid})["id"], "name": name}
            size = 0
        chunk, todo = todo[:cap - size], todo[cap - size:]
        api.call("POST", "/contacts/import", json={"jsonBody": chunk, "listIds": [cur["id"]],
                                                   "updateExistingContacts": True, "emptyContactsAttributes": False})
        added[cur["name"]] = added.get(cur["name"], 0) + len(chunk)
        size += len(chunk)
    return {"added": added, "already_in_a_batch": len(contacts) - len(seen)}


def _sent_on(camp: dict) -> str:
    return (camp.get("sentDate") or "")[:10]


# --- follow-up dates -----------------------------------------------------------------------

def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def us_holidays(year: int) -> set[date]:
    """US federal (bank) holidays, with Saturday ones observed Friday and Sunday ones observed Monday."""
    fixed = [date(year, 1, 1), date(year, 6, 19), date(year, 7, 4), date(year, 11, 11), date(year, 12, 25)]
    out = set()
    for d in fixed:
        out.add(d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1) if d.weekday() == 6 else d)
    out |= {_nth_weekday(year, 1, 0, 3), _nth_weekday(year, 2, 0, 3), _last_weekday(year, 5, 0),
            _nth_weekday(year, 9, 0, 1), _nth_weekday(year, 10, 0, 2), _nth_weekday(year, 11, 3, 4)}
    nxt = date(year + 1, 1, 1)
    if nxt.weekday() == 5:          # Jan 1 on a Saturday is observed Dec 31
        out.add(date(year, 12, 31))
    return out


def next_business_day(d: date) -> date:
    while d.weekday() >= 5 or d in us_holidays(d.year):
        d += timedelta(days=1)
    return d


def follow_up_date(sent_day: str) -> str:
    """FOLLOW_UP_DAYS after the first email, moved to the next business day for weekends and holidays."""
    return next_business_day(date.fromisoformat(sent_day[:10]) + timedelta(days=FOLLOW_UP_DAYS)).isoformat()


def follow_up_at(day: str) -> str:
    """FOLLOW_UP_TIME Eastern on that day, as an ISO time with the right offset (EST or EDT)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    h, m = map(int, FOLLOW_UP_TIME.split(":"))
    return datetime(*map(int, day.split("-")), h, m, tzinfo=ZoneInfo("America/New_York")).isoformat()


def due_follow_ups(api: Brevo, today: str) -> list[dict]:
    """First-email batches whose follow-up day (the one she chose, else FOLLOW_UP_DAYS later moved to a business
    day) has come and that have no follow-up yet, with their sendable emails."""
    st = _state()
    due = []
    for c in st["campaigns"]:
        if "follow_campaign" in c:
            continue
        camp = api.campaign(c["campaign"])
        if camp.get("status") != "sent" or not _sent_on(camp):
            continue
        when = c["follow_at"][:10] if c.get("follow_at") else follow_up_date(_sent_on(camp))
        if when <= today:
            due.append({**c, "sent": _sent_on(camp), "emails": sorted(api.list_emails(c["list"]))})
    return due


def follow_up(api: Brevo, today: str, replied: set[str]) -> list[dict]:
    """A follow-up draft for every batch whose first email went out FOLLOW_UP_DAYS or more ago.

    Leaves out people who replied (emails passed in, found in Outlook), unsubscribed/blocklisted contacts,
    and anyone in a batch that was SENT after this one (they already got a fresher email, and their
    merge fields now describe newer jobs).
    """
    st = _state()
    replied = {e.lower() for e in replied}
    sent = {}
    for c in st["campaigns"]:
        camp = api.campaign(c["campaign"])
        if camp.get("status") == "sent":
            sent[c["campaign"]] = camp.get("sentDate") or ""
    made = []
    for d in due_follow_ups(api, today):
        mine = sent[d["campaign"]]
        newer = set()
        for c in st["campaigns"]:
            if sent.get(c["campaign"], "") > mine:
                newer |= api.list_emails(c["list"])
        stop = paused(today)
        keep = sorted(e for e in set(d["emails"]) - newer - replied if not is_paused(e, stop))
        entry = next(c for c in st["campaigns"] if c["campaign"] == d["campaign"])
        if not keep:
            entry["follow_campaign"] = 0
            _save(st)
            continue
        label = f"Daily Jobs {d['day']} - batch {d['batch']} of {d['of']} - follow-up"
        lid = _new_list(api, label, keep)
        cid = api.draft_campaign(label, st["follow_template"], lid, "daily-jobs-follow-up")
        if not entry.get("follow_at"):     # the user's rule: 6 days later, next business day, 12:30 PM ET
            entry["follow_at"] = follow_up_at(follow_up_date(d["sent"]))
        if entry["follow_at"][:10] >= today:
            api.schedule(cid, entry["follow_at"])
            entry["follow_scheduled"] = entry["follow_at"]
        entry.update({"follow_list": lid, "follow_campaign": cid, "follow_contacts": len(keep),
                      "left_out_replied": len(set(d["emails"]) & replied)})
        _save(st)
        made.append(entry)
    return made


BREVO_CONTACTS = STATE.parent / "brevo_contacts.json"


def export_contacts(api: Brevo, out: Path = BREVO_CONTACTS) -> int:
    """Save Brevo's business contacts (those with a company name, not blocklisted) in the same
    shape as contacts.json, so they can back up the master list when matching jobs to contacts."""
    from .marketing import parse_location
    rows, off = [], 0
    while True:
        page = api.call("GET", f"/contacts?limit=1000&offset={off}")
        for c in page.get("contacts", []):
            a = c.get("attributes", {})
            if c.get("emailBlacklisted") or not a.get("COMPANY_NAME") or "@" not in c.get("email", ""):
                continue
            city, state, remote = parse_location(a.get("OFFICE_LOCATION") or "")
            rows.append({"company": str(a["COMPANY_NAME"]).strip(), "first": a.get("FIRSTNAME") or "",
                         "last": a.get("LASTNAME") or "", "title": a.get("JOB_TITLE") or "",
                         "email": c["email"].lower(), "phone": "", "city": city, "state": state, "remote": remote})
        off += 1000
        if off >= page.get("count", 0) or not page.get("contacts"):
            break
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"contacts": rows, "excluded": []}))
    return len(rows)


def read_contact_file(path: Path, day: str | None = None) -> list[dict]:
    """Contacts from a pasted list, minus never-contact companies (the user wants nothing else skipped)."""
    import csv
    if path.suffix == ".json":
        rows = json.loads(path.read_text())
    else:
        rows = list(csv.DictReader(path.open(), delimiter="\t" if path.suffix in (".tsv", ".txt") else ","))
    never = never_contact()
    out = []
    for r in rows:
        r = {k.strip().upper(): (v or "").strip() for k, v in r.items() if k}
        e = (r.get("EMAIL") or "").lower()
        company = r.get("COMPANY_NAME") or r.get("COMPANY") or ""
        if not e or is_never_contact(e, never):
            continue
        out.append({"email": e, "attributes": {"FIRSTNAME": r.get("FIRSTNAME", ""), "LASTNAME": r.get("LASTNAME", ""),
                                               "COMPANY_NAME": company, "JOB_TITLE": r.get("JOB_TITLE", "")}})
    return out


def main(argv=None) -> None:
    import argparse
    import openpyxl
    p = argparse.ArgumentParser(prog="python -m jobscraper.brevo")
    p.add_argument("step", choices=["setup", "first", "due", "follow", "schedule", "export", "learn", "pause", "batch"])
    p.add_argument("--contacts", help="for batch: .tsv/.csv with EMAIL, FIRSTNAME, LASTNAME, COMPANY(_NAME), JOB_TITLE, or a JSON list")
    p.add_argument("--pauses", help="for pause: JSON file {email: reply date} from the 'remove from marketing list' folder")
    p.add_argument("--plan", help="for schedule: JSON file [{campaign, first_at, follow_at}] (times with offset)")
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
        made = first_email(api, rows, a.day, a.sender)
        od = OUTLOOK_DIR / f"{a.day}.json"
        res = {"brevo_batches": made, "outlook_drafts_file": str(od) if od.exists() else None,
               "outlook_drafts": len(json.loads(od.read_text())) if od.exists() else 0}
    elif a.step == "due":
        due = due_follow_ups(api, a.day)
        if a.out:
            Path(a.out).write_text("\n".join(sorted({e for d in due for e in d["emails"]})))
        res = {"due": bool(due), "since": min((d["sent"] for d in due), default=None),
               "batches": [{k: d[k] for k in ("day", "batch", "of", "sent")} | {"emails": len(d["emails"])} for d in due]}
    elif a.step == "pause":
        if a.pauses:
            pause(json.loads(Path(a.pauses).read_text()))
        res = {"paused_now": sorted(paused(a.day)), "taken_out_of_unsent_batches": unschedule_paused(api, a.day)}
    elif a.step == "learn":
        res = learn_bounces(api)
    elif a.step == "batch":
        res = add_to_mass_batch(api, read_contact_file(Path(a.contacts), a.day))
    elif a.step == "export":
        res = {"brevo_contacts": export_contacts(api)}
    elif a.step == "schedule":
        st = _state()
        res = []
        for item in json.loads(Path(a.plan).read_text()):
            entry = next(c for c in st["campaigns"] if c["campaign"] == item["campaign"])
            if item.get("first_at"):
                api.schedule(entry["campaign"], item["first_at"])
                entry["first_at"] = item["first_at"]
            if item.get("follow_at"):
                entry["follow_at"] = item["follow_at"]
            _save(st)
            res.append({k: entry.get(k) for k in ("batch", "campaign", "first_at", "follow_at")})
    else:
        replied = set(Path(a.replied).read_text().split()) if a.replied else set()
        res = follow_up(api, a.day, replied)
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()

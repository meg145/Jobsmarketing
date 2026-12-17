"""Decide whether a posting is a loan / mortgage / private lending job, and which category it fits.

The filter is deliberately strict: the job TITLE must name a lending function
(loan officer, underwriter, processor, closer, originator, credit risk/policy, ...).
That applies at fintech lenders too: their underwriting and credit roles are kept,
while tech, product, data, legal and marketing roles are dropped everywhere.
"""
from __future__ import annotations

import re

from .models import Job

# Checked in order. A job can match more than one category.
CATEGORIES: dict[str, list[str]] = {
    # Retail, wholesale, correspondent, non-QM and reverse mortgage lending
    "Mortgage Lending": [
        r"mortgage", r"home (lending|loan|equity)", r"\bmlo\b", r"\bnmls\b", r"\bheloc\b",
        r"\bfha\b", r"\bva\b.*(loan|underwrit)", r"residential (lending|loan|underwrit)",
        r"wholesale (account executive|lending|account manager)", r"\bnon[- ]?qm\b",
        r"correspondent (lending|account|client|sales|relationship|underwrit|purchase|loan)",
        r"\bqm\b", r"\btpo\b", r"third[- ]party origination",
    ],
    # Banks and credit unions: personal, auto, indirect, installment, member loans
    "Consumer Lending": [
        r"consumer (lending|loan|credit|underwrit)", r"personal loan", r"auto (loan|lending|finance)",
        r"indirect (lending|loan)", r"installment loan", r"member (loan|lending)", r"student loan",
        r"retail lending", r"\bpos (lending|financing)",
    ],
    "Private & Asset-Based Lending": [
        r"private (lending|lender|credit|debt|money)", r"hard money", r"direct lending",
        r"bridge (loan|lending)", r"fix[- ]and[- ]flip", r"\bdscr\b", r"\brtl\b",
        r"investor (loan|lending)", r"construction (lending|loan)", r"asset[- ]based", r"\babl\b",
        r"field exam", r"collateral (analyst|examiner|manager)", r"specialty finance", r"\bdebt fund",
        r"real estate (lending|loan|credit)",
    ],
    # Underwriting and credit decisioning, at banks, lenders and fintech lenders alike.
    "Underwriting & Credit": [
        r"underwrit", r"credit (risk|policy|analyst|officer|review|decision\w*|operations|manager|strategy)",
        r"(director|head|vp|vice president) (of )?credit\b", r"chief credit", r"loan review",
        r"income verification", r"loan verification",
    ],
}
OTHER = "Loan Operations"  # lending roles that fit none of the above

# The title must contain one of these to count as a lending job at all.
LENDING_TITLE = re.compile(
    r"\bloans?\b|lend(ing|er)|mortgage|underwrit|originat|\bmlo\b|\bnmls\b|\bheloc\b|"
    r"hard money|private (credit|debt|money)|\bdscr\b|bridge loan|fix[- ]and[- ]flip|\bnon[- ]?qm\b|"
    r"credit (risk|policy|analyst|officer|underwriter|review|decision\w*|operations)|"
    r"(director|head|vp|vice president) (of )?credit\b|chief credit|"
    r"wholesale account (executive|manager)|correspondent (lending|account|client|sales|relationship|underwrit|purchase|loan)|"
    r"asset[- ]based|\babl\b|field exam|collateral (analyst|examiner)|indirect (lending|dealer)|"
    r"home equity|\bheloc\b|"
    # Title and escrow work on real estate loans (the user wants these)
    r"\btitle (processor|examiner|closer|closing|officer|searcher|clerk|curative|coordinator|abstractor|specialist|production|analyst|assistant|agent)|"
    r"\bescrow (officer|assistant|processor|coordinator|closer|specialist|manager)",
    re.I,
)

# Roles that mention lending in the title but are not lending jobs.
TITLE_EXCLUDE = re.compile(
    r"\b(intern(ship)?|engineer(ing)?|developer|software|tech lead|technical|architect|devops|product|strategist|trading|trader|"
    r"model (governance|risk)|contact center|call center|customer service|"
    r"designer|data scientist|machine learning|\bml\b|\bai\b|counsel|attorney|paralegal|legal|"
    r"marketing|recruit\w*|talent|people partner|security|(?<!mortgage )insurance|claims|nurse|driver)\b",
    re.I,
)

_compiled = {c: [re.compile(p, re.I) for p in ps] for c, ps in CATEGORIES.items()}


# Insurers hire "underwriters" who underwrite policies, not loans.
INSURER = re.compile(r"blue cross|blue shield|insurance|assurance|casualty|\bmutual\b|\blife\b|"
                     r"progressive|allstate|geico|state farm|travelers|chubb|aflac|humana|aetna|"
                     r"\bcna\b|\baxa\b|acrisure|beazley|\blwcc\b|risk strategies|markel|zurich|the hartford|"
                     r"hartford financial|berkley|sompo|tokio marine|reinsurance|munich re|swiss re|hiscox|\baig\b|"
                     r"fm global|cincinnati financial|\bemc\b|utica|sentara|health ?care|health plan|lloyd'?s", re.I)
# For insurers "commercial" means commercial insurance lines, so it is not a sign of a lending role.
LOAN_CONTEXT = re.compile(r"loan|lend|mortgage|credit|real estate|\bcre\b|debt|non-?qm|\bbank\b|bancorp", re.I)


# Role families the user recruits for (Dec 17): processing & closing, servicing, compliance & risk,
# capital markets & secondary, mortgage accounting, loss mitigation, bankruptcy & foreclosure,
# title & escrow, operations & document processing, private and commercial lending.
# These names only exist in lending, so they count anywhere.
LENDING_ROLE = re.compile(
    r"loss mit\w*|foreclos\w*|bankruptcy|\breo\b|home retention|\bworkout\b|loan modification|default (servicing|specialist|analyst|management)|"
    r"secondary market\w*|lock desk|\bpricing desk\b|loan (delivery|purchase|boarding)|investor (delivery|reporting|accounting|relations specialist)|"
    r"\bhmda\b|fair lending|post[- ]?closing|trailing doc\w*|final doc\w*|\bpayoffs?\b|escrow (analyst|administrator|reconciliation)|"
    r"draw (administrator|specialist|coordinator|analyst)|\bfunder\b|\bhud\b|\bfha\b|\bnmls\b",
    re.I)
# Generic names (closing, collections, compliance, QC, accounting, documents...) count only at a lender.
GENERIC_ROLE = re.compile(
    r"\bclosing\b|\bcloser\b|funding|disclosure|collections?|compliance|quality control|\bqc\b|quality assurance|"
    r"\b(risk|pricing|hedge|hedging|capital markets) analyst|\btrader\b|accountant|accounting|reconciliation|cash management|"
    r"servicing|document(s|ation)?\b|\bimaging\b|collateral|\boperations (specialist|analyst|coordinator|associate|manager|supervisor)|"
    r"\bclaims\b|\bescrow\b|capital markets|whole loan|loan trad\w*|\btrading\b",
    re.I)
LENDER = re.compile(
    r"\bbank|banc|credit union|\bf?cu\b|federal credit|savings|mortgage|home ?loans?|lending|\blender|\bloans?\b|"
    r"servicing|financial|finance|capital|funding|\bcredit\b|farm credit|trust company|\btitle\b|escrow|"
    r"fannie mae|freddie mac|ginnie mae|federal home loan|newrez|rocket|mr\.? cooper|carrington|freedom|pennymac|loancare|"
    r"shellpoint|cenlar|dovenmuehle|nationstar|sofi|figure|\buwm\b|united wholesale|"
    # Employer types the user works with (Dec 17): brokers, hard/private money, title, BPO, servicers,
    # TPR / due-diligence firms, HELOC and non-QM lenders, investment firms that lend.
    r"\bbrokers?\b|brokerage|hard money|private money|private credit|private lend|\bdebt\b|\babstract\b|settlement|closing services|"
    r"lender services|loan services|mortgage services|lending services|fulfillment services|diligence|third[- ]party review|\btpr\b|valuation|"
    r"\bbpo\b|outsourc|sutherland|firstsource|infosys bpm|wipro|mphasis|digital risk|covius|clayton|consolidated analytics|situsamc|"
    r"\bamc\b|opus capital|recovco|inglet blair|canopy financial|metasource|mortgage connect|incenter|allied solutions|"
    r"selene|rushmore|specialized loan|\bsls\b|planet home|fay servicing|bsi financial|onity|\bphh\b|midland mortgage|gregory funding|"
    r"fci lender|statebridge|servicemac|loancare|newrez|ocwen|cardinal financial|"
    r"spring ?eq|\bpoint\b|hometap|unlock|splash|achieve|\baven\b|"
    r"angel oak|deephaven|acra|verus|nqm|champions funding|a&d mortgage|defy|change lending|sprout|newfi|arc home|kind lending|"
    r"homexpress|citadel servicing|logan finance|lendsure|oaktree funding|excelerate|emporium|quontic|real tpo|"
    r"jpm|jp ?morgan|chase|citi|wells fargo|pnc|truist|regions|huntington|keybank|keycorp|fifth third|\btd\b|hsbc|usaa|"
    r"citizens|first citizens|m&t|santander|ally|capital one|u\.?s\.? bank|bmo|zions|comerica|synovus|webster|valley national|"
    r"state street|nomura|credit agricole|cr[eé]dit agricole|bnp|barclays|"
    r"\bbanc|bancorp|bankers|\bfsb\b|\bnatbk\b|"
    # Nonprofit and HUD-related housing lenders (user, Dec 17)
    r"habitat for humanity|neighborhood housing|neighborworks|housing partnership|housing finance|community development|\bcdfi\b|loan fund|self-help|\bhud\b",
    re.I)
# Exceptions to TITLE_EXCLUDE for lending work that uses the same words.
EXCLUDE_EXCEPT = re.compile(
    r"secondary market\w*|"
    r"(foreclos\w*|bankruptcy|default|reo|loss mit\w*|fha|\bva\b|hud) (paralegal|claims?|specialist)|"
    r"(paralegal|claims?)\b.{0,25}\b(foreclos\w*|bankruptcy|default|reo|fha|va|hud)\b|escrow|hazard|flood",
    re.I)
# Trading words are excluded except for loan trading at a lender (capital markets / secondary).
TRADING_EXCEPT = re.compile(r"(mortgage|loan|whole loan|mbs|tba) trad(er|ing)", re.I)


def is_lending_title(title: str, company: str) -> bool:
    if TITLE_EXCLUDE.search(title) and not EXCLUDE_EXCEPT.search(title) \
            and not (TRADING_EXCEPT.search(title) and LENDER.search(company)):
        return False
    if LENDING_TITLE.search(title) or LENDING_ROLE.search(title):
        return True
    return bool(GENERIC_ROLE.search(title) and LENDER.search(company))


def classify(job: Job) -> list[str]:
    title = job.title or ""
    company = job.company or ""
    if not is_lending_title(title, company):
        return []
    if INSURER.search(company) and not LOAN_CONTEXT.search(title) and not LOAN_CONTEXT.search(company):
        return []
    desc = (job.description or "")[:6000]
    cats = []
    for cat, pats in _compiled.items():
        # A title match is decisive; from the description, two different signals are needed.
        if any(p.search(title) for p in pats) or sum(1 for p in pats if p.search(desc)) >= 2:
            cats.append(cat)
    return cats or [OTHER]


def all_categories() -> list[str]:
    return list(CATEGORIES) + [OTHER]


# --- Institution type, from the employer's name -----------------------------
_INSTITUTIONS = [
    ("Credit Union", re.compile(r"(?i:credit union|federal credit)|\b[A-Za-z]{0,5}CU\b|\bF?CU\b")),
    ("Bank", re.compile(r"\bbank|bancorp|bancshares|\bbanc\b|savings|trust company|\bn\.?a\.?$|"
                        r"jpmc|jpmorgan|\bchase\b|wells fargo|\bciti(bank|group)?\b|citizens|truist|\bpnc\b|"
                        r"capital one|\bally\b|u\.?s\.? bancorp|fifth third|keybank|m&t|regions|huntington|"
                        r"santander|\btd\b|bmo|first citizens|synchrony|discover", re.I)),
    ("Mortgage Lender", re.compile(r"mortgage|home ?loans?|home lending|\blending\b|\bfunding\b|\bnmls", re.I)),
]


def institution_type(company: str, overrides: dict | None = None) -> str:
    """Bank, Credit Union, Mortgage Lender, Fintech Lender, Private Lender... or '' if unknown."""
    if overrides and company in overrides:
        return overrides[company]
    for label, rx in _INSTITUTIONS:
        if rx.search(company or ""):
            return label
    return ""

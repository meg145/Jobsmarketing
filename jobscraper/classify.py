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


def classify(job: Job) -> list[str]:
    title = job.title or ""
    if TITLE_EXCLUDE.search(title) or not LENDING_TITLE.search(title):
        return []
    company = job.company or ""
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

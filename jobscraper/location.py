"""US location detection for free-text job locations."""
from __future__ import annotations

import re

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}  # the 50 states plus Washington DC

# Territories are left out.
_outside_states = re.compile(
    r"puerto rico|(,\s*|^)(PR|GU|VI|AS|MP)\b|"
    r"\bguam\b|virgin islands|american samoa|northern mariana|san juan,", re.I)

US_CITIES = [
    "new york", "nyc", "san francisco", "los angeles", "chicago", "boston", "seattle",
    "austin", "dallas", "houston", "miami", "atlanta", "denver", "phoenix", "charlotte",
    "detroit", "philadelphia", "washington", "salt lake", "minneapolis", "nashville",
    "san diego", "san jose", "irvine", "scottsdale", "tampa", "orlando", "columbus",
    "jersey city", "brooklyn", "plano", "frisco", "raleigh", "portland", "las vegas",
]

_us_words = re.compile(r"\b(united states|nationwide)\b", re.I)
_us_abbr = re.compile(r"\b(US|USA|U\.S\.A?)(?![a-z])")
_state_names = re.compile(r"\b(" + "|".join(STATES.values()) + r")\b", re.I)
# Abbreviations only count after a comma or as the whole string ("Austin, TX", "TX").
_state_abbr = re.compile(r"(?:,\s*|^)(" + "|".join(STATES) + r")\b(?!\.)")
_cities = re.compile(r"\b(" + "|".join(US_CITIES) + r")\b", re.I)
_non_us = re.compile(
    r"\b(canada|toronto|vancouver|montreal|ontario|united kingdom|uk|london|england|ireland|"
    r"dublin|india|bangalore|bengaluru|hyderabad|pune|mexico|brazil|germany|berlin|france|"
    r"paris|spain|poland|israel|tel aviv|philippines|manila|singapore|australia|sydney|"
    r"netherlands|amsterdam|portugal|lisbon|colombia|argentina|emea|apac|latam)\b",
    re.I,
)
_remote = re.compile(r"\b(remote|anywhere|virtual|work from home|wfh)\b", re.I)


def is_us(location: str, country: str = "") -> bool:
    if country and country.strip():
        return country.strip().upper() in {"US", "USA", "UNITED STATES", "UNITED STATES OF AMERICA"}
    loc = (location or "").strip()
    if not loc or _outside_states.search(loc):
        return False
    us_hit = bool(_us_words.search(loc) or _us_abbr.search(loc) or _state_names.search(loc)
                  or _state_abbr.search(loc) or _cities.search(loc))
    if us_hit:
        return True  # "Remote - US or Canada" still counts as hiring in the US
    if _non_us.search(loc):
        return False
    # Bare "Remote" from a US-focused company: keep it; the reader can judge.
    return bool(_remote.fullmatch(loc) or loc.lower() in {"remote", "hybrid"})


def is_remote(location: str) -> bool:
    return bool(_remote.search(location or ""))

import os
from pathlib import Path
from unittest import mock

import pytest

from jobscraper.__main__ import merge_locations
from jobscraper.classify import classify
from jobscraper.location import is_us
from jobscraper.models import Job
from jobscraper.sources import aggregators, workday
from jobscraper.store import Store


def job(title, desc="", source="adzuna", loc="Dallas, TX"):
    return Job(source=source, company="Acme", title=title, location=loc, url="https://x", description=desc)


@pytest.mark.parametrize("title,expected", [
    ("Mortgage Loan Officer", "Mortgage Lending"),
    ("Senior Mortgage Underwriter", "Mortgage Lending"),
    ("Mortgage Closer", "Mortgage Lending"),
    ("Home Equity Loan Originator", "Mortgage Lending"),
    ("HELOC Underwriter", "Mortgage Lending"),
    ("Wholesale Account Executive", "Mortgage Lending"),
    ("VA Loan Processor", "Mortgage Lending"),
    ("Private Lending Associate", "Private & Asset-Based Lending"),
    ("Hard Money Loan Officer", "Private & Asset-Based Lending"),
    ("DSCR Loan Originator", "Private & Asset-Based Lending"),
    ("Fix and Flip Loan Underwriter", "Private & Asset-Based Lending"),
    ("Construction Loan Administrator", "Private & Asset-Based Lending"),
    ("Bridge Loan Originator", "Private & Asset-Based Lending"),
    ("Credit Underwriter", "Underwriting & Credit"),
    ("Senior Underwriter, Small Business Loans", "Underwriting & Credit"),
    ("Credit Policy & Governance Associate", "Underwriting & Credit"),
    ("Director of Credit", "Underwriting & Credit"),
    ("Credit Risk Analyst", "Underwriting & Credit"),
    ("Underwriting Specialist", "Underwriting & Credit"),
    ("Commercial Loan Officer", "Loan Operations"),
    ("Loan Processor", "Loan Operations"),
    ("Credit Analyst", "Underwriting & Credit"),
    ("Auto Loan Underwriter", "Underwriting & Credit"),
])
def test_categories(title, expected):
    assert expected in classify(job(title))


def test_description_can_add_category():
    desc = "Originate DSCR and fix-and-flip loans for real estate investors."
    assert "Private & Asset-Based Lending" in classify(job("Loan Officer", desc=desc))


@pytest.mark.parametrize("title", [
    "Software Engineer", "Registered Nurse", "Insurance Underwriter", "Marketing Manager",
    # fintech / non-lending roles at lenders are dropped
    "Senior Software Engineer, Home Lending", "Product Manager, Personal Loans",
    "Data Scientist, Credit", "Tech Lead Manager, Lending", "Lead Legal Counsel - HELOC", "Credit Card Strategy Manager",
    "Collections Representative", "Capital Markets Analyst", "Senior Product Designer, Escrow",
    "Product Quality Manager, Unsecured Lending", "Senior Manager, Whole Loan Trading",
    "Contact Center Department Manager - Loan Processing", "Mortgage Product Strategist",
])
def test_not_lending(title):
    assert classify(job(title, desc="We offer student loan repayment benefits and a credit card.")) == []


@pytest.mark.parametrize("loc,ok", [
    ("Austin, TX", True), ("New York, New York, United States", True), ("Remote US", True),
    ("Remote - US or Canada", True), ("Chicago, IL, USA; San Francisco, CA, USA", True),
    ("Remote", True), ("Frisco, TX", True),
    ("Remote Canada", False), ("London, UK", False), ("São Paulo, Brazil", False),
    ("Bengaluru, India", False), ("Latin America", False), ("Remote Poland", False), ("", False),
])
def test_is_us(loc, ok):
    assert is_us(loc) is ok


def test_merge_locations():
    loc = "A"
    for x in "BCDEFG":
        loc = merge_locations(loc, x)
    assert loc == "A; B; C; D; +3 more"


def test_store_reports_only_new(tmp_path):
    s = Store(str(tmp_path / "j.db"))
    a, b = job("Mortgage Loan Officer"), job("Loan Processor")
    assert len(s.upsert([a], "2026-01-01")) == 1
    assert [j.title for j in s.upsert([a, b], "2026-01-02")] == ["Loan Processor"]
    assert len(s.active("2026-01-02")) == 2
    s.upsert([b], "2026-01-03")
    assert [r["title"] for r in s.active("2026-01-03")] == ["Loan Processor"]


class FakeResp:
    def __init__(self, data, status=200):
        self.data, self.status_code, self.headers = data, status, {}

    def json(self):
        return self.data

    def raise_for_status(self):
        pass


def test_adzuna_parsing():
    data = {"results": [{"title": "<strong>Mortgage</strong> Loan Officer", "company": {"display_name": "Bank"},
                         "location": {"display_name": "Austin, Travis County"}, "redirect_url": "https://a",
                         "description": "NMLS", "created": "2026-12-14T10:00:00Z",
                         "salary_min": 60000, "salary_max": 90000}]}
    session = mock.Mock()
    session.request.return_value = FakeResp(data)
    with mock.patch.dict(os.environ, {"ADZUNA_APP_ID": "x", "ADZUNA_APP_KEY": "y"}):
        jobs = aggregators.fetch_adzuna({"adzuna": {"enabled": True}, "search_terms": ["mortgage"]}, session)
    assert jobs[0].title == "Mortgage Loan Officer"
    assert jobs[0].posted_at == "2026-12-14" and jobs[0].salary == "$60,000-$90,000"
    assert is_us(jobs[0].location)


def test_jsearch_parsing():
    data = {"data": [{"job_title": "CRE Loan Originator", "employer_name": "Lender", "job_city": "Miami",
                      "job_publisher": "ZipRecruiter",
                      "job_state": "FL", "job_country": "US", "job_apply_link": "https://j",
                      "job_posted_at_datetime_utc": "2026-12-13T00:00:00.000Z", "job_is_remote": False}]}
    session = mock.Mock()
    session.request.return_value = FakeResp(data)
    with mock.patch.dict(os.environ, {"RAPIDAPI_KEY": "k"}):
        jobs = aggregators.fetch_jsearch({"jsearch": {"enabled": True}, "search_terms": ["cre"]}, session)
    assert jobs[0].location == "Miami, FL, US" and jobs[0].source == "ZipRecruiter"
    assert classify(jobs[0]) == ["Loan Operations"]


def test_mortgage_underwriter_gets_both_tags():
    assert classify(job("Mortgage Underwriter")) == ["Mortgage Lending", "Underwriting & Credit"]


def test_jsearch_only_publishers():
    data = {"data": [{"job_title": "Mortgage Closer", "employer_name": "A", "job_publisher": "Glassdoor",
                      "job_country": "US", "job_state": "TX", "job_apply_link": "https://a"},
                     {"job_title": "Mortgage Closer", "employer_name": "B", "job_publisher": "Monster",
                      "job_country": "US", "job_state": "TX", "job_apply_link": "https://b"}]}
    session = mock.Mock()
    session.request.return_value = FakeResp(data)
    cfg = {"jsearch": {"enabled": True, "only_publishers": ["Glassdoor", "SimplyHired"]}, "search_terms": ["x"]}
    with mock.patch.dict(os.environ, {"RAPIDAPI_KEY": "k"}):
        jobs = aggregators.fetch_jsearch(cfg, session)
    assert [j.source for j in jobs] == ["Glassdoor"]


def test_jobspy_rows_and_blocked_site_skipped():
    import pandas as pd
    from jobscraper.sources import jobboards
    row = {"title": "Mortgage Underwriter", "company": "Lender", "location": "Dallas, TX",
           "job_url": "https://zip/1", "job_url_direct": None, "description": "NMLS",
           "date_posted": "2026-12-15", "is_remote": False, "min_amount": 70000.0,
           "max_amount": 90000.0, "interval": "yearly"}
    calls = []

    def fake_scrape(site_name, search_term, **kw):
        calls.append((site_name[0], search_term))
        return pd.DataFrame([row]) if site_name[0] == "zip_recruiter" else pd.DataFrame()

    cfg = {"jobspy": {"enabled": True, "sites": ["zip_recruiter", "glassdoor"]}, "search_terms": ["a", "b"]}
    with mock.patch("jobspy.scrape_jobs", fake_scrape):
        jobs = jobboards.fetch(cfg)
    assert len(jobs) == 2 and jobs[0].source == "ZipRecruiter" and jobs[0].salary == "$70,000-$90,000 yearly"
    assert ("glassdoor", "b") not in calls  # blocked on the first search, so not retried


def test_workday_parsing():
    data = {"total": 1, "jobPostings": [{"title": "Mortgage Underwriter", "externalPath": "/job/Dallas/MU_1",
                                         "locationsText": "Dallas, TX", "postedOn": "Posted 3 Days Ago"}]}
    session = mock.Mock()
    session.request.return_value = FakeResp(data)
    site = {"company": "Bank", "host": "bank.wd5.myworkdayjobs.com", "tenant": "bank", "site": "External"}
    jobs = workday.fetch_site(site, ["mortgage", "loan"], session)
    assert len(jobs) == 1  # same posting from two searches is kept once
    assert jobs[0].url == "https://bank.wd5.myworkdayjobs.com/External/job/Dallas/MU_1"
    assert session.request.call_args.args[0] == "POST"


@pytest.mark.parametrize("title,expected", [
    ("Correspondent Lending Underwriter", "Mortgage Lending"),
    ("Wholesale Account Manager", "Mortgage Lending"),
    ("Non-QM Loan Officer", "Mortgage Lending"),
    ("Consumer Loan Officer", "Consumer Lending"),
    ("Indirect Lending Specialist", "Consumer Lending"),
    ("Member Loan Officer", "Consumer Lending"),
    ("ABL Portfolio Manager", "Private & Asset-Based Lending"),
    ("Field Examiner, Asset Based Lending", "Private & Asset-Based Lending"),
])
def test_lender_type_titles(title, expected):
    assert expected in classify(job(title))


def test_foreign_correspondent_is_not_lending():
    assert classify(job("Foreign Correspondent")) == []


@pytest.mark.parametrize("company,kind", [
    ("Navy Federal Credit Union", "Credit Union"), ("BECU", "Credit Union"), ("Golden 1 CU", "Credit Union"),
    ("Wells Fargo Bank, N.A.", "Bank"), ("Huntington Bancshares", "Bank"),
    ("Angel Oak Mortgage Solutions", "Mortgage Lender"), ("Acme Widgets", ""),
])
def test_institution_type(company, kind):
    from jobscraper.classify import institution_type
    assert institution_type(company) == kind
    assert institution_type(company, {company: "Non-QM Lender"}) == "Non-QM Lender"


def test_jsearch_state_rotation_covers_every_state_once():
    from datetime import date, timedelta
    from jobscraper.location import STATES
    cfg = {"search_terms": ["a"], "jsearch": {"state_terms": ["mortgage"], "rotate_days": 7}}
    seen = []
    for d in range(7):
        qs = aggregators.jsearch_queries(cfg, date(2026, 1, 1) + timedelta(days=d))
        assert qs[0] == "a in USA"
        seen += [q.removeprefix("mortgage in ") for q in qs[1:]]
    assert sorted(seen) == sorted(STATES.values())


def test_insurance_underwriter_dropped_but_insurer_cre_kept():
    j = job("Underwriter"); j.company = "Blue Cross and Blue Shield"
    assert classify(j) == []
    j = job("CRE Underwriting Analyst - Real Estate Finance"); j.company = "RGA Reinsurance"
    assert classify(j)


@pytest.mark.parametrize("company,title", [
    ("EMC Insurance Companies", "Commercial Underwriter"),
    ("Utica Mutual Insurance Company", "Small Commercial Underwriter (Hybrid)"),
    ("AXA XL", "Senior Underwriter, Commercial Bond"), ("Beazley", "Underwriter - US Safeguard"),
    ("Acrisure", "Underwriter"), ("LWCC", "Associate Underwriter"), ("Risk Strategies", "Underwriter 66062"),
    ("Sentara Healthcare", "Senior Underwriter - Remote"),
    ("00200 CNA Financial Corporation", "Surety Underwriting Associate | 1-Year Path to Underwriter")])
def test_insurer_underwriters_dropped(company, title):
    j = job(title); j.company = company
    assert classify(j) == []


def test_acrisure_and_surety_excluded():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    co, titles = exclude_pattern(cfg, "exclude_companies"), exclude_pattern(cfg)
    for name in ["Acrisure", "Acrisure Mortgage LLC"]:
        assert co.search(name), name
    for t in ["Surety Underwriter", "Surety Underwriting Associate | 1-Year Path to Underwriter"]:
        assert titles.search(t), t


@pytest.mark.parametrize("company", ["Ally Financial", "JPMC Candidate Experience", "Wells Fargo", "PNC"])
def test_big_banks(company):
    from jobscraper.classify import institution_type
    assert institution_type(company) == "Bank"


def test_config_excludes_originators():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    rx = exclude_pattern(yaml.safe_load(open("config.yaml")))
    for t in ["Mortgage Loan Officer", "Senior Loan Officer, Mortgage", "Retail Loan Originator",
              "Mortgage Loan Consultant", "Home Loan Advisor", "MLO - Remote", "Mortgage Banker",
              "Consumer Direct Mortgage Banker", "Commercial Loan Officer", "Senior Mortgage Loan Partner",
              "Mortgage Banking Originator", "Mortgage Origination Leader", "Loan Originator - DSCR",
              "Sr. Mortgage Lending Officer SAFE Act", "Mortgage Branch Manager", "Branch Manager - Lending",
              "Regional Sales Manager, Mortgage", "Mortgage Sales Manager", "Director of Mortgage Sales",
              "VP, Wholesale Sales - Non-QM", "Mortgage Production Manager", "Area Sales Leader, Home Lending",
              "Wholesale Account Executive", "Non-QM Mortgage Account Executive", "Account Executive - HELOC"]:
        assert rx.search(t), t
    for t in ["Loan Officer Assistant", "Mortgage Underwriter", "Loan Processor", "Mortgage Closer",
              "Chief Credit Officer", "Credit Officer", "Loan Origination Processor",
              "Construction Loan Administrator",
              "Underwriting Manager", "Loan Servicing Manager", "Closing Manager"]:
        assert not rx.search(t), t


@pytest.mark.parametrize("loc", ["San Juan, Puerto Rico", "Guaynabo, PR", "Hagatna, Guam", "San Juan, US"])
def test_territories_excluded(loc):
    assert is_us(loc) is False


def test_washington_state_and_dc_count():
    assert is_us("Seattle, Washington, US") and is_us("Spokane, WA")
    assert is_us("Washington, DC") and is_us("Washington, District of Columbia, US")


def test_state_searches_cover_50_states_and_dc():
    from jobscraper.location import STATES
    assert len(STATES) == 51
    qs = aggregators.jsearch_queries({"jsearch": {"state_terms": ["x"], "rotate_days": 1}})
    assert len(qs) == 51 and "x in Puerto Rico" not in qs and "x in District of Columbia" in qs


def test_jsearch_daily_cap_and_budget():
    import yaml
    from datetime import date, timedelta
    cfg = yaml.safe_load(open("config.yaml"))
    days = [len(aggregators.jsearch_queries(cfg, date(2026, 12, 1) + timedelta(d))) for d in range(31)]
    assert max(days) <= cfg["jsearch"]["max_per_day"]
    assert sum(days) < 10_000  # fits a 10k/month plan
    assert len(aggregators.jsearch_queries({"search_terms": ["a"] * 50, "jsearch": {"max_per_day": 7}})) == 7


def test_backup_round_trip(tmp_path):
    from pathlib import Path
    from jobscraper.backup import pack, unpack
    src = tmp_path / "src"
    (src / "jobscraper").mkdir(parents=True)
    (src / "jobscraper" / "a.py").write_text("x = 1")
    (src / "config.yaml").write_text("k: v")
    (src / "data").mkdir()
    s = Store(str(src / "data" / "jobs.db")); s.upsert([job("Loan Processor")]); s.close()
    pack(src, tmp_path / "b.b64")
    dst = tmp_path / "dst"
    unpack(tmp_path / "b.b64", dst)
    assert (dst / "jobscraper" / "a.py").read_text() == "x = 1"
    assert len(Store(str(dst / "data" / "jobs.db")).active("2000-01-01")) == 1


# --- marketing sheet ---------------------------------------------------------
from jobscraper import marketing as mk


def contact(company, first, email, loc):
    city, state, remote = mk.parse_location(loc)
    return {"company": company, "first": first, "last": "X", "title": "VP", "email": email, "phone": "",
            "city": city, "state": state, "remote": remote, "keys": mk.company_keys(company)}


def test_company_names_match_across_spellings():
    assert mk.company_keys("CrossCountry Mortgage, LLC")[0] == mk.company_keys("Cross Country Mortgage")[0]
    assert mk.company_keys("Rocket Mortgage")[1] == mk.company_keys("Rocket Companies")[1] == "rocket"
    assert mk.company_keys("First Bank")[1] == ""  # too generic to match on its core


@pytest.mark.parametrize("loc,expect", [("Columbus, OH", ("columbus", "OH")), ("Columbus, Ohio", ("columbus", "OH")),
                                        ("Harrisburg PA", ("harrisburg", "PA")), ("Plano, Texas, US", ("plano", "TX")),
                                        ("San Diego, CA, USA", ("sandiego", "CA"))])
def test_parse_location(loc, expect):
    assert mk.parse_location(loc)[:2] == expect


def test_each_email_once_with_all_positions():
    contacts = [contact("Acme Mortgage", f"P{i}", f"p{i}@acme.com", "Austin, TX") for i in range(4)]
    jobs = [{"company": "Acme Mortgage LLC", "title": f"Underwriter {i}", "location": "Austin, TX"} for i in range(4)]
    rows = mk.build_rows(jobs, contacts, set(), "2026-12-16")
    assert len(rows) == 4 and len({r[6] for r in rows}) == 4
    assert rows[0][7] == "Underwriter 0, Underwriter 1, Underwriter 2, and Underwriter 3"


def test_branch_company_matched_by_location():
    contacts = [contact("CrossCountry Mortgage", "Cle", "a@ccm.com", "Cleveland, OH"),
                contact("CrossCountry Mortgage", "Col", "b@ccm.com", "Columbus, Ohio"),
                contact("CrossCountry Mortgage", "Tam", "c@ccm.com", "Tampa, FL")]
    jobs = [{"company": "Cross Country Mortgage", "title": "Processor", "location": "Cleveland, Ohio, US"},
            {"company": "CrossCountry Mortgage, LLC", "title": "Closer", "location": "Orlando, FL, US"},
            {"company": "CrossCountry Mortgage", "title": "Underwriter", "location": "Dallas, TX, US"}]
    rows = {r[6] or r[1]: r for r in mk.build_rows(jobs, contacts, set(), "2026-12-16")}
    assert rows["a@ccm.com"][7] == "Processor"          # same city only
    assert "b@ccm.com" not in rows
    assert rows["c@ccm.com"][7] == "Closer"             # no Orlando contact, so same state
    assert rows["Dallas, TX"][2] == "" and rows["Dallas, TX"][7] == "Underwriter"  # nobody in TX


def test_excluded_companies_left_off():
    rows = mk.build_rows([{"company": "DLL", "title": "Credit Analyst", "location": "Wayne, PA"}], [],
                         {mk.company_keys("DLL")[0]}, "2026-12-16")
    assert rows == []


def test_staffing_agencies_and_job_boards_excluded():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    p = exclude_pattern(yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml")), "exclude_companies")
    for agency in ["Mission Staffing", "Selby Jennings", "Robert Half", "Relate Search", "gpac",
                   "Manpower, Inc.", "TalentAlly", "Jobtome", "General Placement Service", "System One"]:
        assert p.search(agency), agency
    for lender in ["CrossCountry Mortgage", "Ocean Bank", "Third Federal Career", "Planet Home Lending",
                   "Hilltop Holdings", "Peoples Bank and Trust",
                   "Atrium Health Credit Union", "SitusAMC Holdings Corp."]:
        assert not p.search(lender), lender


def test_sales_and_insurance_titles_excluded():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    p = exclude_pattern(yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml")))
    for t in ["Outbound Mortgage Sales Representative", "Loan Sales Specialist", "Mortgage Banking Officers",
              "Mortgage Protection Agent", "Junior Underwriter Ocean Marine", "Commercial Auto Underwriter",
              "Senior Underwriter - Excess Casualty", "Field Underwriter (Remote)", "Senior Life Underwriter",
              "Mortgage Broker", "Non-QM Mortgage Sales Executive",
              "Commercial Lines Underwriter | Remote", "Surety Underwriting Associate", "Personal Lines Underwriter"]:
        assert p.search(t), t
    for t in ["Sales Credit Representative (Underwriter)", "Mortgage Underwriter", "Loan Processor",
              "Commercial Credit Analyst", "Loan Officer Assistant", "Property Loan Closer",
              "Commercial Line Underwriter (Full time)", "Commercial Loan Underwriter II"]:
        assert not p.search(t), t


def test_contacts_json_round_trip(tmp_path):
    contacts = [{"company": "CrossCountry Mortgage", "first": "A", "last": "B", "title": "VP", "email": "a@x.com",
                 "phone": "", "city": "cleveland", "state": "OH", "remote": False,
                 "keys": mk.company_keys("CrossCountry Mortgage")}]
    mk.save_contacts(contacts, {"acme"}, tmp_path / "c.json")
    back, excluded = mk.load_contacts(tmp_path / "c.json")
    assert back == contacts and excluded == {"acme"}


def test_user_removed_list_rules():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    tp, cp = exclude_pattern(cfg), exclude_pattern(cfg, "exclude_companies")
    assert not tp.search("Chief Lending Officer")
    for t in ["SVP, Originations", "Senior Mortgage Lender", "Home Loan Representative", "Consumer Lending Specialist",
              "SBA Banker", "Virtual Banker - Onsite", "Business Relationship Manager", "Member Service Representative",
              "Credit Union Assistant Manager", "Senior Product Manager", "Senior Equipment Finance Sales",
              "Senior FHA Healthcare Underwriter", "Regional Mortgage Manager - 100% Remote", "Client Partner"]:
        assert tp.search(t), t
    for c in ["DriveTime", "Southeast Toyota Finance", "Community Loans of America", "Equify Financial, LLC",
              "Fusion Funding", "YouLend", "U.S. Small Business Administration", "Leidos", "Ullico Inc.",
              "HomeServices of America", "Korn Ferry", "Dexian", "Bullpen", "Mortgage Company", "Stone Management"]:
        assert cp.search(c), c
    for t in ["Mortgage Underwriter", "Loan Closing Coordinator", "Assistant Closing Manager-Mortgage",
              "VP of Lending", "Commercial Credit Analyst", "Loan Officer Assistant"]:
        assert not tp.search(t), t
    for c in ["CrossCountry Mortgage", "Dream Finders Homes", "Habitat for Humanity International",
              "Westcor Global", "Mutual of Omaha Mortgage, Inc.", "Ally Financial", "Rise Real Estate Group"]:
        assert not cp.search(c), c


def test_position_field_reads_as_a_sentence():
    from jobscraper.marketing import clean_title, join_list, split_positions, add_unique
    assert join_list([]) == ""
    assert join_list(["Closer"]) == "Closer"
    assert join_list(["Underwriter", "Closer"]) == "Underwriter and Closer"
    assert join_list(["Mortgage Processor", "Loan Officer Assistant",
                      "Mortgage Lending Loan Officer Assistant", "Closer"]) == \
        "Mortgage Processor, Loan Officer Assistant, Mortgage Lending Loan Officer Assistant, and Closer"
    items = []
    for t in ["Loan Processor", "LOAN PROCESSOR", "Closer"]:
        add_unique(items, t)
    assert items == ["Loan Processor", "Closer"]
    assert split_positions("A Specialist, Project Coordinator, and Senior Closer") == \
        ["A Specialist", "Project Coordinator", "Senior Closer"]
    assert split_positions("Underwriter and Processor") == ["Underwriter", "Processor"]
    assert split_positions("Mortgage Processing and Closing Manager") == ["Mortgage Processing and Closing Manager"]
    cases = {
        "Loan Acquisition Specialist at OneMain Financial - Clearwater, Florida": "Loan Acquisition Specialist",
        "Manager, Mortgage Lending\nReq# 2364": "Mortgage Lending Manager",
        "Sr. Credit Analyst": "Senior Credit Analyst",
        "MORTGAGE LOAN PROCESSOR": "Mortgage Loan Processor",
        "Remote Loan Processor": "Loan Processor",
        "Underwriting Manager 70072": "Underwriting Manager",
        "Entry Level | Mortgage Underwriter near Allen Park | Hiring now": "Mortgage Underwriter",
        "Mortgage Operations - Senior Loan Closer​/Funder": "Senior Loan Closer/Funder",
        "Commercial Loan Assistant, Sr.": "Senior Commercial Loan Assistant",
        "Vice President, Mortgage Lending": "Vice President of Mortgage Lending",
        "Chief Lending Officer": "Chief Lending Officer",
        "Collateral Processor (Collateral Servicing - Commercial Lending)":
            "Collateral Processor (Collateral Servicing - Commercial Lending)",
    }
    for raw, want in cases.items():
        assert clean_title(raw) == want, raw
    # No title may carry a comma, which would break the list grammar.
    for raw in cases:
        assert "," not in clean_title(raw)


def test_location_field_reads_as_a_sentence():
    from jobscraper.marketing import format_locations as f
    assert f("Ithaca, NY (Hybrid)") == "Ithaca, NY"
    assert f("TX") == "Texas"
    assert f("Allen Park, MI, Belleville, MI, and MI") == "Allen Park and Belleville, MI"
    assert f("Corona, CA and Gig Harbor, WA") == "Corona, CA and Gig Harbor, WA"
    assert f("Jonesboro, AR, Nashville, TN, and Yuma, AZ") == "Jonesboro, AR; Nashville, TN; and Yuma, AZ"
    assert f("Kansas City, KS, Leawood, KS, and Schaumburg, IL") == "Kansas City and Leawood, KS; and Schaumburg, IL"
    assert f("CT, New York, NY, and Washington, DC") == "Connecticut; New York, NY; and Washington, DC"
    assert f("Missouri and Ohio") == "Missouri and Ohio"
    assert f("Remote") == "Remote"
    # Formatting is stable when a cell is read back and written again.
    for t in ["Kansas City and Leawood, KS; and Schaumburg, IL", "Jonesboro, AR; Nashville, TN; and Yuma, AZ"]:
        assert f(t) == t


def test_same_job_on_several_sites_is_one_job():
    from jobscraper.models import job_key, is_city_spam
    assert job_key("JMAC Lending", "Government Underwriter 37013") == job_key("JMAC Lending, Inc.", "Government Underwriter")
    assert job_key("Guild Mortgage", "Originating LOA") == job_key("Guild Mortgage Company LLC", "Originating LOA")
    assert job_key("OneMain Financial", "Loan Acquisition Specialist at OneMain Financial - Clearwater, Florida") == \
        job_key("OneMain Financial", "Loan Acquisition Specialist")
    assert job_key("United Wholesale Mortgage", "Entry Level | Mortgage Underwriter near Allen Park | Hiring now") == \
        job_key("United Wholesale Mortgage", "Mortgage Underwriter")
    assert job_key("Acme Bank", "Underwriter") != job_key("Acme Bank", "Senior Underwriter")
    assert is_city_spam("Jobilize", "ABL Collateral Risk Management 33012")
    assert not is_city_spam("LinkedIn", "Underwriter 33012")


def test_old_history_is_rekeyed_without_losing_first_seen(tmp_path):
    import sqlite3
    from jobscraper.store import SCHEMA, Store
    db = sqlite3.connect(tmp_path / "j.db")
    db.executescript(SCHEMA)
    for k, t, src, first in [("a", "Closer 33012", "Jobilize", "2026-12-10"), ("b", "Closer 72401", "Jobilize", "2026-12-12"),
                             ("c", "Closer - Remote", "LinkedIn", "2026-12-15")]:
        db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (k, src, "Acme Mortgage", t, "Miami, FL", "u", "", "", 0, "", "", first, "2026-12-16"))
    db.commit(); db.close()
    rows = Store(str(tmp_path / "j.db")).active(since="2026-12-01")
    assert len(rows) == 1 and rows[0]["first_seen"] == "2026-12-10" and rows[0]["last_seen"] == "2026-12-16"


def test_brevo_position_fields_and_articles():
    from jobscraper.brevo import position_fields, rows_to_contacts, with_article
    assert with_article("Underwriter") == "an Underwriter"
    assert with_article("SVP of Credit") == "an SVP of Credit"
    assert with_article("Unit Manager") == "a Unit Manager"
    assert with_article("Mortgage Processor") == "a Mortgage Processor"
    assert with_article("HR Generalist") == "an HR Generalist"
    plain, a = position_fields("Mortgage Processor, Underwriter, and Closer")
    assert plain == "Mortgage Processor, Underwriter, and Closer"
    assert a == "a Mortgage Processor, an Underwriter, and a Closer"
    rows = [["Bell Bank", "St. Louis, MO", "Ann", "Lee", "VP Ops", "", "Ann@Bell.com", "Underwriter", "2026-12-16"],
            ["Bell Bank", "", "", "", "", "", "", "Closer", "2026-12-16"],
            ["Bell Bank", "", "Ann", "", "", "", "ann@bell.com", "Closer", "2026-12-16"]]
    c = rows_to_contacts(rows)
    assert len(c) == 1 and c[0]["email"] == "ann@bell.com"
    assert c[0]["attributes"]["POSITIONS_A"] == "an Underwriter"


def test_brevo_campaigns_are_drafts_and_follow_up_rules(tmp_path, monkeypatch):
    from jobscraper import brevo

    class Fake(brevo.Brevo):
        def __init__(self):
            self.calls, self.lists, self.sent = [], {}, set()

        def call(self, method, path, **kw):
            self.calls.append((method, path, kw.get("json")))
            body = kw.get("json") or {}
            if path == "/senders":
                return {"senders": [{"id": 7, "email": "me@x.com", "active": True}]}
            if path.startswith("/contacts/attributes/normal/"):
                return {}
            if path == "/contacts/attributes":
                return {"attributes": []}
            if path.startswith("/smtp/templates?"):
                return {"templates": [], "count": 0}
            if path == "/smtp/templates":
                return {"id": 100 + len(self.calls)}
            if path.startswith("/smtp/templates/"):
                return {"subject": "S", "htmlContent": "H", "sender": {"email": "me@x.com", "name": "Meg"}}
            if "/lists?" in path:
                return {"lists": [], "count": 0}
            if path.startswith("/contacts/folders"):
                return {"folders": [{"id": 1, "name": "Daily Jobs"}]}
            if path == "/contacts/lists":
                lid = len(self.lists) + 1
                self.lists[lid] = set()
                return {"id": lid}
            if path == "/contacts/import":
                self.lists[body["listIds"][0]] |= {c["email"] for c in body["jsonBody"]}
                return {}
            if path.endswith("/contacts/add"):
                self.lists[int(path.split("/")[3])] |= set(body["emails"])
                return {}
            if "/contacts?" in path:
                lid = int(path.split("/")[3])
                return {"contacts": [{"email": e} for e in self.lists[lid]], "count": len(self.lists[lid])}
            if path == "/emailCampaigns":
                assert "scheduledAt" not in body
                return {"id": 500 + len(self.calls)}
            if path.startswith("/emailCampaigns/"):
                cid = int(path.split("/")[2])
                return {"status": "sent" if cid in self.sent else "draft",
                        "sentDate": getattr(self, "sent_dates", {}).get(cid, "")}
            if path.startswith("/contacts/lists/") and path.count("/") == 3:
                return {"uniqueSubscribers": len(self.lists[int(path.split("/")[3])])}
            raise AssertionError(path)

    monkeypatch.setattr(brevo, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(brevo, "recently_contacted", lambda day, days=30: set())  # this test re-emails c on purpose
    api = Fake()
    row = lambda e, pos: ["Co", "", "A", "B", "", "", e, pos, ""]
    nap = lambda s: None
    b1 = brevo.first_email(api, [row(f"{x}@x.com", "Closer") for x in "abcde"], "2026-12-01", "me@x.com", batch_size=2, sleep=nap)
    assert [b["contacts"] for b in b1] == [2, 2, 1] and b1[0]["of"] == 3
    assert brevo.first_email(api, [], "2026-12-01", "me@x.com", sleep=nap) == b1      # same day: nothing new
    b2 = brevo.first_email(api, [row("c@x.com", "Underwriter")], "2026-12-04", "me@x.com", sleep=nap)
    assert brevo.follow_up(api, "2026-12-20", set()) == []                     # nothing sent yet
    api.sent_dates = {b1[0]["campaign"]: "2026-12-02T10:00", b1[1]["campaign"]: "2026-12-05T10:00",
                      b2[0]["campaign"]: "2026-12-04T10:00"}
    api.sent = set(api.sent_dates)
    made = brevo.follow_up(api, "2026-12-09", {"A@x.com"})                     # only batch 1 is due (6 days: 12-08)
    assert len(made) == 1 and api.lists[made[0]["follow_list"]] == {"b@x.com"}
    made = brevo.follow_up(api, "2026-12-12", set())                           # batch 2 (c, d), sent after c's 12-04 email
    assert api.lists[made[0]["follow_list"]] == {"c@x.com", "d@x.com"}
    assert brevo.follow_up(api, "2026-12-30", set()) == []        # 12-04 email: c got a newer one on 12-05
    assert brevo._state()["campaigns"][-1]["follow_campaign"] == 0
    assert brevo.due_follow_ups(api, "2026-12-30") == []
    assert not any(p.endswith("/send") or (j or {}).get("scheduledAt") for _, p, j in api.calls)


def test_brevo_contacts_only_fill_companies_missing_from_master():
    from jobscraper.marketing import add_backup_contacts, company_keys
    mk = lambda co, e: {"company": co, "email": e, "keys": company_keys(co)}
    master = [mk("Bell Bank", "a@bell.bank")]
    brevo = [mk("Bell Bank", "b@bell.bank"), mk("Acme Lending", "c@acme.com"), mk("Acme Lending LLC", "c@acme.com")]
    out = add_backup_contacts(master, brevo)
    assert [c["email"] for c in out] == ["a@bell.bank", "c@acme.com"]


def test_strict_bank_domains_go_to_outlook_drafts(tmp_path, monkeypatch):
    import json
    from jobscraper import brevo
    monkeypatch.setattr(brevo, "BLOCKED", tmp_path / "blocked.json")
    (tmp_path / "blocked.json").write_text(json.dumps({"domains": {
        "bank.com": {"sent": 3, "bounced": 3}, "ok.com": {"sent": 5, "bounced": 1}, "one.com": {"sent": 1, "bounced": 1}}}))
    assert brevo.blocked_domains() == {"bank.com"}
    c = brevo.rows_to_contacts([["Bank & Co", "", "Ann Marie", "Lee", "", "", "ann@bank.com", "Underwriter and Closer", ""]])[0]
    d = brevo.outlook_draft(c)
    assert d["to"] == "ann@bank.com" and d["subject"] == "Your Underwriter and Closer search"
    assert "<p>Hi Ann,</p>" in d["html"] and "an Underwriter and a Closer" in d["html"]


def test_outlook_job_alerts_become_jobs(tmp_path, monkeypatch):
    import json
    from jobscraper.sources import email_alerts
    from jobscraper.classify import classify
    monkeypatch.setattr(email_alerts, "DIR", tmp_path)
    (tmp_path / "2026-12-16.json").write_text(json.dumps([
        {"title": "Mortgage Loan Closer II", "company": "Center Parc Credit Union", "location": "Atlanta, GA",
         "jk": "c04be6b46274ccc7", "received": "2026-12-16T16:28:39Z"},
        {"title": "", "company": "Nobody"}]))
    jobs = email_alerts.fetch({}, day="2026-12-16")
    assert len(jobs) == 1 and jobs[0].url.endswith("jk=c04be6b46274ccc7")
    assert jobs[0].posted_at == "2026-12-16" and classify(jobs[0])
    assert email_alerts.fetch({}, day="2026-12-17") == []


def test_not_interested_pauses_job_emails_for_90_days(tmp_path, monkeypatch):
    from jobscraper import brevo
    monkeypatch.setattr(brevo, "PAUSED", tmp_path / "paused.json")
    brevo.pause({"Ann@Bank.com": "2026-12-16T15:00:00Z"})
    assert brevo.paused("2027-01-10") == {"ann@bank.com"}
    assert brevo.paused("2027-03-16") == set()                      # 90 days later: back on the list
    brevo.pause({"ann@bank.com": "2026-10-01"})                     # an older reply never shortens it
    assert brevo._paused_all()["ann@bank.com"]["until"] == "2027-03-16"


def test_company_wide_pause(tmp_path, monkeypatch):
    from jobscraper import brevo
    monkeypatch.setattr(brevo, "PAUSED", tmp_path / "paused.json")
    brevo.pause({"@prmg.net": "2026-12-16"})
    stop = brevo.paused("2026-12-20")
    assert brevo.is_paused("Kpisha@PRMG.net", stop) and not brevo.is_paused("a@uwm.com", stop)


def test_lending_only_review_dec17():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    titles, co = exclude_pattern(cfg), exclude_pattern(cfg, "exclude_companies")
    for t in ["Mortgage Growth Advisor – North IL & WI", "Mortgage Lending Relationship Builder | Commission Eligible",
              "Realtors/Mortgage Professionals", "Remote CRE Mortgage Producer: Originate & Close",
              "Loan Solutions Specialist — Growth, Incentives & Impact", "Student Loan Operations & Financial Aid Specialist",
              "Mortgage Loan Signing Agent Jobs", "Business Strategy Lead Analyst, Personal Loans and Lines"]:
        assert titles.search(t), t
    for c in ["Koch Industries Inc.", "PBF Energy", "Fitch Group", "Coface", "Certified Mobile Notary",
              "Kendall Cadillac", "Long Ridge Partners", "Coinbase, Inc."]:
        assert co.search(c), c
    for t in ["Reverse Mortgage Closer — Growth", 
              "Commercial Loan Operations & Relationship Specialist", "Loan Processor — Growth‑Focused Lending Role",
              "Mortgage Loan Officer Assistant", "Senior Credit Officer", "Chief Lending Officer", "Credit Analyst I"]:
        assert not titles.search(t), t
    for c in ["Glacier Bancorp, Inc.", "SoFi", "Figure", "Regions Bank"]:
        assert not co.search(c), c


@pytest.mark.parametrize("company,title", [
    ("First American Title", "Title Processor"), ("Fidelity National Title", "Title Examiner"),
    ("Old Republic Title", "Escrow Assistant"), ("Stewart Title", "Title Closer"),
    ("Title Resources", "Commercial Title Processor"), ("Westgate Resorts", "Mortgage Title Processor (Deeding)")])
def test_title_and_escrow_jobs_kept(company, title):
    import yaml
    from jobscraper.__main__ import exclude_pattern
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    j = job(title); j.company = company
    assert classify(j)
    assert not exclude_pattern(cfg).search(title) and not exclude_pattern(cfg, "exclude_companies").search(company)


@pytest.mark.parametrize("title", [
    "Closing Specialist", "Funding Specialist", "Disclosure Specialist", "Escrow Analyst", "Payoff Specialist",
    "Investor Reporting Analyst", "Collections Specialist", "Default Servicing Specialist",
    "Insurance and Tax Specialist - Escrow", "Quality Control Analyst", "HMDA Analyst", "Compliance Officer",
    "Secondary Marketing Analyst", "Capital Markets Analyst", "Lock Desk Specialist", "Pricing Analyst",
    "Mortgage Trader", "Senior Manager, Whole Loan Trading", "Investor Delivery Specialist", "Mortgage Accountant",
    "Servicing Accountant", "Cash Reconciliation Analyst", "Loss Mitigation Specialist", "Home Retention Specialist",
    "Bankruptcy Specialist", "Foreclosure Paralegal", "REO Specialist", "Claims Specialist - FHA",
    "Title Processor", "Escrow Assistant", "Document Control Specialist", "Trailing Documents Specialist",
    "Collateral Specialist", "Final Documents Specialist", "Draw Administrator", "Commercial Loan Closer",
    "Private Lending Underwriter"])
def test_wanted_role_families_at_lenders(title):
    import yaml
    from jobscraper.__main__ import exclude_pattern
    j = job(title); j.company = "Example Mortgage Bank"
    assert classify(j), title
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    assert not exclude_pattern(cfg).search(title), title


@pytest.mark.parametrize("company,title", [
    ("Duke Energy", "Collections Specialist"), ("Acme Manufacturing", "Accounting Specialist"),
    ("Goldman Sachs", "Capital Markets Analyst"), ("Regional Hospital", "Compliance Officer"),
    ("Law Offices of Smith", "Closing Specialist")])
def test_generic_roles_need_a_lender(company, title):
    j = job(title); j.company = company
    assert classify(j) == []


@pytest.mark.parametrize("company", [
    "Smith Mortgage Brokers", "ABC Hard Money Lending", "Patriot Private Money", "First American Title", "Lakeside Abstract",
    "Sutherland Global", "Consolidated Analytics", "Covius", "Selene Finance", "LoanCare", "Spring EQ", "Angel Oak Mortgage",
    "Deephaven Mortgage", "Acra Lending", "Opus Capital Markets Consultants", "Recovco"])
def test_generic_roles_pass_at_users_employer_types(company):
    for title in ["Closing Specialist", "Document Control Specialist", "Compliance Analyst", "Collections Specialist"]:
        j = job(title); j.company = company
        assert classify(j), (company, title)


def test_cooldown_skips_people_emailed_recently(tmp_path, monkeypatch):
    from jobscraper import brevo
    monkeypatch.setattr(brevo, "CONTACTED", tmp_path / "contacted.json")
    brevo.record_contacted(["A@x.com", "b@y.com"], "2026-12-16")
    brevo.record_contacted(["c@z.com"], "2026-11-01")
    recent = brevo.recently_contacted("2026-12-17")
    assert recent == {"a@x.com", "b@y.com"}                 # yesterday counts, 46 days ago does not
    assert brevo.recently_contacted("2026-12-16") == set()   # the same day is not "already emailed"


def test_marketing_sheet_skips_old_postings_and_recent_contacts(tmp_path, monkeypatch):
    import json, argparse
    from jobscraper import brevo, __main__ as m, marketing
    monkeypatch.setattr(brevo, "CONTACTED", tmp_path / "contacted.json")
    brevo.record_contacted(["old@acme.com"], "2026-12-16")
    contacts = [{"company": "Acme Mortgage", "first": "Old", "last": "P", "title": "VP", "phone": "", "email": "old@acme.com",
                 "city": "Dallas", "state": "TX", "remote": False},
                {"company": "Acme Mortgage", "first": "New", "last": "P", "title": "VP", "phone": "", "email": "new@acme.com",
                 "city": "Dallas", "state": "TX", "remote": False}]
    marketing.save_contacts(contacts, set(), tmp_path / "contacts.json")
    captured = {}
    monkeypatch.setattr(marketing, "write_sheet", lambda rows, out, tpl=None: captured.setdefault("rows", rows))
    args = argparse.Namespace(db=str(tmp_path / "jobs.db"), out=str(tmp_path), config_data={"marketing_posted_within_days": 3})
    jobs = [{"company": "Acme Mortgage", "title": "Mortgage Underwriter", "location": "Dallas, TX", "posted_at": "2026-12-16"},
            {"company": "Acme Mortgage", "title": "Loan Processor", "location": "Dallas, TX", "posted_at": "2026-12-01"}]
    m.write_marketing_sheet(args, jobs, "2026-12-17")
    rows = captured["rows"]
    assert [r[6] for r in rows] == ["new@acme.com"]           # yesterday's contact left out
    assert rows[0][7] == "Mortgage Underwriter"                # the Dec 1 posting is not marketed


def test_big_banks_that_never_answer_are_left_off():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    co = exclude_pattern(yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml")), "exclude_companies")
    for c in ["JPMorgan Chase", "JP Morgan Chase", "JPMorganChase", "JPMC Candidate Experience page", "Chase",
              "Bank of America", "Bank of America Corporation", "BofA Securities", "Morgan Stanley"]:
        assert co.search(c), c
    for c in ["Chesapeake Bank", "First National Bank of America", "Bank of the West", "America First Credit Union", "Morgan Federal Credit Union"]:
        assert not co.search(c), c


def test_escrow_officers_left_off():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    p = exclude_pattern(yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml")))
    for t in ["Escrow Officer", "Escrow Officer - Austin, TX", "Senior Escrow Officer"]:
        assert p.search(t), t
    for t in ["Escrow Assistant / Title Processor", "Escrow Analyst", "Title Officer", "Mortgage Loan Officer Assistant"]:
        assert not p.search(t), t


def test_hr_contacts_cover_jobs_with_no_local_contact():
    from jobscraper.marketing import ContactIndex
    cs = [{"company": "Acme Bank", "first": "A", "last": "Ops", "title": "VP Loan Operations", "email": "a@acme.com",
           "phone": "", "city": "dallas", "state": "TX", "remote": False},
          {"company": "Acme Bank", "first": "B", "last": "HR", "title": "Director, Talent Acquisition", "email": "b@acme.com",
           "phone": "", "city": "", "state": "NY", "remote": False}]
    assert [c["email"] for c in ContactIndex.for_job(cs, "Dallas, TX")] == ["a@acme.com"]       # local first
    assert [c["email"] for c in ContactIndex.for_job(cs, "Miami, FL")] == ["b@acme.com"]        # no one in FL -> HR
    assert [c["email"] for c in ContactIndex.for_job(cs, "United States")] == ["b@acme.com"]


def test_only_mortgage_fintech():
    import yaml
    from jobscraper.__main__ import exclude_pattern, HOME_LENDING
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    co, mo = exclude_pattern(cfg, "exclude_companies"), exclude_pattern(cfg, "mortgage_only_companies")
    for c in ["Affirm", "Enova", "Happy Money", "ClarityPay", "PowerPay", "Brex", "Capchase"]:
        assert co.search(c), c
    for c in ["SoFi", "Figure", "Better", "Rocket Mortgage", "Pylon", "Tomo", "Hometap", "Habitat for Humanity International"]:
        assert not co.search(c) and not mo.search(c), c
    assert mo.search("Upstart") and HOME_LENDING.search("HELOC Processor") and not HOME_LENDING.search("Senior Credit Analyst")


@pytest.mark.parametrize("company", ["Habitat for Humanity of Greater Atlanta", "Neighborhood Housing Services of Chicago",
                                     "NeighborWorks America", "Self-Help Ventures Fund", "Boston Community Loan Fund"])
def test_nonprofit_housing_lenders_count_as_lenders(company):
    j = job("Closing Specialist"); j.company = company
    assert classify(j), company


def test_current_clients_are_never_marketed(tmp_path, monkeypatch):
    import json, argparse
    from jobscraper import brevo, __main__ as m, marketing
    monkeypatch.setattr(brevo, "CONTACTED", tmp_path / "contacted.json")
    (tmp_path / "clients.json").write_text(json.dumps({"companies": ["acme mortgage"]}))
    contacts = [{"company": "Acme Mortgage", "first": "A", "last": "B", "title": "VP", "phone": "", "email": "a@acme.com",
                 "city": "dallas", "state": "TX", "remote": False}]
    marketing.save_contacts(contacts, set(), tmp_path / "contacts.json")
    got = {}
    monkeypatch.setattr(marketing, "write_sheet", lambda rows, out, tpl=None: got.setdefault("rows", rows))
    args = argparse.Namespace(db=str(tmp_path / "jobs.db"), out=str(tmp_path), config_data={})
    m.write_marketing_sheet(args, [{"company": "Acme Mortgage", "title": "Underwriter", "location": "Dallas, TX",
                                    "posted_at": "2026-12-17"}], "2026-12-17")
    assert got["rows"] == []
    flags = json.loads((tmp_path / "client_flags" / "2026-12-17.json").read_text())
    assert [f["company"] for f in flags] == ["Acme Mortgage"]          # flagged for the user instead


def test_dec18_review_rules():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    titles, co = exclude_pattern(cfg), exclude_pattern(cfg, "exclude_companies")
    for c in ["ADP, Inc.", "Automatic Data Processing, Inc.", "Kumabe HR", "Nava Software Solutions", "NAVA Software Solutions",
              "1872 Consulting", "Confidential - to be discussed during interview", "Oak View Group", "JM Family Enterprises",
              "Ryan Specialty", "CU Student Choice Partners LLC", "Young & Associates, Inc.", "Job MobZ"]:
        assert co.search(c), c
    for t in ["Home Improvement Financing Lending Specialist", "Automotive Credit Risk & Lending Analyst",
              "Affordable Housing Lending & Home Repair Coordinator", "College Funding Advisor",
              "Remote Purchase Mortgage Officer (Hawaii)", "Community Lending & Financial Solutions Officer",
              "Mortgage Lending & Homeownership Solutions Specialist", "Senior Mortgage Lending & Homeownership Advisor"]:
        assert titles.search(t), t
    for t in ["Mortgage Loan Processor", "Loan Servicing Specialist", "Chief Lending Officer", "Senior Credit Officer",
              "Title Processor", "Escrow Assistant", "Mortgage Loan Officer Assistant", "Affordable Housing Underwriter"]:
        assert not titles.search(t), t
    for c in ["Ascend Bank", "Selene Finance LP", "Fannie Mae", "Utah Housing Corporation", "Habitat for Humanity", "Gelt Financial, LLC"]:
        assert not co.search(c), c


def test_dec18_real_estate_only_rules():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    titles, co = exclude_pattern(cfg), exclude_pattern(cfg, "exclude_companies")
    for t in ["Consumer Lending Loan Coordinator", "Auto Underwriter, Buyer", "Senior Indirect Lending Underwriter/Processor", "Operations Consumer Loan Servicing Representative",
              "SBA Underwriter", "Small Business Underwriter", "Senior Business Banking Underwriter", "Middle Market Underwriter",
              "Underwriter I, Sponsor Finance", "Syndicated Loan Operations Specialist | Virtual",
              "Associate, Corporate Direct Lending Underwriting", "Sr. Analyst, Credit – Tech Lending",
              "Loan Assistant/Specialist (Agricultural)", "Loan Support Analyst Sr (Asset Backed Finance - Commercial)",
              "Corporate Banking Credit Analyst", "Alternative Investments Financing Lead Wealth Underwriter",
              "MSA - Loan Queue - Reno", "Senior Member (Depositories) Credit Analyst"]:
        assert titles.search(t), t
    for t in ["Mortgage Loan Processor", "Senior CRE Underwriter | $50M–$750M Deals", "Commercial Loan Closer",
              "Real Estate Loan Processor 1", "Loss Mitigation Specialist - SPOC", "Mortgage Servicing Specialist",
              "Senior Commercial Underwriter", "Home Equity Supervisor", "Senior Mortgage Warehouse Specialist",
              "Real Estate Title Underwriter | Transaction Specialist", "Fair Lending Specialist- Compliance",
              # consumer lending is fine when it is underwriting (user, Dec 18)
              "Consumer Underwriter 05401", "Consumer Loan Underwriter", "Consumer Lending Underwriter",
              "Manager, Underwriting (Consumer Loans Underwriting Analytics)", "Senior Mortgage & Consumer Lending Underwriter"]:
        assert not titles.search(t), t
    for c in ["RATP", "DOLLAR LOAN CENTER WISCONSIN LLC", "Trinity Capital", "Apollo",
              "US Farm Service Agency", "Vermont Economic Development Authority", "Centro", "Trovy", "Capital Financial Partners"]:
        assert co.search(c), c
    for c in ["Federal Home Loan Bank of Boston", "SoFi", "Selene Finance LP", "Utah Housing Corporation", "Western Alliance Bank",
              "Apollo Mortgage", "Centro Mortgage"]:
        assert not co.search(c), c


def test_generic_core_names_do_not_match():
    from jobscraper.marketing import company_keys
    # "Capital Financial Partners" must not pull contacts from Financial Partners CU or Mortgage Capital Partners
    assert company_keys("Capital Financial Partners")[1] == ""
    assert company_keys("Financial Partners Credit Union")[1] == ""
    assert company_keys("Rocket Mortgage")[1] == company_keys("Rocket Companies")[1] == "rocket"


def test_underwriting_only_companies():
    import yaml, re
    from jobscraper.__main__ import exclude_pattern, UNDERWRITING
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    uo, mo = exclude_pattern(cfg, "underwriting_only_companies"), exclude_pattern(cfg, "mortgage_only_companies")
    assert uo.search("BHG Financial") and uo.search("OneMain Financial") and mo.search("Ally")
    assert UNDERWRITING.search("Consumer Underwriter") and not UNDERWRITING.search("Jr. Loan Processor")


def test_clean_title_caps_codes_and_country():
    from jobscraper.marketing import clean_title
    assert clean_title("410 SR CREDIT ANALYST IV") == "Senior Credit Analyst IV"
    assert clean_title("Commercial Loan Admin III US 11368") == "Commercial Loan Admin III"
    assert clean_title("Sr. Mortgage Underwriter") == "Senior Mortgage Underwriter"
    assert clean_title("Jr. Loan Processor") == "Junior Loan Processor"


class _FakeBatchAPI:
    def __init__(self, members):
        self.lists = {70: {"id": 70, "name": "Batch 1 2027", "folderId": 9},
                      86: {"id": 86, "name": "Batch 12 2027", "folderId": 9},
                      85: {"id": 85, "name": "Batch 11", "folderId": 9},
                      107: {"id": 107, "name": "Daily Jobs 2026-12-18 - all", "folderId": 3}}
        self.members = {70: {"old@x.com"}, 86: set(members), 85: set(), 107: set()}
        self.next_id = 200

    def call(self, method, path, json=None):
        import re as _re
        if path.startswith("/contacts/folders"):
            return {"folders": [{"id": 9, "name": "2027 Validated Marketing"}, {"id": 3, "name": "Daily Jobs"}]}
        if path.startswith("/contacts/lists?"):
            off = int(_re.search(r"offset=(\d+)", path).group(1))
            ls = [dict(l, uniqueSubscribers=len(self.members[l["id"]])) for l in self.lists.values()]
            return {"lists": ls[off:off + 50]}
        m = _re.match(r"/contacts/lists/(\d+)/contacts\?limit=(\d+)&offset=(\d+)", path)
        if m:
            lid, lim, off = map(int, m.groups())
            return {"contacts": [{"email": e} for e in sorted(self.members[lid])][off:off + lim]}
        if path == "/contacts/lists" and method == "POST":
            self.next_id += 1
            self.lists[self.next_id] = {"id": self.next_id, "name": json["name"], "folderId": json["folderId"]}
            self.members[self.next_id] = set()
            return {"id": self.next_id}
        if path == "/contacts/import":
            for lid in json["listIds"]:
                self.members[lid] |= {c["email"] for c in json["jsonBody"]}
            return {}
        raise AssertionError(path)


def test_mass_batch_fills_to_cap_then_starts_next():
    from jobscraper.brevo import add_to_mass_batch
    api = _FakeBatchAPI({f"b{i}@x.com" for i in range(795)})
    new = [{"email": "OLD@x.com", "attributes": {}}, {"email": "b1@x.com", "attributes": {}}] + \
          [{"email": f"n{i}@y.com", "attributes": {"FIRSTNAME": "A", "JOB_TITLE": ""}} for i in range(12)]
    res = add_to_mass_batch(api, new)
    assert res == {"added": {"Batch 12 2027": 5, "Batch 13 2027": 7}, "already_in_a_batch": 2}
    b13 = next(l for l in api.lists.values() if l["name"] == "Batch 13 2027")
    assert b13["folderId"] == 9 and len(api.members[86]) == 800 and len(api.members[b13["id"]]) == 7


def test_read_contact_file_skips_clients_and_paused(tmp_path, monkeypatch):
    import jobscraper.brevo as B
    monkeypatch.setattr(B, "paused", lambda day=None: {"stop@bank.com"})
    monkeypatch.setattr(B, "STATE", tmp_path / "brevo_state.json")
    (tmp_path / "clients.json").write_text('{"companies": ["^client co"]}')
    f = tmp_path / "p.tsv"
    f.write_text("EMAIL\tFIRSTNAME\tLASTNAME\tCOMPANY\tJOB_TITLE\nA@Lender.com\tAnn\tLee\tLender\tHR\n"
                 "b@client.com\tBo\t\tClient Co\t\nstop@bank.com\tSam\t\tBank\t\n")
    monkeypatch.setattr(B, "never_contact", lambda: {"client.com"})
    out = B.read_contact_file(f)
    assert [o["email"] for o in out] == ["a@lender.com", "stop@bank.com"]     # only never-contact companies are skipped


def test_marketing_window_holds_weekend_for_monday():
    from jobscraper.__main__ import marketing_window
    cfg = {"marketing_weekdays": [0, 1, 2, 3, 4]}
    assert marketing_window(cfg, "2026-12-19") is None          # Saturday
    assert marketing_window(cfg, "2026-12-20") is None          # Sunday
    assert marketing_window(cfg, "2026-12-21") == "2026-12-19"  # Monday takes Sat, Sun and Mon
    assert marketing_window(cfg, "2026-12-22") == "2026-12-22"  # Tuesday: only today
    assert marketing_window({}, "2026-12-18") == "2026-12-18"   # default Mon-Fri


def test_monday_sheet_keeps_weekend_jobs_and_skips_companies_emailed_this_week(tmp_path, monkeypatch):
    import argparse, json
    from jobscraper import __main__ as M, brevo
    d = tmp_path / "data"; d.mkdir()
    (d / "contacts.json").write_text(json.dumps({"excluded": [], "contacts": [
        {"company": "Lender A", "first": "Ann", "last": "Lee", "title": "HR Director", "email": "ann@lendera.com", "phone": "", "city": "", "state": "", "remote": False},
        {"company": "Bank B", "first": "Bo", "last": "Ray", "title": "HR Director", "email": "bo@bankb.com", "phone": "", "city": "", "state": "", "remote": False}]}))
    monkeypatch.setattr(brevo, "recently_contacted", lambda day, days=30: {"someone@bankb.com"} if days == 7 else set())
    args = argparse.Namespace(db=str(d / "jobs.db"), out=str(tmp_path / "out"),
                              config_data={"marketing_posted_within_days": 3, "company_cooldown_days": 7})
    jobs = [{"company": "Lender A", "title": "Mortgage Processor", "location": "", "url": "", "posted_at": "2026-12-18", "first_seen": "2026-12-19"},
            {"company": "Bank B", "title": "Mortgage Closer", "location": "", "url": "", "posted_at": "2026-12-20", "first_seen": "2026-12-20"},
            {"company": "Lender A", "title": "Old Underwriter", "location": "", "url": "", "posted_at": "2026-12-10", "first_seen": "2026-12-19"}]
    out = M.write_marketing_sheet(args, jobs, "2026-12-21")
    import openpyxl
    rows = [r for r in openpyxl.load_workbook(out).active.iter_rows(min_row=2, values_only=True) if r[0]]
    emails = {r[6] for r in rows if r[6]}
    positions = " ".join(str(r[7]) for r in rows)
    assert "ann@lendera.com" in emails and "bo@bankb.com" not in emails   # Bank B was emailed this week
    assert "Mortgage Processor" in positions and "Old Underwriter" not in positions   # Saturday job kept for Monday


def test_dec19_review_rules():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    titles, co = exclude_pattern(cfg), exclude_pattern(cfg, "exclude_companies")
    for c in ["ApTask", "Careers Integrated Resources Inc", "GITSIT Solutions, LLC", "Arbour Specialty LLC", "Assa Abloy Ab",
              "Keystone Automotive Operations Inc", "CardWorks Servicing LLC", "Citi", "Citibank, N.A.", "Capital Bank, N.A."]:
        assert co.search(c), c
    for c in ["Citizens Bank", "First Citizens Bank", "Citizens Financial Group Inc", "Texas Capital Bank", "First Capital Bank",
              "PlainsCapital Bank", "Capital One"]:
        assert not co.search(c), c
    for t in ["Stop Loss Underwriter Lead", "Sr Analyst - Underwriter II - TMT (Technology, Media, Telecom) Hybrid",
              "Private Bank, PE/VC Credit Analyst"]:
        assert titles.search(t), t


def test_dec19_full_review_rules():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    titles, co = exclude_pattern(cfg), exclude_pattern(cfg, "exclude_companies")
    for c in ["JCW Group", "JobTracks", "Rose International", "Odyssey Group", "Great West, an Old Republic Company", "Uline", "LKQ",
              "Williams", "Eaton Corporation", "Federal Reserve Bank", "IDBNY", "eCapital", "The Interface Financial Group", "Vye"]:
        assert co.search(c), c
    for c in ["Old Republic Title", "PenFed Credit Union", "Williams Bank", "Scotiabank", "Wells Fargo", "PNC"]:
        assert not co.search(c), c
    for t in ["Underwriter I - Operations - Indirect Auto", "Indirect Loan Processor", "Lending Transaction Specialist Syndicated - Commercial Lending",
              "Senior Credit Analyst, Corporate Agribusiness", "2027 Mortgage Capital Markets Summer Analyst - Houston",
              "Mortgage Consumer Direct Sales Consultant (SAFE)", "Auto Loan Collateral & Title Protection Specialist",
              "Senior Vice President, Chief Accounting Officer", "ABL Underwriter", "Director of Underwriting, Private Credit/ABL"]:
        assert titles.search(t), t
    for t in ["Mortgage Loan Processor", "Home Equity Closer", "Mortgage Default & REO Portfolio Resolution Specialist",
              "General Ledger Reconciliation Specialist", "Draw Analyst, Construction", "Loan Officer Assistant",
              "Underwriter, CRE Private Credit", "Consumer Loan Underwriter — Home Equity & Auto Loans", "LOAN SERVICING SPECIALIST"]:
        assert not titles.search(t), t


def test_dec20_review_rules():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    titles, co = exclude_pattern(cfg), exclude_pattern(cfg, "exclude_companies")
    for c in ["Hunt Mortgage", "Hunt Mortgage Group", "Hunt Real Estate Capital", "VirtualVocations", "Apex Systems", "SERVION INC",
              "Inficare Technologies", "HeartCentrix Solutions", "US104 Guidehouse Managed Services LLC", "Disabledperson, Inc",
              "CLA (CliftonLarsonAllen)", "knightsofc", "FM", "Wheels", "Founders First Capital Partners", "Bryn Mawr College",
              "Carrington College California-Sacramento", "mn.gov", "Wisconsin Bankers Association", "Wisconsin Evangelical Lutheran Synod",
              "Stone Coast Fund Services", "LPL Financial", "Cornerstone Insurance Group", "Farm Credit", "TransUnion"]:
        assert co.search(c), c
    for c in ["University Federal Credit Union (UFCU)", "University Credit Union", "College Savings Bank", "Huntington Bank",
              "Carrington Mortgage Services", "FMC Freedom Mortgage Corporation", "Cornerstone Home Lending", "Farm Bureau Bank"]:
        assert not co.search(c), c
    for t in ["Mortgage Ln Officer", "LOAN CENTRAL ASSOCIATE LENDER", "Mortgage Loan Outreach Officer", "Industry Executive - Mortgage"]:
        assert titles.search(t), t


def test_goldman_sachs_always_excluded():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    co = exclude_pattern(yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml")), "exclude_companies")
    for c in ["Goldman Sachs", "The Goldman Sachs Group, Inc.", "Goldman Sachs Bank USA", "Marcus by Goldman Sachs"]:
        assert co.search(c), c


def test_mass_batch_skips_only_never_contact(monkeypatch):
    import jobscraper.brevo as B
    monkeypatch.setattr(B, "never_contact", lambda: {"huntmortgage.com"})
    api = _FakeBatchAPI(set())
    res = B.add_to_mass_batch(api, [{"email": "a@huntmortgage.com", "attributes": {}}, {"email": "b@lender.com", "attributes": {}},
                                    {"email": "c@jpmorgan.com", "attributes": {}}])     # paused companies still go in
    assert res["added"] == {"Batch 12 2027": 2} and "a@huntmortgage.com" not in api.members[86]


def test_never_contact_list_has_hunt():
    from jobscraper.brevo import never_contact, is_never_contact
    assert is_never_contact("tferrara@HuntMortgage.com", never_contact())
    assert not is_never_contact("someone@huntington.com", never_contact())


def test_dec20_audit_rules():
    import yaml
    from jobscraper.__main__ import exclude_pattern
    cfg = yaml.safe_load(open(Path(__file__).parent.parent / "config.yaml"))
    titles, co = exclude_pattern(cfg), exclude_pattern(cfg, "exclude_companies")
    for c in ["TNBankers", "Minnbankers", "Maine Credit Unions", "Cu Today, Llc", "Compeer Financial", "Louisiana Land Bank", "Farmer Mac",
              "Delta Dental of Missouri", "The HR Pro", "Cognizant Softvision", "NewtekOne (NASDAQ: NEWT)", "Wealthfront", "ICE",
              "Moberly Area Economic Development Corporation", "Clear Lake Fire Department (Iowa)", "Santander Consumer USA Inc."]:
        assert co.search(c), c
    for c in ["Land Home Financial", "Iceberg Bank", "Westgate Resorts", "Williston Financial Group", "Manatee Title LLC",
              "Peoples Bank", "State Bank of Texas", "Origin Bank", "Santander Bank", "The Agency Bank"]:
        assert not co.search(c), c
    for t in ["Card Underwriter I", "Telecommute Loan Processor/Flexible Hours 38654", "Loan Processor Needed ASAP!", "Full Time Loan Processor I",
              "Sr. Underwriter- Marine/ Yacht", "Senior Underwriter - Energy", "Residential Mortgage Sales", "Mortgage Regional Manager 85364",
              "Credit Analyst II - Structured Finance", "Associate, Specialty Underwriter & Portfolio Manager -  FIG",
              "Mortgage Lending", "Mortgage & Consumer Loan Underwriter; LO", "Collections Officer", "Digital Asset Credit Analyst"]:
        assert titles.search(t), t
    for t in ["Mortgage Loan Processor", "Title Escrow Closer", "Mortgage Lending Manager", "Loan Resolution Counselor",
              "Senior Mortgage Underwriter", "Commercial Loan Closer", "Mortgage Specialist", "Loan Processor I"]:
        assert not titles.search(t), t



def test_follow_up_dates_six_days_next_business_day_1230pm():
    from jobscraper.brevo import follow_up_date, follow_up_at, us_holidays
    from datetime import date
    assert follow_up_date("2026-12-16") == "2026-12-22"       # Tuesday
    assert follow_up_date("2026-12-21") == "2026-12-28"       # 12-27 is a Sunday -> Monday
    assert follow_up_date("2026-12-19") == "2026-12-28"       # 12-25 is Christmas (Fri) -> Monday 12-28
    assert follow_up_date("2026-12-26") == "2027-01-04"       # 1-1 (Fri) holiday, weekend -> Monday
    assert follow_up_date("2027-01-12") == "2027-01-19"       # 1-18 is MLK Day -> Tuesday
    assert follow_up_at("2026-12-22") == "2026-12-22T12:30:00-05:00"
    assert follow_up_at("2027-06-01") == "2027-06-01T12:30:00-04:00"   # daylight time
    assert date(2026, 11, 26) in us_holidays(2026) and date(2027, 7, 5) in us_holidays(2027)   # Thanksgiving; July 4 observed

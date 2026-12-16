# US Loan & Mortgage Jobs Scraper

Collects loan, mortgage and private lending jobs in the United States once a
day, remembers what it has already seen, and publishes a searchable dashboard
plus CSV files. It can also send the day's new jobs to Slack or email.

| Category | Examples of what it catches |
|---|---|
| Mortgage Lending | Mortgage loan officer / MLO, underwriter, processor, closer, HELOC / home equity, wholesale AE, non-QM, reverse |
| Private Lending | Hard money, private lender / credit, DSCR, fix-and-flip, bridge, construction loans |
| Underwriting & Credit | Underwriters, credit risk / policy / analyst roles, credit officers, at banks, lenders and fintech lenders |
| Loan Operations | Other loan roles: loan processors, closers, funders, servicing, loan administration |

**No loan officer / originator roles.** Loan officers, originators, MLOs, mortgage bankers and loan consultants/advisors are left out (`exclude_titles` in `config.yaml`); support roles like Loan Officer Assistant are kept.

**Strict title filter.** A job is kept only if its *title* names a lending role
(loan, mortgage, underwriter, originator, MLO, hard money, DSCR…). Tech, product,
data, legal, marketing, trading and call-center roles are dropped, while underwriting and credit roles
at fintech lenders (Affirm, Upstart, SoFi, Chime, Pagaya…) are kept.
Rules live in `jobscraper/classify.py`.

## Where the jobs come from

| Source | What it covers | Needs |
|---|---|---|
| **JSearch** (Google for Jobs) | ZipRecruiter, Glassdoor, SimplyHired, LinkedIn, Indeed and company sites. Each job is labelled with its board, so you can filter by board on the dashboard | `OPENWEBNINJA_API_KEY` (openwebninja.com) or `RAPIDAPI_KEY` (rapidapi.com) |
| JobSpy (direct) | ZipRecruiter, Glassdoor, Indeed | Nothing, but these sites block cloud servers. Mostly works only when run on your own computer |
| Company career boards | ~28 lenders and fintech lenders: SoFi, Tomo, GoodLeap, Figure, Kiavi, Upstart, Affirm, Pagaya, Prosper… | Nothing |
| Adzuna | Whole-US keyword search | Free `ADZUNA_APP_ID` / `ADZUNA_APP_KEY` |
| Workday | Banks / large lenders you add in `config.yaml` | Nothing |

**About ZipRecruiter, Glassdoor and SimplyHired.** All three put a bot check
in front of their pages that refuses automated tools from servers. The reliable
way to get their listings is JSearch, which reads them through Google for Jobs.
To keep only those three boards, set `jsearch.only_publishers` in `config.yaml`.
Without a JSearch or Adzuna key, the app sees only the company career boards,
which is a few dozen jobs a day rather than thousands.

## How many API searches it uses

JSearch searches each run = nationwide `search_terms` + `state_terms` × 51 (50 states + DC) ÷ `rotate_days`.
The settings in `config.yaml` are sized for a 10,000-a-month plan:
30 + 10 × 51 ÷ 2 ≈ **285 a day, ~2,000 a week, ~8,800 a month**, with every state searched every 2 days.
`max_per_day` (300) is a hard daily cap. For a one-off catch-up, `python -m jobscraper run --days 2 --all-states`
searches every state at once (about 540 searches; the daily cap does not apply to it).

## Run it daily for free with GitHub Actions

1. Create a GitHub repository (private is fine) and push this folder to it.
2. **Optional API keys:** under Settings → Secrets and variables → Actions, add any of
   - `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`
   - `OPENWEBNINJA_API_KEY` (JSearch key from openwebninja.com, starts with `ak_`), or `RAPIDAPI_KEY` (JSearch on rapidapi.com). **This is what brings in ZipRecruiter, Glassdoor and SimplyHired.**
   - `SLACK_WEBHOOK_URL` for a Slack message of each day's new jobs
   - `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`, `EMAIL_TO` for an email digest
3. **Dashboard:** under Settings → Pages, choose "Deploy from a branch", branch `main`, folder `/docs`.
   Then add a repository *variable* `REPORT_URL` with the Pages address, so Slack and email messages link to it.
   (GitHub Pages on a private repository requires a paid GitHub plan. On the free plan, download `docs/index.html` and open it in a browser.)
4. Go to the Actions tab → "Daily lending jobs scrape" → **Run workflow** for the first run.

After that it runs every morning (11:17 UTC; change the `cron` line in
`.github/workflows/daily.yml`). Each run commits the updated history and reports.

## Run it on your own computer

```bash
pip install -r requirements.txt
python -m jobscraper run          # scrape, then write docs/index.html and the CSVs
python -m jobscraper validate     # check every company board in config.yaml
python -m pytest                  # tests
```
To schedule it locally instead of on GitHub, use cron (macOS/Linux), e.g.
`17 6 * * * cd /path/to/lending-jobs-scraper && python3 -m jobscraper run`.
On Windows, use Task Scheduler.

## Output

| File | What it is |
|---|---|
| `docs/index.html` | Dashboard: search, filter by category, state, source, remote and "new today"; click a column to sort |
| `docs/jobs_active.csv` | Every job seen in the last 14 days (opens in Excel) |
| `docs/daily/new_YYYY-MM-DD.csv` | Only the jobs first found that day |
| `data/jobs.db` | SQLite history of every job ever found, with first-seen and last-seen dates |

A job that stops appearing is dropped from the dashboard after 14 days (`--keep-days`).
The same opening posted in several cities is shown once, with its cities listed.

## Customising

Everything is in `config.yaml`:
- **`search_terms`**: what JSearch, JobSpy, Adzuna and Workday search for (mortgage, private lending and loan-role terms).
- **`jsearch.only_publishers`**: limit results to certain boards, e.g. ZipRecruiter, Glassdoor, SimplyHired.
- **`greenhouse` / `lever` / `ashby`**: add a company by its board name, which is the
  last part of its careers URL (`boards.greenhouse.io/<name>`, `jobs.lever.co/<name>`,
  `jobs.ashbyhq.com/<name>`). Run `python -m jobscraper validate` afterwards.
- **`workday`**: add banks and large lenders from their `*.myworkdayjobs.com` careers URL.
- Category rules live in `jobscraper/classify.py`. Each one is a short list of patterns, easy to extend.

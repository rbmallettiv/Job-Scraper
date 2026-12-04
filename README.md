# Azimuth

A personal job-search intelligence tool. Azimuth watches the career boards of the companies you care about, scores every new role against your resume with Claude, checks whether you actually meet each posting's stated minimums, and tracks your applications from first click to offer.

I built it for my own transition from the Marine Corps into defense technology, using [Claude Code](https://claude.com/claude-code) as my engineering partner. I set the requirements, made the product calls and tested every change against my real search; Claude wrote most of the code.

## What it does

- **Watches about 75 companies' job boards every morning.** Adapters for Greenhouse, Ashby, Lever, Workday, BrassRing, iCIMS, Rippling, Workable, Dover, Gem, Teamtailor and Manatal, plus a headless-browser fallback for career pages that need JavaScript. Title, location and per-company keyword filters decide what is worth scoring.
- **Scores each new role against your resume and LinkedIn profile.** Claude returns structured output: a 0–100 fit score, a two-sentence "why you fit / what's missing", and growth signals (founding role, new team, scaling). Low scores are hidden automatically; anything you have starred or applied to is never hidden.
- **Checks the posting's stated minimums separately from fit.** A second pass pulls out the required years, degree, clearance, licences and certifications, and code (not the model) labels each role *within reach*, *stretch* (up to three years short) or *out of reach* (a hard requirement missing, or further short). A score of 72 means little if the posting asks for 13 years and you have 8.
- **Tracks your pipeline as a funnel.** Status, how you applied (referral, cold, SkillBridge) and the date each stage was first reached, so you can see conversion by channel and, once there is enough data, whether high scores actually convert better.
- **Tells you only what changed.** A daily email lists new roles only, plus an alert when a posting you applied to disappears and a source-health box when a board breaks or quietly stops returning anything useful.
- **On-demand drafting:** a pitch paragraph, an interview-prep brief built from your own bank of STAR stories, a company dossier, and negotiation notes.
- **Exports everything** — every role ever seen, companies and run history — as CSV or JSON.

## How it is built

| Layer | Choice |
|---|---|
| API and pages | FastAPI, Jinja2 templates, HTMX |
| Dashboard | React 19 + Vite + TypeScript + Tailwind CSS v4 (`frontend/`), served by FastAPI at `/next` |
| Data | SQLite on a persistent volume; additive migrations run at startup |
| Scheduling | APScheduler inside the app (one daily scan; scans can also be started from the dashboard) |
| AI | Anthropic API (Claude) with structured outputs and prompt caching on the candidate profile |
| Scraping | `requests` against each board's public JSON API; Playwright only where a page needs a browser |
| Hosting | Docker on Fly.io |

Notable details:

- **Removal is not trusted on one miss.** Keyword-searched boards return partial results, so a role is only marked closed after several consecutive absences.
- **Every run records, per board, how many postings came back before filtering and how many matched after.** That is what lets the email say "this board went dark" instead of "no new jobs".
- **Duplicate boards are impossible by construction:** a unique index on the normalised board URL stops two company rows from flipping each other's jobs to "new" every day.

## Run it locally

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
export ANTHROPIC_API_KEY=...       # optional; without it, scoring is skipped
python migrate.py                  # creates the database; first password is "changeme"
uvicorn app.main:app --reload
```

Open http://localhost:8000 and sign in with `changeme`, then change the password under **Settings**, add companies under **Companies**, upload your resume under **Settings**, and press **Run scan**.

The dashboard is prebuilt into `app/static/next/`. To change it:

```bash
cd frontend
pnpm install
FIGMA_PUBLIC_URL=/static/next VITE_AZIMUTH_API=/api pnpm run build
# then copy frontend/dist/* to app/static/next/
```

Without `VITE_AZIMUTH_API` the dashboard runs on bundled sample data, which is how the design was iterated in Figma Make.

## Deploy

Copy `fly.toml.example` to `fly.toml`, set your app name, then:

```bash
fly volumes create jobs_data --size 1
fly secrets set ANTHROPIC_API_KEY=...
fly deploy
```

Email digests use Gmail SMTP with an app password, configured under **Settings** in the app.

## Tests

```bash
python -m unittest discover -s tests
```

About 110 tests covering the board parsers, scoring cut-offs, the requirements verdict, funnel maths, the JSON API, exports and source-health warnings.

## Layout

```
app/            FastAPI app: routes, JSON API, scoring, funnel, exports, templates
frontend/       React dashboard source
scraper.py      Board adapters
notifier.py     Daily email
fpds.py         Federal contract awards (FPDS) per company
tests/          Unit and API tests
main.py         The original single-file CLI version (uses config.yaml)
```

## License

MIT. See [LICENSE](LICENSE).

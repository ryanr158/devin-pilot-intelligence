# Devin Pilot Intelligence

Deployment intelligence for AI software engineers.

Given an engineering organization's repositories, issues, pull requests, commits and
review history, this prototype answers a specific question:

> I just got access to this engineering organization. Where should we deploy Devin
> first, what kind of work should we target, and how confident should we be that it
> will succeed?

It is **not** a coding assistant. It mines the work an organization actually did,
discovers the recurring shapes of that work, scores each shape for agent suitability
from observable evidence, ranks the shapes by business value, and turns the top ones
into a concrete pilot plan you could hand to an agent tomorrow. Every number is
traceable back to the pull requests it came from.

```
raw activity ──► task mining ──► pattern discovery ──► suitability scoring ──►
ranking ──► pilot plan ──► (optional) simulated experiment ──► prediction vs. observed
```

## Quickstart (demo mode, no credentials)

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"

# Analyze the bundled synthetic organization and print ranked opportunities
.venv/bin/devin-pilot analyze

# Serve the dashboard + API on http://localhost:8000
.venv/bin/devin-pilot serve
```

Demo mode generates a deterministic synthetic organization (repositories, PRs, issues,
commits, reviews, comments, labels, contributors, CI results, reverts). The synthetic
data contains **raw engineering activity only** — no scores, verdicts or
recommendations — so every recommendation is derived by the analysis pipeline, not
baked into the fixture. `tests/test_demo_dataset.py` asserts this.

## Analyzing a real GitHub organization

```bash
export GITHUB_TOKEN=ghp_...            # read-only scopes are enough
.venv/bin/devin-pilot analyze my-org --source github
.venv/bin/devin-pilot analyze my-org --source github -r my-org/api -r my-org/web
```

The token is read from the environment (or a local `.env`) only. It is never written to
the database or to the HTTP cache, and the API only ever reports whether a token is
present. Without a token, `--source github` fails fast with an explanatory error and
demo mode remains fully available.

The GitHub client handles pagination, per-second rate limiting, `Retry-After` /
secondary rate limits, retries with exponential backoff, conditional-request-free
on-disk response caching, and 404s on repositories you cannot see.

## CLI

| Command | What it does |
| --- | --- |
| `devin-pilot analyze [ORG] [--source demo\|github] [-r REPO] [--top N] [--json]` | Run the pipeline and print (or dump) the ranked report |
| `devin-pilot list [--limit N]` | List stored analyses |
| `devin-pilot show [ANALYSIS_ID] [--top N]` | Re-print a stored analysis |
| `devin-pilot opportunity OPP_ID [--analysis ID]` | Score derivation, evidence table and pilot plan for one opportunity |
| `devin-pilot experiment OPPORTUNITY_ID [--difficulty-bias X]` | Start a new simulated run of that opportunity's pilot and compare prediction with observation |
| `devin-pilot experiments [EXPERIMENT_ID] [--analysis ID]` | List stored runs, or re-print one |
| `devin-pilot export PATH [--include-tasks]` | Write a stored report to JSON |
| `devin-pilot serve [--host --port --reload]` | Serve the dashboard and API |
| `devin-pilot version` | Print the version |

## API

FastAPI app: `devin_pilot.api.app:app`. Interactive docs at `/api/docs`; the dashboard
is served from `/`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Version, demo availability, whether a GitHub token is present |
| GET | `/api/sources/{source}/repositories?organization=` | Repositories visible for a source |
| POST | `/api/analyses` | Run an analysis (`{organization, source, repositories}`) |
| GET | `/api/analyses` | Stored analyses (summary rows) |
| GET | `/api/analyses/current` | Newest analysis, seeding the demo analysis on a cold start |
| GET | `/api/analyses/{id}` | One analysis |
| DELETE | `/api/analyses/{id}` | Delete an analysis |
| GET | `/api/analyses/{id}/opportunities[?include_human_led=true]` | Ranked opportunities |
| GET | `/api/analyses/{id}/opportunities/{opp_id}` | One opportunity with evidence and pilot plan |
| GET | `/api/analyses/{id}/tasks[?pattern_id=&repository=&limit=]` | Mined tasks behind the analysis |
| POST | `/api/analyses/{id}/opportunities/{opp_id}/experiments` | Run the pilot through the executor |
| GET | `/api/analyses/{id}/experiments[?opportunity_id=]` | Experiment runs |
| GET | `/api/experiments/{id}` | One experiment run |

Report responses omit the full mined-task list for payload size; fetch it from the
`/tasks` endpoint.

## Dashboard

Plain HTML/CSS/JS served by FastAPI (no build step):

- Organization overview: repositories, PRs and issues analyzed, tasks mined,
  high-confidence opportunities, estimated annual engineering hours, agent-addressable
  hours, average suitability.
- **Start here**: the three specific first recommendations.
- Ranked opportunity cards with verdict, suitability, priority, impact and confidence.
- Evidence explorer: the representative historical PRs behind a pattern, plus the
  weighted score components that produced the suitability number.
- Pilot plan: repository, task type, concrete tasks modelled on real PRs, required
  tools, difficulty, verification method, risks, success criteria.
- Human-led work, listed separately and deliberately: ambiguous, architectural and
  judgement-heavy patterns are *not* pilot candidates.
- Simulated experiment view, labelled as simulation everywhere it appears.

## Configuration

All settings come from the environment or a local `.env` (nothing is hardcoded in the
analysis code).

| Variable | Default | Meaning |
| --- | --- | --- |
| `GITHUB_TOKEN` | — | GitHub token; enables `--source github` |
| `DEVIN_PILOT_DATA_DIR` | `~/.devin-pilot` | SQLite database and HTTP cache location |
| `DEVIN_PILOT_DATABASE_URL` | `sqlite:///$DATA_DIR/devin_pilot.db` | Override the database |
| `DEVIN_PILOT_LOG_LEVEL` | `INFO` | Log level |
| `DEVIN_PILOT_GITHUB_REQUESTS_PER_SECOND` | `8` | Client-side rate limit |
| `DEVIN_PILOT_GITHUB_MAX_RETRIES` | `5` | Retries for transient failures |
| `DEVIN_PILOT_CACHE_TTL_SECONDS` | `3600` | HTTP cache lifetime |
| `DEVIN_PILOT_INGEST_*` | see `config.py` | Lookback window, repo/PR/issue caps, bot and fork handling |
| `DEVIN_PILOT_ANALYSIS_*` | see `config.py` | Pattern minimums, similarity threshold, verdict thresholds, effort model |
| `DEVIN_PILOT_LLM_*` | disabled | Optional summarization only — never scoring |

If LLM enrichment is enabled it may only rewrite human-readable prose. Scores, ROI and
verdicts are computed arithmetically from evidence, and no code path lets a model
produce them.

## Development

```bash
.venv/bin/ruff check .
.venv/bin/mypy backend
.venv/bin/pytest
```

131 tests cover the synthetic generator, feature extraction, classification,
clustering, scoring, ranking, evidence, pilot plans, the executor and comparison, the
storage layer, the service, the API routes, the GitHub client (mock transport:
pagination, rate limits, retries, caching, auth errors) and the CLI.

## Simulation disclaimer

The bundled `MockAgentExecutor` is a **simulator**. It exists to demonstrate the
measurement loop — predicted suitability versus observed outcomes — not to claim agent
performance. Every simulated run is flagged `is_simulated=True`, carries a disclaimer
through the API and UI, and the simulator is deliberately blind to the suitability
score it is compared against. Real numbers require a real executor; see
[`docs/architecture.md`](docs/architecture.md) for the `AgentExecutor` seam.

## Documentation

- [`docs/architecture.md`](docs/architecture.md) — pipeline stages, scoring model, data
  flow, extension points.
- [`docs/scoring.md`](docs/scoring.md) — every suitability component, its weight, and
  the evidence it reads.

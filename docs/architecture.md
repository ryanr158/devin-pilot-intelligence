# Architecture

## Shape of the system

```
                 ┌────────────────┐
  GitHub  ──────►│                │
  (live)         │  SourceAdapter │──►  SourceDataset  (raw activity, source-agnostic)
  Synthetic ────►│                │
  (demo)         └────────────────┘
                                          │
                         ┌────────────────┴─────────────────┐
                         ▼                                  ▼
                 FeatureExtractor                     RepositoryInfrastructure
                 (per-PR TaskObservation)             (agent readiness signals)
                         │
                         ▼
                 PatternDiscoverer  (TF-IDF + agglomerative clustering per category)
                         │
                         ▼
                 SuitabilityScorer  (weighted, evidence-backed 0..100 + confidence)
                         │
              ┌──────────┴──────────┐
              ▼                     ▼
        Opportunity (ranked)   human-led patterns (reported, never piloted)
              │
              ▼
        PilotPlan  ──►  AgentExecutor  ──►  ExperimentRun ──► PredictionComparison
```

Layers, and where they live:

| Layer | Module | Responsibility |
| --- | --- | --- |
| Configuration | `devin_pilot.config` | Every tunable and threshold; credentials read from env only |
| Source models | `devin_pilot.models.source` | `SourceDataset`, `Repository`, `PullRequest`, `Issue`, `Commit`, `Review`, `Comment`, `Contributor`, `RepositoryInfrastructure` |
| GitHub integration | `devin_pilot.integrations.github` | HTTP client (pagination, retries, rate limits, cache) + collector that maps payloads to source models |
| Demo source | `devin_pilot.demo` | Deterministic synthetic organization built from archetypes |
| Analysis | `devin_pilot.analysis` | Features, classification, clustering, metrics, effort, suitability, ranking, evidence, pilot plans, pipeline |
| Experiments | `devin_pilot.experiments` | `AgentExecutor` protocol, simulator, runner and prediction comparison |
| Storage | `devin_pilot.storage` | SQLAlchemy-backed persistence of datasets, reports and experiment runs |
| Service | `devin_pilot.service` | Use-case orchestration shared by the API and the CLI |
| Interfaces | `devin_pilot.api`, `devin_pilot.cli`, `frontend/` | FastAPI routes, Typer commands, static dashboard |

Everything above the source layer speaks only `SourceDataset`. Adding GitLab or Jira
means writing one adapter; no analysis code changes.

## Stage 1 — ingestion

The GitHub collector walks organization repositories, then for each repository collects
pull requests within the lookback window plus their files, commits, reviews, comments,
check runs and linked issues, and the issue list. Repository infrastructure (tests, CI,
lint config, type checking, setup docs, dependency manifest, containerization) is read
from the default-branch tree and converted into a single `readiness` score, which later
answers "*could* an agent even work here?" separately from "*should* it?".

Bot pull requests are collected by default and flagged, not dropped: Dependabot volume
is direct evidence that a class of work is already mechanical. They are excluded from
human effort totals (they cost review time, not authoring time).

Demo mode generates the same structures from archetypes with a seeded RNG, so the demo
is byte-stable across runs while containing no recommendations of its own.

## Stage 2 — task mining

`FeatureExtractor` turns each merged/closed PR into a `TaskObservation` carrying
measured features rather than opinions:

- **Size**: files changed, additions, deletions, churn, commits, directories touched, test files touched.
- **Timing**: issue→PR, PR→first review, PR→merge durations; created/merged timestamps.
- **Collaboration**: distinct authors, reviewers, human comment count, review cycles (review rounds bucketed by hour), requested-changes count.
- **Verification**: CI conclusion, whether tests changed alongside code, whether the repository can verify at all.
- **Risk**: revert relationships (both directions), reopened/abandoned work.
- **Context**: linked issue, description length, label set.

`classification.py` assigns a seed category by transparent rules over titles, bodies,
labels and paths (dependency upgrade, lint/type fix, test coverage, documentation, CI
fix, configuration, API migration, framework migration, observability, release,
database migration, refactoring, performance, security fix, bug fix, feature,
architecture, unclassified) with a confidence value. These are *seeds*, not the final
answer: the categories exist to keep clustering from mixing unrelated work, and the
`Classifier`/`PatternDiscoverer` protocols let an embedding or LLM classifier drop in
without touching the pipeline.

## Stage 3 — pattern discovery

Within each seed category, tasks are vectorized (TF-IDF over normalized titles,
keywords and paths, 1–2 grams, no `max_df` pruning — a term shared by every task in a
category *is* the repetition signal) and clustered with cosine-average agglomerative
clustering at a configurable similarity threshold. Clusters below
`min_tasks_per_pattern` are pooled into a residual "mixed work" pattern for the
category rather than silently discarded, and every task that ends up in no pattern is
tracked in `unpatterned_task_keys` so the report accounts for 100% of mined work.

Each `TaskPattern` carries aggregate metrics: task count, frequency per year, medians
(files, churn, commits, review cycles, hours to merge), CI coverage, merge rate, revert
rate, linked-issue rate, title similarity, category purity, repository spread,
observation window, and estimated annual hours from the effort model.

## Stage 4 — suitability

See [`scoring.md`](scoring.md). Key property: the score is a weighted sum of normalized
measurements, and each term reports its weight, value, contribution, a sentence of
explanation and the raw evidence strings behind it. Confidence is computed separately
from evidence volume, CI coverage, observation window, cluster purity and repository
readiness — a high score on eight examples is not the same claim as a high score on
eighty.

## Stage 5 — ranking, evidence, pilot plans

Suitability is not priority. Ranking mixes suitability (35), impact in annual hours
recovered (25), frequency (15), confidence (10), ease of deployment (8) and
verification quality (7), each reported as a component. Patterns whose score falls
below `human_led_suitability_ceiling`, or judgement-heavy categories below
`min_suitability_for_pilot`, are routed to a separate human-led list with the reason
attached.

Evidence for each opportunity is a sample of real PRs, including the one closest to the
cluster centroid (marked representative), with the numbers a reviewer would want to
check: files, churn, review cycles, CI conclusion, merge outcome, hours to merge.

Every `PILOT_NOW` opportunity gets a `PilotPlan`: the best repository (chosen by
readiness plus pattern density, with a rationale), task type, three concrete tasks each
modelled on a specific historical PR, required tools, expected difficulty,
verification method, risks and success criteria.

## Stage 6 — the executor seam

```python
class AgentExecutor(Protocol):
    name: str
    is_simulated: bool
    def run_task(self, request: AgentTaskRequest) -> ExperimentTaskResult: ...
```

A real integration implements exactly this: create a Devin session for the task,
poll it, map the terminal state onto `ExperimentTaskResult` (outcome, duration, files
changed, tests/lint status, human interventions) and set `is_simulated = False`. Nothing
downstream changes — the runner, comparison, storage, API and UI all depend only on the
protocol.

The bundled `MockAgentExecutor` is a simulator. It is driven by task-level properties
only (size, verification availability, specification quality) and is deliberately blind
to the suitability score it is compared against, so the comparison cannot be a
tautology. Every result and run it produces is flagged `is_simulated=True` and carries
a disclaimer through the API and the dashboard.

`PredictionComparison` keeps three things apart, which is the whole point of the
experiment loop: what history showed, what the model predicted, and what the run
observed.

## Persistence and interfaces

SQLite (configurable) stores datasets, reports and experiment runs as validated JSON
documents keyed by id, with summary columns for listing. The service layer owns
use cases (`analyze`, `analyze_dataset`, `get_analysis`, `list_analyses`,
`ensure_demo_analysis`, `opportunity`, `run_experiment`, `list_experiments`) and is
shared verbatim by the FastAPI routes and the Typer CLI, so the two interfaces cannot
drift.

## Extension points

| Want to | Implement |
| --- | --- |
| Add a data source | A collector producing `SourceDataset` |
| Change classification | The `Classifier` protocol in `analysis/classification.py` |
| Change clustering | The `PatternDiscoverer` protocol in `analysis/clustering.py` |
| Retune scoring | `POSITIVE_WEIGHTS` / `PENALTY_WEIGHTS` and `AnalysisSettings` |
| Run real pilots | `AgentExecutor` in `experiments/executor.py` |
| Enrich prose with an LLM | `DEVIN_PILOT_LLM_*`; summaries only, never scores |

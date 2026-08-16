# Suitability, effort and priority

Three different numbers, deliberately kept apart:

- **Suitability (0–100)** — would an agent do this class of work well?
- **Effort (hours/year)** — how much human time this work costs today.
- **Priority (0–100)** — what to deploy *first*, which mixes suitability with value.

Every one of them is arithmetic over measured signals. No model output feeds a number;
optional LLM enrichment may only rewrite prose.

## Suitability

```
suitability = repetition + verification + predictability + historical_success
            + bounded_scope + low_collaboration_overhead + context_availability
            + environment_readiness
            - ambiguity - cross_team_dependencies - architectural_judgment
```

Positive weights sum to 100; penalties can subtract up to 36. The result is clamped to
0–100. Each term normalizes its inputs into 0–1 with explicit "good" and "bad"
anchors, and every term is emitted as a `ScoreComponent` with `weight`, `value`,
`contribution`, one sentence of `explanation`, and the raw `evidence` strings behind it.

### Positive terms

| Term | Weight | Measured from |
| --- | --- | --- |
| Repetition | 18 | Tasks/year (4→60), mean pairwise text similarity (0.15→0.6), touched-directory overlap (0.05→0.5) |
| Automated verification | 18 | CI coverage, CI pass rate (0.5→0.95), test-touch rate (0.05→0.6), whether every affected repo has tests |
| Predictability | 14 | Churn coefficient of variation (0.6→2.2, inverted), p90/median files ratio (2→7, inverted), median review cycles (1→4, inverted) |
| Historical success | 14 | Merge rate (0.6→0.97), revert rate (0.01→0.12, inverted), changes-requested rate (0.1→0.6, inverted) |
| Bounded scope | 10 | Median files (5→25, inverted), median churn (150→1200, inverted), median commits (2→10, inverted) |
| Low coordination overhead | 10 | Median review cycles, hours to first review (8→72, inverted), hours to merge (24→336, inverted) |
| Context availability | 8 | Linked-issue rate (0.1→0.7), mean description length (60→500 chars), share of repos with setup docs |
| Environment readiness | 8 | Mean repository readiness: setup docs, tests, CI, lint, type checking, dependency manifest, containerization |

### Penalties

| Term | Weight | Measured from |
| --- | --- | --- |
| Ambiguity | 12 | Classification doubt, text spread within the cluster, human comments per task (3→20), issue→PR incubation time (72h→800h) |
| Cross-team dependency surface | 10 | Repository spread (2→6), reviewers per task (1.5→4), directories touched per task (4→15) |
| Architectural judgement required | 14 | Category prior (architecture 1.0 … dependency upgrade 0.0), median files (8→30), median review cycles (2→6) |

The category prior is the only judgement-shaped input, and it is a published table
(`_JUDGEMENT_HEAVY` in `analysis/suitability.py`) rather than a model call — it is half
of one 14-point penalty, so it can shade a ranking but cannot manufacture one.

### Confidence

Computed independently of the score, from evidence volume, CI coverage, observation
window, cluster purity and repository readiness:

| Signal | Points |
| --- | --- |
| ≥ `high_confidence_min_tasks` (20) historical examples | +2 |
| ≥ `min_tasks_per_pattern` (5) examples | +1 |
| CI signal on ≥80% of instances | +1 |
| Observation window ≥180 days | +1 |
| Cluster category purity ≥80% | +1 |
| Affected repositories below 0.5 readiness | −1 |

≥4 points is `high`, ≥2 is `medium`, otherwise `low`. Every point (and every missing
point) is reported as a reason string, so "high suitability, low confidence" is a
statement the UI can make honestly.

### Blockers vs. risks

A missing test suite in one repository is a *risk* and a constraint on repository
choice. It becomes a **blocker** only when no repository touched by the pattern has both
CI and tests — because then the agent cannot verify its own work anywhere.

### Human-led work

A pattern is reported as human-led (never as a pilot candidate) when its score is at or
below `human_led_suitability_ceiling` (45), or when it is a judgement-heavy category
scoring below `min_suitability_for_pilot` (60). Architecture redesign, ambiguous
feature work and design-heavy refactors are expected to land here; the report says so
explicitly instead of quietly ranking them last.

## Effort model

Per task, from work volume rather than self-reported estimates:

```
hours = hours_per_100_lines * (churn / 100)
      + hours_per_file * files_changed
      + hours_per_commit * commits
      + hours_per_review_cycle * (review_cycles + changes_requested)
      + 0.25 * ci_reruns
```

capped at `max_hours_per_task` (80) so one giant refactor cannot dominate an
organization's totals. Bot-authored PRs are charged review time only
(`0.4 * review_cycles`), because they cost humans review, not authoring. Every estimate
carries its formula and per-term breakdown.

Annual hours for a pattern scale the mean task estimate by observed frequency in the
window. Agent-addressable hours scale that by suitability and cap it at
`agent_automatable_share_cap` (0.85), because even fully automated work keeps human
review overhead. It is an estimate of *capacity shifted*, not a savings promise.

## Priority

```
priority = 0.35 * suitability
         + 0.25 * impact (annual hours recovered, log-scaled)
         + 0.15 * frequency (log-scaled)
         + 0.10 * confidence (high 1.0 / medium 0.6 / low 0.25)
         + 0.08 * ease of deployment (best repository readiness)
         + 0.07 * verification quality (the verification component's value)
```

Impact and frequency are log-scaled so a pattern that occurs 400 times a year does not
crush everything else. Impact level (`high`/`medium`/`low`) is a separate label:
`high` at ≥250 annual hours *and* ≥12 tasks/year, `medium` at ≥80 hours or ≥25
tasks/year.

Verdicts come from suitability and confidence together:

| Verdict | Meaning |
| --- | --- |
| `pilot_now` | Score ≥ `min_suitability_for_pilot`, confidence above `low`, and the best repository ≥0.6 ready; gets a full pilot plan |
| `pilot_later` | Fits an agent, but thin evidence, low confidence or a readiness gap says wait |
| `needs_investment` | The work fits an agent but no affected repository can verify it (a blocker) |
| `human_led` | Keep humans on it |

## Tuning

Everything above is configuration, not code: `DEVIN_PILOT_ANALYSIS_*` for thresholds and
the effort model, `POSITIVE_WEIGHTS` / `PENALTY_WEIGHTS` for the score itself. Because
the pipeline is deterministic, changing a weight and re-running is a legitimate way to
argue about a recommendation.

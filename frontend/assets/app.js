/**
 * Devin Pilot Intelligence dashboard.
 *
 * The backend report is the single source of truth: this module renders it and never
 * derives a score, ranking or recommendation of its own.
 */

const state = {
  report: null,
  health: null,
  experiments: [],
  view: "overview",
};

const el = (id) => document.getElementById(id);

// ---------------------------------------------------------------- formatting
const fmtInt = (value) => Math.round(value ?? 0).toLocaleString();
const fmtNum = (value, digits = 1) =>
  value === null || value === undefined ? "—" : Number(value).toFixed(digits);
const fmtPct = (value) => (value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`);
const fmtHours = (value) => `${fmtInt(value)} h`;
const fmtDate = (value) => (value ? new Date(value).toLocaleDateString() : "—");
const titleCase = (value) =>
  String(value ?? "")
    .replace(/[_-]/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());

const escapeHtml = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[c]);

const scoreClass = (score) => (score >= 70 ? "good" : score >= 50 ? "warn" : "bad");

const bar = (value, max = 100) => {
  const pct = Math.max(0, Math.min(100, (value / max) * 100));
  return `<span class="bar ${scoreClass((value / max) * 100)}"><span style="width:${pct}%"></span></span>`;
};

const scoreCell = (score) =>
  `<span class="score">${bar(score)}<strong>${fmtNum(score)}</strong></span>`;

const tag = (value, cls) =>
  `<span class="tag ${cls ?? String(value ?? "").toLowerCase()}">${escapeHtml(titleCase(value))}</span>`;

const chips = (items) =>
  `<div class="chips">${(items ?? []).map((item) => `<span class="tag">${escapeHtml(item)}</span>`).join("")}</div>`;

const bullets = (items, cls = "") =>
  (items ?? []).length
    ? `<ul class="list ${cls}">${items.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>`
    : `<p class="muted">None recorded.</p>`;

// ---------------------------------------------------------------------- API
async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "content-type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (body.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch (error) {
      /* response had no JSON body */
    }
    throw new Error(detail);
  }
  if (response.status === 204) return null;
  return response.json();
}

// ------------------------------------------------------------------ overview
function renderOverview() {
  const report = state.report;
  const summary = report.summary;
  const top = report.opportunities.filter((o) => o.pilot).slice(0, 3);

  const metrics = [
    ["Repositories", fmtInt(summary.repositories_analyzed), "analyzed"],
    ["Pull requests", fmtInt(summary.pull_requests_analyzed), "mined for tasks"],
    ["Issues", fmtInt(summary.issues_analyzed), "linked where available"],
    ["Tasks discovered", fmtInt(summary.tasks_mined), `${fmtInt(summary.patterns_discovered)} recurring patterns`],
    ["High-confidence", fmtInt(summary.high_confidence_opportunities), "opportunities"],
    ["Annual engineering", fmtHours(summary.estimated_annual_hours), "estimated human hours"],
    ["Agent-addressable", fmtHours(summary.automatable_annual_hours), "capped by review overhead"],
    ["Avg suitability", fmtNum(summary.average_suitability), "across all patterns"],
  ];

  const caveats = summary.data_caveats?.length
    ? `<div class="notice">${summary.data_caveats.map(escapeHtml).join("<br />")}</div>`
    : "";

  el("view-overview").innerHTML = `
    ${caveats}
    <div class="metrics">
      ${metrics
        .map(
          ([label, value, sub]) => `<div class="metric">
            <div class="label">${label}</div>
            <div class="value">${value}</div>
            <div class="sub">${sub}</div>
          </div>`,
        )
        .join("")}
    </div>

    <div class="panel">
      <header>
        <div>
          <h2>Start here: the first three things to use Devin for</h2>
          <p>Highest-priority patterns that already have the verification and repetition an agent needs.</p>
        </div>
        <span class="muted">${fmtInt(summary.observation_window_days)} days of history
          (${fmtDate(summary.window_start)} → ${fmtDate(summary.window_end)})</span>
      </header>
      <div class="cards">
        ${top.length ? top.map(renderCard).join("") : `<p class="muted">No pattern currently clears the pilot threshold. See Opportunities for what is closest and what is missing.</p>`}
      </div>
    </div>

    <div class="split">
      <div class="panel">
        <header><div><h2>Work mix</h2><p>Mined task categories by volume.</p></div></header>
        <div class="scroll">
          <table>
            <thead><tr><th>Category</th><th class="num">Tasks</th><th class="num">Share</th></tr></thead>
            <tbody>
              ${(summary.category_distribution ?? [])
                .slice(0, 12)
                .map(
                  ([category, count]) => `<tr>
                    <td>${escapeHtml(titleCase(category))}</td>
                    <td class="num">${fmtInt(count)}</td>
                    <td class="num">${fmtPct(count / Math.max(1, summary.tasks_mined))}</td>
                  </tr>`,
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="panel">
        <header>
          <div><h2>Keep human-led</h2><p>Patterns the evidence says should not go to an agent first.</p></div>
        </header>
        <div class="scroll">
          <table>
            <thead><tr><th class="wrap">Pattern</th><th class="num">Suitability</th><th class="num">Annual hours</th></tr></thead>
            <tbody>
              ${(report.human_led ?? [])
                .slice(0, 10)
                .map(
                  (opportunity) => `<tr class="clickable" data-opportunity="${escapeHtml(opportunity.id)}">
                    <td class="wrap">${escapeHtml(opportunity.name)}</td>
                    <td class="num">${fmtNum(opportunity.suitability.score)}</td>
                    <td class="num">${fmtInt(opportunity.estimated_annual_hours)}</td>
                  </tr>`,
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `;
}

function renderCard(opportunity) {
  const pilot = opportunity.pilot;
  return `<div class="card" data-opportunity="${escapeHtml(opportunity.id)}">
    <div class="rank">#${opportunity.rank} · ${escapeHtml(titleCase(opportunity.category))}</div>
    <h3>${escapeHtml(opportunity.name)}</h3>
    <div class="chips">
      ${tag(opportunity.verdict)}
      ${tag(opportunity.suitability.confidence)} 
      <span class="tag">${fmtNum(opportunity.suitability.score)} suitability</span>
      <span class="tag">${fmtInt(opportunity.automatable_annual_hours)} h/yr addressable</span>
    </div>
    <p class="muted" style="margin:10px 0 0">${escapeHtml(opportunity.summary)}</p>
    ${
      pilot
        ? `<ul>
            <li>Pilot repository: <strong>${escapeHtml(pilot.repository)}</strong></li>
            <li>First task: ${escapeHtml(pilot.tasks?.[0]?.title ?? "—")}</li>
            <li>Verified by: ${escapeHtml((pilot.verification_method ?? [])[0] ?? "—")}</li>
          </ul>`
        : ""
    }
  </div>`;
}

// ------------------------------------------------------------- opportunities
function opportunityRows(items) {
  return items
    .map(
      (opportunity) => `<tr class="clickable" data-opportunity="${escapeHtml(opportunity.id)}">
        <td class="num">${opportunity.rank}</td>
        <td class="wrap">${escapeHtml(opportunity.name)}<div class="muted mono">${escapeHtml(opportunity.pattern_id)}</div></td>
        <td>${escapeHtml(titleCase(opportunity.category))}</td>
        <td>${tag(opportunity.verdict)}</td>
        <td>${scoreCell(opportunity.suitability.score)}</td>
        <td>${scoreCell(opportunity.priority_score)}</td>
        <td>${tag(opportunity.impact)}</td>
        <td>${tag(opportunity.suitability.confidence)}</td>
        <td class="num">${fmtNum(opportunity.tasks_per_year, 0)}</td>
        <td class="num">${fmtInt(opportunity.estimated_annual_hours)}</td>
        <td class="num">${fmtInt(opportunity.automatable_annual_hours)}</td>
        <td class="num">${fmtInt(opportunity.evidence_count)}</td>
        <td class="wrap">${escapeHtml((opportunity.repositories ?? []).slice(0, 3).join(", "))}</td>
      </tr>`,
    )
    .join("");
}

function renderOpportunities() {
  const report = state.report;
  const head = `<thead><tr>
      <th class="num">#</th><th class="wrap">Pattern</th><th>Category</th><th>Verdict</th>
      <th>Suitability</th><th>Priority</th><th>Impact</th><th>Confidence</th>
      <th class="num">Tasks/yr</th><th class="num">Annual h</th><th class="num">Addressable h</th>
      <th class="num">Evidence</th><th class="wrap">Repositories</th>
    </tr></thead>`;

  el("view-opportunities").innerHTML = `
    <div class="notice info">
      Suitability is computed from measured engineering signals (repetition, verification,
      size predictability, historical success, collaboration load, context, repository readiness)
      minus penalties for ambiguity, cross-team dependencies and architectural judgement.
      Click any row to see the full derivation and the pull requests behind it.
    </div>
    <div class="panel">
      <header><div><h2>Ranked opportunities</h2><p>${report.opportunities.length} patterns worth considering for an agent.</p></div></header>
      <div class="scroll"><table>${head}<tbody>${opportunityRows(report.opportunities)}</tbody></table></div>
    </div>
    <div class="panel">
      <header><div><h2>Human-led work</h2><p>${report.human_led.length} patterns to keep with engineers for now.</p></div></header>
      <div class="scroll"><table>${head}<tbody>${opportunityRows(report.human_led)}</tbody></table></div>
    </div>
  `;
}

// ---------------------------------------------------------------- pilot plan
function renderPilot() {
  const candidates = state.report.opportunities.filter((o) => o.pilot).slice(0, 3);
  if (!candidates.length) {
    el("view-pilot").innerHTML = `<div class="notice">No pattern currently clears the pilot threshold of
      ${fmtNum(state.report.summary.average_suitability)} average suitability. Review the Opportunities tab:
      each entry lists the blockers that would have to be closed first.</div>`;
    return;
  }
  el("view-pilot").innerHTML = candidates.map(pilotPanel).join("");
}

function pilotPanel(opportunity) {
  const pilot = opportunity.pilot;
  return `<div class="panel">
    <header>
      <div>
        <h2>Pilot ${opportunity.rank}: ${escapeHtml(pilot.task_type)} in ${escapeHtml(pilot.repository)}</h2>
        <p>${escapeHtml(pilot.repository_rationale)}</p>
      </div>
      <div class="chips">${tag(pilot.expected_difficulty)} ${tag(pilot.confidence)}
        <span class="tag">${fmtNum(pilot.expected_suitability)} expected suitability</span></div>
    </header>
    <div class="panel-body">
      <div class="scroll">
        <table>
          <thead><tr><th class="wrap">Proposed first task</th><th class="wrap">Why this one</th>
            <th class="num">Files</th><th class="num">Est. hours</th><th>Modelled on</th></tr></thead>
          <tbody>
            ${pilot.tasks
              .map(
                (task) => `<tr>
                  <td class="wrap">${escapeHtml(task.title)}</td>
                  <td class="wrap muted">${escapeHtml(task.rationale)}</td>
                  <td class="num">${fmtInt(task.expected_files_changed)}</td>
                  <td class="num">${fmtNum(task.expected_hours)}</td>
                  <td>${
                    task.modelled_on_url
                      ? `<a href="${escapeHtml(task.modelled_on_url)}" target="_blank" rel="noreferrer" class="mono">${escapeHtml(task.modelled_on)}</a>`
                      : `<span class="mono">${escapeHtml(task.modelled_on)}</span>`
                  }</td>
                </tr>`,
              )
              .join("")}
          </tbody>
        </table>
      </div>
      <div class="split" style="margin-top:18px">
        <div><h3>Verification</h3>${bullets(pilot.verification_method)}</div>
        <div><h3>Success criteria</h3>${bullets(pilot.success_criteria)}</div>
        <div><h3>Risks</h3>${bullets(pilot.risks, "risk")}</div>
        <div><h3>Required tools</h3>${chips(pilot.required_tools)}
          ${pilot.setup_gaps?.length ? `<h3>Setup gaps</h3>${bullets(pilot.setup_gaps, "risk")}` : ""}</div>
      </div>
      <div style="margin-top:18px" class="chips">
        <button class="btn secondary" data-opportunity="${escapeHtml(opportunity.id)}">Open evidence</button>
        <button class="btn" data-run-experiment="${escapeHtml(opportunity.id)}">Run simulated pilot</button>
      </div>
    </div>
  </div>`;
}

// -------------------------------------------------------------- repositories
function renderRepositories() {
  const repositories = state.report.summary.repositories ?? [];
  el("view-repositories").innerHTML = `
    <div class="notice info">
      Readiness measures whether a repository is <em>set up</em> for autonomous work: CI, tests,
      linting, type checking, containerized setup and documented onboarding. A high-suitability
      pattern in a low-readiness repository is an infrastructure task, not a pilot.
    </div>
    <div class="panel">
      <header><div><h2>Repositories</h2><p>${repositories.length} analyzed.</p></div></header>
      <div class="scroll"><table>
        <thead><tr><th>Repository</th><th>Language</th><th class="num">PRs</th><th class="num">Issues</th>
          <th class="num">Contributors</th><th class="num">Merge rate</th><th class="num">CI pass</th>
          <th class="num">Median merge</th><th>Readiness</th><th class="wrap">Gaps</th>
          <th class="wrap">Top work</th><th class="num">Annual h</th></tr></thead>
        <tbody>
          ${repositories
            .map(
              (repo) => `<tr>
                <td>${escapeHtml(repo.name)}</td>
                <td>${escapeHtml(repo.primary_language ?? "—")}</td>
                <td class="num">${fmtInt(repo.pull_requests)}</td>
                <td class="num">${fmtInt(repo.issues)}</td>
                <td class="num">${fmtInt(repo.contributors)}</td>
                <td class="num">${fmtPct(repo.merge_rate)}</td>
                <td class="num">${fmtPct(repo.ci_pass_rate)}</td>
                <td class="num">${repo.median_hours_to_merge === null ? "—" : `${fmtNum(repo.median_hours_to_merge)} h`}</td>
                <td>${scoreCell(repo.agent_readiness * 100)}</td>
                <td class="wrap muted">${escapeHtml((repo.readiness_gaps ?? []).join(", ") || "none")}</td>
                <td class="wrap muted">${escapeHtml((repo.top_categories ?? []).map(([c, n]) => `${titleCase(c)} (${n})`).join(", "))}</td>
                <td class="num">${fmtInt(repo.estimated_annual_hours)}</td>
              </tr>`,
            )
            .join("")}
        </tbody>
      </table></div>
    </div>
  `;
}

// ---------------------------------------------------------------- experiments
function renderExperiments() {
  const runs = state.experiments;
  const body = runs.length
    ? runs.map(experimentPanel).join("")
    : `<p class="muted">No experiment has been run yet. Open the Pilot plan tab and run a simulated pilot to
       compare the predicted suitability against observed executor results.</p>`;
  el("view-experiments").innerHTML = `
    <div class="notice">
      Results below come from the bundled <strong>simulated</strong> executor. They demonstrate the
      prediction-versus-reality loop and are <strong>not</strong> evidence of real Devin performance.
      A real executor plugs into the same <code>AgentExecutor</code> interface.
    </div>
    ${body}
  `;
}

function experimentPanel(run) {
  const comparison = run.comparison;
  const opportunity = state.report.opportunity_index?.[run.opportunity_id];
  const name = opportunity ? opportunity.name : run.opportunity_id;
  return `<div class="panel">
    <header>
      <div><h2>${escapeHtml(name)}</h2><p class="mono">${escapeHtml(run.id)} · executor ${escapeHtml(run.executor)}</p></div>
      <div class="chips">${run.is_simulated ? tag("simulated", "human_led") : tag("measured", "good")}
        ${tag(comparison.prediction_accuracy, comparison.prediction_accuracy === "close" ? "good" : comparison.prediction_accuracy === "fair" ? "medium" : "bad")}</div>
    </header>
    <div class="panel-body">
      <div class="kv">
        <div><div class="label">Predicted suitability</div><div class="value">${fmtNum(comparison.predicted_suitability)}</div></div>
        <div><div class="label">Predicted completion</div><div class="value">${fmtPct(comparison.predicted_completion_rate)}</div></div>
        <div><div class="label">Observed completion${run.is_simulated ? " (simulated)" : ""}</div><div class="value">${fmtPct(comparison.observed_completion_rate)}</div></div>
        <div><div class="label">Completion error</div><div class="value">${fmtNum(comparison.completion_rate_error * 100, 0)} pts</div></div>
        <div><div class="label">Predicted / observed files</div><div class="value">${fmtNum(comparison.predicted_median_files, 0)} / ${fmtNum(comparison.observed_median_files, 0)}</div></div>
        <div><div class="label">Predicted / observed minutes</div><div class="value">${fmtNum(comparison.predicted_median_minutes, 0)} / ${fmtNum(comparison.observed_median_minutes, 0)}</div></div>
      </div>
      <div class="scroll" style="margin-top:16px">
        <table>
          <thead><tr><th class="wrap">Task</th><th>Outcome</th><th class="num">Minutes</th><th class="num">Files</th>
            <th>Tests</th><th>Lint</th><th class="num">Human steps</th><th class="wrap">Notes</th></tr></thead>
          <tbody>
            ${run.results
              .map(
                (result) => `<tr>
                  <td class="wrap">${escapeHtml(result.task_title)}</td>
                  <td>${tag(result.outcome, result.outcome === "completed" ? "good" : result.outcome === "partial" ? "medium" : "bad")}</td>
                  <td class="num">${fmtNum(result.duration_minutes, 0)}</td>
                  <td class="num">${fmtInt(result.files_changed)}</td>
                  <td>${result.tests_passed === null ? "—" : result.tests_passed ? "pass" : "fail"}</td>
                  <td>${result.lint_passed === null ? "—" : result.lint_passed ? "pass" : "fail"}</td>
                  <td class="num">${fmtInt(result.human_interventions)}</td>
                  <td class="wrap muted">${escapeHtml(result.failure_reason ?? "")}</td>
                </tr>`,
              )
              .join("")}
          </tbody>
        </table>
      </div>
      <h3>Calibration notes</h3>${bullets(comparison.notes)}
      <p class="muted">${escapeHtml(run.disclaimer ?? "")}</p>
    </div>
  </div>`;
}

// ---------------------------------------------------------------- methodology
function renderMethod() {
  el("view-method").innerHTML = `
    <div class="panel">
      <header><div><h2>How a recommendation is produced</h2>
        <p>Methodology version ${escapeHtml(state.report.methodology_version)} ·
        LLM enrichment ${state.report.llm_enrichment_used ? "used for labelling only" : "not used"}.</p></div></header>
      <div class="panel-body">
        <ol class="list">
          <li><strong>Collect</strong> repositories, pull requests, issues, reviews, commits, files and CI outcomes.</li>
          <li><strong>Mine</strong> each merged pull request into a task observation with measured features:
            size, churn, commits, directories, durations, reviewers, review cycles, CI results, reverts, tests, context.</li>
          <li><strong>Discover patterns</strong> by clustering task text and touched directories, rather than trusting
            a fixed taxonomy. Categories seed the clustering; clusters may split or merge them.</li>
          <li><strong>Score suitability</strong> from repetition, verification strength, size predictability,
            historical success, bounded scope, collaboration overhead, context availability and repository readiness,
            minus penalties for ambiguity, cross-team dependencies and architectural judgement. Every term keeps its
            raw measurement.</li>
          <li><strong>Rank</strong> by suitability, impact, frequency, confidence, ease of deployment and verification
            quality — separately from suitability, because a highly suitable but rare pattern is a bad first pilot.</li>
          <li><strong>Plan</strong> a concrete pilot: repository, three representative tasks modelled on real pull
            requests, required tools, verification method, risks and success criteria.</li>
          <li><strong>Test</strong> the prediction by running the pilot through an executor and comparing predicted
            with observed results.</li>
        </ol>
        <h3>What this system will not do</h3>
        ${bullets([
          "Invent a score from an LLM opinion: language models are only used to label or summarize evidence.",
          "Present simulated executor results as real agent performance.",
          "Recommend work in a repository with no way to verify the outcome.",
          "Hide the evidence: every opportunity links back to the pull requests it was derived from.",
        ])}
      </div>
    </div>`;
}

// --------------------------------------------------------------- drawer
function openOpportunity(opportunityId) {
  const opportunity = state.report.opportunity_index[opportunityId];
  if (!opportunity) return;
  const suitability = opportunity.suitability;

  el("drawer-body").innerHTML = `
    <h2>${escapeHtml(opportunity.name)}</h2>
    <div class="chips" style="margin-top:10px">
      ${tag(opportunity.verdict)} ${tag(opportunity.category, "")} ${tag(suitability.confidence)}
      ${tag(opportunity.impact)}<span class="tag mono">${escapeHtml(opportunity.pattern_id)}</span>
    </div>
    <p class="muted">${escapeHtml(opportunity.summary)}</p>
    <div class="kv">
      <div><div class="label">Suitability</div><div class="value">${fmtNum(suitability.score)}</div></div>
      <div><div class="label">Priority</div><div class="value">${fmtNum(opportunity.priority_score)}</div></div>
      <div><div class="label">Tasks / year</div><div class="value">${fmtNum(opportunity.tasks_per_year, 0)}</div></div>
      <div><div class="label">Annual hours</div><div class="value">${fmtInt(opportunity.estimated_annual_hours)}</div></div>
      <div><div class="label">Addressable hours</div><div class="value">${fmtInt(opportunity.automatable_annual_hours)}</div></div>
      <div><div class="label">Evidence</div><div class="value">${fmtInt(opportunity.evidence_count)} PRs</div></div>
    </div>

    <h3>Suitability derivation</h3>
    ${suitability.components
      .map(
        (component) => `<div class="component">
          <div>${component.direction > 0 ? "+" : "−"} ${escapeHtml(component.label)}
            <div class="muted mono">value ${fmtNum(component.value, 2)} × weight ${fmtNum(component.weight, 0)}</div></div>
          <div class="contrib ${component.contribution >= 0 ? "pos" : "neg"}">${component.contribution >= 0 ? "+" : ""}${fmtNum(component.contribution)}</div>
          <div class="why">${escapeHtml(component.explanation)}
            ${component.evidence?.length ? `<div class="muted mono">${escapeHtml(component.evidence.join(" · "))}</div>` : ""}</div>
        </div>`,
      )
      .join("")}
    <p class="muted">Positives ${fmtNum(suitability.positives_total)} of ${fmtNum(suitability.max_positive_points)} ·
      penalties −${fmtNum(suitability.penalties_total)} → ${fmtNum(suitability.score)}</p>

    <h3>Priority derivation</h3>
    ${opportunity.priority_components
      .map(
        (component) => `<div class="component">
          <div>${escapeHtml(component.label)}</div>
          <div class="contrib pos">+${fmtNum(component.contribution)}</div>
          <div class="why">${escapeHtml(component.explanation)}</div>
        </div>`,
      )
      .join("")}

    <div class="split" style="margin-top:20px">
      <div><h3>Strengths</h3>${bullets(suitability.strengths)}</div>
      <div><h3>Risks</h3>${bullets(suitability.risks, "risk")}</div>
      <div><h3>Blockers</h3>${bullets(suitability.blockers, "blocker")}</div>
      <div><h3>Confidence</h3>${bullets(suitability.confidence_reasons)}</div>
    </div>

    <h3>Evidence: historical pull requests</h3>
    <div class="scroll"><table>
      <thead><tr><th>PR</th><th class="wrap">Title</th><th class="num">Files</th><th class="num">Churn</th>
        <th class="num">Commits</th><th class="num">Reviewers</th><th class="num">Cycles</th><th>CI</th>
        <th>Merged</th><th class="num">Hours</th><th>Date</th></tr></thead>
      <tbody>
        ${opportunity.evidence
          .map(
            (item) => `<tr>
              <td class="mono">${
                item.url
                  ? `<a href="${escapeHtml(item.url)}" target="_blank" rel="noreferrer">${escapeHtml(item.task_key)}</a>`
                  : escapeHtml(item.task_key)
              }${item.representative ? ' <span class="tag good">typical</span>' : ""}</td>
              <td class="wrap">${escapeHtml(item.title)}</td>
              <td class="num">${fmtInt(item.files_changed)}</td>
              <td class="num">${fmtInt(item.churn)}</td>
              <td class="num">${fmtInt(item.commits)}</td>
              <td class="num">${fmtInt(item.reviewers)}</td>
              <td class="num">${fmtInt(item.review_cycles)}</td>
              <td>${escapeHtml(item.ci)}</td>
              <td>${item.merged ? "yes" : "no"}</td>
              <td class="num">${fmtNum(item.hours_to_merge, 0)}</td>
              <td>${fmtDate(item.created_at)}</td>
            </tr>`,
          )
          .join("")}
      </tbody>
    </table></div>

    ${
      opportunity.pilot
        ? `<h3>Pilot plan</h3>${pilotPanel(opportunity)}`
        : `<h3>Pilot plan</h3><p class="muted">No pilot plan: this pattern is not among the recommended
           first deployments. The blockers and risks above explain why.</p>`
    }
  `;
  el("drawer").hidden = false;
  el("drawer-backdrop").hidden = false;
}

function closeDrawer() {
  el("drawer").hidden = true;
  el("drawer-backdrop").hidden = true;
}

// ------------------------------------------------------------------ actions
async function runExperiment(opportunityId, button) {
  if (button) {
    button.disabled = true;
    button.textContent = "Running simulated pilot…";
  }
  try {
    await api(`/api/analyses/${state.report.id}/opportunities/${opportunityId}/experiments`, {
      method: "POST",
      body: JSON.stringify({ executor: "mock" }),
    });
    await loadExperiments();
    switchView("experiments");
  } catch (error) {
    window.alert(`Experiment failed: ${error.message}`);
  } finally {
    if (button) {
      button.disabled = false;
      button.textContent = "Run simulated pilot";
    }
  }
}

async function loadExperiments() {
  state.experiments = await api(`/api/analyses/${state.report.id}/experiments`);
  renderExperiments();
}

function indexReport(report) {
  const index = {};
  for (const opportunity of [...report.opportunities, ...report.human_led]) {
    index[opportunity.id] = opportunity;
  }
  report.opportunity_index = index;
  return report;
}

function renderAll() {
  renderOverview();
  renderOpportunities();
  renderPilot();
  renderRepositories();
  renderExperiments();
  renderMethod();
  const summary = state.report.summary;
  el("analysis-meta").innerHTML = `
    <strong>${escapeHtml(state.report.organization)}</strong> ·
    ${escapeHtml(summary.source)} · ${fmtInt(summary.repositories_analyzed)} repos ·
    ${fmtInt(summary.pull_requests_analyzed)} PRs<br />
    analysis <span class="mono">${escapeHtml(state.report.id)}</span> · ${fmtDate(state.report.created_at)}`;
}

function switchView(view) {
  state.view = view;
  for (const tab of document.querySelectorAll(".tab")) {
    tab.classList.toggle("active", tab.dataset.view === view);
  }
  for (const section of document.querySelectorAll(".view")) {
    section.hidden = section.id !== `view-${view}`;
  }
}

async function bootstrap() {
  try {
    state.health = await api("/api/health");
    state.report = indexReport(await api("/api/analyses/current"));
    renderAll();
    await loadExperiments();
    el("loading").hidden = true;
    switchView(state.view);
  } catch (error) {
    el("loading").className = "error";
    el("loading").textContent = `Could not load an analysis: ${error.message}`;
  }
}

async function submitRun() {
  const button = el("run-submit");
  button.disabled = true;
  button.textContent = "Analyzing…";
  el("run-error").hidden = true;
  try {
    const repositories = el("run-repos")
      .value.split(",")
      .map((name) => name.trim())
      .filter(Boolean);
    const report = await api("/api/analyses", {
      method: "POST",
      body: JSON.stringify({
        organization: el("run-org").value.trim(),
        source: el("run-source").value,
        repositories,
      }),
    });
    state.report = indexReport(report);
    renderAll();
    await loadExperiments();
    el("run-modal").hidden = true;
    switchView("overview");
  } catch (error) {
    el("run-error").textContent = error.message;
    el("run-error").hidden = false;
  } finally {
    button.disabled = false;
    button.textContent = "Run analysis";
  }
}

// -------------------------------------------------------------------- events
document.addEventListener("click", (event) => {
  const target = event.target;
  const tab = target.closest?.(".tab");
  if (tab) {
    switchView(tab.dataset.view);
    return;
  }
  const runButton = target.closest?.("[data-run-experiment]");
  if (runButton) {
    runExperiment(runButton.dataset.runExperiment, runButton);
    return;
  }
  const opportunityTarget = target.closest?.("[data-opportunity]");
  if (opportunityTarget) {
    openOpportunity(opportunityTarget.dataset.opportunity);
  }
});

el("drawer-close").addEventListener("click", closeDrawer);
el("drawer-backdrop").addEventListener("click", closeDrawer);
el("open-run").addEventListener("click", () => {
  el("run-modal").hidden = false;
});
el("run-cancel").addEventListener("click", () => {
  el("run-modal").hidden = true;
});
el("run-submit").addEventListener("click", submitRun);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    closeDrawer();
    el("run-modal").hidden = true;
  }
});

bootstrap();

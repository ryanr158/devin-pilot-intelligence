"""Command line interface.

The CLI exists so the analysis can be driven and inspected without the dashboard --
useful when onboarding an organization over SSH, or in CI.
"""

from __future__ import annotations

import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from devin_pilot import __version__
from devin_pilot.config import get_settings
from devin_pilot.demo.synthetic import DEMO_ORGANIZATION
from devin_pilot.errors import DevinPilotError
from devin_pilot.experiments.executor import MockAgentExecutor
from devin_pilot.logging_config import configure_logging
from devin_pilot.models.opportunity import ExperimentRun, Opportunity
from devin_pilot.models.report import AnalysisReport
from devin_pilot.service import PilotIntelligenceService

app = typer.Typer(
    add_completion=False,
    help="Devin Pilot Intelligence: find where an AI software engineer should be deployed first.",
)
console = Console()


def _service() -> PilotIntelligenceService:
    configure_logging(get_settings().log_level)
    return PilotIntelligenceService()


def _fail(error: DevinPilotError) -> None:
    console.print(f"[bold red]Error:[/] {error}")
    raise typer.Exit(code=1)


@app.command()
def version() -> None:
    """Print the version."""
    console.print(f"devin-pilot-intelligence {__version__}")


@app.command()
def analyze(
    organization: str = typer.Argument(DEMO_ORGANIZATION, help="Organization login to analyze."),
    source: str = typer.Option("demo", "--source", "-s", help="'demo' or 'github'."),
    repository: list[str] | None = typer.Option(
        None, "--repository", "-r", help="Restrict to these repositories (repeatable)."
    ),
    top: int = typer.Option(10, "--top", "-n", help="Opportunities to display."),
    json_output: bool = typer.Option(False, "--json", help="Print the full report as JSON."),
) -> None:
    """Analyze an organization and print the ranked opportunities."""
    service = _service()
    try:
        with console.status(f"Analyzing {organization} ({source})…"):
            report = service.analyze(organization, source, repository or None)
    except DevinPilotError as error:
        _fail(error)
        return

    if json_output:
        console.print_json(report.model_dump_json(exclude={"tasks"}))
        return
    _print_report(report, top)


@app.command("show")
def show(
    analysis_id: str | None = typer.Argument(
        None, help="Analysis to display. Defaults to the most recent one."
    ),
    top: int = typer.Option(10, "--top", "-n"),
) -> None:
    """Display a stored analysis."""
    service = _service()
    try:
        report = (
            service.get_analysis(analysis_id) if analysis_id else service.latest_analysis()
        )
    except DevinPilotError as error:
        _fail(error)
        return
    if report is None:
        console.print("[yellow]No analysis stored yet. Run 'devin-pilot analyze' first.[/]")
        raise typer.Exit(code=1)
    _print_report(report, top)


@app.command("list")
def list_analyses(limit: int = typer.Option(20, "--limit", "-l")) -> None:
    """List stored analyses."""
    rows = _service().list_analyses(limit)
    if not rows:
        console.print("[yellow]No analyses stored yet.[/]")
        return
    table = Table(title="Stored analyses", box=None, header_style="dim")
    left_aligned = {"id", "organization", "source"}
    for column in ("id", "organization", "source", "created", "repos", "PRs", "tasks", "avg score"):
        table.add_column(column, justify="left" if column in left_aligned else "right")
    for row in rows:
        table.add_row(
            row.id,
            row.organization,
            row.source,
            row.created_at.strftime("%Y-%m-%d %H:%M"),
            str(row.repositories_analyzed),
            str(row.pull_requests_analyzed),
            str(row.tasks_mined),
            f"{row.average_suitability:.1f}",
        )
    console.print(table)


@app.command()
def opportunity(
    opportunity_id: str = typer.Argument(..., help="Opportunity id to explain."),
    analysis_id: str | None = typer.Option(None, "--analysis", "-a"),
) -> None:
    """Explain one opportunity: score derivation, evidence and pilot plan."""
    service = _service()
    try:
        report = (
            service.get_analysis(analysis_id) if analysis_id else service.latest_analysis()
        )
        if report is None:
            console.print("[yellow]No analysis stored yet.[/]")
            raise typer.Exit(code=1)
        found = report.opportunity(opportunity_id)
    except DevinPilotError as error:
        _fail(error)
        return
    if found is None:
        console.print(f"[red]Opportunity '{opportunity_id}' is not in analysis {report.id}.[/]")
        raise typer.Exit(code=1)
    _print_opportunity(found)


@app.command()
def experiment(
    opportunity_id: str = typer.Argument(
        ..., metavar="OPPORTUNITY_ID", help="Opportunity id (as printed by `analyze`/`show`)."
    ),
    analysis_id: str | None = typer.Option(None, "--analysis", "-a"),
    difficulty_bias: float = typer.Option(
        0.0, "--difficulty-bias", help="Shift the simulator's success probability (-0.5..0.5)."
    ),
) -> None:
    """Run a pilot through the simulated executor and compare prediction with observation.

    Takes an *opportunity* id and starts a new simulated run each time. Use
    `devin-pilot experiments` to list or re-print runs that already happened.
    """
    service = _service()
    try:
        report = (
            service.get_analysis(analysis_id) if analysis_id else service.latest_analysis()
        )
        if report is None:
            console.print("[yellow]No analysis stored yet.[/]")
            raise typer.Exit(code=1)
        run = service.run_experiment(
            report.id, opportunity_id, MockAgentExecutor(difficulty_bias=difficulty_bias)
        )
    except DevinPilotError as error:
        _fail(error)
        return
    _print_experiment(run)


@app.command("experiments")
def list_experiments(
    experiment_id: str | None = typer.Argument(
        None, metavar="[EXPERIMENT_ID]", help="Re-print one stored run instead of listing."
    ),
    analysis_id: str | None = typer.Option(None, "--analysis", "-a"),
) -> None:
    """List stored experiment runs, or re-print one by id."""
    service = _service()
    try:
        if experiment_id is not None:
            _print_experiment(service.get_experiment(experiment_id))
            return
        runs = service.list_experiments(analysis_id)
    except DevinPilotError as error:
        _fail(error)
        return
    if not runs:
        console.print("[yellow]No experiment runs stored yet.[/]")
        return
    table = Table(title="Experiment runs", box=None, header_style="dim")
    left_aligned = {"id", "opportunity", "executor"}
    for column in ("id", "opportunity", "executor", "simulated", "tasks", "completion"):
        table.add_column(column, justify="left" if column in left_aligned else "right")
    for run in runs:
        completion = (
            "—"
            if run.comparison is None
            else f"{run.comparison.observed_completion_rate:.0%}"
        )
        table.add_row(
            run.id,
            run.opportunity_id,
            run.executor,
            "yes" if run.is_simulated else "no",
            str(len(run.results)),
            completion,
        )
    console.print(table)


@app.command()
def serve(
    host: str = typer.Option("0.0.0.0", "--host"),
    port: int = typer.Option(8000, "--port", "-p"),
    reload: bool = typer.Option(False, "--reload"),
) -> None:
    """Serve the API and dashboard."""
    console.print(f"Dashboard on [bold]http://localhost:{port}[/] (API docs at /api/docs)")
    uvicorn.run("devin_pilot.api.app:app", host=host, port=port, reload=reload)


@app.command("export")
def export(
    path: str = typer.Argument(..., help="File to write the report JSON to."),
    analysis_id: str | None = typer.Option(None, "--analysis", "-a"),
    include_tasks: bool = typer.Option(False, "--include-tasks"),
) -> None:
    """Export a stored analysis as JSON."""
    service = _service()
    try:
        report = (
            service.get_analysis(analysis_id) if analysis_id else service.latest_analysis()
        )
    except DevinPilotError as error:
        _fail(error)
        return
    if report is None:
        console.print("[yellow]No analysis stored yet.[/]")
        raise typer.Exit(code=1)
    payload = report.model_dump_json(exclude=None if include_tasks else {"tasks"}, indent=2)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(payload)
    console.print(f"Wrote {path}")


# --------------------------------------------------------------------- rendering
def _print_report(report: AnalysisReport, top: int) -> None:
    summary = report.summary
    console.print(
        Panel(
            f"[bold]{report.organization}[/] via {summary.source.value} · "
            f"analysis [dim]{report.id}[/]\n"
            f"{summary.repositories_analyzed} repositories · "
            f"{summary.pull_requests_analyzed} PRs · "
            f"{summary.issues_analyzed} issues · {summary.tasks_mined} tasks mined · "
            f"{summary.patterns_discovered} patterns\n"
            f"{summary.estimated_annual_hours:,.0f} estimated engineering hours/year · "
            f"{summary.automatable_annual_hours:,.0f} h/year agent-addressable · "
            f"average suitability {summary.average_suitability:.1f} · "
            f"{summary.high_confidence_opportunities} high-confidence opportunities",
            title="Devin Pilot Intelligence",
            border_style="blue",
        )
    )
    for caveat in summary.data_caveats:
        console.print(f"[yellow]caveat[/] {caveat}")

    table = Table(title="Ranked opportunities", box=None, header_style="dim")
    table.add_column("#", justify="right")
    table.add_column("pattern")
    table.add_column("verdict")
    table.add_column("score", justify="right")
    table.add_column("prio", justify="right")
    table.add_column("conf")
    table.add_column("tasks/yr", justify="right")
    table.add_column("h/yr", justify="right")
    table.add_column("addressable", justify="right")
    table.add_column("repositories")
    for item in report.opportunities[:top]:
        table.add_row(
            str(item.rank),
            item.name,
            item.verdict.value,
            f"{item.suitability.score:.1f}",
            f"{item.priority_score:.1f}",
            item.suitability.confidence.value,
            f"{item.tasks_per_year:.0f}",
            f"{item.estimated_annual_hours:,.0f}",
            f"{item.automatable_annual_hours:,.0f}",
            ", ".join(item.repositories[:2]),
        )
    console.print(table)

    first = [item for item in report.opportunities if item.pilot][:3]
    if first:
        console.print("\n[bold]Start here[/] — recommended first deployments:")
        for item in first:
            plan = item.pilot
            assert plan is not None
            console.print(
                f"  [bold]{item.rank}. {item.name}[/] in [cyan]{plan.repository}[/] "
                f"({plan.expected_difficulty} difficulty, {plan.confidence.value} confidence)"
            )
            for task in plan.tasks:
                console.print(f"     · {task.title}  [dim]modelled on {task.modelled_on}[/]")

    if report.human_led:
        console.print("\n[bold]Keep human-led[/] (lowest suitability first):")
        for item in report.human_led[:5]:
            console.print(
                f"  · {item.name} [dim]score {item.suitability.score:.1f} · "
                f"{item.estimated_annual_hours:,.0f} h/yr[/]"
            )
    example_id = report.opportunities[0].id if report.opportunities else "<id>"
    console.print(f"\n[dim]Inspect one with: devin-pilot opportunity {example_id}[/]")


def _print_opportunity(item: Opportunity) -> None:
    console.print(
        Panel(
            f"[bold]{item.name}[/]\n{item.summary}\n\n"
            f"verdict [bold]{item.verdict.value}[/] · "
            f"suitability [bold]{item.suitability.score:.1f}[/] · "
            f"priority {item.priority_score:.1f} · impact {item.impact.value} · "
            f"confidence {item.suitability.confidence.value}\n"
            f"{item.tasks_per_year:.0f} tasks/year · "
            f"{item.estimated_annual_hours:,.0f} h/year · "
            f"{item.automatable_annual_hours:,.0f} h/year addressable · "
            f"{item.evidence_count} PRs of evidence",
            title=item.id,
            border_style="blue",
        )
    )

    table = Table(title="Suitability derivation", box=None, header_style="dim")
    table.add_column("term")
    table.add_column("value", justify="right")
    table.add_column("weight", justify="right")
    table.add_column("points", justify="right")
    table.add_column("why")
    for component in item.suitability.components:
        table.add_row(
            ("+ " if component.direction > 0 else "- ") + component.label,
            f"{component.value:.2f}",
            f"{component.weight:.0f}",
            f"{component.contribution:+.1f}",
            component.explanation,
        )
    console.print(table)

    for label, entries, style in (
        ("Strengths", item.suitability.strengths, "green"),
        ("Risks", item.suitability.risks, "yellow"),
        ("Blockers", item.suitability.blockers, "red"),
        ("Confidence", item.suitability.confidence_reasons, "dim"),
    ):
        if entries:
            console.print(f"\n[bold {style}]{label}[/]")
            for entry in entries:
                console.print(f"  · {entry}")

    evidence = Table(title="Evidence", box=None, header_style="dim")
    for column in ("PR", "title", "files", "churn", "cycles", "CI", "merged", "hours"):
        evidence.add_column(column, justify="left" if column in {"PR", "title", "CI"} else "right")
    for example in item.evidence:
        evidence.add_row(
            example.task_key + (" *" if example.representative else ""),
            example.title[:70],
            str(example.files_changed),
            str(example.churn),
            str(example.review_cycles),
            example.ci,
            "yes" if example.merged else "no",
            "—" if example.hours_to_merge is None else f"{example.hours_to_merge:.0f}",
        )
    console.print(evidence)
    console.print("[dim]* closest to the pattern centroid (most representative)[/]")

    plan = item.pilot
    if plan is None:
        console.print(
            "\n[yellow]No pilot plan: this pattern is not a recommended first deployment.[/]"
        )
        return
    console.print(
        Panel(
            f"repository [cyan]{plan.repository}[/] — {plan.repository_rationale}\n"
            f"task type: {plan.task_type} · difficulty {plan.expected_difficulty}\n\n"
            + "\n".join(
                f"· {task.title}\n  [dim]{task.rationale} (modelled on {task.modelled_on})[/]"
                for task in plan.tasks
            )
            + "\n\n[bold]Verification[/]\n"
            + "\n".join(f"· {step}" for step in plan.verification_method)
            + "\n\n[bold]Success criteria[/]\n"
            + "\n".join(f"· {criterion}" for criterion in plan.success_criteria)
            + (
                "\n\n[bold]Risks[/]\n" + "\n".join(f"· {risk}" for risk in plan.risks)
                if plan.risks
                else ""
            )
            + f"\n\nrequired tools: {', '.join(plan.required_tools)}",
            title="Pilot plan",
            border_style="green",
        )
    )


def _print_experiment(run: ExperimentRun) -> None:
    comparison = run.comparison
    console.print(
        Panel(
            f"executor [bold]{run.executor}[/]"
            + (" [yellow](simulated)[/]" if run.is_simulated else "")
            + f"\n{run.disclaimer}",
            title=run.id,
            border_style="yellow" if run.is_simulated else "green",
        )
    )
    table = Table(title="Task results", box=None, header_style="dim")
    for column in ("task", "outcome", "minutes", "files", "tests", "lint", "human steps"):
        table.add_column(column, justify="left" if column in {"task", "outcome"} else "right")
    for result in run.results:
        table.add_row(
            result.task_title[:60],
            result.outcome.value,
            "—" if result.duration_minutes is None else f"{result.duration_minutes:.0f}",
            "—" if result.files_changed is None else str(result.files_changed),
            "—" if result.tests_passed is None else ("pass" if result.tests_passed else "fail"),
            "—" if result.lint_passed is None else ("pass" if result.lint_passed else "fail"),
            "—" if result.human_interventions is None else str(result.human_interventions),
        )
    console.print(table)
    if comparison is None:
        return
    observed_files = (
        "—" if comparison.observed_median_files is None else comparison.observed_median_files
    )
    observed_minutes = (
        "—" if comparison.observed_median_minutes is None else comparison.observed_median_minutes
    )
    notes = (
        "\n\n" + "\n".join(f"· {note}" for note in comparison.notes) if comparison.notes else ""
    )
    console.print(
        Panel(
            f"predicted suitability {comparison.predicted_suitability:.1f} → "
            f"predicted completion {comparison.predicted_completion_rate:.0%}\n"
            f"observed completion {comparison.observed_completion_rate:.0%} "
            f"({comparison.completion_rate_error:+.0%} error, {comparison.prediction_accuracy})\n"
            f"median files predicted {comparison.predicted_median_files:.0f} vs observed "
            f"{observed_files}\n"
            f"median minutes predicted {comparison.predicted_median_minutes:.0f} vs observed "
            f"{observed_minutes}" + notes,
            title="Prediction vs. observation",
            border_style="blue",
        )
    )


if __name__ == "__main__":  # pragma: no cover
    app()

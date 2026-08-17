"""HTTP layer: the dashboard's contract."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from devin_pilot.api.app import create_app
from devin_pilot.api.dependencies import get_app_settings, get_service
from devin_pilot.config import Settings
from devin_pilot.models.report import AnalysisReport
from devin_pilot.models.source import SourceDataset
from devin_pilot.service import PilotIntelligenceService


@pytest.fixture()
def client(
    service: PilotIntelligenceService, settings: Settings, dataset: SourceDataset
) -> Iterator[TestClient]:
    """A client whose service is pointed at a temporary database, pre-seeded once.

    The analysis is seeded from the small fixture dataset so tests exercise the routes
    rather than the (slower) full demo generator.
    """
    service.analyze_dataset(dataset)
    app = create_app(settings)
    app.dependency_overrides[get_service] = lambda: service
    app.dependency_overrides[get_app_settings] = lambda: settings
    with TestClient(app) as test_client:
        yield test_client


def stored_report(service: PilotIntelligenceService) -> AnalysisReport:
    report = service.latest_analysis()
    assert report is not None
    return report


def test_health_reports_demo_availability_without_credentials(client: TestClient) -> None:
    payload = client.get("/api/health").json()

    assert payload["status"] == "ok"
    assert payload["demo_available"] is True
    assert payload["github_token_present"] is False
    assert payload["llm_enrichment_enabled"] is False
    assert payload["version"]


def test_index_and_assets_are_served(client: TestClient) -> None:
    index = client.get("/")
    assert index.status_code == 200
    assert "Devin Pilot Intelligence" in index.text
    assert client.get("/assets/app.js").status_code == 200
    assert client.get("/assets/styles.css").status_code == 200


def test_current_analysis_omits_the_task_list_but_keeps_opportunities(
    client: TestClient,
) -> None:
    payload = client.get("/api/analyses/current").json()

    assert "tasks" not in payload
    assert payload["opportunities"]
    assert payload["summary"]["tasks_mined"] > 0
    top = payload["opportunities"][0]
    assert top["rank"] == 1
    assert top["suitability"]["components"]
    assert top["evidence"]


def test_analyses_can_be_listed_fetched_and_deleted(
    client: TestClient, service: PilotIntelligenceService
) -> None:
    report = stored_report(service)

    rows = client.get("/api/analyses").json()
    assert [row["id"] for row in rows] == [report.id]
    assert client.get(f"/api/analyses/{report.id}").json()["id"] == report.id

    assert client.delete(f"/api/analyses/{report.id}").status_code == 204
    assert client.get("/api/analyses").json() == []


def test_missing_analysis_returns_404(client: TestClient) -> None:
    assert client.get("/api/analyses/analysis-missing").status_code == 404
    assert client.get("/api/analyses/analysis-missing/opportunities").status_code == 404
    assert client.delete("/api/analyses/analysis-missing").status_code == 404


def test_opportunities_endpoint_separates_human_led_work(
    client: TestClient, service: PilotIntelligenceService
) -> None:
    report = stored_report(service)

    recommended = client.get(f"/api/analyses/{report.id}/opportunities").json()
    everything = client.get(
        f"/api/analyses/{report.id}/opportunities", params={"include_human_led": True}
    ).json()

    assert len(everything) > len(recommended)
    assert all(item["verdict"] != "human_led" for item in recommended)
    assert any(item["verdict"] == "human_led" for item in everything)


def test_single_opportunity_carries_its_evidence_and_plan(
    client: TestClient, service: PilotIntelligenceService
) -> None:
    report = stored_report(service)
    opportunity = next(o for o in report.opportunities if o.pilot is not None)

    payload = client.get(
        f"/api/analyses/{report.id}/opportunities/{opportunity.id}"
    ).json()

    assert payload["pilot"]["tasks"]
    assert payload["pilot"]["verification_method"]
    assert payload["evidence"][0]["task_key"]
    assert client.get(
        f"/api/analyses/{report.id}/opportunities/opp-missing"
    ).status_code == 404


def test_tasks_endpoint_supports_evidence_drilldown(
    client: TestClient, service: PilotIntelligenceService
) -> None:
    report = stored_report(service)
    pattern_id = report.opportunities[0].pattern_id
    pattern = report.pattern(pattern_id)
    assert pattern is not None

    payload = client.get(
        f"/api/analyses/{report.id}/tasks",
        params={"pattern_id": pattern_id, "limit": 5},
    ).json()

    assert payload["total"] == len(pattern.task_keys)
    assert len(payload["tasks"]) <= 5
    assert {task["key"] for task in payload["tasks"]} <= set(pattern.task_keys)
    assert (
        client.get(
            f"/api/analyses/{report.id}/tasks", params={"pattern_id": "pattern-missing"}
        ).status_code
        == 404
    )


def test_repository_listing_for_demo_source(client: TestClient) -> None:
    payload = client.get(
        "/api/sources/demo/repositories", params={"organization": "northwind-labs"}
    ).json()
    assert payload["repositories"]

    unknown = client.get(
        "/api/sources/gitlab/repositories", params={"organization": "acme"}
    )
    assert unknown.status_code == 400


def test_github_analysis_without_a_token_is_a_client_error(client: TestClient) -> None:
    response = client.post(
        "/api/analyses", json={"organization": "acme", "source": "github"}
    )
    assert response.status_code == 400
    assert "GITHUB_TOKEN" in response.json()["detail"]


def test_analyze_request_validation(client: TestClient) -> None:
    assert client.post("/api/analyses", json={"organization": ""}).status_code == 422
    assert (
        client.post(
            "/api/analyses", json={"organization": "acme", "source": "bitbucket"}
        ).status_code
        == 422
    )


def test_experiment_endpoint_flags_simulated_results(
    client: TestClient, service: PilotIntelligenceService
) -> None:
    report = stored_report(service)
    opportunity = next(o for o in report.opportunities if o.pilot is not None)

    created = client.post(
        f"/api/analyses/{report.id}/opportunities/{opportunity.id}/experiments",
        json={"executor": "mock", "difficulty_bias": 0.0},
    )
    assert created.status_code == 201
    run = created.json()
    assert run["is_simulated"] is True
    assert run["executor"] == "mock-simulator"
    assert "NOT evidence of real" in run["disclaimer"]
    assert all(result["is_simulated"] for result in run["results"])
    assert run["comparison"]["predicted_suitability"] == opportunity.suitability.score

    listed = client.get(f"/api/analyses/{report.id}/experiments").json()
    assert [item["id"] for item in listed] == [run["id"]]
    assert client.get(f"/api/experiments/{run['id']}").json()["id"] == run["id"]
    assert client.get("/api/experiments/experiment-missing").status_code == 404


def test_experiment_on_human_led_work_is_a_conflict(
    client: TestClient, service: PilotIntelligenceService
) -> None:
    report = stored_report(service)
    human_led = report.human_led[0]

    response = client.post(
        f"/api/analyses/{report.id}/opportunities/{human_led.id}/experiments", json={}
    )
    assert response.status_code == 409

"""Tests for the metrics and the ontology service, using the FinVantage sample data."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from adapter.csv_loader import load_csv_folder
from adapter.memory import InMemoryBackend
from adapter.metrics import MetricError, load_metrics_file
from adapter.service import OntologyService, ServiceError, normalize, stem, words
from spec.loader import load_ontology

FINVANTAGE = Path(__file__).resolve().parents[1] / "examples" / "finvantage"
TODAY = date(2026, 11, 23)


@pytest.fixture(scope="module")
def service() -> OntologyService:
    ontology = load_ontology(FINVANTAGE / "ontology.yaml")
    backend = InMemoryBackend()
    load_csv_folder(ontology, backend, FINVANTAGE / "sample_data")
    metrics = load_metrics_file(FINVANTAGE / "metrics.py")
    return OntologyService(ontology, backend, metrics, today=TODAY)


@pytest.fixture
def empty_service() -> OntologyService:
    ontology = load_ontology(FINVANTAGE / "ontology.yaml")
    backend = InMemoryBackend()
    backend.load_schema(ontology)
    return OntologyService(ontology, backend, today=TODAY)


# --- text helpers -----------------------------------------------------------


def test_stem_handles_plurals_and_endings():
    assert stem("payments") == stem("payment")
    assert stem("missed") == stem("miss")
    assert stem("allowance") == stem("allowed")
    assert stem("miss") == "miss"


def test_words_split_camel_and_snake_case():
    assert words("OverdueLease") == [stem("overdue"), stem("lease")]
    assert words("allowed_miles") == [stem("allowed"), stem("miles")]


def test_normalize_ignores_case_spacing_and_plural():
    assert normalize("Mileage Readings") == normalize("MileageReading")


# --- metrics file -----------------------------------------------------------


def test_metrics_file_loads_all_five_metrics():
    assert set(load_metrics_file(FINVANTAGE / "metrics.py")) == {
        "ActiveLease",
        "OverdueLease",
        "MileageOverage",
        "DrivingRiskScore",
        "ServiceDue",
    }


def test_missing_metrics_file_is_reported(tmp_path):
    with pytest.raises(MetricError, match="not found"):
        load_metrics_file(tmp_path / "nope.py")


def test_metrics_file_without_metrics_is_reported(tmp_path):
    path = tmp_path / "bad.py"
    path.write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(MetricError, match="METRICS"):
        load_metrics_file(path)


def test_metrics_file_with_error_is_reported(tmp_path):
    path = tmp_path / "broken.py"
    path.write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    with pytest.raises(MetricError, match="boom"):
        load_metrics_file(path)


# --- overview ---------------------------------------------------------------


def test_overview_of_loaded_graph(service):
    info = service.overview()
    assert info["ready"] is True
    assert info["ontology"]["name"] == "finvantage"
    assert info["entities"]["Customer"] == 30
    assert info["relationships"]["SIGNED"]["edges"] == 40
    assert info["metrics"]["OverdueLease"] == {"computable": True}
    json.dumps(info)  # must be JSON-safe


def test_overview_of_empty_graph(empty_service):
    info = empty_service.overview()
    assert info["ready"] is False
    assert "no data" in info["message"]


# --- searching --------------------------------------------------------------


def test_search_finds_metric_by_name(service):
    top = service.search_terms("overdue lease")["results"][0]
    assert (top["kind"], top["name"]) == ("metric", "OverdueLease")


def test_search_finds_entity_by_synonym(service):
    top = service.search_terms("driving pattern")["results"][0]
    assert top["name"] == "TelematicsSummary"


def test_search_finds_property_values(service):
    names = [r["name"] for r in service.search_terms("missed")["results"]]
    assert "Payment.status = missed" in names


def test_search_respects_limit(service):
    assert len(service.search_terms("lease", limit=2)["results"]) == 2


def test_search_with_only_stopwords_is_rejected(service):
    with pytest.raises(ServiceError, match="at least one word"):
        service.search_terms("the of and")


# --- describing -------------------------------------------------------------


def test_get_entity_by_name_synonym_and_plural(service):
    for name in ("Lease", "lease", "Contracts", "agreement"):
        assert service.get_entity(name)["name"] == "Lease"


def test_get_entity_contents(service):
    lease = service.get_entity("Lease")
    assert lease["key"] == "lease_id"
    assert lease["rows"] == 40
    assert lease["properties"]["status"]["allowed_values"] == ["active", "ended", "terminated"]
    assert set(lease["metrics"]) == {"ActiveLease", "OverdueLease", "MileageOverage"}
    assert {r["name"] for r in lease["relationships"]} == {"SIGNED", "COVERS", "HAS_PAYMENT"}


def test_unknown_entity_suggests_alternatives(service):
    with pytest.raises(ServiceError, match="Did you mean: Customer"):
        service.get_entity("Custmer")


def test_get_relationships_for_entity_shows_direction(service):
    rels = {r["name"]: r for r in service.get_relationships("Lease")["relationships"]}
    assert rels["SIGNED"]["direction_from_entity"] == "in"
    assert rels["COVERS"]["direction_from_entity"] == "out"


def test_get_all_relationships(service):
    assert len(service.get_relationships()["relationships"]) == 7


def test_get_metric(service):
    metric = service.get_metric("overdue lease")
    assert metric["name"] == "OverdueLease"
    assert "late" in metric["definition"]
    assert metric["computable"] is True


def test_unknown_metric_is_reported(service):
    with pytest.raises(ServiceError, match="Known metrics"):
        service.get_metric("Profit")


# --- evaluating metrics -----------------------------------------------------


def test_active_leases(service):
    result = service.evaluate_metric("ActiveLease")
    assert result["evaluated"] == 40
    assert 0 < result["true_count"] < 40
    assert result["as_of"] == "2026-11-23"


def test_overdue_leases_have_unpaid_payments(service):
    result = service.evaluate_metric("OverdueLease", only_true=True, limit=100)
    assert result["true_count"] == len(result["results"]) > 0
    for row in result["results"]:
        payments = service.backend.neighbors("Lease", row["key"], "HAS_PAYMENT")
        assert any(p["status"] in ("late", "missed") for p in payments)


def test_overdue_for_one_lease(service):
    overdue = service.evaluate_metric("OverdueLease", only_true=True, limit=1)["results"][0]
    single = service.evaluate_metric("OverdueLease", key=overdue["key"])
    assert single["results"] == [{"key": overdue["key"], "value": True}]


def test_mileage_overage_is_sorted_and_never_negative(service):
    result = service.evaluate_metric("MileageOverage", limit=100)
    values = [r["value"] for r in result["results"]]
    assert values == sorted(values, reverse=True)
    assert min(values) >= 0
    assert max(values) > 0
    assert 0 in values  # some drivers stay inside their allowance


def test_driving_risk_score_separates_risky_from_calm(service):
    values = [r["value"] for r in service.evaluate_metric("DrivingRiskScore", limit=100)["results"]]
    assert all(0 <= v <= 100 for v in values)
    assert max(values) > 60 > 30 > min(values)


def test_driving_risk_score_counts_vehicles_without_data(service):
    result = service.evaluate_metric("DrivingRiskScore", limit=100)
    assert result["not_enough_data"] > 0
    assert result["evaluated"] == 40


def test_service_due(service):
    result = service.evaluate_metric("ServiceDue", only_true=True, limit=100)
    assert 0 < result["true_count"] < 40


def test_limit_caps_results(service):
    assert len(service.evaluate_metric("MileageOverage", limit=3)["results"]) == 3


def test_metric_without_calculation_is_reported(empty_service):
    with pytest.raises(ServiceError, match="no calculation"):
        empty_service.evaluate_metric("OverdueLease")


def test_evaluating_missing_node_is_reported(service):
    with pytest.raises(ServiceError, match="does not exist"):
        service.evaluate_metric("OverdueLease", key="L9999")


def test_evaluate_results_are_json_safe(service):
    json.dumps(service.evaluate_metric("MileageOverage"))


# --- reading the graph ------------------------------------------------------


def test_get_node(service):
    result = service.get_node("customer", "C0001")
    assert result["node"]["customer_id"] == "C0001"
    json.dumps(result)


def test_get_missing_node_is_reported(service):
    with pytest.raises(ServiceError, match="does not exist"):
        service.get_node("Customer", "C9999")


def test_find_nodes_with_filters(service):
    result = service.find_nodes("Payment", {"status": "missed"})
    assert result["total"] > 0
    assert all(n["status"] == "missed" for n in result["nodes"])


def test_find_nodes_converts_filter_types(service):
    result = service.find_nodes("Lease", {"allowed_miles": "12000"})
    assert all(n["allowed_miles"] == 12000 for n in result["nodes"])
    assert service.find_nodes("Lease", {"start_date": "2026-08-28"})["total"] >= 1


def test_find_nodes_with_unknown_property_is_reported(service):
    with pytest.raises(ServiceError, match="no property 'colour'"):
        service.find_nodes("Lease", {"colour": "red"})


def test_find_nodes_with_bad_value_is_reported(service):
    with pytest.raises(ServiceError, match="not a valid integer"):
        service.find_nodes("Lease", {"allowed_miles": "lots"})


def test_find_nodes_limit(service):
    result = service.find_nodes("Payment", limit=5)
    assert result["returned"] == 5
    assert result["total"] > 5


def test_get_neighbors_follows_a_relationship(service):
    leases = service.get_neighbors("Customer", "C0001", "SIGNED")
    assert leases["leads_to"] == "Lease"
    assert leases["total"] >= 1
    vehicle = service.get_neighbors("Lease", leases["nodes"][0]["lease_id"], "COVERS")
    assert vehicle["nodes"][0]["vehicle_id"].startswith("V")


def test_get_neighbors_backwards(service):
    owner = service.get_neighbors("Lease", "L0001", "SIGNED", direction="in")
    assert owner["leads_to"] == "Customer"
    assert owner["total"] == 1


def test_get_neighbors_with_wrong_start_is_reported(service):
    with pytest.raises(ServiceError, match="starts at"):
        service.get_neighbors("Vehicle", "V0001", "SIGNED")


def test_get_neighbors_with_unknown_relationship_is_reported(service):
    with pytest.raises(ServiceError, match="Known relationships"):
        service.get_neighbors("Customer", "C0001", "FLIES_TO")


# --- answerability ----------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "Which customers are over their mileage allowance and have a missed payment?",
        "Which vehicles are due for service based on sensor readings?",
        "Which vehicles have the highest driving risk score?",
        "Show me overdue leases",
    ],
)
def test_covered_questions_are_answerable(service, question):
    result = service.check_answerable(question)
    assert result["answerable"] is True, result
    assert result["verdict"] == "answerable"
    assert result["unmatched_words"] == []


def test_question_with_a_missing_term_is_partial(service):
    result = service.check_answerable("What is each customer's credit score?")
    assert result["answerable"] is False
    assert result["verdict"] == "partial"
    assert "credit" in result["unmatched_words"]
    assert "credit" in result["message"]


def test_question_about_missing_data_is_not_answerable(service):
    result = service.check_answerable("What was our average customer acquisition cost?")
    assert result["verdict"] == "not_answerable"
    assert {"acquisition", "cost"} <= set(result["unmatched_words"])


def test_unrelated_question_is_not_answerable(service):
    result = service.check_answerable("What is the weather in Lahore?")
    assert result["verdict"] == "not_answerable"
    assert result["coverage"] < 0.4


def test_question_of_only_stopwords_is_unclear(service):
    assert service.check_answerable("what is the")["verdict"] == "unclear"


def test_answerable_result_suggests_terms(service):
    result = service.check_answerable("Show me overdue leases")
    assert "OverdueLease" in result["suggested_terms"]

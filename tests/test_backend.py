"""Tests for the graph backend interface and the in-memory backend."""

from __future__ import annotations

from pathlib import Path

import pytest

from adapter.backend import BackendError, GraphBackend
from adapter.memory import InMemoryBackend
from spec.loader import load_ontology

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "finvantage" / "ontology.yaml"


@pytest.fixture
def backend() -> InMemoryBackend:
    """An empty backend loaded with the FinVantage ontology."""
    b = InMemoryBackend()
    b.load_schema(load_ontology(EXAMPLE))
    return b


@pytest.fixture
def small_graph(backend: InMemoryBackend) -> InMemoryBackend:
    """Two customers, one vehicle, one lease and three payments."""
    backend.add_node("Customer", {"customer_id": "C1", "name": "Ayesha Khan"})
    backend.add_node("Customer", {"customer_id": "C2", "name": "Bilal Ahmed"})
    backend.add_node("Vehicle", {"vehicle_id": "V1", "make": "Toyota", "model": "Corolla"})
    backend.add_node("Lease", {"lease_id": "L1", "status": "active", "allowed_miles": 36000})
    backend.add_node("Payment", {"payment_id": "P1", "status": "paid", "paid_date": "2026-09-02"})
    backend.add_node("Payment", {"payment_id": "P2", "status": "paid", "paid_date": "2026-10-01"})
    backend.add_node("Payment", {"payment_id": "P3", "status": "late", "paid_date": None})
    backend.add_edge("SIGNED", "C1", "L1")
    backend.add_edge("COVERS", "L1", "V1")
    for payment in ("P1", "P2", "P3"):
        backend.add_edge("HAS_PAYMENT", "L1", payment)
    return backend


# --- interface --------------------------------------------------------------


def test_interface_cannot_be_instantiated():
    with pytest.raises(TypeError):
        GraphBackend()  # type: ignore[abstract]


def test_in_memory_backend_is_a_graph_backend():
    assert isinstance(InMemoryBackend(), GraphBackend)


# --- schema -----------------------------------------------------------------


def test_new_schema_starts_empty(backend):
    assert backend.count_nodes("Customer") == 0
    assert backend.count_edges() == 0


def test_operations_before_load_schema_are_rejected():
    with pytest.raises(BackendError, match="load_schema"):
        InMemoryBackend().add_node("Customer", {"customer_id": "C1"})


def test_load_schema_again_clears_data(small_graph):
    small_graph.load_schema(load_ontology(EXAMPLE))
    assert small_graph.count_nodes("Customer") == 0
    assert small_graph.count_edges() == 0


# --- adding and reading nodes ----------------------------------------------


def test_add_and_get_node(backend):
    backend.add_node("Customer", {"customer_id": "C1", "name": "Ayesha Khan"})
    assert backend.get_node("Customer", "C1") == {"customer_id": "C1", "name": "Ayesha Khan"}
    assert backend.count_nodes("Customer") == 1


def test_get_missing_node_returns_none(backend):
    assert backend.get_node("Customer", "nope") is None


def test_returned_node_is_a_copy(backend):
    backend.add_node("Customer", {"customer_id": "C1", "name": "Ayesha Khan"})
    backend.get_node("Customer", "C1")["name"] = "Changed"
    assert backend.get_node("Customer", "C1")["name"] == "Ayesha Khan"


def test_unknown_entity_is_rejected(backend):
    with pytest.raises(BackendError, match="unknown entity 'Spaceship'"):
        backend.add_node("Spaceship", {"id": "1"})


def test_unknown_property_is_rejected(backend):
    with pytest.raises(BackendError, match="no property: colour"):
        backend.add_node("Customer", {"customer_id": "C1", "colour": "blue"})


def test_missing_key_is_rejected(backend):
    with pytest.raises(BackendError, match="key 'customer_id'"):
        backend.add_node("Customer", {"name": "No Key"})


def test_duplicate_key_is_rejected(backend):
    backend.add_node("Customer", {"customer_id": "C1"})
    with pytest.raises(BackendError, match="already exists"):
        backend.add_node("Customer", {"customer_id": "C1"})


def test_value_outside_allowed_values_is_rejected(backend):
    with pytest.raises(BackendError, match="must be one of"):
        backend.add_node("Lease", {"lease_id": "L1", "status": "pending"})


def test_none_on_non_nullable_property_is_rejected(backend):
    with pytest.raises(BackendError, match="cannot be empty"):
        backend.add_node("Customer", {"customer_id": "C1", "name": None})


def test_none_on_nullable_property_is_allowed(backend):
    backend.add_node("Payment", {"payment_id": "P1", "paid_date": None})
    assert backend.get_node("Payment", "P1")["paid_date"] is None


# --- finding nodes ----------------------------------------------------------


def test_find_nodes_by_property(small_graph):
    late = small_graph.find_nodes("Payment", status="late")
    assert [p["payment_id"] for p in late] == ["P3"]


def test_find_nodes_without_filters_returns_all(small_graph):
    assert len(small_graph.find_nodes("Payment")) == 3


def test_find_nodes_with_unknown_property_is_rejected(small_graph):
    with pytest.raises(BackendError, match="no property: colour"):
        small_graph.find_nodes("Payment", colour="blue")


# --- edges and traversal ----------------------------------------------------


def test_follow_relationship_out_and_in(small_graph):
    leases = small_graph.neighbors("Customer", "C1", "SIGNED")
    assert [lease["lease_id"] for lease in leases] == ["L1"]

    owners = small_graph.neighbors("Lease", "L1", "SIGNED", direction="in")
    assert [c["customer_id"] for c in owners] == ["C1"]


def test_traverse_customer_to_lease_to_vehicle(small_graph):
    lease = small_graph.neighbors("Customer", "C1", "SIGNED")[0]
    vehicle = small_graph.neighbors("Lease", lease["lease_id"], "COVERS")[0]
    assert vehicle["model"] == "Corolla"


def test_customer_without_leases_has_no_neighbors(small_graph):
    assert small_graph.neighbors("Customer", "C2", "SIGNED") == []


def test_edge_counts(small_graph):
    assert small_graph.count_edges("HAS_PAYMENT") == 3
    assert small_graph.count_edges("SIGNED") == 1
    assert small_graph.count_edges() == 5


def test_adding_same_edge_twice_changes_nothing(small_graph):
    small_graph.add_edge("SIGNED", "C1", "L1")
    assert small_graph.count_edges("SIGNED") == 1


def test_edge_with_unknown_relationship_is_rejected(small_graph):
    with pytest.raises(BackendError, match="unknown relationship 'FLIES_TO'"):
        small_graph.add_edge("FLIES_TO", "C1", "L1")


def test_edge_with_missing_node_is_rejected(small_graph):
    with pytest.raises(BackendError, match="does not exist"):
        small_graph.add_edge("COVERS", "L1", "V-missing")


def test_neighbors_from_wrong_entity_is_rejected(small_graph):
    with pytest.raises(BackendError, match="starts at Customer"):
        small_graph.neighbors("Lease", "L1", "SIGNED", direction="out")


def test_neighbors_with_bad_direction_is_rejected(small_graph):
    with pytest.raises(BackendError, match="direction"):
        small_graph.neighbors("Customer", "C1", "SIGNED", direction="sideways")


def test_neighbors_of_missing_node_is_rejected(small_graph):
    with pytest.raises(BackendError, match="does not exist"):
        small_graph.neighbors("Customer", "C-missing", "SIGNED")


# --- cardinality ------------------------------------------------------------


def test_many_to_one_blocks_second_target(small_graph):
    small_graph.add_node("Vehicle", {"vehicle_id": "V2"})
    with pytest.raises(BackendError, match="many_to_one"):
        small_graph.add_edge("COVERS", "L1", "V2")


def test_one_to_many_blocks_second_source(small_graph):
    with pytest.raises(BackendError, match="one_to_many"):
        small_graph.add_edge("SIGNED", "C2", "L1")


def test_one_to_many_allows_many_targets(small_graph):
    small_graph.add_node("Lease", {"lease_id": "L2"})
    small_graph.add_edge("SIGNED", "C1", "L2")
    assert len(small_graph.neighbors("Customer", "C1", "SIGNED")) == 2

"""Tests for the CSV loader."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from adapter.csv_loader import (
    LoadError,
    convert_value,
    default_file_stems,
    find_csv_files,
    load_csv_folder,
)
from adapter.memory import InMemoryBackend
from spec.loader import load_ontology
from spec.models import Property

FINVANTAGE = Path(__file__).resolve().parents[1] / "examples" / "finvantage"
ONTOLOGY = FINVANTAGE / "ontology.yaml"
SAMPLE = FINVANTAGE / "sample_data"


@pytest.fixture(scope="module")
def ontology():
    return load_ontology(ONTOLOGY)


@pytest.fixture
def sample_copy(tmp_path) -> Path:
    """A writable copy of the sample data, so tests can break it."""
    target = tmp_path / "data"
    shutil.copytree(SAMPLE, target)
    return target


# --- file matching ----------------------------------------------------------


def test_default_file_stems():
    assert "customers" in default_file_stems("Customer")
    assert "telematics_summaries" in default_file_stems("TelematicsSummary")
    assert "mileage_readings" in default_file_stems("MileageReading")


def test_find_csv_files_matches_all_entities(ontology):
    found = find_csv_files(ontology, SAMPLE)
    assert set(found) == set(ontology.entities)


# --- value conversion -------------------------------------------------------


@pytest.mark.parametrize(
    ("type_name", "raw", "expected"),
    [
        ("string", " hello ", "hello"),
        ("integer", "42", 42),
        ("decimal", "12.50", 12.5),
        ("boolean", "yes", True),
        ("boolean", "0", False),
        ("string", "", None),
    ],
)
def test_convert_value(type_name, raw, expected):
    assert convert_value(raw, Property(type=type_name), "x") == expected


def test_convert_dates():
    from datetime import date, datetime

    assert convert_value("2026-11-23", Property(type="date"), "x") == date(2026, 11, 23)
    assert convert_value("2026-11-23T08:00:00", Property(type="datetime"), "x") == datetime(
        2026, 11, 23, 8, 0
    )


@pytest.mark.parametrize(
    ("type_name", "raw"),
    [("integer", "abc"), ("decimal", "1,5"), ("date", "23/11/2026"), ("boolean", "maybe")],
)
def test_convert_value_rejects_bad_input(type_name, raw):
    with pytest.raises(LoadError, match="not a valid"):
        convert_value(raw, Property(type=type_name), "file.csv line 2")


# --- loading the sample data ------------------------------------------------


def test_load_sample_data_counts(ontology):
    backend = InMemoryBackend()
    report = load_csv_folder(ontology, backend, SAMPLE)

    assert report.nodes["Customer"] == 30
    assert report.nodes["Lease"] == 40
    assert report.nodes["Vehicle"] == 40
    assert report.total_nodes == sum(backend.count_nodes(e) for e in ontology.entities)
    assert report.total_edges == backend.count_edges()


def test_foreign_keys_become_edges(ontology):
    backend = InMemoryBackend()
    report = load_csv_folder(ontology, backend, SAMPLE)

    assert report.edges["SIGNED"] == 40  # one per lease
    assert report.edges["COVERS"] == 40
    assert report.edges["HAS_PAYMENT"] == backend.count_nodes("Payment")
    assert report.edges["HAS_SERVICE"] == backend.count_nodes("ServiceRecord")


def test_graph_can_be_traversed_after_loading(ontology):
    backend = InMemoryBackend()
    load_csv_folder(ontology, backend, SAMPLE)

    leases = backend.neighbors("Customer", "C0001", "SIGNED")
    assert leases
    vehicle = backend.neighbors("Lease", leases[0]["lease_id"], "COVERS")[0]
    assert vehicle["vehicle_id"].startswith("V")


def test_values_are_typed(ontology):
    backend = InMemoryBackend()
    load_csv_folder(ontology, backend, SAMPLE)

    lease = backend.get_node("Lease", "L0001")
    assert lease["allowed_miles"] == 12000
    assert isinstance(lease["monthly_amount"], float)
    assert lease["start_date"].year == 2026


def test_empty_cells_become_none(ontology):
    backend = InMemoryBackend()
    load_csv_folder(ontology, backend, SAMPLE)

    unpaid = backend.find_nodes("Payment", status="missed")
    assert unpaid
    assert all(p["paid_date"] is None for p in unpaid)


def test_loading_twice_does_not_duplicate(ontology):
    backend = InMemoryBackend()
    load_csv_folder(ontology, backend, SAMPLE)
    load_csv_folder(ontology, backend, SAMPLE)
    assert backend.count_nodes("Customer") == 30


# --- errors -----------------------------------------------------------------


def test_missing_folder_is_reported(ontology):
    with pytest.raises(LoadError, match="not found"):
        load_csv_folder(ontology, InMemoryBackend(), SAMPLE / "nope")


def test_folder_without_matching_files_is_reported(ontology, tmp_path):
    (tmp_path / "unrelated.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(LoadError, match="no CSV files"):
        load_csv_folder(ontology, InMemoryBackend(), tmp_path)


def test_missing_key_column_is_reported(ontology, sample_copy):
    (sample_copy / "customers.csv").write_text("name\nAyesha\n", encoding="utf-8")
    with pytest.raises(LoadError, match="missing key column 'customer_id'"):
        load_csv_folder(ontology, InMemoryBackend(), sample_copy)


def test_unknown_column_is_reported(ontology, sample_copy):
    (sample_copy / "customers.csv").write_text(
        "customer_id,name,shoe_size\nC1,Ayesha,7\n", encoding="utf-8"
    )
    with pytest.raises(LoadError, match="shoe_size"):
        load_csv_folder(ontology, InMemoryBackend(), sample_copy)


def test_bad_value_reports_file_and_line(ontology, sample_copy):
    (sample_copy / "vehicles.csv").write_text(
        "vehicle_id,vin,make,model,year\nV1,VIN,Toyota,Corolla,not-a-year\n", encoding="utf-8"
    )
    with pytest.raises(LoadError, match=r"vehicles.csv line 2.*not a valid integer"):
        load_csv_folder(ontology, InMemoryBackend(), sample_copy)


def test_value_not_allowed_by_ontology_is_reported(ontology, sample_copy):
    path = sample_copy / "payments.csv"
    path.write_text(
        "payment_id,due_date,paid_date,amount,status,lease_id\n"
        "P1,2026-01-01,2026-01-02,100,refunded,L0001\n",
        encoding="utf-8",
    )
    with pytest.raises(LoadError, match="must be one of"):
        load_csv_folder(ontology, InMemoryBackend(), sample_copy)


def test_edge_to_missing_node_is_reported(ontology, sample_copy):
    path = sample_copy / "payments.csv"
    path.write_text(
        "payment_id,due_date,paid_date,amount,status,lease_id\n"
        "P1,2026-01-01,2026-01-02,100,paid,L-DOES-NOT-EXIST\n",
        encoding="utf-8",
    )
    with pytest.raises(LoadError, match="does not exist"):
        load_csv_folder(ontology, InMemoryBackend(), sample_copy)


def test_files_mapping_overrides_name_matching(ontology, sample_copy):
    renamed = sample_copy / "people_export.csv"
    (sample_copy / "customers.csv").rename(renamed)
    backend = InMemoryBackend()
    load_csv_folder(ontology, backend, sample_copy, files={"Customer": renamed})
    assert backend.count_nodes("Customer") == 30


def test_files_mapping_with_unknown_entity_is_reported(ontology):
    with pytest.raises(LoadError, match="unknown entity"):
        load_csv_folder(ontology, InMemoryBackend(), SAMPLE, files={"Spaceship": "x.csv"})

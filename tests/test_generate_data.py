"""Tests for the FinVantage synthetic data generator."""

from __future__ import annotations

import csv
import importlib.util
from datetime import date
from pathlib import Path

import pytest

from spec.loader import load_ontology

FINVANTAGE = Path(__file__).resolve().parents[1] / "examples" / "finvantage"
GENERATOR = FINVANTAGE / "generate_data.py"
ONTOLOGY = FINVANTAGE / "ontology.yaml"


def _load_generator():
    module_spec = importlib.util.spec_from_file_location("finvantage_generate_data", GENERATOR)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


gen = _load_generator()


def read(folder: Path, name: str) -> list[dict[str, str]]:
    with (folder / f"{name}.csv").open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("finvantage")
    gen.generate(folder, seed=42)
    return folder


# --- files and columns ------------------------------------------------------


def test_all_files_are_written_and_not_empty(data_dir):
    for name in gen.COLUMNS:
        assert len(read(data_dir, name)) > 0, name


def test_expected_row_counts(data_dir):
    assert len(read(data_dir, "customers")) == gen.N_CUSTOMERS
    assert len(read(data_dir, "leases")) == gen.N_LEASES
    assert len(read(data_dir, "vehicles")) == gen.N_LEASES


def test_every_ontology_property_has_a_column():
    ontology = load_ontology(ONTOLOGY)
    assert set(gen.FILE_TO_ENTITY) == set(gen.COLUMNS)
    assert set(gen.FILE_TO_ENTITY.values()) == set(ontology.entities)
    for file_name, entity in gen.FILE_TO_ENTITY.items():
        missing = set(ontology.entities[entity].properties) - set(gen.COLUMNS[file_name])
        assert not missing, f"{file_name}.csv is missing columns {sorted(missing)}"


def test_headers_match_the_column_list(data_dir):
    for name, columns in gen.COLUMNS.items():
        with (data_dir / f"{name}.csv").open(encoding="utf-8") as f:
            assert f.readline().strip().split(",") == columns


# --- repeatability ----------------------------------------------------------


def test_same_seed_gives_identical_files(data_dir, tmp_path):
    gen.generate(tmp_path, seed=42)
    for name in gen.COLUMNS:
        assert (tmp_path / f"{name}.csv").read_bytes() == (data_dir / f"{name}.csv").read_bytes()


def test_different_seed_gives_different_files(data_dir, tmp_path):
    gen.generate(tmp_path, seed=7)
    assert (tmp_path / "leases.csv").read_bytes() != (data_dir / "leases.csv").read_bytes()


# --- consistency ------------------------------------------------------------


def test_ids_are_unique(data_dir):
    for name, key in [
        ("customers", "customer_id"),
        ("vehicles", "vehicle_id"),
        ("leases", "lease_id"),
        ("payments", "payment_id"),
        ("mileage_readings", "reading_id"),
        ("telematics_summaries", "summary_id"),
        ("sensor_readings", "reading_id"),
        ("service_records", "service_id"),
    ]:
        values = [row[key] for row in read(data_dir, name)]
        assert len(values) == len(set(values)), name


def test_foreign_keys_point_to_existing_rows(data_dir):
    customers = {r["customer_id"] for r in read(data_dir, "customers")}
    vehicles = {r["vehicle_id"] for r in read(data_dir, "vehicles")}
    leases = {r["lease_id"] for r in read(data_dir, "leases")}

    for row in read(data_dir, "leases"):
        assert row["customer_id"] in customers
        assert row["vehicle_id"] in vehicles
    for row in read(data_dir, "payments"):
        assert row["lease_id"] in leases
    for name in ("mileage_readings", "telematics_summaries", "sensor_readings", "service_records"):
        for row in read(data_dir, name):
            assert row["vehicle_id"] in vehicles, name


def test_every_customer_has_a_lease_and_every_vehicle_one_lease(data_dir):
    leases = read(data_dir, "leases")
    assert {r["customer_id"] for r in leases} == {
        r["customer_id"] for r in read(data_dir, "customers")
    }
    vehicle_ids = [r["vehicle_id"] for r in leases]
    assert len(vehicle_ids) == len(set(vehicle_ids))


def test_status_values_follow_the_ontology(data_dir):
    ontology = load_ontology(ONTOLOGY)
    checks = [
        ("leases", "status", "Lease", "status"),
        ("payments", "status", "Payment", "status"),
        ("sensor_readings", "sensor_type", "SensorReading", "sensor_type"),
    ]
    for file_name, column, entity, prop in checks:
        allowed = set(ontology.entities[entity].properties[prop].values)
        used = {row[column] for row in read(data_dir, file_name)}
        assert used <= allowed, f"{file_name}.{column}: {sorted(used - allowed)}"


def test_unpaid_payments_have_no_paid_date(data_dir):
    for row in read(data_dir, "payments"):
        if row["status"] == "paid":
            assert row["paid_date"] != ""
        else:
            assert row["paid_date"] == ""


def test_no_data_after_the_reference_date(data_dir):
    today = gen.REFERENCE_DATE.isoformat()
    for row in read(data_dir, "payments"):
        assert row["due_date"] <= today
    for row in read(data_dir, "mileage_readings"):
        assert row["read_at"][:10] <= today
    for row in read(data_dir, "telematics_summaries"):
        assert row["day"] <= today


# --- the demo questions have answers ----------------------------------------


def test_some_active_leases_are_overdue(data_dir):
    active = {r["lease_id"] for r in read(data_dir, "leases") if r["status"] == "active"}
    overdue = {
        r["lease_id"]
        for r in read(data_dir, "payments")
        if r["status"] in ("late", "missed") and r["lease_id"] in active
    }
    assert 0 < len(overdue) < len(active)


def test_both_late_and_missed_payments_exist(data_dir):
    statuses = {r["status"] for r in read(data_dir, "payments")}
    assert {"paid", "late", "missed"} <= statuses


def test_some_active_leases_are_over_their_mileage(data_dir):
    readings: dict[str, list[dict[str, str]]] = {}
    for row in read(data_dir, "mileage_readings"):
        readings.setdefault(row["vehicle_id"], []).append(row)

    today = gen.REFERENCE_DATE
    over = 0
    active = 0
    for lease in read(data_dir, "leases"):
        if lease["status"] != "active":
            continue
        active += 1
        rows = sorted(readings[lease["vehicle_id"]], key=lambda r: r["read_at"])
        driven = int(rows[-1]["miles"]) - int(rows[0]["miles"])
        start = date.fromisoformat(lease["start_date"])
        end = date.fromisoformat(lease["end_date"])
        share = (today - start).days / (end - start).days
        if driven - int(lease["allowed_miles"]) * share > 0:
            over += 1
    assert 0 < over < active


def test_some_active_vehicles_are_due_for_service(data_dir):
    active_vehicles = {
        r["vehicle_id"] for r in read(data_dir, "leases") if r["status"] == "active"
    }
    latest: dict[str, dict[str, str]] = {}
    for row in sorted(read(data_dir, "service_records"), key=lambda r: r["serviced_on"]):
        latest[row["vehicle_id"]] = row

    today = gen.REFERENCE_DATE.isoformat()
    due = [v for v in active_vehicles if latest[v]["next_service_due_on"] < today]
    assert 0 < len(due) < len(active_vehicles)


def test_there_are_risky_and_calm_drivers(data_dir):
    braking: dict[str, int] = {}
    for row in read(data_dir, "telematics_summaries"):
        braking[row["vehicle_id"]] = braking.get(row["vehicle_id"], 0) + int(
            row["harsh_braking_count"]
        )
    assert max(braking.values()) > 3 * min(braking.values())

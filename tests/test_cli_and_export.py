"""Tests for the command-line tool and the Omnigraph export."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from adapter.cli import main
from adapter.csv_loader import load_csv_folder
from adapter.memory import InMemoryBackend
from adapter.omnigraph import ExportError, compile_schema, export_jsonl
from spec.loader import load_ontology

FINVANTAGE = Path(__file__).resolve().parents[1] / "examples" / "finvantage"
ONTOLOGY = FINVANTAGE / "ontology.yaml"
DATA = FINVANTAGE / "sample_data"


@pytest.fixture(scope="module")
def ontology():
    return load_ontology(ONTOLOGY)


# --- schema export ----------------------------------------------------------


def test_schema_has_a_node_for_every_entity(ontology):
    schema = compile_schema(ontology)
    for name in ontology.entities:
        assert re.search(rf"^node {name} \{{$", schema, re.MULTILINE), name


def test_schema_has_an_edge_for_every_relationship(ontology):
    schema = compile_schema(ontology)
    for rel in ontology.relationships:
        assert f"edge {rel.name}: {rel.source} -> {rel.target}" in schema


def test_schema_marks_keys_types_and_optionals(ontology):
    schema = compile_schema(ontology)
    assert "customer_id: String @key" in schema
    assert "allowed_miles: I64" in schema
    assert "monthly_amount: F64" in schema
    assert "start_date: Date" in schema
    assert "read_at: DateTime" in schema
    assert "paid_date: Date?" in schema
    assert "next_service_due_miles: I64?" in schema


def test_schema_turns_allowed_values_into_enums(ontology):
    schema = compile_schema(ontology)
    assert "status: enum(active, ended, terminated)" in schema
    assert "status: enum(paid, late, missed)" in schema


def test_schema_declares_nodes_before_edges(ontology):
    schema = compile_schema(ontology)
    assert schema.rindex("\nnode ") < schema.index("\nedge ")


def test_schema_rejects_reserved_names(ontology):
    broken = ontology.model_copy(deep=True)
    broken.entities["Node"] = broken.entities.pop("Customer")
    with pytest.raises(ExportError, match="cannot be used"):
        compile_schema(broken)


# --- data export ------------------------------------------------------------


@pytest.fixture(scope="module")
def jsonl_lines(ontology):
    backend = InMemoryBackend()
    report = load_csv_folder(ontology, backend, DATA)
    return report, list(export_jsonl(ontology, backend))


def test_every_line_is_valid_json(jsonl_lines):
    _, lines = jsonl_lines
    for line in lines:
        json.loads(line)


def test_line_counts_match_the_graph(jsonl_lines):
    report, lines = jsonl_lines
    parsed = [json.loads(line) for line in lines]
    assert sum(1 for p in parsed if "type" in p) == report.total_nodes
    assert sum(1 for p in parsed if "edge" in p) == report.total_edges


def test_nodes_come_before_edges(jsonl_lines):
    _, lines = jsonl_lines
    kinds = ["node" if "type" in json.loads(line) else "edge" for line in lines]
    assert kinds == sorted(kinds, key=lambda k: k == "edge")


def test_node_and_edge_line_shape(jsonl_lines):
    _, lines = jsonl_lines
    customer = json.loads(lines[0])
    assert customer["type"] == "Customer"
    assert customer["data"]["customer_id"] == "C0001"
    assert customer["data"]["joined_on"][:2] == "20"  # dates are written as text

    edge = next(json.loads(line) for line in lines if '"edge": "SIGNED"' in line)
    assert set(edge) == {"edge", "from", "to"}
    assert edge["from"].startswith("C")
    assert edge["to"].startswith("L")


def test_empty_values_are_left_out(jsonl_lines):
    _, lines = jsonl_lines
    unpaid = [
        json.loads(line)
        for line in lines
        if '"status": "missed"' in line and '"type": "Payment"' in line
    ]
    assert unpaid
    assert all("paid_date" not in p["data"] for p in unpaid)


# --- command line -----------------------------------------------------------


def test_cli_validate_ok(capsys):
    assert main(["validate", str(ONTOLOGY)]) == 0
    assert "8 entities" in capsys.readouterr().out


def test_cli_validate_reports_errors(tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text("entities: {}\n", encoding="utf-8")
    assert main(["validate", str(bad)]) == 1
    assert "error:" in capsys.readouterr().err


def test_cli_validate_missing_file(tmp_path, capsys):
    assert main(["validate", str(tmp_path / "nope.yaml")]) == 1
    assert "not found" in capsys.readouterr().err


def test_cli_load_prints_counts(capsys):
    assert main(["load", str(ONTOLOGY), "--data", str(DATA)]) == 0
    out = capsys.readouterr().out
    assert "Customer: 30" in out
    assert "SIGNED: 40 edges" in out


def test_cli_load_reports_bad_folder(tmp_path, capsys):
    assert main(["load", str(ONTOLOGY), "--data", str(tmp_path / "nope")]) == 1
    assert "not found" in capsys.readouterr().err


def test_cli_export_writes_files(tmp_path, capsys):
    out = tmp_path / "out"
    assert main(["export-omnigraph", str(ONTOLOGY), "--out", str(out), "--data", str(DATA)]) == 0
    assert (out / "schema.pg").read_text(encoding="utf-8").startswith("// Generated")
    assert (out / "data.jsonl").read_text(encoding="utf-8").count("\n") > 1000
    assert "omnigraph load" in capsys.readouterr().out


def test_cli_export_schema_only(tmp_path):
    out = tmp_path / "out"
    assert main(["export-omnigraph", str(ONTOLOGY), "--out", str(out)]) == 0
    assert (out / "schema.pg").exists()
    assert not (out / "data.jsonl").exists()


def test_cli_requires_a_command():
    with pytest.raises(SystemExit):
        main([])

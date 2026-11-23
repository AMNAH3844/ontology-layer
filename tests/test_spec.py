"""Tests for the ontology spec models and loader."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from spec.loader import OntologyError, load_ontology
from spec.models import Ontology

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "finvantage" / "ontology.yaml"


@pytest.fixture
def raw() -> dict:
    """The FinVantage example as a plain dictionary, safe to modify in a test."""
    with EXAMPLE.open(encoding="utf-8") as f:
        return copy.deepcopy(yaml.safe_load(f))


def write_yaml(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "ontology.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


# --- valid ontology ---------------------------------------------------------


def test_example_ontology_loads():
    ontology = load_ontology(EXAMPLE)
    assert ontology.ontology.name == "finvantage"


def test_example_ontology_contents():
    ontology = load_ontology(EXAMPLE)
    assert len(ontology.entities) == 8
    assert len(ontology.relationships) == 7
    assert set(ontology.metrics) == {
        "ActiveLease",
        "OverdueLease",
        "MileageOverage",
        "DrivingRiskScore",
        "ServiceDue",
    }


def test_relationship_from_and_to_are_read():
    ontology = load_ontology(EXAMPLE)
    signed = next(r for r in ontology.relationships if r.name == "SIGNED")
    assert signed.source == "Customer"
    assert signed.target == "Lease"


# --- broken relationships and metrics --------------------------------------


def test_relationship_to_unknown_entity_is_rejected(tmp_path, raw):
    raw["relationships"][0]["to"] = "Spaceship"
    with pytest.raises(OntologyError, match="unknown entity 'Spaceship'"):
        load_ontology(write_yaml(tmp_path, raw))


def test_relationship_from_unknown_entity_is_rejected(tmp_path, raw):
    raw["relationships"][0]["from"] = "Ghost"
    with pytest.raises(OntologyError, match="unknown entity 'Ghost'"):
        load_ontology(write_yaml(tmp_path, raw))


def test_duplicate_relationship_name_is_rejected(tmp_path, raw):
    raw["relationships"][1]["name"] = raw["relationships"][0]["name"]
    with pytest.raises(OntologyError, match="duplicate relationship name"):
        load_ontology(write_yaml(tmp_path, raw))


def test_metric_with_unknown_entity_is_rejected(tmp_path, raw):
    raw["metrics"]["ActiveLease"]["entity"] = "Nothing"
    with pytest.raises(OntologyError, match="unknown entity 'Nothing'"):
        load_ontology(write_yaml(tmp_path, raw))


# --- broken entities and properties ----------------------------------------


def test_entity_without_key_is_rejected(tmp_path, raw):
    raw["entities"]["Customer"]["properties"]["customer_id"]["key"] = False
    with pytest.raises(OntologyError, match="exactly one key"):
        load_ontology(write_yaml(tmp_path, raw))


def test_entity_with_two_keys_is_rejected(tmp_path, raw):
    raw["entities"]["Customer"]["properties"]["name"]["key"] = True
    with pytest.raises(OntologyError, match="exactly one key"):
        load_ontology(write_yaml(tmp_path, raw))


def test_entity_without_properties_is_rejected(tmp_path, raw):
    raw["entities"]["Customer"]["properties"] = {}
    with pytest.raises(OntologyError, match="at least one property"):
        load_ontology(write_yaml(tmp_path, raw))


def test_unknown_property_type_is_rejected(tmp_path, raw):
    raw["entities"]["Customer"]["properties"]["name"]["type"] = "banana"
    with pytest.raises(OntologyError, match="Customer.properties.name.type"):
        load_ontology(write_yaml(tmp_path, raw))


def test_values_on_non_string_property_is_rejected(tmp_path, raw):
    raw["entities"]["Lease"]["properties"]["allowed_miles"]["values"] = ["1", "2"]
    with pytest.raises(OntologyError, match="only be used on string"):
        load_ontology(write_yaml(tmp_path, raw))


def test_nullable_key_is_rejected(tmp_path, raw):
    raw["entities"]["Customer"]["properties"]["customer_id"]["nullable"] = True
    with pytest.raises(OntologyError, match="cannot be nullable"):
        load_ontology(write_yaml(tmp_path, raw))


def test_unknown_field_is_rejected(tmp_path, raw):
    raw["entities"]["Customer"]["colour"] = "blue"
    with pytest.raises(OntologyError, match="colour"):
        load_ontology(write_yaml(tmp_path, raw))


def test_no_entities_is_rejected(tmp_path, raw):
    raw["entities"] = {}
    raw["relationships"] = []
    raw["metrics"] = {}
    with pytest.raises(OntologyError, match="at least one entity"):
        load_ontology(write_yaml(tmp_path, raw))


# --- broken files -----------------------------------------------------------


def test_missing_file_is_reported(tmp_path):
    with pytest.raises(OntologyError, match="not found"):
        load_ontology(tmp_path / "nope.yaml")


def test_invalid_yaml_is_reported(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("entities: [unclosed", encoding="utf-8")
    with pytest.raises(OntologyError, match="Invalid YAML"):
        load_ontology(path)


def test_top_level_list_is_rejected(tmp_path):
    path = tmp_path / "list.yaml"
    path.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(OntologyError, match="YAML mapping"):
        load_ontology(path)


def test_ontology_model_can_be_built_directly():
    ontology = Ontology.model_validate(
        {
            "ontology": {"name": "tiny", "version": "0.1.0"},
            "entities": {
                "Thing": {
                    "description": "A thing.",
                    "properties": {"id": {"type": "string", "key": True}},
                }
            },
        }
    )
    assert list(ontology.entities) == ["Thing"]

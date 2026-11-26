"""Load CSV files into a graph backend, guided by the ontology.

Each CSV file holds the rows of one entity. Columns that match an entity
property become node properties. Any other column is treated as a foreign key:
its name must match the key property of another entity, and the ontology must
define exactly one relationship between the two entities. That relationship is
used to connect the nodes, in whichever direction the ontology declares it.

Example: leases.csv has the column ``customer_id``. ``customer_id`` is the key
of Customer, and the ontology has ``SIGNED: Customer -> Lease``, so every row
creates a SIGNED edge from the customer to the lease.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from adapter.backend import BackendError, GraphBackend
from spec.models import Ontology, Property, PropertyType, Relationship


class LoadError(Exception):
    """Raised when CSV data cannot be loaded."""


@dataclass
class LoadReport:
    """How many nodes and edges were loaded."""

    nodes: dict[str, int] = field(default_factory=dict)
    edges: dict[str, int] = field(default_factory=dict)

    @property
    def total_nodes(self) -> int:
        return sum(self.nodes.values())

    @property
    def total_edges(self) -> int:
        return sum(self.edges.values())


def snake_case(name: str) -> str:
    """CamelCase -> camel_case."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def default_file_stems(entity: str) -> set[str]:
    """File names (without .csv) that are accepted for an entity.

    TelematicsSummary -> telematics_summary, telematics_summarys, telematics_summaries
    """
    base = snake_case(entity)
    stems = {base, base + "s", base + "es"}
    if base.endswith("y"):
        stems.add(base[:-1] + "ies")
    return stems


def find_csv_files(ontology: Ontology, folder: Path) -> dict[str, Path]:
    """Match the .csv files in a folder to ontology entities by file name."""
    stems = {p.stem.lower(): p for p in folder.glob("*.csv")}
    found: dict[str, Path] = {}
    for entity in ontology.entities:
        matches = [stems[s] for s in default_file_stems(entity) if s in stems]
        if len(matches) > 1:
            names = ", ".join(sorted(m.name for m in matches))
            raise LoadError(f"more than one file matches {entity}: {names}")
        if matches:
            found[entity] = matches[0]
    return found


def convert_value(raw: str, prop: Property, where: str) -> Any:
    """Convert one CSV cell to the Python type of the property.

    Empty cells become None. `where` is used in error messages.
    """
    text = raw.strip()
    if text == "":
        return None
    try:
        if prop.type == PropertyType.STRING:
            return text
        if prop.type == PropertyType.INTEGER:
            return int(text)
        if prop.type == PropertyType.DECIMAL:
            return float(Decimal(text))
        if prop.type == PropertyType.DATE:
            return date.fromisoformat(text)
        if prop.type == PropertyType.DATETIME:
            return datetime.fromisoformat(text)
        if prop.type == PropertyType.BOOLEAN:
            lowered = text.lower()
            if lowered in ("true", "1", "yes"):
                return True
            if lowered in ("false", "0", "no"):
                return False
            raise ValueError(text)
    except (ValueError, InvalidOperation) as exc:
        raise LoadError(f"{where}: '{text}' is not a valid {prop.type.value}") from exc
    raise LoadError(f"{where}: unsupported type {prop.type.value}")  # pragma: no cover


def _key_property(ontology: Ontology, entity: str) -> str:
    return next(n for n, p in ontology.entities[entity].properties.items() if p.key)


def _plan_foreign_keys(
    ontology: Ontology, entity: str, columns: list[str], file_name: str
) -> dict[str, tuple[Relationship, str, str]]:
    """For each non-property column, find the relationship it represents.

    Returns column -> (relationship, direction, other entity), where direction is
    "out" if the row's entity is the relationship source and "in" if it is the target.
    """
    properties = ontology.entities[entity].properties
    key_owner = {_key_property(ontology, name): name for name in ontology.entities}
    plan: dict[str, tuple[Relationship, str, str]] = {}

    for column in columns:
        if column in properties:
            continue
        other = key_owner.get(column)
        if other is None:
            raise LoadError(
                f"{file_name}: column '{column}' is neither a property of {entity} "
                f"nor the key of another entity"
            )
        candidates = [
            (rel, "out" if rel.source == entity else "in")
            for rel in ontology.relationships
            if (rel.source == entity and rel.target == other)
            or (rel.source == other and rel.target == entity)
        ]
        if len(candidates) != 1:
            raise LoadError(
                f"{file_name}: column '{column}' needs exactly one relationship between "
                f"{entity} and {other}, found {len(candidates)}"
            )
        rel, direction = candidates[0]
        plan[column] = (rel, direction, other)
    return plan


def load_csv_folder(
    ontology: Ontology,
    backend: GraphBackend,
    folder: str | Path,
    files: Mapping[str, str | Path] | None = None,
) -> LoadReport:
    """Load all CSV files in a folder into the backend.

    `files` can map entity names to file paths to override the name matching.
    The schema is loaded into the backend first, which clears any existing data.
    Nodes are added before edges, so file order does not matter.
    """
    folder_path = Path(folder)
    if not folder_path.is_dir():
        raise LoadError(f"data folder not found: {folder_path}")

    sources = find_csv_files(ontology, folder_path)
    for entity, path in (files or {}).items():
        if entity not in ontology.entities:
            raise LoadError(f"unknown entity '{entity}' in files mapping")
        sources[entity] = Path(path)
    if not sources:
        raise LoadError(f"no CSV files matching the ontology entities found in {folder_path}")

    backend.load_schema(ontology)
    report = LoadReport()
    pending_edges: list[tuple[str, Any, Any]] = []

    for entity, path in sources.items():
        properties = ontology.entities[entity].properties
        key_name = _key_property(ontology, entity)
        try:
            handle = path.open(encoding="utf-8-sig", newline="")
        except FileNotFoundError as exc:
            raise LoadError(f"file not found: {path}") from exc

        with handle:
            reader = csv.DictReader(handle)
            columns = list(reader.fieldnames or [])
            if key_name not in columns:
                raise LoadError(f"{path.name}: missing key column '{key_name}'")
            plan = _plan_foreign_keys(ontology, entity, columns, path.name)

            count = 0
            for line_number, row in enumerate(reader, start=2):
                where = f"{path.name} line {line_number}"
                values = {
                    column: convert_value(row[column] or "", properties[column], where)
                    for column in columns
                    if column in properties
                }
                try:
                    backend.add_node(entity, values)
                except BackendError as exc:
                    raise LoadError(f"{where}: {exc}") from exc
                count += 1

                node_key = values[key_name]
                for column, (rel, direction, other) in plan.items():
                    other_prop = ontology.entities[other].properties[_key_property(ontology, other)]
                    other_key = convert_value(row[column] or "", other_prop, where)
                    if other_key is None:
                        continue
                    if direction == "out":
                        pending_edges.append((rel.name, node_key, other_key))
                    else:
                        pending_edges.append((rel.name, other_key, node_key))
            report.nodes[entity] = count

    for relationship, source_key, target_key in pending_edges:
        try:
            backend.add_edge(relationship, source_key, target_key)
        except BackendError as exc:
            raise LoadError(f"edge {relationship} {source_key} -> {target_key}: {exc}") from exc
        report.edges[relationship] = report.edges.get(relationship, 0) + 1

    return report

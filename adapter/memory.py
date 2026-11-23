"""A simple in-memory graph backend.

It stores everything in Python dictionaries. It is meant for tests and demos,
and it enforces the ontology on every write: known entities and properties,
exactly one key per node, allowed values, and relationship cardinality.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from adapter.backend import BackendError, GraphBackend
from spec.models import Cardinality, Entity, Ontology, Relationship


class InMemoryBackend(GraphBackend):
    """Graph backend that keeps nodes and edges in memory."""

    def __init__(self) -> None:
        self._ontology: Ontology | None = None
        self._key_names: dict[str, str] = {}
        self._relationships: dict[str, Relationship] = {}
        self._nodes: dict[str, dict[Any, dict[str, Any]]] = {}
        self._out: dict[str, dict[Any, list[Any]]] = {}
        self._in: dict[str, dict[Any, list[Any]]] = {}
        self._edge_counts: dict[str, int] = {}

    # --- setup --------------------------------------------------------------

    def load_schema(self, ontology: Ontology) -> None:
        self._ontology = ontology
        self._key_names = {
            name: next(prop_name for prop_name, prop in entity.properties.items() if prop.key)
            for name, entity in ontology.entities.items()
        }
        self._relationships = {rel.name: rel for rel in ontology.relationships}
        self._nodes = {name: {} for name in ontology.entities}
        self._out = {name: {} for name in self._relationships}
        self._in = {name: {} for name in self._relationships}
        self._edge_counts = {name: 0 for name in self._relationships}

    # --- writing ------------------------------------------------------------

    def add_node(self, entity: str, properties: Mapping[str, Any]) -> None:
        definition = self._entity(entity)

        unknown = sorted(set(properties) - set(definition.properties))
        if unknown:
            raise BackendError(f"entity '{entity}' has no property: {', '.join(unknown)}")

        key_name = self._key_names[entity]
        key = properties.get(key_name)
        if key is None:
            raise BackendError(f"entity '{entity}' needs a value for key '{key_name}'")

        for name, value in properties.items():
            prop = definition.properties[name]
            if value is None:
                if not prop.nullable:
                    raise BackendError(f"property '{name}' of '{entity}' cannot be empty")
            elif prop.values is not None and value not in prop.values:
                allowed = ", ".join(prop.values)
                raise BackendError(
                    f"property '{name}' of '{entity}' must be one of [{allowed}], got '{value}'"
                )

        if key in self._nodes[entity]:
            raise BackendError(f"{entity} with {key_name} '{key}' already exists")

        self._nodes[entity][key] = dict(properties)

    def add_edge(self, relationship: str, source_key: Any, target_key: Any) -> None:
        rel = self._relationship(relationship)

        if source_key not in self._nodes[rel.source]:
            raise BackendError(f"{rel.source} '{source_key}' does not exist")
        if target_key not in self._nodes[rel.target]:
            raise BackendError(f"{rel.target} '{target_key}' does not exist")

        targets = self._out[relationship].setdefault(source_key, [])
        if target_key in targets:
            return  # adding the same edge twice changes nothing

        sources = self._in[relationship].setdefault(target_key, [])

        # many_to_one / one_to_one: a source may point to only one target.
        if rel.cardinality in (Cardinality.MANY_TO_ONE, Cardinality.ONE_TO_ONE) and targets:
            raise BackendError(
                f"{relationship} is {rel.cardinality.value}: "
                f"{rel.source} '{source_key}' already has a {rel.target}"
            )
        # one_to_many / one_to_one: a target may have only one source.
        if rel.cardinality in (Cardinality.ONE_TO_MANY, Cardinality.ONE_TO_ONE) and sources:
            raise BackendError(
                f"{relationship} is {rel.cardinality.value}: "
                f"{rel.target} '{target_key}' already has a {rel.source}"
            )

        targets.append(target_key)
        sources.append(source_key)
        self._edge_counts[relationship] += 1

    # --- reading ------------------------------------------------------------

    def get_node(self, entity: str, key: Any) -> dict[str, Any] | None:
        self._entity(entity)
        node = self._nodes[entity].get(key)
        return dict(node) if node is not None else None

    def find_nodes(self, entity: str, **filters: Any) -> list[dict[str, Any]]:
        definition = self._entity(entity)
        unknown = sorted(set(filters) - set(definition.properties))
        if unknown:
            raise BackendError(f"entity '{entity}' has no property: {', '.join(unknown)}")
        return [
            dict(node)
            for node in self._nodes[entity].values()
            if all(node.get(name) == value for name, value in filters.items())
        ]

    def neighbors(
        self, entity: str, key: Any, relationship: str, direction: str = "out"
    ) -> list[dict[str, Any]]:
        if direction not in ("out", "in"):
            raise BackendError("direction must be 'out' or 'in'")

        rel = self._relationship(relationship)
        here, there = (rel.source, rel.target) if direction == "out" else (rel.target, rel.source)
        if entity != here:
            raise BackendError(
                f"following {relationship} '{direction}' starts at {here}, not {entity}"
            )
        if key not in self._nodes[entity]:
            raise BackendError(f"{entity} '{key}' does not exist")

        adjacency = self._out if direction == "out" else self._in
        return [dict(self._nodes[there][k]) for k in adjacency[relationship].get(key, [])]

    def count_nodes(self, entity: str) -> int:
        self._entity(entity)
        return len(self._nodes[entity])

    def count_edges(self, relationship: str | None = None) -> int:
        self._require_schema()
        if relationship is None:
            return sum(self._edge_counts.values())
        self._relationship(relationship)
        return self._edge_counts[relationship]

    # --- helpers ------------------------------------------------------------

    def _require_schema(self) -> Ontology:
        if self._ontology is None:
            raise BackendError("no schema loaded: call load_schema() first")
        return self._ontology

    def _entity(self, name: str) -> Entity:
        ontology = self._require_schema()
        if name not in ontology.entities:
            raise BackendError(f"unknown entity '{name}'")
        return ontology.entities[name]

    def _relationship(self, name: str) -> Relationship:
        self._require_schema()
        if name not in self._relationships:
            raise BackendError(f"unknown relationship '{name}'")
        return self._relationships[name]

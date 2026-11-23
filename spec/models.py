"""Pydantic models that describe the structure of an ontology file."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PropertyType(str, Enum):
    """Data types a property can have."""

    STRING = "string"
    INTEGER = "integer"
    DECIMAL = "decimal"
    DATE = "date"
    DATETIME = "datetime"
    BOOLEAN = "boolean"


class Cardinality(str, Enum):
    """How many entities can sit on each side of a relationship."""

    ONE_TO_ONE = "one_to_one"
    ONE_TO_MANY = "one_to_many"
    MANY_TO_ONE = "many_to_one"
    MANY_TO_MANY = "many_to_many"


class _Strict(BaseModel):
    """Base model that rejects unknown fields, so typos in the YAML are caught."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class OntologyInfo(_Strict):
    """General information about the ontology."""

    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    description: str | None = None


class Property(_Strict):
    """A single property (field) of an entity."""

    type: PropertyType
    key: bool = False
    nullable: bool = False
    description: str | None = None
    values: list[str] | None = None

    @model_validator(mode="after")
    def _check_values(self) -> Property:
        if self.values is not None and self.type != PropertyType.STRING:
            raise ValueError("'values' can only be used on string properties")
        if self.key and self.nullable:
            raise ValueError("a key property cannot be nullable")
        return self


class Entity(_Strict):
    """A business concept, such as Customer or Lease."""

    description: str = Field(min_length=1)
    synonyms: list[str] = Field(default_factory=list)
    properties: dict[str, Property]

    @model_validator(mode="after")
    def _check_properties(self) -> Entity:
        if not self.properties:
            raise ValueError("an entity must have at least one property")
        keys = [name for name, prop in self.properties.items() if prop.key]
        if len(keys) != 1:
            raise ValueError(
                f"an entity must have exactly one key property, found {len(keys)}"
            )
        return self


class Relationship(_Strict):
    """A named link between two entities."""

    name: str = Field(min_length=1)
    source: str = Field(alias="from", min_length=1)
    target: str = Field(alias="to", min_length=1)
    cardinality: Cardinality
    description: str | None = None


class Metric(_Strict):
    """A business calculation defined once, such as OverdueLease."""

    description: str = Field(min_length=1)
    entity: str = Field(min_length=1)
    definition: str = Field(min_length=1)
    notes: str | None = None


class Ontology(_Strict):
    """The whole ontology: entities, relationships and metrics."""

    ontology: OntologyInfo
    entities: dict[str, Entity]
    relationships: list[Relationship] = Field(default_factory=list)
    metrics: dict[str, Metric] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_references(self) -> Ontology:
        if not self.entities:
            raise ValueError("an ontology must define at least one entity")

        problems: list[str] = []
        known = set(self.entities)

        seen_names: set[str] = set()
        for rel in self.relationships:
            if rel.name in seen_names:
                problems.append(f"duplicate relationship name '{rel.name}'")
            seen_names.add(rel.name)
            if rel.source not in known:
                problems.append(
                    f"relationship '{rel.name}' starts at unknown entity '{rel.source}'"
                )
            if rel.target not in known:
                problems.append(
                    f"relationship '{rel.name}' ends at unknown entity '{rel.target}'"
                )

        for name, metric in self.metrics.items():
            if metric.entity not in known:
                problems.append(
                    f"metric '{name}' refers to unknown entity '{metric.entity}'"
                )

        if problems:
            raise ValueError("; ".join(problems))
        return self

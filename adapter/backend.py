"""The interface that every graph backend must implement.

The adapter talks only to this interface, so the in-memory backend used for
testing and the Omnigraph backend can be swapped without changing other code.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any

from spec.models import Ontology


class BackendError(Exception):
    """Raised when a backend operation is invalid."""


class GraphBackend(ABC):
    """A store for nodes and edges that follow an ontology."""

    @abstractmethod
    def load_schema(self, ontology: Ontology) -> None:
        """Prepare the backend for the given ontology. Clears any existing data."""

    @abstractmethod
    def add_node(self, entity: str, properties: Mapping[str, Any]) -> None:
        """Add one node. `properties` must include the entity's key property."""

    @abstractmethod
    def add_edge(self, relationship: str, source_key: Any, target_key: Any) -> None:
        """Connect two existing nodes using a relationship defined in the ontology."""

    @abstractmethod
    def get_node(self, entity: str, key: Any) -> dict[str, Any] | None:
        """Return the node with this key, or None if it does not exist."""

    @abstractmethod
    def find_nodes(self, entity: str, **filters: Any) -> list[dict[str, Any]]:
        """Return all nodes of an entity whose properties equal the given filters."""

    @abstractmethod
    def neighbors(
        self, entity: str, key: Any, relationship: str, direction: str = "out"
    ) -> list[dict[str, Any]]:
        """Return the nodes connected to a node through a relationship.

        direction="out" follows the relationship from its source to its target.
        direction="in" follows it backwards, from target to source.
        """

    @abstractmethod
    def count_nodes(self, entity: str) -> int:
        """Return how many nodes an entity has."""

    @abstractmethod
    def count_edges(self, relationship: str | None = None) -> int:
        """Return the number of edges, for one relationship or for all of them."""

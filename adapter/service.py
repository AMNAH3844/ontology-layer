"""The ontology service: everything an agent can ask, in plain Python.

The MCP server is a thin wrapper around this class, so all behaviour can be
tested without running a server. Every method returns plain dictionaries and
lists that can be turned into JSON.
"""

from __future__ import annotations

import difflib
import re
from datetime import date, datetime
from typing import Any

from adapter.backend import GraphBackend
from adapter.csv_loader import convert_value
from adapter.metrics import MetricFunction
from spec.models import Entity, Ontology, Relationship


class ServiceError(Exception):
    """Raised when a request cannot be answered. The message is meant to be read."""


# --- text helpers -----------------------------------------------------------

STOPWORDS = frozenset(
    """a an the of in on at to for by with and or is are was were be been being which what who
    whom how many much show list give me tell find get all each every any their there this that
    those these have has had do does did than over under from as last next past current today now
    month week year day quarter total number count average per our we my i it its can could
    should would will if not no between above below more most less least top based about into
    highest lowest best worst largest smallest biggest greatest fewest s""".split()
)

HIGH_COVERAGE = 0.7
LOW_COVERAGE = 0.4


def stem(word: str) -> str:
    """A very small stemmer, enough to match plurals and common endings."""
    for suffix in ("ances", "ance", "ings", "ing", "ied", "ies", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    if word.endswith("y") and len(word) > 3:
        return word[:-1]
    return word


def words(text: str) -> list[str]:
    """Split text into lower-case word stems. Handles CamelCase and snake_case."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return [stem(w) for w in re.findall(r"[a-zA-Z0-9]+", spaced.lower())]


def content_words(text: str) -> list[str]:
    """Stems of the words in a question that carry meaning."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    raw = re.findall(r"[a-zA-Z]+", spaced.lower())
    return [stem(w) for w in raw if w not in STOPWORDS and len(w) > 1]


def normalize(name: str) -> str:
    """Compare names ignoring case, spaces, underscores and a plural 's'."""
    flat = re.sub(r"[^a-z0-9]", "", name.lower())
    return flat[:-1] if flat.endswith("s") and not flat.endswith("ss") else flat


def jsonable(value: Any) -> Any:
    """Turn dates and nested containers into JSON-friendly values."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in value]
    return value


# --- the service ------------------------------------------------------------


class OntologyService:
    """Answers questions about an ontology and the data loaded into its graph."""

    def __init__(
        self,
        ontology: Ontology,
        backend: GraphBackend,
        metrics: dict[str, MetricFunction] | None = None,
        today: date | None = None,
    ) -> None:
        self.ontology = ontology
        self.backend = backend
        self.metrics = dict(metrics or {})
        self.today = today or date.today()
        self._key_names = {
            name: next(p for p, prop in entity.properties.items() if prop.key)
            for name, entity in ontology.entities.items()
        }
        self._index = self._build_index()

    # --- lookups ------------------------------------------------------------

    def _entity_name(self, name: str) -> str:
        """Find an entity by name or synonym, ignoring case and plurals."""
        wanted = normalize(name)
        for entity_name, entity in self.ontology.entities.items():
            names = [entity_name, *entity.synonyms]
            if any(normalize(n) == wanted for n in names):
                return entity_name
        close = difflib.get_close_matches(name, list(self.ontology.entities), n=3, cutoff=0.5)
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        known = ", ".join(self.ontology.entities)
        raise ServiceError(f"Unknown entity '{name}'. Known entities: {known}.{hint}")

    def _metric_name(self, name: str) -> str:
        wanted = normalize(name)
        for metric_name in self.ontology.metrics:
            if normalize(metric_name) == wanted:
                return metric_name
        close = difflib.get_close_matches(name, list(self.ontology.metrics), n=3, cutoff=0.5)
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        known = ", ".join(self.ontology.metrics)
        raise ServiceError(f"Unknown metric '{name}'. Known metrics: {known}.{hint}")

    def _relationship(self, name: str) -> Relationship:
        for rel in self.ontology.relationships:
            if rel.name.lower() == name.lower():
                return rel
        known = ", ".join(r.name for r in self.ontology.relationships)
        raise ServiceError(f"Unknown relationship '{name}'. Known relationships: {known}.")

    def _key_value(self, entity: str, raw_key: Any) -> Any:
        """Convert a key given as text to the type of the entity's key property."""
        prop = self.ontology.entities[entity].properties[self._key_names[entity]]
        if isinstance(raw_key, str):
            try:
                return convert_value(raw_key, prop, f"key of {entity}")
            except Exception as exc:
                raise ServiceError(str(exc)) from exc
        return raw_key

    # --- overview -----------------------------------------------------------

    def overview(self) -> dict[str, Any]:
        """A quick summary: is the graph loaded and what does it contain?"""
        counts = {name: self.backend.count_nodes(name) for name in self.ontology.entities}
        loaded = any(counts.values())
        return jsonable(
            {
                "ontology": {
                    "name": self.ontology.ontology.name,
                    "version": self.ontology.ontology.version,
                    "description": self.ontology.ontology.description,
                },
                "ready": loaded,
                "as_of": self.today,
                "entities": counts,
                "relationships": {
                    rel.name: {
                        "from": rel.source,
                        "to": rel.target,
                        "edges": self.backend.count_edges(rel.name),
                    }
                    for rel in self.ontology.relationships
                },
                "metrics": {
                    name: {"computable": name in self.metrics}
                    for name in self.ontology.metrics
                },
                "message": (
                    "Graph is loaded and ready."
                    if loaded
                    else "The ontology is defined but no data has been loaded."
                ),
            }
        )

    # --- searching ----------------------------------------------------------

    def _build_index(self) -> list[dict[str, Any]]:
        """One searchable item per entity, property, value, relationship and metric."""
        items: list[dict[str, Any]] = []
        for name, entity in self.ontology.entities.items():
            items.append(
                {
                    "kind": "entity",
                    "name": name,
                    "names": [name, *entity.synonyms],
                    "description": entity.description,
                }
            )
            for prop_name, prop in entity.properties.items():
                items.append(
                    {
                        "kind": "property",
                        "name": f"{name}.{prop_name}",
                        "names": [prop_name],
                        "description": prop.description or "",
                    }
                )
                for value in prop.values or []:
                    items.append(
                        {
                            "kind": "value",
                            "name": f"{name}.{prop_name} = {value}",
                            "names": [value],
                            "description": f"An allowed value of {name}.{prop_name}.",
                        }
                    )
        for rel in self.ontology.relationships:
            items.append(
                {
                    "kind": "relationship",
                    "name": rel.name,
                    "names": [rel.name],
                    "description": rel.description or "",
                }
            )
        for name, metric in self.ontology.metrics.items():
            items.append(
                {
                    "kind": "metric",
                    "name": name,
                    "names": [name],
                    "description": metric.description,
                }
            )
        for item in items:
            item["name_phrases"] = [tuple(words(n)) for n in item["names"]]
            item["description_words"] = set(words(item["description"]))
        return items

    def search_terms(self, query: str, limit: int = 10) -> dict[str, Any]:
        """Find ontology terms (entities, properties, values, relationships, metrics)."""
        query_words = content_words(query)
        if not query_words:
            raise ServiceError("Give at least one word to search for.")
        query_phrase = tuple(query_words)

        results = []
        for item in self._index:
            score = 0.0
            for phrase in item["name_phrases"]:
                if phrase == query_phrase:
                    score = max(score, 10.0)
                    continue
                overlap = len(set(phrase) & set(query_words))
                if overlap:
                    score = max(score, 3.0 * overlap / len(phrase) + overlap)
            score += 0.5 * len(item["description_words"] & set(query_words))
            if score > 0:
                results.append((score, item))

        results.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
        top = results[: max(1, limit)]
        return {
            "query": query,
            "count": len(top),
            "results": [
                {
                    "kind": item["kind"],
                    "name": item["name"],
                    "description": item["description"],
                    "score": round(score, 2),
                }
                for score, item in top
            ],
        }

    # --- describing ---------------------------------------------------------

    def get_entity(self, name: str) -> dict[str, Any]:
        """Describe an entity: properties, relationships, metrics and row count."""
        entity_name = self._entity_name(name)
        entity: Entity = self.ontology.entities[entity_name]
        return jsonable(
            {
                "name": entity_name,
                "description": entity.description,
                "synonyms": entity.synonyms,
                "key": self._key_names[entity_name],
                "rows": self.backend.count_nodes(entity_name),
                "properties": {
                    prop_name: {
                        "type": prop.type.value,
                        **({"key": True} if prop.key else {}),
                        **({"nullable": True} if prop.nullable else {}),
                        **({"allowed_values": prop.values} if prop.values else {}),
                        **({"description": prop.description} if prop.description else {}),
                    }
                    for prop_name, prop in entity.properties.items()
                },
                "relationships": self.get_relationships(entity_name)["relationships"],
                "metrics": {
                    metric_name: metric.description
                    for metric_name, metric in self.ontology.metrics.items()
                    if metric.entity == entity_name
                },
            }
        )

    def get_relationships(self, entity: str | None = None) -> dict[str, Any]:
        """List relationships, optionally only those touching one entity."""
        entity_name = self._entity_name(entity) if entity else None
        found = []
        for rel in self.ontology.relationships:
            if entity_name is None or entity_name in (rel.source, rel.target):
                found.append(
                    {
                        "name": rel.name,
                        "from": rel.source,
                        "to": rel.target,
                        "cardinality": rel.cardinality.value,
                        "description": rel.description,
                        **(
                            {"direction_from_entity": "out" if rel.source == entity_name else "in"}
                            if entity_name
                            else {}
                        ),
                    }
                )
        return {"entity": entity_name, "relationships": found}

    def get_metric(self, name: str) -> dict[str, Any]:
        """Describe how a business metric is defined."""
        metric_name = self._metric_name(name)
        metric = self.ontology.metrics[metric_name]
        return {
            "name": metric_name,
            "entity": metric.entity,
            "description": metric.description,
            "definition": " ".join(metric.definition.split()),
            "notes": metric.notes,
            "computable": metric_name in self.metrics,
        }

    # --- evaluating metrics -------------------------------------------------

    def evaluate_metric(
        self, name: str, key: str | None = None, only_true: bool = False, limit: int = 25
    ) -> dict[str, Any]:
        """Compute a metric for one node, or for every node of its entity.

        For yes/no metrics, `only_true` keeps just the nodes where it is true.
        For numeric metrics, results are sorted from highest to lowest.
        """
        metric_name = self._metric_name(name)
        function = self.metrics.get(metric_name)
        if function is None:
            raise ServiceError(
                f"Metric '{metric_name}' is defined in the ontology but has no calculation "
                f"registered, so it cannot be evaluated. Use get_metric to read its definition."
            )
        entity = self.ontology.metrics[metric_name].entity
        key_name = self._key_names[entity]

        if key is not None:
            node = self.backend.get_node(entity, self._key_value(entity, key))
            if node is None:
                raise ServiceError(f"{entity} '{key}' does not exist.")
            nodes = [node]
        else:
            nodes = self.backend.find_nodes(entity)

        rows = [
            {"key": node[key_name], "value": function(self.backend, node, self.today)}
            for node in nodes
        ]
        values = [r["value"] for r in rows if r["value"] is not None]
        is_yes_no = bool(values) and all(isinstance(v, bool) for v in values)

        summary: dict[str, Any] = {
            "metric": metric_name,
            "entity": entity,
            "as_of": self.today,
            "evaluated": len(rows),
            "not_enough_data": len(rows) - len(values),
        }
        rows = [r for r in rows if r["value"] is not None]
        if is_yes_no:
            summary["true_count"] = sum(1 for r in rows if r["value"])
            if only_true:
                rows = [r for r in rows if r["value"]]
        else:
            rows.sort(key=lambda r: -r["value"] if isinstance(r["value"], (int, float)) else 0)

        summary["returned"] = min(len(rows), max(1, limit))
        summary["results"] = rows[: max(1, limit)]
        return jsonable(summary)

    # --- reading the graph --------------------------------------------------

    def get_node(self, entity: str, key: str) -> dict[str, Any]:
        """Return one node by its key."""
        entity_name = self._entity_name(entity)
        node = self.backend.get_node(entity_name, self._key_value(entity_name, key))
        if node is None:
            raise ServiceError(f"{entity_name} '{key}' does not exist.")
        return jsonable({"entity": entity_name, "node": node})

    def find_nodes(
        self, entity: str, filters: dict[str, Any] | None = None, limit: int = 25
    ) -> dict[str, Any]:
        """Find nodes whose properties equal the given values."""
        entity_name = self._entity_name(entity)
        properties = self.ontology.entities[entity_name].properties
        typed: dict[str, Any] = {}
        for prop_name, raw in (filters or {}).items():
            if prop_name not in properties:
                known = ", ".join(properties)
                raise ServiceError(f"{entity_name} has no property '{prop_name}'. Known: {known}.")
            if isinstance(raw, str):
                try:
                    typed[prop_name] = convert_value(raw, properties[prop_name], prop_name)
                except Exception as exc:
                    raise ServiceError(str(exc)) from exc
            else:
                typed[prop_name] = raw
        matches = self.backend.find_nodes(entity_name, **typed)
        shown = matches[: max(1, limit)]
        return jsonable(
            {"entity": entity_name, "total": len(matches), "returned": len(shown), "nodes": shown}
        )

    def get_neighbors(
        self,
        entity: str,
        key: str,
        relationship: str,
        direction: str = "out",
        limit: int = 25,
    ) -> dict[str, Any]:
        """Follow a relationship from one node to the nodes it connects to."""
        entity_name = self._entity_name(entity)
        rel = self._relationship(relationship)
        try:
            nodes = self.backend.neighbors(
                entity_name, self._key_value(entity_name, key), rel.name, direction
            )
        except Exception as exc:
            raise ServiceError(str(exc)) from exc
        shown = nodes[: max(1, limit)]
        target = rel.target if direction == "out" else rel.source
        return jsonable(
            {
                "from": {"entity": entity_name, "key": key},
                "relationship": rel.name,
                "direction": direction,
                "leads_to": target,
                "total": len(nodes),
                "returned": len(shown),
                "nodes": shown,
            }
        )

    # --- answerability ------------------------------------------------------

    def check_answerable(self, question: str) -> dict[str, Any]:
        """Estimate whether the ontology covers the words of a question.

        This is a vocabulary check, not a proof. It tells an agent which words
        of the question match ontology terms, and which do not, so the agent
        can ask for clarification instead of guessing.
        """
        tokens = content_words(question)
        if not tokens:
            return {
                "question": question,
                "verdict": "unclear",
                "answerable": False,
                "coverage": 0.0,
                "message": "The question has no content words to check.",
            }

        full_phrases: dict[tuple[str, ...], str] = {}
        components: dict[str, str] = {}
        description_words: set[str] = set()
        priority = {"metric": 0, "entity": 1, "relationship": 2, "property": 3, "value": 4}
        for item in sorted(self._index, key=lambda i: priority[i["kind"]]):
            description_words |= item["description_words"]
            for phrase in item["name_phrases"]:
                if phrase:
                    full_phrases.setdefault(phrase, item["name"])
                if len(phrase) > 1:
                    for part in phrase:
                        components.setdefault(part, item["name"])

        # Words that are part of a complete term, such as "service due".
        credit = [0.0] * len(tokens)
        matched: dict[str, str] = {}
        for size in range(min(4, len(tokens)), 0, -1):
            for start in range(len(tokens) - size + 1):
                phrase = tuple(tokens[start : start + size])
                if phrase in full_phrases:
                    for i in range(start, start + size):
                        credit[i] = 1.0
                    matched[" ".join(tokens[start : start + size])] = full_phrases[phrase]

        for i, token in enumerate(tokens):
            if credit[i] == 0.0 and token in components:
                credit[i] = 0.75
                matched.setdefault(token, components[token])
            elif credit[i] == 0.0 and token in description_words:
                credit[i] = 0.5

        unmatched = [t for t, c in zip(tokens, credit, strict=True) if c == 0.0]
        coverage = round(sum(credit) / len(tokens), 2)

        if not unmatched and coverage >= HIGH_COVERAGE:
            verdict, answerable = "answerable", True
            message = "Every important word in the question matches the ontology."
        elif coverage >= LOW_COVERAGE:
            verdict, answerable = "partial", False
            message = (
                "Part of the question matches the ontology. Nothing in it covers: "
                f"{', '.join(unmatched) or 'some words'}. Ask the user to clarify, or answer "
                "only the part that is covered."
            )
        else:
            verdict, answerable = "not_answerable", False
            message = (
                "The ontology does not cover this question"
                + (f" (no term for: {', '.join(unmatched)})." if unmatched else ".")
                + " Say so, and ask whether the data lives in another source."
            )

        suggestions = self.search_terms(question, limit=5)["results"] if coverage > 0 else []
        return {
            "question": question,
            "verdict": verdict,
            "answerable": answerable,
            "coverage": coverage,
            "matched_terms": matched,
            "unmatched_words": unmatched,
            "suggested_terms": [s["name"] for s in suggestions],
            "message": message,
        }

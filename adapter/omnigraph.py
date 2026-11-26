"""Export an ontology and its data in the formats Omnigraph reads.

EXPERIMENTAL. The formats follow the public Omnigraph documentation:

  * schema.pg: node and edge types written in Omnigraph's schema language
  * data.jsonl: one node or edge per line, loaded with `omnigraph load`

The output has not been checked against a running Omnigraph server. Treat it as
a starting point and run the commands from print_load_hint() to confirm.

Cardinality and metric definitions are written as comments, because Omnigraph
does not have an equivalent that matches how this project uses them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import date, datetime
from typing import Any

from adapter.backend import GraphBackend
from spec.models import Ontology, Property, PropertyType

SCALAR_TYPES = {
    PropertyType.STRING: "String",
    PropertyType.INTEGER: "I64",
    PropertyType.DECIMAL: "F64",
    PropertyType.DATE: "Date",
    PropertyType.DATETIME: "DateTime",
    PropertyType.BOOLEAN: "Bool",
}

RESERVED_NAMES = frozenset({"node", "edge", "interface", "implements", "enum"})
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ExportError(Exception):
    """Raised when the ontology cannot be expressed in Omnigraph's formats."""


def _check_name(name: str, what: str) -> None:
    if not _IDENTIFIER.match(name) or name.lower() in RESERVED_NAMES:
        raise ExportError(f"{what} '{name}' cannot be used as a name in an Omnigraph schema")


def _property_type(prop: Property) -> str:
    """The Omnigraph type of a property, without the optional marker."""
    if prop.values and prop.type == PropertyType.STRING:
        if all(_IDENTIFIER.match(v) for v in prop.values):
            return f"enum({', '.join(prop.values)})"
    return SCALAR_TYPES[prop.type]


def compile_schema(ontology: Ontology) -> str:
    """Write the ontology as an Omnigraph schema (.pg)."""
    lines = [
        f"// Generated from the '{ontology.ontology.name}' ontology, version "
        f"{ontology.ontology.version}.",
        "// EXPERIMENTAL: not yet checked against a running Omnigraph server.",
    ]
    if ontology.ontology.description:
        lines.append(f"// {ontology.ontology.description}")

    for entity_name, entity in ontology.entities.items():
        _check_name(entity_name, "entity")
        lines += ["", f"// {entity.description}", f"node {entity_name} {{"]
        for prop_name, prop in entity.properties.items():
            _check_name(prop_name, f"property of {entity_name}")
            type_text = _property_type(prop) + ("?" if prop.nullable else "")
            suffix = " @key" if prop.key else ""
            lines.append(f"  {prop_name}: {type_text}{suffix}")
        lines.append("}")

    if ontology.relationships:
        lines.append("")
    for rel in ontology.relationships:
        _check_name(rel.name, "relationship")
        note = f"{rel.cardinality.value}"
        if rel.description:
            note += f": {rel.description}"
        lines.append(f"// {note}")
        lines.append(f"edge {rel.name}: {rel.source} -> {rel.target}")

    if ontology.metrics:
        lines += ["", "// Metrics are defined in the ontology file, not in the graph:"]
        for name, metric in ontology.metrics.items():
            lines.append(f"//   {name} ({metric.entity}): {metric.description}")

    return "\n".join(lines) + "\n"


def _json_value(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def export_jsonl(ontology: Ontology, backend: GraphBackend) -> Iterator[str]:
    """Yield one JSON line per node, then one per edge, ready for `omnigraph load`."""
    key_names = {
        name: next(p for p, prop in entity.properties.items() if prop.key)
        for name, entity in ontology.entities.items()
    }

    for entity_name in ontology.entities:
        for node in backend.find_nodes(entity_name):
            data = {k: _json_value(v) for k, v in node.items() if v is not None}
            yield json.dumps({"type": entity_name, "data": data}, ensure_ascii=False)

    for rel in ontology.relationships:
        for node in backend.find_nodes(rel.source):
            source_key = node[key_names[rel.source]]
            for target in backend.neighbors(rel.source, source_key, rel.name, "out"):
                line = {
                    "edge": rel.name,
                    "from": _json_value(source_key),
                    "to": _json_value(target[key_names[rel.target]]),
                }
                yield json.dumps(line, ensure_ascii=False)


def print_load_hint(folder: str, has_data: bool) -> str:
    """Commands for trying the exported files with the Omnigraph CLI."""
    steps = [
        "Next steps with the Omnigraph CLI (see https://github.com/ModernRelay/omnigraph):",
        f"  1. Create a graph from {folder}/schema.pg (see the quickstart for the exact command).",
    ]
    if has_data:
        steps.append(
            f"  2. omnigraph load --data {folder}/data.jsonl --mode overwrite --target ./graph.omni"
        )
    return "\n".join(steps)

"""The MCP server: lets any MCP-capable agent read the ontology and its graph.

Every tool is read-only. The tools are thin wrappers around OntologyService,
so the behaviour is tested there.

Run it over stdio, which is what Claude Desktop and most agents expect:

    ontology-layer-mcp --ontology examples/finvantage/ontology.yaml \\
        --data examples/finvantage/sample_data \\
        --metrics examples/finvantage/metrics.py
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from adapter.csv_loader import LoadError, load_csv_folder
from adapter.memory import InMemoryBackend
from adapter.metrics import MetricError, load_metrics_file
from adapter.service import OntologyService, ServiceError
from spec.loader import OntologyError, load_ontology

try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server
    from mcp.server.fastmcp.exceptions import ToolError

INSTRUCTIONS = """\
This server describes a business: what its terms mean, how they connect, and how its
key metrics are defined. Use it before writing queries or answering business questions.

Suggested order:
1. check_readiness: is data loaded, and what does it contain?
2. check_answerable: does the ontology cover the question? If not, say so and ask the
   user to clarify. Do not guess.
3. search_terms / get_entity / get_metric: learn what the terms mean.
4. evaluate_metric, find_nodes, get_neighbors: get the actual numbers and records.
Always use the metric definitions from the ontology instead of inventing your own.
"""


def _answer(function: Callable[..., dict[str, Any]], *args: Any) -> dict[str, Any]:
    """Call a service method. Expected problems become tool errors that the agent can read.

    Any other exception is a bug, and the MCP library hides its message from the agent.
    """
    try:
        return function(*args)
    except ServiceError as exc:
        raise ToolError(str(exc)) from exc


def build_server(service: OntologyService, name: str | None = None) -> Any:
    """Create an MCP server whose tools are backed by the given service."""
    server = _Server(name or f"ontology-layer-{service.ontology.ontology.name}",
                     instructions=INSTRUCTIONS)

    @server.tool()
    def check_readiness() -> dict[str, Any]:
        """Summarise the ontology and whether data is loaded: entity counts, relationships,
        and which metrics can be calculated."""
        return _answer(service.overview)

    @server.tool()
    def check_answerable(question: str) -> dict[str, Any]:
        """Check whether a business question is covered by the ontology BEFORE answering it.
        Returns a verdict (answerable, partial, not_answerable), the words that matched,
        and the words that have no matching term."""
        return _answer(service.check_answerable, question)

    @server.tool()
    def search_terms(query: str, limit: int = 10) -> dict[str, Any]:
        """Search the ontology for entities, properties, allowed values, relationships and
        metrics that match some words, such as 'overdue lease' or 'driving pattern'."""
        return _answer(service.search_terms, query, limit)

    @server.tool()
    def get_entity(name: str) -> dict[str, Any]:
        """Describe a business entity (name or synonym): its meaning, properties, allowed
        values, relationships and metrics."""
        return _answer(service.get_entity, name)

    @server.tool()
    def get_relationships(entity: str | None = None) -> dict[str, Any]:
        """List how entities connect. Give an entity to see only the relationships
        that touch it."""
        return _answer(service.get_relationships, entity)

    @server.tool()
    def get_metric(name: str) -> dict[str, Any]:
        """Read the agreed definition of a business metric, such as OverdueLease."""
        return _answer(service.get_metric, name)

    @server.tool()
    def evaluate_metric(
        name: str, key: str | None = None, only_true: bool = False, limit: int = 25
    ) -> dict[str, Any]:
        """Calculate a metric using its agreed definition. Give a key (for example a lease
        id) for one record, or leave it out for every record. For yes/no metrics set
        only_true to list just the matches. Numeric results are sorted highest first."""
        return _answer(service.evaluate_metric, name, key, only_true, limit)

    @server.tool()
    def get_node(entity: str, key: str) -> dict[str, Any]:
        """Get one record by its key, for example entity 'Lease' and key 'L0001'."""
        return _answer(service.get_node, entity, key)

    @server.tool()
    def find_nodes(
        entity: str, filters: dict[str, Any] | None = None, limit: int = 25
    ) -> dict[str, Any]:
        """Find records whose properties equal the given values, for example entity
        'Payment' with filters {"status": "missed"}."""
        return _answer(service.find_nodes, entity, filters, limit)

    @server.tool()
    def get_neighbors(
        entity: str, key: str, relationship: str, direction: str = "out", limit: int = 25
    ) -> dict[str, Any]:
        """Follow a relationship from one record. direction 'out' goes from the relationship's
        source to its target, 'in' goes backwards. Example: entity 'Customer', key 'C0001',
        relationship 'SIGNED' returns that customer's leases."""
        return _answer(
            service.get_neighbors, entity, key, relationship, direction, limit
        )

    return server


def build_service(
    ontology_path: str | Path,
    data_folder: str | Path | None = None,
    metrics_path: str | Path | None = None,
    today: date | None = None,
) -> OntologyService:
    """Load the ontology, fill the graph from CSV files, and return a service."""
    ontology = load_ontology(ontology_path)
    backend = InMemoryBackend()
    if data_folder:
        load_csv_folder(ontology, backend, data_folder)
    else:
        backend.load_schema(ontology)
    metrics = load_metrics_file(metrics_path) if metrics_path else {}
    return OntologyService(ontology, backend, metrics, today=today)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="ontology-layer-mcp",
        description="Serve a business ontology and its knowledge graph over MCP.",
    )
    parser.add_argument("--ontology", required=True, type=Path, help="ontology YAML file")
    parser.add_argument("--data", type=Path, help="folder of CSV files to load into the graph")
    parser.add_argument("--metrics", type=Path, help="Python file that defines METRICS")
    parser.add_argument(
        "--today",
        type=date.fromisoformat,
        help="date to measure metrics against, as YYYY-MM-DD (default: the real date)",
    )
    parser.add_argument(
        "--transport", choices=["stdio", "streamable-http"], default="stdio",
        help="stdio for desktop agents (default), streamable-http for a network server",
    )
    parser.add_argument("--host", default="127.0.0.1", help="host for streamable-http")
    parser.add_argument("--port", type=int, default=8000, help="port for streamable-http")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    try:
        service = build_service(args.ontology, args.data, args.metrics, args.today)
    except (OntologyError, LoadError, MetricError) as exc:
        # stdout belongs to the MCP protocol, so errors go to stderr.
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

    server = build_server(service)
    if args.transport == "stdio":
        server.run()
        return
    try:
        server.run(args.transport, host=args.host, port=args.port)
    except TypeError:  # mcp 1.x takes host and port as settings
        server.settings.host = args.host
        server.settings.port = args.port
        server.run(args.transport)


if __name__ == "__main__":
    main()

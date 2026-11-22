# Ontology Layer

**Ontology Layer** helps AI agents understand your business. Instead of guessing what "revenue" or "overdue lease" means, agents read a shared ontology that defines your business concepts, how they connect, and how key metrics are calculated.

You describe your business in a simple YAML file. The adapter validates it and builds a knowledge graph (starting with [Omnigraph](https://github.com/ModernRelay/omnigraph)). An MCP server then lets any open-source agent search and query it.

> Status: early design stage. Not ready for use yet.

## Why

AI agents can read databases, but they do not know what the data means. They may not know what "revenue" really is or which tables to join. The result is fast answers that are sometimes wrong. An ontology gives agents trusted business meaning.

## How it works

```
Ontology file (YAML) -> Adapter -> Knowledge graph (Omnigraph) -> MCP server -> AI agent
```

1. **Define**: write entities, relationships and metrics in YAML.
2. **Adapt**: the adapter validates the file and compiles it into a graph backend.
3. **Serve**: the MCP server exposes read-only tools so agents can query it.

## Example: FinVantage

The repo includes an example ontology for **FinVantage**, a fictional car-leasing company.

- Customers sign **Leases** for **Vehicles**
- Leases have **Payments** (paid, late, missed)
- Vehicles produce **Telematics**, **Sensor Readings**, **Mileage Readings** and **Service Records**

Metrics defined once, so every agent calculates them the same way:

| Metric | Meaning |
|---|---|
| Active Lease | A lease that has started and not yet ended |
| Overdue Lease | A lease with a missed or late payment past its due date |
| Mileage Overage | Miles driven beyond the lease's allowed mileage |
| Driving Risk Score | Score from harsh braking, speeding and night driving |
| Service Due | A vehicle past its service date or mileage |

All example data is synthetic.

## Planned MCP tools (read-only)

- `search_terms`
- `get_entity`
- `get_relationships`
- `get_metric`
- `check_answerable`
- `query_graph`

## Project structure

```
spec/                  ontology format definition
adapter/               validator, compiler, graph backends
mcp_server/            MCP server and tools
examples/finvantage/   example ontology and synthetic data
tests/                 tests
```

## Getting started

```bash
git clone <your-repo-url>
cd ontology-layer
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest
```

## Roadmap

- [ ] Ontology spec and validator
- [ ] Adapter with in-memory backend
- [ ] Omnigraph backend
- [ ] MCP server
- [ ] FinVantage demo
- [ ] Docs and CI
- [ ] Stretch: import/export Ossie YAML, auto-generate from a database

## References

- [Omnigraph](https://github.com/ModernRelay/omnigraph)
- [NVIDIA Auto-Ontology](https://github.com/NVIDIA/auto-ontology)
- [Model Context Protocol](https://modelcontextprotocol.io)

## License

To be decided (MIT or Apache-2.0).

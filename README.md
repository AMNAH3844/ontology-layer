# Ontology Layer

**Ontology Layer** helps AI agents understand your business. Instead of guessing what "revenue" or "overdue lease" means, agents read a shared ontology that defines your business concepts, how they connect, and how key metrics are calculated.

You describe your business in a simple YAML file. The tool validates it, loads your data into a knowledge graph, and serves it to any MCP-capable agent (Claude Desktop, Cursor, open-source agents) through read-only tools.

```
Ontology file (YAML) -> Adapter -> Knowledge graph -> MCP server -> AI agent
        + CSV data        validate     in-memory       10 read-only
        + metric code     and load     (Omnigraph      tools
                                        export)
```

## Why

AI agents can read databases, but they do not know what the data means. They may not know what "overdue" really is, or which tables to join. The result is fast answers that are sometimes wrong. An ontology gives agents trusted business meaning, and lets them say "I can't answer that" instead of guessing.

## Quick start

```bash
git clone https://github.com/AMNAH3844/ontology-layer.git
cd ontology-layer
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest
python examples/finvantage/demo.py
```

The demo asks the FinVantage ontology three business questions and shows what an agent would do with each: check that the question is covered, read the agreed definitions, then get the answer from the graph. The third question is deliberately not covered, and the demo shows that it is refused instead of guessed.

## Example: FinVantage

FinVantage is a fictional company that leases cars and monitors the leases.

- Customers sign **Leases** that cover **Vehicles**
- Leases have **Payments** (paid, late, missed)
- Vehicles produce **Mileage Readings**, **Telematics Summaries**, **Sensor Readings** and **Service Records**

Five metrics are defined once, so every agent calculates them the same way:

| Metric | Meaning |
|---|---|
| ActiveLease | A lease that has started and not yet ended |
| OverdueLease | A lease with a late or missed payment past its due date |
| MileageOverage | Miles driven beyond the allowance, pro-rated to date |
| DrivingRiskScore | 0 to 100 from harsh braking, speeding and night driving (last 30 days) |
| ServiceDue | A vehicle past its next service date or service mileage |

All example data is synthetic. Regenerate it with `python examples/finvantage/generate_data.py`; the same seed always gives the same files.

## Connect an agent (MCP)

Install the package, then point your agent at the server. For Claude Desktop, add this to `claude_desktop_config.json` (use the full paths on your computer):

```json
{
  "mcpServers": {
    "finvantage": {
      "command": "C:\\path\\to\\ontology-layer\\.venv\\Scripts\\ontology-layer-mcp.exe",
      "args": [
        "--ontology", "C:\\path\\to\\ontology-layer\\examples\\finvantage\\ontology.yaml",
        "--data",     "C:\\path\\to\\ontology-layer\\examples\\finvantage\\sample_data",
        "--metrics",  "C:\\path\\to\\ontology-layer\\examples\\finvantage\\metrics.py",
        "--today",    "2026-11-23"
      ]
    }
  }
}
```

On macOS or Linux the command is `/path/to/ontology-layer/.venv/bin/ontology-layer-mcp`. Restart Claude Desktop afterwards. `--today` pins the date used by the metrics so the sample data gives the same answers every time; leave it out to use the real date.

To run as a network server instead: `ontology-layer-mcp ... --transport streamable-http --port 8000`.

Then try asking the agent:

- "Which customers are over their mileage allowance and have a missed payment?"
- "Which vehicles are due for service?"
- "What is each customer's credit score?" (not covered, so the agent should say so)

### Tools

All tools are read-only.

| Tool | What it does |
|---|---|
| `check_readiness` | Is data loaded, and what does the graph contain? |
| `check_answerable` | Does the ontology cover this question? Returns `answerable`, `partial` or `not_answerable`, and the words with no matching term |
| `search_terms` | Find entities, properties, allowed values, relationships and metrics by words |
| `get_entity` | Meaning, properties, relationships and metrics of an entity (names and synonyms work) |
| `get_relationships` | How entities connect |
| `get_metric` | The agreed definition of a metric |
| `evaluate_metric` | Calculate a metric for one record or all of them |
| `get_node` | One record by key |
| `find_nodes` | Records whose properties equal given values |
| `get_neighbors` | Follow a relationship from a record |

## Write your own ontology

1. **Ontology file** (YAML): entities with typed properties (exactly one `key`), relationships with a cardinality, and metrics with a description and definition. See [`examples/finvantage/ontology.yaml`](examples/finvantage/ontology.yaml). Check it with:
   ```bash
   ontology-layer validate my-ontology.yaml
   ```
2. **Data** (optional): one CSV per entity, named after it (`customers.csv`, `lease.csv`, ...). Columns matching a property become properties. A column named after another entity's key (for example `customer_id` in `leases.csv`) creates the relationship the ontology defines between the two. Check it with:
   ```bash
   ontology-layer load my-ontology.yaml --data my-data/
   ```
3. **Metrics** (optional): a Python file with `METRICS = {"MetricName": function}`, where each function takes `(backend, node, today)`. See [`examples/finvantage/metrics.py`](examples/finvantage/metrics.py). Metrics without a function can still be read with `get_metric`, but not calculated.

## Omnigraph export (experimental)

```bash
ontology-layer export-omnigraph examples/finvantage/ontology.yaml --out out/ --data examples/finvantage/sample_data
```

writes `schema.pg` and `data.jsonl` in the formats described in the [Omnigraph](https://github.com/ModernRelay/omnigraph) documentation. These files have **not** been tested against a running Omnigraph server, so treat them as a starting point.

## Project structure

```
spec/                  ontology format: pydantic models and YAML loader
adapter/
  backend.py           GraphBackend interface
  memory.py            in-memory backend (enforces the ontology on every write)
  csv_loader.py        loads CSV files into a backend
  metrics.py           loads metric calculations
  service.py           search, answerability check and all queries
  omnigraph.py         Omnigraph schema and data export (experimental)
  cli.py               ontology-layer command
mcp_server/server.py   MCP server (ontology-layer-mcp command)
examples/finvantage/   example ontology, metrics, generator, sample data and demo
tests/                 tests
```

## Limitations

- The graph is held in memory and loaded when the server starts. It suits demos and small datasets, not large production data.
- Metric definitions in the ontology are written in words. The calculations are Python functions you provide; the two must be kept in step by hand.
- `check_answerable` compares the words of a question with the ontology's vocabulary. It is a guard against obvious gaps, not a proof that a question can be answered.
- The risk-score weights in the FinVantage example are placeholders to be agreed with the business.
- Only the in-memory backend is implemented. Other backends can implement `GraphBackend`.

## Development workflow

We use GitHub Flow: short-lived feature branches, pull requests into `main`, and review before merging. Run `pytest` before opening a pull request. CI runs the tests on Linux and Windows.

## Roadmap

- [x] Ontology spec and validator
- [x] Graph backend interface and in-memory backend
- [x] Synthetic FinVantage data generator
- [x] CSV loader
- [x] Metrics, search and answerability check
- [x] MCP server
- [x] Demo, CLI and CI
- [ ] Omnigraph backend (the export exists, a live backend does not)
- [ ] Import and export of the Ossie semantic model format
- [ ] Generate a draft ontology from a database

## References

- [Omnigraph](https://github.com/ModernRelay/omnigraph)
- [NVIDIA Auto-Ontology](https://github.com/NVIDIA/auto-ontology)
- [Model Context Protocol](https://modelcontextprotocol.io)

## License

To be decided (MIT or Apache-2.0). Add a `LICENSE` file once chosen.

"""Command-line tool for working with ontology files.

    ontology-layer validate examples/finvantage/ontology.yaml
    ontology-layer load     examples/finvantage/ontology.yaml --data examples/finvantage/sample_data
    ontology-layer export-omnigraph examples/finvantage/ontology.yaml --out out/ --data ...
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from adapter.csv_loader import LoadError, load_csv_folder
from adapter.memory import InMemoryBackend
from adapter.omnigraph import ExportError, compile_schema, export_jsonl, print_load_hint
from spec.loader import OntologyError, load_ontology


def _validate(args: argparse.Namespace) -> int:
    ontology = load_ontology(args.ontology)
    print(
        f"OK: {args.ontology} is a valid ontology "
        f"({len(ontology.entities)} entities, {len(ontology.relationships)} relationships, "
        f"{len(ontology.metrics)} metrics)."
    )
    return 0


def _load(args: argparse.Namespace) -> int:
    ontology = load_ontology(args.ontology)
    report = load_csv_folder(ontology, InMemoryBackend(), args.data)
    print(f"Loaded {report.total_nodes} nodes and {report.total_edges} edges.")
    for entity, count in report.nodes.items():
        print(f"  {entity}: {count}")
    for relationship, count in report.edges.items():
        print(f"  {relationship}: {count} edges")
    return 0


def _export_omnigraph(args: argparse.Namespace) -> int:
    ontology = load_ontology(args.ontology)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    (out / "schema.pg").write_text(compile_schema(ontology), encoding="utf-8")
    print(f"Wrote {out / 'schema.pg'}")

    if args.data:
        backend = InMemoryBackend()
        load_csv_folder(ontology, backend, args.data)
        lines = list(export_jsonl(ontology, backend))
        (out / "data.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Wrote {out / 'data.jsonl'} ({len(lines)} lines)")

    print(print_load_hint(str(out), bool(args.data)))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ontology-layer", description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)

    validate = commands.add_parser("validate", help="check that an ontology file is valid")
    validate.add_argument("ontology", type=Path)
    validate.set_defaults(run=_validate)

    load = commands.add_parser("load", help="load CSV files into a graph and show counts")
    load.add_argument("ontology", type=Path)
    load.add_argument("--data", type=Path, required=True, help="folder of CSV files")
    load.set_defaults(run=_load)

    export = commands.add_parser(
        "export-omnigraph", help="write schema.pg (and data.jsonl) for Omnigraph (experimental)"
    )
    export.add_argument("ontology", type=Path)
    export.add_argument("--out", type=Path, required=True, help="folder to write files to")
    export.add_argument("--data", type=Path, help="folder of CSV files, to also write data.jsonl")
    export.set_defaults(run=_export_omnigraph)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.run(args)
    except (OntologyError, LoadError, ExportError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

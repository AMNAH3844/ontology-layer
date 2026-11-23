"""Load and validate an ontology file."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import ValidationError

from spec.models import Ontology


class OntologyError(Exception):
    """Raised when an ontology file cannot be read or is not valid."""


def load_ontology(path: str | Path) -> Ontology:
    """Read a YAML file and return a validated Ontology.

    Raises OntologyError with a readable message if the file is missing,
    is not valid YAML, or does not follow the ontology format.
    """
    file_path = Path(path)

    try:
        text = file_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise OntologyError(f"Ontology file not found: {file_path}") from exc

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise OntologyError(f"Invalid YAML in {file_path}: {exc}") from exc

    if not isinstance(data, dict):
        raise OntologyError(f"{file_path} must contain a YAML mapping at the top level")

    try:
        return Ontology.model_validate(data)
    except ValidationError as exc:
        raise OntologyError(_format_errors(file_path, exc)) from exc


def _format_errors(file_path: Path, exc: ValidationError) -> str:
    """Turn pydantic errors into a short, readable list."""
    lines = [f"{file_path} is not a valid ontology:"]
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"]) or "(root)"
        lines.append(f"  - {location}: {error['msg']}")
    return "\n".join(lines)

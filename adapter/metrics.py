"""Metric calculations.

The ontology describes each metric in words (name, description, definition).
This module connects those names to Python functions that compute them, so the
numbers come out the same way every time.

A metric function takes the backend, one node of the metric's entity, and
today's date, and returns the value (a bool, a number, or None when there is
not enough data).

Metric functions live next to the ontology they belong to. For the FinVantage
example, see examples/finvantage/metrics.py. Such a file only needs to define
a dictionary called METRICS that maps metric names to functions.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from adapter.backend import GraphBackend

MetricFunction = Callable[[GraphBackend, dict[str, Any], date], Any]


class MetricError(Exception):
    """Raised when a metrics file cannot be loaded."""


def load_metrics_file(path: str | Path) -> dict[str, MetricFunction]:
    """Load the METRICS dictionary from a Python file."""
    file_path = Path(path)
    if not file_path.is_file():
        raise MetricError(f"metrics file not found: {file_path}")

    module_spec = importlib.util.spec_from_file_location(f"_metrics_{file_path.stem}", file_path)
    if module_spec is None or module_spec.loader is None:
        raise MetricError(f"cannot load metrics file: {file_path}")
    module = importlib.util.module_from_spec(module_spec)
    try:
        module_spec.loader.exec_module(module)
    except Exception as exc:  # the file is user code, so report any failure clearly
        raise MetricError(f"error while loading {file_path}: {exc}") from exc

    metrics = getattr(module, "METRICS", None)
    if not isinstance(metrics, dict) or not all(callable(f) for f in metrics.values()):
        raise MetricError(f"{file_path} must define METRICS = {{'MetricName': function, ...}}")
    return dict(metrics)

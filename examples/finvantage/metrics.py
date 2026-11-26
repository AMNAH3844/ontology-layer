"""FinVantage metric calculations.

Each function matches one metric in ontology.yaml and takes:
    backend  the loaded graph
    node     the node being measured (a Lease or a Vehicle)
    today    the date to measure against

The scoring weights in driving_risk_score are placeholders that the business
should confirm (see the note on DrivingRiskScore in ontology.yaml).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from adapter.backend import GraphBackend

RISK_WINDOW_DAYS = 30

# Daily averages at or above these values count as the worst possible behaviour.
BRAKING_CAP = 8  # harsh braking events per day
SPEEDING_CAP = 60  # minutes speeding per day
NIGHT_CAP = 150  # minutes of night driving per day
WEIGHTS = {"braking": 0.40, "speeding": 0.35, "night": 0.25}  # sum to 1


def _vehicle_of(backend: GraphBackend, lease: dict[str, Any]) -> dict[str, Any] | None:
    vehicles = backend.neighbors("Lease", lease["lease_id"], "COVERS")
    return vehicles[0] if vehicles else None


def active_lease(backend: GraphBackend, lease: dict[str, Any], today: date) -> bool:
    """A lease that has started and not yet ended."""
    return (
        lease["status"] == "active"
        and lease["start_date"] <= today
        and lease["end_date"] >= today
    )


def overdue_lease(backend: GraphBackend, lease: dict[str, Any], today: date) -> bool:
    """A lease with a late or missed payment past its due date."""
    payments = backend.neighbors("Lease", lease["lease_id"], "HAS_PAYMENT")
    return any(p["status"] in ("late", "missed") and p["due_date"] < today for p in payments)


def mileage_overage(backend: GraphBackend, lease: dict[str, Any], today: date) -> float | None:
    """Miles driven beyond the allowance so far, never below zero.

    The allowance is spread evenly over the lease, so a lease that is halfway
    through has used half of its allowed miles. Returns None when the vehicle
    has fewer than two odometer readings.
    """
    vehicle = _vehicle_of(backend, lease)
    if vehicle is None:
        return None
    readings = backend.neighbors("Vehicle", vehicle["vehicle_id"], "HAS_MILEAGE_READING")
    readings = [r for r in readings if r["read_at"].date() <= today]
    if len(readings) < 2:
        return None

    readings.sort(key=lambda r: r["read_at"])
    driven = readings[-1]["miles"] - readings[0]["miles"]

    total_days = (lease["end_date"] - lease["start_date"]).days
    elapsed_days = (min(today, lease["end_date"]) - lease["start_date"]).days
    if total_days <= 0:
        return None
    allowed_so_far = lease["allowed_miles"] * max(0, elapsed_days) / total_days

    return round(max(0.0, driven - allowed_so_far), 1)


def driving_risk_score(backend: GraphBackend, vehicle: dict[str, Any], today: date) -> float | None:
    """A score from 0 (calm) to 100 (risky) from the last 30 days of driving.

    Each daily average is divided by its cap, limited to 1, and combined with
    the weights above. Returns None when there is no telematics data.
    """
    since = today - timedelta(days=RISK_WINDOW_DAYS)
    days = [
        d
        for d in backend.neighbors("Vehicle", vehicle["vehicle_id"], "HAS_TELEMATICS")
        if since < d["day"] <= today
    ]
    if not days:
        return None

    def average(field: str) -> float:
        return sum(d[field] for d in days) / len(days)

    braking = min(average("harsh_braking_count") / BRAKING_CAP, 1.0)
    speeding = min(average("speeding_minutes") / SPEEDING_CAP, 1.0)
    night = min(average("night_driving_minutes") / NIGHT_CAP, 1.0)

    score = 100 * (
        WEIGHTS["braking"] * braking + WEIGHTS["speeding"] * speeding + WEIGHTS["night"] * night
    )
    return round(score, 1)


def service_due(backend: GraphBackend, vehicle: dict[str, Any], today: date) -> bool | None:
    """True when the next service date has passed or the next service mileage is reached.

    Returns None when the vehicle has no service record.
    """
    records = backend.neighbors("Vehicle", vehicle["vehicle_id"], "HAS_SERVICE")
    if not records:
        return None
    latest = max(records, key=lambda r: r["serviced_on"])

    due_on = latest["next_service_due_on"]
    if due_on is not None and due_on < today:
        return True

    due_miles = latest["next_service_due_miles"]
    readings = backend.neighbors("Vehicle", vehicle["vehicle_id"], "HAS_MILEAGE_READING")
    readings = [r for r in readings if r["read_at"].date() <= today]
    if due_miles is not None and readings:
        current = max(readings, key=lambda r: r["read_at"])["miles"]
        if current >= due_miles:
            return True
    return False


METRICS = {
    "ActiveLease": active_lease,
    "OverdueLease": overdue_lease,
    "MileageOverage": mileage_overage,
    "DrivingRiskScore": driving_risk_score,
    "ServiceDue": service_due,
}

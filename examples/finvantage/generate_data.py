"""Generate synthetic FinVantage data as CSV files.

All data is fake. The output is repeatable: the same seed always produces the
same files. It is built so the demo questions have answers: some leases have
late or missed payments, some drivers go over their mileage allowance, some
drivers are risky, and some vehicles are overdue for service.

Usage, from the project root:
    python examples/finvantage/generate_data.py
    python examples/finvantage/generate_data.py --out some/folder --seed 7

Every CSV has one column per ontology property, plus the foreign-key columns
(customer_id, vehicle_id, lease_id) that follow the ontology relationships.

Payment status rules used here:
    paid    paid on time or a few days after the due date
    late    unpaid, due 30 days ago or less (paid_date is empty)
    missed  unpaid, due more than 30 days ago (paid_date is empty)
Units: engine_temp in degrees C, battery in volts, tire_pressure in psi,
oil_life in percent.
"""

from __future__ import annotations

import argparse
import csv
import random
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

# "Today" is fixed so the output never changes from one day to the next.
REFERENCE_DATE = date(2026, 11, 23)
DEFAULT_SEED = 42

N_CUSTOMERS = 30
N_LEASES = 40  # one vehicle per lease, so 40 vehicles

LEASE_TERMS = [12, 24, 36, 48]  # months
ALLOWED_MILES_PER_MONTH = 1000
SERVICE_INTERVAL_MONTHS = 6
SERVICE_INTERVAL_MILES = 7500
DAYS_PER_MONTH = 30.4375

SENSOR_TYPES = ["engine_temp", "battery", "tire_pressure", "oil_life"]
SERVICE_TYPES = ["Oil change", "Tire rotation", "Brake inspection", "Full service"]
MODELS = [
    ("Toyota", "Corolla"),
    ("Toyota", "RAV4"),
    ("Honda", "Civic"),
    ("Honda", "CR-V"),
    ("Ford", "Focus"),
    ("Hyundai", "Elantra"),
    ("Hyundai", "Tucson"),
    ("Kia", "Sportage"),
    ("Nissan", "Altima"),
    ("Tesla", "Model 3"),
]
FIRST_NAMES = [
    "Ayesha", "Bilal", "Carmen", "Daniel", "Elena", "Farhan", "Grace", "Hamza", "Isabel",
    "James", "Khadija", "Liam", "Maya", "Noah", "Olivia", "Priya", "Quinn", "Rohan",
    "Sara", "Tariq",
]  # fmt: skip
LAST_NAMES = [
    "Ahmed", "Brown", "Chen", "Davis", "Evans", "Farooq", "Garcia", "Hassan", "Iqbal",
    "Johnson", "Khan", "Lopez", "Malik", "Nguyen", "Patel", "Qureshi", "Rossi", "Shah",
    "Taylor", "Wilson",
]  # fmt: skip
VIN_CHARS = "ABCDEFGHJKLMNPRSTUVWXYZ0123456789"

# CSV file name -> columns. Must cover every property of the matching entity.
COLUMNS: dict[str, list[str]] = {
    "customers": ["customer_id", "name", "email", "joined_on"],
    "vehicles": ["vehicle_id", "vin", "make", "model", "year"],
    "leases": [
        "lease_id", "start_date", "end_date", "monthly_amount", "allowed_miles", "status",
        "customer_id", "vehicle_id",
    ],  # fmt: skip
    "payments": ["payment_id", "due_date", "paid_date", "amount", "status", "lease_id"],
    "mileage_readings": ["reading_id", "read_at", "miles", "vehicle_id"],
    "telematics_summaries": [
        "summary_id", "day", "distance_miles", "harsh_braking_count", "speeding_minutes",
        "night_driving_minutes", "vehicle_id",
    ],  # fmt: skip
    "sensor_readings": ["reading_id", "read_at", "sensor_type", "value", "vehicle_id"],
    "service_records": [
        "service_id", "serviced_on", "service_type", "mileage_at_service",
        "next_service_due_on", "next_service_due_miles", "vehicle_id",
    ],  # fmt: skip
}

# CSV file name -> ontology entity.
FILE_TO_ENTITY = {
    "customers": "Customer",
    "vehicles": "Vehicle",
    "leases": "Lease",
    "payments": "Payment",
    "mileage_readings": "MileageReading",
    "telematics_summaries": "TelematicsSummary",
    "sensor_readings": "SensorReading",
    "service_records": "ServiceRecord",
}


def add_months(d: date, months: int) -> date:
    """Add months to a date. Days are capped at 28 so every month is valid."""
    index = d.year * 12 + (d.month - 1) + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(d.day, 28))


def months_between(start: date, d: date) -> float:
    return (d - start).days / DAYS_PER_MONTH


def at_hour(d: date, hour: int) -> str:
    return datetime.combine(d, time(hour, 0)).isoformat()


class Ids:
    """Hands out ids like P00001, P00002, ..."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    def next(self, prefix: str, width: int = 5) -> str:
        self._counts[prefix] = self._counts.get(prefix, 0) + 1
        return f"{prefix}{self._counts[prefix]:0{width}d}"


def _sensor_value(
    rng: random.Random, sensor_type: str, low_tires: bool, weak_battery: bool, low_oil: bool
) -> float:
    if sensor_type == "engine_temp":
        return round(rng.uniform(85, 102), 1)
    if sensor_type == "battery":
        return round(rng.uniform(11.2, 11.8) if weak_battery else rng.uniform(12.3, 12.9), 2)
    if sensor_type == "tire_pressure":
        return round(rng.uniform(22, 27) if low_tires else rng.uniform(32, 36), 1)
    return round(rng.uniform(3, 12) if low_oil else rng.uniform(25, 95), 1)  # oil_life


def generate(out_dir: Path | str, seed: int = DEFAULT_SEED) -> dict[str, int]:
    """Write all CSV files to out_dir and return the number of rows in each."""
    rng = random.Random(seed)
    ids = Ids()
    today = REFERENCE_DATE
    rows: dict[str, list[dict[str, Any]]] = {name: [] for name in COLUMNS}

    customer_ids = [f"C{i:04d}" for i in range(1, N_CUSTOMERS + 1)]
    first_lease_start: dict[str, date] = {}

    for i in range(N_LEASES):
        lease_id = f"L{i + 1:04d}"
        vehicle_id = f"V{i + 1:04d}"
        # The first N_CUSTOMERS leases give every customer at least one lease.
        customer_id = customer_ids[i] if i < N_CUSTOMERS else rng.choice(customer_ids)

        term = rng.choice(LEASE_TERMS)
        start = today - timedelta(days=rng.randint(60, 900))
        start = start.replace(day=min(start.day, 28))
        end = add_months(start, term)
        age_days = (today - start).days

        if end < today:
            status = "ended"
        elif age_days > 240 and rng.random() < 0.08:
            status = "terminated"  # ended early
            end = today - timedelta(days=rng.randint(10, 90))
        else:
            status = "active"
        is_active = status == "active"
        horizon = min(end, today)  # last day we have data for

        # Behaviour of this lease. Random numbers are always drawn so the
        # sequence stays stable.
        r_late, r_over, r_risky = rng.random(), rng.random(), rng.random()
        r_skip, r_tires, r_battery = rng.random(), rng.random(), rng.random()
        late_payer = is_active and r_late < 0.20
        over_mileage = r_over < 0.20
        risky = r_risky < 0.15
        skip_service = is_active and age_days > 270 and r_skip < 0.15
        low_tires = r_tires < 0.10
        weak_battery = r_battery < 0.10

        monthly_amount = round(rng.uniform(280, 650), 2)
        start_miles = rng.randint(0, 3000)
        rate = rng.uniform(1300, 1800) if over_mileage else rng.uniform(600, 980)

        def miles_at(d: date, start=start, start_miles=start_miles, rate=rate) -> int:
            return start_miles + int(rate * months_between(start, d))

        first_lease_start[customer_id] = min(first_lease_start.get(customer_id, start), start)

        # --- vehicle and lease ---
        make, model = rng.choice(MODELS)
        rows["vehicles"].append(
            {
                "vehicle_id": vehicle_id,
                "vin": "".join(rng.choice(VIN_CHARS) for _ in range(17)),
                "make": make,
                "model": model,
                "year": min(start.year, 2026) - rng.choice([0, 0, 1]),
            }
        )
        rows["leases"].append(
            {
                "lease_id": lease_id,
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "monthly_amount": monthly_amount,
                "allowed_miles": term * ALLOWED_MILES_PER_MONTH,
                "status": status,
                "customer_id": customer_id,
                "vehicle_id": vehicle_id,
            }
        )

        # --- payments ---
        dues = [add_months(start, k) for k in range(1, term + 1)]
        dues = [d for d in dues if d <= horizon]
        unpaid: set[date] = set()
        if late_payer:
            past = [d for d in dues if d < today]
            how_many = min(len(past), rng.randint(1, 3))
            if how_many:
                unpaid = set(past[-how_many:])
        for due in dues:
            if due in unpaid:
                pay_status = "late" if (today - due).days <= 30 else "missed"
                paid_date = ""
            else:
                pay_status = "paid"
                paid_date = min(due + timedelta(days=rng.randint(0, 3)), today).isoformat()
            rows["payments"].append(
                {
                    "payment_id": ids.next("P"),
                    "due_date": due.isoformat(),
                    "paid_date": paid_date,
                    "amount": monthly_amount,
                    "status": pay_status,
                    "lease_id": lease_id,
                }
            )

        # --- mileage readings: monthly, plus one on the last day ---
        read_dates = [start]
        read_dates += [add_months(start, k) for k in range(1, term + 1)]
        read_dates = [d for d in read_dates if d <= horizon]
        if read_dates[-1] != horizon:
            read_dates.append(horizon)
        for d in read_dates:
            rows["mileage_readings"].append(
                {
                    "reading_id": ids.next("MR"),
                    "read_at": at_hour(d, 8),
                    "miles": miles_at(d),
                    "vehicle_id": vehicle_id,
                }
            )

        # --- telematics: one summary per day for the last 30 days ---
        day = max(start, today - timedelta(days=29))
        while day <= horizon:
            if risky:
                braking = rng.randint(3, 9)
                speeding = rng.randint(20, 90)
                night = rng.randint(60, 200)
            else:
                braking = rng.randint(0, 2)
                speeding = rng.randint(0, 15)
                night = rng.randint(0, 45)
            rows["telematics_summaries"].append(
                {
                    "summary_id": ids.next("T"),
                    "day": day.isoformat(),
                    "distance_miles": round(rate / DAYS_PER_MONTH * rng.uniform(0.3, 1.7), 1),
                    "harsh_braking_count": braking,
                    "speeding_minutes": speeding,
                    "night_driving_minutes": night,
                    "vehicle_id": vehicle_id,
                }
            )
            day += timedelta(days=1)

        # --- sensors: weekly readings over the last 4 weeks ---
        for week in range(4):
            d = today - timedelta(days=7 * week)
            if not start <= d <= horizon:
                continue
            for sensor_type in SENSOR_TYPES:
                rows["sensor_readings"].append(
                    {
                        "reading_id": ids.next("SN"),
                        "read_at": at_hour(d, 9),
                        "sensor_type": sensor_type,
                        "value": _sensor_value(
                            rng, sensor_type, low_tires, weak_battery, skip_service
                        ),
                        "vehicle_id": vehicle_id,
                    }
                )

        # --- service records: at delivery, then every 6 months ---
        service_dates = [start]
        service_dates += [
            add_months(start, SERVICE_INTERVAL_MONTHS * k)
            for k in range(1, term // SERVICE_INTERVAL_MONTHS + 1)
        ]
        service_dates = [d for d in service_dates if d <= horizon]
        if skip_service:
            # Stop servicing 8+ months ago, so the vehicle is overdue.
            service_dates = [d for d in service_dates if d <= add_months(today, -8)]
        for k, d in enumerate(service_dates):
            miles = miles_at(d)
            rows["service_records"].append(
                {
                    "service_id": ids.next("S"),
                    "serviced_on": d.isoformat(),
                    "service_type": (
                        "Delivery inspection"
                        if k == 0
                        else SERVICE_TYPES[(k - 1) % len(SERVICE_TYPES)]
                    ),
                    "mileage_at_service": miles,
                    "next_service_due_on": add_months(d, SERVICE_INTERVAL_MONTHS).isoformat(),
                    "next_service_due_miles": miles + SERVICE_INTERVAL_MILES,
                    "vehicle_id": vehicle_id,
                }
            )

    # --- customers (built last, because joined_on depends on their leases) ---
    for n, customer_id in enumerate(customer_ids, start=1):
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        joined = first_lease_start[customer_id] - timedelta(days=rng.randint(0, 30))
        rows["customers"].append(
            {
                "customer_id": customer_id,
                "name": f"{first} {last}",
                "email": f"{first.lower()}.{last.lower()}{n}@example.com",
                "joined_on": joined.isoformat(),
            }
        )

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    for name, columns in COLUMNS.items():
        with (out_path / f"{name}.csv").open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows[name])

    return {name: len(table) for name, table in rows.items()}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic FinVantage CSV data.")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(__file__).resolve().parent / "sample_data",
        help="folder to write the CSV files to (default: examples/finvantage/sample_data)",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="random seed")
    args = parser.parse_args(argv)

    counts = generate(args.out, args.seed)
    for name, count in counts.items():
        print(f"{name}.csv: {count} rows")
    print(f"Wrote {len(counts)} files to {args.out}")


if __name__ == "__main__":
    main()

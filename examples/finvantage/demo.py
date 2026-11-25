"""Demo: ask the FinVantage ontology three business questions.

This does what an agent does through MCP, but by calling the service directly,
so you can see the steps without any agent software.

    python examples/finvantage/demo.py

Each question follows the same pattern: check that the ontology covers it, look
up the agreed definitions, then get the answer from the graph.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))  # lets the script run without installing the package

from mcp_server.server import build_service  # noqa: E402

TODAY = date(2026, 11, 23)  # the date the sample data was generated for


def heading(text: str) -> None:
    print(f"\n{'=' * 70}\n{text}\n{'=' * 70}")


def show_check(check: dict) -> None:
    print(f"check_answerable -> {check['verdict']} (coverage {check['coverage']})")
    if check["matched_terms"]:
        found = ", ".join(f"{word} = {term}" for word, term in check["matched_terms"].items())
        print(f"  matched: {found}")
    if check["unmatched_words"]:
        print(f"  no term for: {', '.join(check['unmatched_words'])}")


def question_1(service) -> None:
    question = "Which customers are over their mileage allowance and have a missed payment?"
    heading(f"1. {question}")
    show_check(service.check_answerable(question))

    overage = service.get_metric("MileageOverage")
    print(f"\nMileageOverage means: {overage['description']}")

    over = {
        r["key"]: r["value"]
        for r in service.evaluate_metric("MileageOverage", limit=1000)["results"]
        if r["value"] > 0
    }
    rows = []
    for lease_id, miles_over in over.items():
        payments = service.get_neighbors("Lease", lease_id, "HAS_PAYMENT", limit=1000)["nodes"]
        missed = [p for p in payments if p["status"] == "missed"]
        if missed:
            owner = service.get_neighbors("Lease", lease_id, "SIGNED", "in")["nodes"][0]
            rows.append((miles_over, owner["name"], owner["customer_id"], lease_id, len(missed)))

    print(f"\n{len(rows)} matching customer(s):")
    for miles_over, name, customer_id, lease_id, missed in sorted(rows, reverse=True):
        print(f"  {name} ({customer_id}), lease {lease_id}: "
              f"{miles_over:,.0f} miles over, {missed} missed payment(s)")


def question_2(service) -> None:
    question = "Which vehicles are due for service?"
    heading(f"2. {question}")
    show_check(service.check_answerable(question))

    due = service.get_metric("ServiceDue")
    print(f"\nServiceDue means: {due['description']}")

    result = service.evaluate_metric("ServiceDue", only_true=True, limit=1000)
    print(f"\n{result['true_count']} of {result['evaluated']} vehicles are due:")
    for row in result["results"][:8]:
        vehicle = service.get_node("Vehicle", row["key"])["node"]
        records = service.get_neighbors("Vehicle", row["key"], "HAS_SERVICE", limit=1000)["nodes"]
        latest = max(records, key=lambda r: r["serviced_on"])
        print(f"  {vehicle['vehicle_id']} {vehicle['make']} {vehicle['model']}: "
              f"service was due on {latest['next_service_due_on']}")
    if result["true_count"] > 8:
        print(f"  ... and {result['true_count'] - 8} more")


def question_3(service) -> None:
    question = "What is each customer's credit score?"
    heading(f"3. {question}")
    check = service.check_answerable(question)
    show_check(check)
    print(f"\nWhat the agent should say:\n  {check['message']}")
    print("\nThe agent does not invent a number. It asks where credit scores are kept.")


def main() -> None:
    service = build_service(
        HERE / "ontology.yaml", HERE / "sample_data", HERE / "metrics.py", today=TODAY
    )
    info = service.overview()
    print(f"Ontology: {info['ontology']['name']} v{info['ontology']['version']} "
          f"| as of {info['as_of']}")
    print(f"Graph: {sum(info['entities'].values())} nodes, "
          f"{sum(r['edges'] for r in info['relationships'].values())} edges")

    question_1(service)
    question_2(service)
    question_3(service)


if __name__ == "__main__":
    main()

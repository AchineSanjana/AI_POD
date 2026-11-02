"""Operator-only Enterprise quote commands, run inside the billing container."""

import argparse
import json
import os

import requests


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage approved Enterprise sandbox quotes")
    actions = parser.add_subparsers(dest="action", required=True)
    offer = actions.add_parser("offer", help="Create the agreed private recurring price")
    offer.add_argument("request_id")
    offer.add_argument("amount_minor", type=int, help="Agreed USD amount in cents")
    offer.add_argument("interval", choices=("month", "year"))
    offer.add_argument("included_personalized", type=int)
    offer.add_argument("included_events", type=int)
    offer.add_argument("rate_limit_rpm", type=int)
    upgrade = actions.add_parser("upgrade", help="Apply a quote to an existing subscription")
    upgrade.add_argument("request_id")
    upgrade.add_argument("billing_mode", choices=(
        "do_not_bill", "prorated_immediately", "prorated_next_billing_period",
        "full_immediately", "full_next_billing_period",
    ))
    args = parser.parse_args()
    token = os.environ.get("BILLING_OPERATOR_TOKEN", "")
    if len(token) < 32:
        parser.error("BILLING_OPERATOR_TOKEN is not configured")
    path = f"/v1/internal/enterprise/requests/{args.request_id}/"
    if args.action == "offer":
        path += "offer"
        body = {field: getattr(args, field) for field in (
            "amount_minor", "interval", "included_personalized", "included_events", "rate_limit_rpm",
        )}
    else:
        path += "apply-upgrade"
        body = {"proration_billing_mode": args.billing_mode}
    response = requests.post(
        "http://127.0.0.1:8001" + path,
        headers={"X-Operator-Token": token}, json=body, timeout=45,
    )
    print(json.dumps({"http_status": response.status_code, "result": response.json()}, indent=2))
    response.raise_for_status()


if __name__ == "__main__":
    main()

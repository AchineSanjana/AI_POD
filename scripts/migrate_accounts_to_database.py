"""Copy existing YAML/SSM account records into ACCOUNT_DATABASE_URL.

Run after a database backup and before switching traffic. API keys remain in
their existing registry; this copies only the account identities and hashes.
"""

from __future__ import annotations

import os

from src.accounts import database
from src.accounts.storage import get_accounts_records


def main() -> None:
    target = os.environ.get("ACCOUNT_DATABASE_URL", "").strip()
    if not target:
        raise SystemExit("Set ACCOUNT_DATABASE_URL to the destination database")
    try:
        del os.environ["ACCOUNT_DATABASE_URL"]
        source = get_accounts_records()
    finally:
        os.environ["ACCOUNT_DATABASE_URL"] = target
    copied = 0
    for account_id, record in source.items():
        if database.by_id(account_id) is not None:
            continue
        database.save(account_id, record, create=True)
        copied += 1
    print(f"Copied {copied} account(s); {len(source) - copied} already existed")


if __name__ == "__main__":
    main()

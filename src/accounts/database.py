"""Transactional account persistence for SQLite development and PostgreSQL deployment."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import unquote, urlparse


class AccountConflictError(Exception):
    """An account ID, email, or tenant already exists."""


def enabled() -> bool:
    return bool(os.environ.get("ACCOUNT_DATABASE_URL", "").strip())


@contextmanager
def connection() -> Iterator[Any]:
    url = os.environ["ACCOUNT_DATABASE_URL"].strip()
    if url.startswith("sqlite:///"):
        raw_path = unquote(url[len("sqlite:///"):])
        path = Path(raw_path)
        if not path.is_absolute():
            path = Path.cwd() / path
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path, timeout=10)
        db.execute("PRAGMA busy_timeout=10000")
    elif urlparse(url).scheme in {"postgresql", "postgres"}:
        import psycopg

        db = psycopg.connect(url)
    else:
        raise ValueError("ACCOUNT_DATABASE_URL must be sqlite:///path or postgresql://...")
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _sqlite(db: Any) -> bool:
    return isinstance(db, sqlite3.Connection)


def _init(db: Any) -> None:
    if _sqlite(db):
        db.execute("""CREATE TABLE IF NOT EXISTS accounts (
            account_id TEXT PRIMARY KEY,
            email TEXT NOT NULL UNIQUE,
            tenant_id TEXT NOT NULL UNIQUE,
            record_json TEXT NOT NULL
        )""")
    else:
        db.execute("""CREATE TABLE IF NOT EXISTS accounts (
            account_id TEXT PRIMARY KEY,
            email TEXT NOT NULL UNIQUE,
            tenant_id TEXT NOT NULL UNIQUE,
            record_json TEXT NOT NULL
        )""")


def all_records() -> dict[str, dict[str, Any]]:
    with connection() as db:
        _init(db)
        rows = db.execute("SELECT account_id, record_json FROM accounts").fetchall()
        return {account_id: json.loads(record) for account_id, record in rows}


def by_id(account_id: str) -> dict[str, Any] | None:
    return _lookup("account_id", account_id.strip())


def by_email(email: str) -> tuple[str, dict[str, Any]] | None:
    with connection() as db:
        _init(db)
        row = db.execute(
            "SELECT account_id, record_json FROM accounts WHERE email = " + ("?" if _sqlite(db) else "%s"),
            (email.strip().lower(),),
        ).fetchone()
        return (row[0], json.loads(row[1])) if row else None


def _lookup(column: str, value: str) -> dict[str, Any] | None:
    with connection() as db:
        _init(db)
        row = db.execute(
            f"SELECT record_json FROM accounts WHERE {column} = " + ("?" if _sqlite(db) else "%s"),
            (value,),
        ).fetchone()
        return json.loads(row[0]) if row else None


def save(account_id: str, record: dict[str, Any], *, create: bool = False) -> None:
    email = record["email"].strip().lower()
    tenant_id = record["tenant_id"]
    data = json.dumps(record)
    with connection() as db:
        _init(db)
        marker = "?" if _sqlite(db) else "%s"
        try:
            if create:
                db.execute(
                    f"INSERT INTO accounts (account_id, email, tenant_id, record_json) VALUES ({marker}, {marker}, {marker}, {marker})",
                    (account_id, email, tenant_id, data),
                )
            else:
                db.execute(
                    f"INSERT INTO accounts (account_id, email, tenant_id, record_json) VALUES ({marker}, {marker}, {marker}, {marker}) "
                    "ON CONFLICT (account_id) DO UPDATE SET email = excluded.email, "
                    "tenant_id = excluded.tenant_id, record_json = excluded.record_json",
                    (account_id, email, tenant_id, data),
                )
        except Exception as exc:
            if isinstance(exc, sqlite3.IntegrityError) or exc.__class__.__name__ == "UniqueViolation":
                raise AccountConflictError("Account email or tenant already exists") from exc
            raise

"""Read-only Telco fixture for the public demo when an account has no catalog.

The fixture uses the same product IDs as the repository's Telco dataset. It
never becomes tenant data and cannot be changed through catalog endpoints.
"""

from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from src.storage.base_storage import StorageBackend

_FIXTURE = Path(__file__).resolve().parents[2] / "demo" / "telco_products.csv"


@lru_cache(maxsize=1)
def _fixture_bytes() -> bytes:
    return _FIXTURE.read_bytes()


class TelcoDemoStorage(StorageBackend):
    """Expose one immutable processed-products file to the similarity engine."""

    def __init__(self, demo_tenant_id: str) -> None:
        self.path = f"data/processed/{demo_tenant_id}/products.csv"

    def read_file(self, path: str) -> bytes:
        if path != self.path:
            raise FileNotFoundError(path)
        return _fixture_bytes()

    def write_file(self, path: str, content: bytes) -> None:
        raise PermissionError("The Telco demo catalog is read-only")

    def exists(self, path: str) -> bool:
        return path == self.path

    def list_files(self, prefix: str) -> list[str]:
        return [self.path] if self.path.startswith(prefix) else []

    def get_version_marker(self, path: str) -> str | None:
        return sha256(_fixture_bytes()).hexdigest() if path == self.path else None

"""Create a consistent local SQLite backup (including committed WAL content)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.engine import make_url

from nexus.config.settings import get_settings


def main() -> int:
    settings = get_settings()
    url = make_url(settings.database_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        print(
            "This backup helper supports file-backed SQLite only; configure a PostgreSQL backup separately."
        )
        return 2
    source_path = Path(url.database).expanduser().resolve()
    if not source_path.exists():
        print(f"Database file not found: {source_path}")
        return 1
    backup_dir = source_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    destination_path = backup_dir / f"nexus-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.db"
    with sqlite3.connect(source_path) as source, sqlite3.connect(destination_path) as destination:
        source.backup(destination)
    destination_path.chmod(0o600)
    print(f"Backup created: {destination_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Smoke-test for the one-time SQLite -> PostgreSQL migration."""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import get_conn, release_conn
from postgres_migration import migrate_sqlite_to_postgres, preflight_postgres_migration


path = os.environ["DB_PATH"]
if os.path.exists(path):
    os.remove(path)

source = sqlite3.connect(path)
source.executescript(
    """
    CREATE TABLE test_users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        telegram_id INTEGER NOT NULL UNIQUE,
        name TEXT NOT NULL
    );
    CREATE TABLE test_events (
        chat_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        message_count INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (chat_id, user_id)
    );
    CREATE UNIQUE INDEX idx_test_users_name
        ON test_users(name) WHERE name IS NOT NULL;
    INSERT INTO test_users (telegram_id, name) VALUES
        (7000000001, 'Amina'), (7000000002, 'Tester');
    INSERT INTO test_events (chat_id, user_id, message_count) VALUES
        (-1004470245410, 7000000001, 42);
    """
)
source.commit()
source.close()

preflight_postgres_migration()
result = migrate_sqlite_to_postgres()
assert result["skipped"] is False, result
assert result["tables"] == 2, result
assert result["rows"] == 3, result

conn = get_conn()
try:
    cur = conn.cursor()
    cur.execute("SELECT telegram_id, name FROM test_users ORDER BY id")
    users = cur.fetchall()
    assert users == [(7000000001, "Amina"), (7000000002, "Tester")], users

    cur.execute("SELECT message_count FROM test_events WHERE chat_id=%s AND user_id=%s",
                (-1004470245410, 7000000001))
    assert cur.fetchone()[0] == 42

    # Sequence must continue after imported explicit IDs.
    cur.execute(
        "INSERT INTO test_users (telegram_id, name) VALUES (%s, %s) RETURNING id",
        (7000000003, "After migration"),
    )
    assert cur.fetchone()[0] == 3
    conn.commit()
finally:
    release_conn(conn)

second = migrate_sqlite_to_postgres()
assert second["skipped"] is True, second
print("[TEST] PostgreSQL migration, row verification, sequence reset and idempotency: OK")

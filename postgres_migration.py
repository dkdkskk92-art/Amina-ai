"""Безопасный однократный перенос общей SQLite-базы в PostgreSQL."""
import os
import re
import sqlite3
from datetime import datetime, timezone

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from database import DB_PATH, DATABASE_URL


MIGRATION_KEY = "sqlite_to_postgresql_v1"
LOCK_ID = 7564741700


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _sqlite_type_to_pg(declared: str) -> str:
    value = (declared or "").upper()
    if "INT" in value:
        return "BIGINT"
    if any(x in value for x in ("REAL", "FLOA", "DOUB")):
        return "DOUBLE PRECISION"
    if "BLOB" in value:
        return "BYTEA"
    if "BOOL" in value:
        return "BOOLEAN"
    return "TEXT"


def _convert_create_table(ddl: str) -> str:
    """Конвертирует DDL отсутствующей таблицы SQLite в совместимый PostgreSQL DDL."""
    if not ddl:
        raise RuntimeError("В SQLite найдена таблица без SQL-описания")
    ddl = re.sub(
        r"\bINTEGER PRIMARY KEY\b",
        "BIGSERIAL PRIMARY KEY",
        ddl,
        flags=re.IGNORECASE,
    )
    ddl = re.sub(r"\bAUTOINCREMENT\b", "", ddl, flags=re.IGNORECASE)
    ddl = re.sub(r"\bCOLLATE\s+NOCASE\b", "", ddl, flags=re.IGNORECASE)
    ddl = re.sub(r"\bINTEGER\b", "BIGINT", ddl, flags=re.IGNORECASE)
    ddl = re.sub(r"\bREAL\b", "DOUBLE PRECISION", ddl, flags=re.IGNORECASE)
    ddl = re.sub(r"\bBLOB\b", "BYTEA", ddl, flags=re.IGNORECASE)
    ddl = re.sub(r"\bWITHOUT\s+ROWID\b", "", ddl, flags=re.IGNORECASE)
    ddl = re.sub(r"\s+", " ", ddl).strip()
    return ddl


def _target_tables(cur):
    cur.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"
    )
    return {row[0] for row in cur.fetchall()}


def _ensure_source_schema(source, cur, target_tables):
    source_tables = [
        row[0] for row in source.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]

    for table in source_tables:
        if table not in target_tables:
            row = source.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            cur.execute(_convert_create_table(row[0]))
            target_tables.add(table)
            print(f"[MIGRATION] Создана отсутствующая таблица: {table}")
            continue

        source_columns = source.execute(
            f"PRAGMA table_info({_q(table)})"
        ).fetchall()
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema=current_schema() AND table_name=%s",
            (table,),
        )
        target_columns = {row[0] for row in cur.fetchall()}
        for column in source_columns:
            name = column[1]
            if name not in target_columns:
                pg_type = _sqlite_type_to_pg(column[2])
                cur.execute(
                    sql.SQL("ALTER TABLE {} ADD COLUMN {} {}").format(
                        sql.Identifier(table),
                        sql.Identifier(name),
                        sql.SQL(pg_type),
                    )
                )
                print(f"[MIGRATION] Добавлена колонка {table}.{name} ({pg_type})")

    return source_tables


def _ensure_source_indexes(source, cur) -> None:
    """Сохраняет обычные и уникальные индексы из исходной SQLite-базы."""
    indexes = source.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
    ).fetchall()
    for (ddl,) in indexes:
        ddl = re.sub(
            r"^CREATE(\s+UNIQUE)?\s+INDEX\s+",
            lambda match: "CREATE" + (match.group(1) or "") + " INDEX IF NOT EXISTS ",
            ddl,
            flags=re.IGNORECASE,
        )
        ddl = re.sub(
            r"\s+COLLATE\s+(NOCASE|BINARY|RTRIM)\b",
            "",
            ddl,
            flags=re.IGNORECASE,
        )
        cur.execute(ddl)

def preflight_postgres_migration() -> None:
    """До init_db убеждается, что незнакомая PostgreSQL-база действительно пустая."""
    if not DATABASE_URL:
        return

    conn = psycopg.connect(DATABASE_URL, connect_timeout=20)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "CREATE TABLE IF NOT EXISTS amina_migrations ("
                "migration_key TEXT PRIMARY KEY, completed_at TEXT NOT NULL, "
                "source_path TEXT NOT NULL, table_counts JSONB NOT NULL)"
            )
            conn.commit()
            cur.execute(
                "SELECT 1 FROM amina_migrations WHERE migration_key=%s",
                (MIGRATION_KEY,),
            )
            if cur.fetchone():
                return

            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema=current_schema() AND table_type='BASE TABLE' "
                "AND table_name <> 'amina_migrations'"
            )
            tables = [row[0] for row in cur.fetchall()]
            populated = []
            for table in tables:
                cur.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table)))
                count = cur.fetchone()[0]
                if count:
                    populated.append((table, count))
            if populated:
                raise RuntimeError(
                    "[MIGRATION] PostgreSQL уже содержит данные, а отметки переноса нет. "
                    "Запуск остановлен до любых изменений: " + repr(populated[:10])
                )
    finally:
        conn.close()


def migrate_sqlite_to_postgres() -> dict:
    """Переносит все таблицы и строки одной транзакцией; безопасен при повторном запуске."""
    if not DATABASE_URL:
        print("[MIGRATION] AminaDatabase не задана — остаёмся на SQLite.")
        return {"skipped": True, "reason": "postgres_not_configured"}

    conn = psycopg.connect(DATABASE_URL, connect_timeout=20)
    source = None
    try:
        with conn.cursor() as cur:
            cur.execute(
                "CREATE TABLE IF NOT EXISTS amina_migrations ("
                "migration_key TEXT PRIMARY KEY, completed_at TEXT NOT NULL, "
                "source_path TEXT NOT NULL, table_counts JSONB NOT NULL)"
            )
            conn.commit()

            cur.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID,))
            cur.execute(
                "SELECT table_counts FROM amina_migrations WHERE migration_key=%s",
                (MIGRATION_KEY,),
            )
            completed = cur.fetchone()
            if completed:
                print("[MIGRATION] SQLite уже перенесена ранее — повторный импорт не нужен.")
                conn.rollback()
                return {"skipped": True, "reason": "already_completed", "table_counts": completed[0]}

            if not os.path.isfile(DB_PATH):
                raise RuntimeError(
                    f"[MIGRATION] Не найден исходный SQLite-файл: {DB_PATH}. "
                    "Останавливаю запуск, чтобы не создать пустую базу вместо старых данных."
                )
            source = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
            source.execute("PRAGMA query_only = ON")

            target_tables = _target_tables(cur)
            source_tables = _ensure_source_schema(source, cur, target_tables)
            _ensure_source_indexes(source, cur)

            # Не объединяем базы вслепую: если в PostgreSQL уже есть записи,
            # импорт должен быть остановлен, а не создавать дубликаты/перезаписывать данные.
            nonempty = []
            for table in source_tables:
                cur.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table)))
                count = cur.fetchone()[0]
                if count:
                    nonempty.append((table, count))
            if nonempty:
                raise RuntimeError(
                    "[MIGRATION] PostgreSQL не пустая. Автоматический импорт остановлен "
                    "без изменения пользовательских данных: " + repr(nonempty[:10])
                )

            counts = {}
            for table in source_tables:
                columns = [row[1] for row in source.execute(
                    f"PRAGMA table_info({_q(table)})"
                ).fetchall()]
                if not columns:
                    continue

                rows = source.execute(f"SELECT * FROM {_q(table)}").fetchall()
                if rows:
                    query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                        sql.Identifier(table),
                        sql.SQL(", ").join(map(sql.Identifier, columns)),
                        sql.SQL(", ").join(sql.Placeholder() for _ in columns),
                    )
                    cur.executemany(query, rows)
                counts[table] = len(rows)
                print(f"[MIGRATION] {table}: {len(rows)} строк")

                if "id" in columns:
                    cur.execute(
                        "SELECT pg_get_serial_sequence(%s, 'id')",
                        (table,),
                    )
                    sequence = cur.fetchone()[0]
                    if sequence:
                        cur.execute(
                            sql.SQL(
                                "SELECT setval(%s, GREATEST(COALESCE(MAX(id), 1), 1), "
                                "COUNT(*) > 0) FROM {}"
                            ).format(sql.Identifier(table)),
                            (sequence,),
                        )

            # Сверяем каждую таблицу до фиксации общей транзакции.
            for table, expected in counts.items():
                cur.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table)))
                actual = cur.fetchone()[0]
                if actual != expected:
                    raise RuntimeError(
                        f"[MIGRATION] Проверка не пройдена для {table}: "
                        f"SQLite={expected}, PostgreSQL={actual}"
                    )

            cur.execute(
                "INSERT INTO amina_migrations "
                "(migration_key, completed_at, source_path, table_counts) "
                "VALUES (%s, %s, %s, %s)",
                (MIGRATION_KEY, datetime.now(timezone.utc).isoformat(), DB_PATH, Jsonb(counts)),
            )
            conn.commit()
            total = sum(counts.values())
            print(f"[MIGRATION] Успешно перенесено {len(counts)} таблиц, {total} строк.")
            return {"skipped": False, "tables": len(counts), "rows": total, "table_counts": counts}
    except Exception:
        conn.rollback()
        raise
    finally:
        if source is not None:
            source.close()
        conn.close()

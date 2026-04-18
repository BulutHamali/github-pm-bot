"""
Shared database configuration — CockroachDB (PostgreSQL) with SQLite fallback.
Copy this file into each bot project directory.
"""

import os
import re
import time
import logging
import sqlite3

logger = logging.getLogger(__name__)

DATABASE_URL = os.environ.get("DATABASE_URL", "")

_using_cockroachdb = False
_pool = None
_SerializationFailure = None

if DATABASE_URL:
    try:
        import psycopg2
        import psycopg2.pool
        import psycopg2.errors

        _SerializationFailure = psycopg2.errors.SerializationFailure

        _pool = psycopg2.pool.SimpleConnectionPool(1, 5, DATABASE_URL)

        _test_conn = _pool.getconn()
        _test_conn.cursor().execute("SELECT 1")
        _pool.putconn(_test_conn)
        del _test_conn

        _using_cockroachdb = True
        print("Connected to CockroachDB")

    except Exception as e:
        logger.warning(f"CockroachDB connection failed ({e}). Falling back to local SQLite.")
        _pool = None
        print("Using local SQLite (fallback)")
else:
    logger.warning("DATABASE_URL not set. Using local SQLite (fallback).")
    print("Using local SQLite (fallback)")


def is_cockroachdb() -> bool:
    return _using_cockroachdb


def get_connection():
    if _using_cockroachdb:
        return _pool.getconn()
    return sqlite3.connect("fallback.db")


def release_connection(conn):
    if _using_cockroachdb:
        _pool.putconn(conn)
    else:
        conn.close()


def _adapt_sql(sql: str) -> str:
    """Convert PostgreSQL DML syntax to SQLite-compatible form."""
    if not _using_cockroachdb:
        sql = sql.replace("%s", "?")
        # INSERT ... ON CONFLICT (...) DO NOTHING → INSERT OR IGNORE
        if re.search(r"ON CONFLICT\s*\([^)]+\)\s*DO\s+NOTHING", sql, re.IGNORECASE):
            sql = re.sub(r"\bINSERT\b", "INSERT OR IGNORE", sql, count=1, flags=re.IGNORECASE)
            sql = re.sub(r"\s+ON CONFLICT\s*\([^)]+\)\s*DO\s+NOTHING", "", sql, flags=re.IGNORECASE)
        # INSERT ... ON CONFLICT (...) DO UPDATE SET ... → INSERT OR REPLACE
        elif re.search(r"ON CONFLICT\s*\([^)]+\)\s*DO\s+UPDATE", sql, re.IGNORECASE):
            sql = re.sub(r"\bINSERT\b", "INSERT OR REPLACE", sql, count=1, flags=re.IGNORECASE)
            sql = re.sub(
                r"\s+ON CONFLICT\s*\([^)]+\)\s*DO\s+UPDATE\s+SET\s+.*$",
                "",
                sql,
                flags=re.IGNORECASE,
            )
    return sql


def _pg_to_sqlite_ddl(sql: str) -> str:
    """Convert PostgreSQL DDL to SQLite-compatible syntax."""
    sql = re.sub(r"\bSERIAL\s+PRIMARY\s+KEY\b", "INTEGER PRIMARY KEY AUTOINCREMENT", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bSERIAL\b", "INTEGER", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bTIMESTAMPTZ\b", "TEXT", sql, flags=re.IGNORECASE)
    sql = re.sub(r"DEFAULT\s+NOW\(\)", "DEFAULT (datetime('now'))", sql, flags=re.IGNORECASE)
    sql = re.sub(r"DEFAULT\s+CURRENT_DATE\b", "DEFAULT (date('now'))", sql, flags=re.IGNORECASE)
    return sql


def execute_query(sql: str, params=None, fetch: str = None):
    """
    Execute a query with automatic retry on CockroachDB serialization failures.
    fetch: None (write only), 'one', or 'all'
    On unrecoverable error, logs and returns sensible default (None or []).
    """
    adapted_sql = _adapt_sql(sql)
    max_retries = 3

    for attempt in range(max_retries):
        conn = None
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute(adapted_sql, params or ())

            result = None
            if fetch == "one":
                result = cursor.fetchone()
            elif fetch == "all":
                result = cursor.fetchall()

            conn.commit()
            return result

        except Exception as e:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass

            if (
                _using_cockroachdb
                and _SerializationFailure
                and isinstance(e, _SerializationFailure)
                and attempt < max_retries - 1
            ):
                logger.warning(f"Serialization failure, retrying (attempt {attempt + 1})...")
                time.sleep(0.1 * (2 ** attempt))
                continue

            logger.error(f"Database error: {e}")
            return [] if fetch == "all" else None

        finally:
            if conn:
                release_connection(conn)

    return [] if fetch == "all" else None


def run_transaction(fn):
    """
    Execute fn(exec_fn) inside a retryable transaction.
    fn receives exec_fn(sql, params=None, fetch=None) — use %s placeholders.
    Returns fn's return value, or None on unrecoverable error.
    """
    max_retries = 3

    for attempt in range(max_retries):
        conn = None
        try:
            conn = get_connection()
            cursor = conn.cursor()

            def exec_fn(sql, params=None, fetch=None):
                cursor.execute(_adapt_sql(sql), params or ())
                if fetch == "one":
                    return cursor.fetchone()
                if fetch == "all":
                    return cursor.fetchall()
                return None

            result = fn(exec_fn)
            conn.commit()
            return result

        except Exception as e:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass

            if (
                _using_cockroachdb
                and _SerializationFailure
                and isinstance(e, _SerializationFailure)
                and attempt < max_retries - 1
            ):
                logger.warning(f"Transaction serialization failure, retry {attempt + 1}...")
                time.sleep(0.1 * (2 ** attempt))
                continue

            logger.error(f"Transaction error: {e}")
            return None

        finally:
            if conn:
                release_connection(conn)

    return None


def init_tables(table_definitions: list):
    """
    Run CREATE TABLE IF NOT EXISTS for each definition.
    Auto-converts PostgreSQL DDL to SQLite when in fallback mode.
    Prints confirmed table count on success.
    """
    conn = None
    try:
        conn = get_connection()
        cursor = conn.cursor()

        for sql in table_definitions:
            adapted = sql if _using_cockroachdb else _pg_to_sqlite_ddl(sql)
            cursor.execute(adapted)

        conn.commit()

        if _using_cockroachdb:
            cursor.execute(
                "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'"
            )
        else:
            cursor.execute("SELECT count(*) FROM sqlite_master WHERE type='table'")

        count = cursor.fetchone()[0]
        print(f"Tables confirmed: {count} table(s) in database")

    except Exception as e:
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        logger.error(f"Failed to initialize tables: {e}")
        raise

    finally:
        if conn:
            release_connection(conn)

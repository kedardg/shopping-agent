"""Shared test fixtures."""

import os
import tempfile
import pytest
import pytest_asyncio

# Ensure imports resolve from project root
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


@pytest_asyncio.fixture
async def db_conn():
    """Provide a fresh in-memory-like temp DB connection with migrations applied."""
    from lib import db

    # Reset module-level connection
    db._conn = None

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name

    try:
        conn = await db.get_connection(db_path)
        await db.run_migrations(conn)
        yield conn
    finally:
        await db.close_connection()
        os.unlink(db_path)
        # Clean up WAL/SHM files
        for ext in ("-wal", "-shm"):
            try:
                os.unlink(db_path + ext)
            except FileNotFoundError:
                pass

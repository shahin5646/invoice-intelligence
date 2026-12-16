"""Each test gets a fresh throwaway database. Needs a superuser URL in TEST_DATABASE_URL."""
import os
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

SQL = Path(__file__).resolve().parents[2] / "migrations" / "sql"


@pytest.fixture
def dsn():
    admin_url = os.environ.get("TEST_DATABASE_URL")
    if not admin_url:
        pytest.skip("TEST_DATABASE_URL is not set")
    name = f"docint_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    url = make_conninfo(admin_url, dbname=name)
    with psycopg.connect(url, autocommit=True) as conn:
        for script in (
            "0001_schema.sql",
            "0001_rls.sql",
            "0003_users.sql",
            "0004_vendor_memory.sql",
            "0005_contract_clauses.sql",
            "0006_auth_lifecycle.sql",
            "0007_egress_blocked.sql",
            "0008_upload_batches.sql",
            "0009_demo_skipped_status.sql",
        ):
            conn.execute((SQL / script).read_text())
    yield url
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')

"""
LEGACY / FROZEN — do not extend.

This module predates the Alembic migrations and the current ``roles`` schema
(it still uses a ``name`` column instead of ``role_name``), so it is NOT run
automatically and is only kept for historical reference. New schema goes through
Alembic (000N migrations); do not add runtime DDL here.

The superadmin seed below now bcrypt-hashes its password (previously it stored
the plain-text ``123``). Password verification is bcrypt-only (see
``app/password_utils.py``).
"""

import os
import pathlib
import importlib
import psycopg2
import bcrypt

# ---------------------------------------------------------------------------
# Load .env via the shared helper (searches repo root, backend/, then app/).
# ---------------------------------------------------------------------------
if __package__:
    config = importlib.import_module(f"{__package__}.config")
else:
    import config

ENV_PATH = config.load_env()
print(f"[InitDB] Loaded .env from: {ENV_PATH}")

DB_NAME = os.getenv("DB_NAME")
DB_USER = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")
DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT")

def get_conn():
    """Create a psycopg2 connection using env credentials."""
    return psycopg2.connect(
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD,
        host=DB_HOST,
        port=DB_PORT,
    )


def init_db():
    """FROZEN — refused to run. Schema is managed by Alembic migrations only."""
    raise RuntimeError(
        "init_db.py is FROZEN and refuses to run: schema is managed by Alembic "
        "migrations only. Use `alembic upgrade head` instead."
    )
    # --- legacy code below is unreachable and kept only for historical reference ---
    try:
        conn = get_conn()
        cursor = conn.cursor()
        print(f"--- Connected to PostgreSQL: {DB_NAME} ---")

        # 1. RECREATE THE ROLES TABLE
        cursor.execute("DROP TABLE IF EXISTS roles CASCADE")
        cursor.execute('''
            CREATE TABLE roles (
                id SERIAL PRIMARY KEY,
                name VARCHAR(50) UNIQUE NOT NULL
            )
        ''')
        
        roles = [(1, 'superAdmin'), (2, 'manager'), (3, 'operator')]
        for role_id, role_name in roles:
            cursor.execute(
                "INSERT INTO roles (id, name) VALUES (%s, %s)",
                (role_id, role_name)
            )
        print("✅ Roles table recreated and populated.")

        # 2. CHECK/CREATE THE USERS TABLE
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                username VARCHAR(255) UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                email VARCHAR(255),
                role_id INTEGER REFERENCES roles(id)
            )
        ''')

        # 3. ADD THE SUPERADMIN
        cursor.execute("SELECT id FROM users WHERE username = %s", ("superadmin",))
        if not cursor.fetchone():
            superadmin_hash = bcrypt.hashpw(b"123", bcrypt.gensalt()).decode("utf-8")
            cursor.execute('''
                INSERT INTO users (username, password_hash, email, role_id)
                VALUES (%s, %s, %s, %s)
            ''', ("superadmin", superadmin_hash, "admin@factory.com", 1))
            print("✅ User 'superadmin' added successfully.")
        else:
            print("ℹ️ 'superadmin' already exists.")

        conn.commit()
        cursor.close()
        conn.close()
        print("--- Initialization completed successfully ---")

    except Exception as e:
        print(f"❌ Error: {e}")


if __name__ == "__main__":
    init_db()
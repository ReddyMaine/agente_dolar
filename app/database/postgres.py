import os
from pathlib import Path
import psycopg2
from dotenv import load_dotenv

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(ENV_PATH, override=True)


def get_connection(connect_timeout: int = 8):
    """
    Connects to Supabase PostgreSQL using either DATABASE_URL / POSTGRES_URL (Pooler/Direct URI)
    or POSTGRES_HOST / POSTGRES_PASSWORD environment variables.
    """
    load_dotenv(ENV_PATH, override=True)
    database_url = (os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or "").strip()
    if database_url:
        return psycopg2.connect(database_url, connect_timeout=connect_timeout)

    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "").strip(),
        database=os.getenv("POSTGRES_DB", "postgres").strip(),
        user=os.getenv("POSTGRES_USER", "postgres").strip(),
        password=os.getenv("POSTGRES_PASSWORD", "").strip(),
        port=os.getenv("POSTGRES_PORT", "5432").strip(),
        sslmode="require",
        connect_timeout=connect_timeout,
    )

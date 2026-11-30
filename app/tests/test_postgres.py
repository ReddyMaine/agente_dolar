import os
from pathlib import Path
import psycopg2
from dotenv import load_dotenv

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(ENV_PATH, override=True)


def test_postgres_connection():
    database_url = (os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or "").strip()
    if database_url:
        conn = psycopg2.connect(database_url, connect_timeout=5)
    else:
        conn = psycopg2.connect(
            host=os.getenv("POSTGRES_HOST", ""),
            database=os.getenv("POSTGRES_DB", "postgres"),
            user=os.getenv("POSTGRES_USER", "postgres"),
            password=os.getenv("POSTGRES_PASSWORD", ""),
            port=os.getenv("POSTGRES_PORT", "5432"),
            sslmode="require",
            connect_timeout=5,
        )
    print("Conectado com sucesso ao Supabase PostgreSQL!")
    conn.close()


if __name__ == "__main__":
    try:
        test_postgres_connection()
    except Exception as e:
        print(f"Aviso: não foi possível conectar ao Supabase agora ({e}).")
        print("O sistema continuará operando normalmente com o espelho local SQLite.")

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from pgvector.psycopg import register_vector


# Load backend environment variables
env_path = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(env_path)


# Neon database URL
DATABASE_URL = os.getenv("DATABASE_URL")
def get_connection():

    if not DATABASE_URL:
        raise ValueError("DATABASE_URL is not set")

    conn = psycopg.connect(
        DATABASE_URL,
        sslmode="require",
        connect_timeout=30
    )

    register_vector(conn)

    return conn



    conn = psycopg.connect(DATABASE_URL)

    # Register pgvector support
    register_vector(conn)

    return conn


def test_connection():

    conn = get_connection()

    try:
        with conn.cursor() as cursor:

            cursor.execute("SELECT version();")
            result = cursor.fetchone()

            print("Neon Database Connected Successfully!")
            print("PostgreSQL:", result[0])

            cursor.execute(
                "SELECT COUNT(*) FROM agricultural_documents;"
            )

            count = cursor.fetchone()[0]

            print("Total Documents:", count)

    finally:
        conn.close()


if __name__ == "__main__":
    test_connection()
"""
The API's connection to the shared Postgres.

The database is shared with the vectors (role 4) and Chainlit, so everything
the API stores goes in its own schema, `api`.

Owner: API role.
"""

import asyncpg

SCHEMA = "api"


async def connect(database_url: str) -> asyncpg.Pool:
    """An async connection pool, with the API's schema created if missing.

    Raises if the server cannot be reached or the URL is not a Postgres URL.
    """
    pool = await asyncpg.create_pool(
        database_url, min_size=1, timeout=5, server_settings={"search_path": SCHEMA}
    )
    try:
        await pool.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    except Exception:
        await pool.close()
        raise
    return pool

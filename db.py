"""
Qualix database layer — PostgreSQL via asyncpg.

Tables
------
players              one row per Discord user, their current rank + lifetime
                      count of tryouts they've been successfully ranked in.
tryouts               one row per hosted session.
participants          one row per (tryout, user) join — snapshots the
                      player's prior rank/count at the moment they joined,
                      so results posted later are historically accurate
                      even if the player gets re-ranked elsewhere later.
"""

import asyncpg
from datetime import datetime, timezone

_pool: asyncpg.Pool | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    user_id         BIGINT PRIMARY KEY,
    current_rank    TEXT,
    tryout_count    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS tryouts (
    id                  SERIAL PRIMARY KEY,
    session_number      INTEGER NOT NULL,
    host_id             BIGINT NOT NULL,
    scheduled_time      TIMESTAMPTZ,         -- NULL means "host it now"
    private_server_link TEXT,
    status              TEXT NOT NULL DEFAULT 'scheduled',
                        -- scheduled -> live -> closed_successful | closed_terminated
    anncs_message_id    BIGINT,
    pings_message_id    BIGINT,
    results_message_id  BIGINT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at          TIMESTAMPTZ,
    closed_at           TIMESTAMPTZ,
    closed_by           BIGINT,
    end_comment         TEXT
);

CREATE TABLE IF NOT EXISTS participants (
    id                  SERIAL PRIMARY KEY,
    tryout_id           INTEGER NOT NULL REFERENCES tryouts(id) ON DELETE CASCADE,
    user_id             BIGINT NOT NULL,
    joined_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    previous_rank       TEXT,            -- snapshot of players.current_rank at join time
    previous_count      INTEGER NOT NULL DEFAULT 0,  -- snapshot of players.tryout_count at join time
    assigned_rank       TEXT,            -- set by host via Update, NULL until then
    UNIQUE (tryout_id, user_id)
);

CREATE TABLE IF NOT EXISTS session_counter (
    id INTEGER PRIMARY KEY DEFAULT 1,
    last_number INTEGER NOT NULL DEFAULT 0,
    CHECK (id = 1)
);
INSERT INTO session_counter (id, last_number) VALUES (1, 0) ON CONFLICT (id) DO NOTHING;
"""


async def init_pool():
    global _pool
    _pool = await asyncpg.create_pool(dsn=_dsn_fixed(), min_size=1, max_size=5)
    async with _pool.acquire() as conn:
        await conn.execute(SCHEMA)
    return _pool


def _dsn_fixed() -> str:
    """Render gives postgres:// URLs; asyncpg wants postgresql://."""
    import os
    dsn = os.environ["DATABASE_URL"]
    if dsn.startswith("postgres://"):
        dsn = "postgresql://" + dsn[len("postgres://"):]
    return dsn


def pool() -> asyncpg.Pool:
    assert _pool is not None, "call init_pool() first"
    return _pool


# ── players ──────────────────────────────────────────────────────────

async def ensure_player(user_id: int):
    await pool().execute(
        "INSERT INTO players (user_id) VALUES ($1) ON CONFLICT DO NOTHING", user_id
    )


async def get_player(user_id: int) -> asyncpg.Record:
    await ensure_player(user_id)
    return await pool().fetchrow("SELECT * FROM players WHERE user_id = $1", user_id)


# ── tryouts ──────────────────────────────────────────────────────────

async def create_tryout(host_id: int, scheduled_time: datetime | None, link: str | None) -> asyncpg.Record:
    async with pool().acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                "UPDATE session_counter SET last_number = last_number + 1 "
                "WHERE id = 1 RETURNING last_number"
            )
            session_number = row["last_number"]
            status = "live" if scheduled_time is None else "scheduled"
            tryout = await conn.fetchrow(
                """
                INSERT INTO tryouts (session_number, host_id, scheduled_time,
                                      private_server_link, status, started_at)
                VALUES ($1, $2, $3, $4, $5, $6)
                RETURNING *
                """,
                session_number, host_id, scheduled_time, link, status,
                None if scheduled_time is not None else datetime.now(timezone.utc),
            )
            return tryout


async def get_tryout(tryout_id: int) -> asyncpg.Record | None:
    return await pool().fetchrow("SELECT * FROM tryouts WHERE id = $1", tryout_id)


async def update_tryout_link(tryout_id: int, link: str):
    await pool().execute("UPDATE tryouts SET private_server_link = $1 WHERE id = $2", link, tryout_id)


async def set_tryout_message_ids(tryout_id: int, *, anncs=None, pings=None, results=None):
    if anncs is not None:
        await pool().execute("UPDATE tryouts SET anncs_message_id = $1 WHERE id = $2", anncs, tryout_id)
    if pings is not None:
        await pool().execute("UPDATE tryouts SET pings_message_id = $1 WHERE id = $2", pings, tryout_id)
    if results is not None:
        await pool().execute("UPDATE tryouts SET results_message_id = $1 WHERE id = $2", results, tryout_id)


async def mark_tryout_live(tryout_id: int):
    await pool().execute(
        "UPDATE tryouts SET status = 'live', started_at = now() WHERE id = $1", tryout_id
    )


async def get_due_scheduled_tryouts() -> list[asyncpg.Record]:
    return await pool().fetch(
        "SELECT * FROM tryouts WHERE status = 'scheduled' AND scheduled_time <= now()"
    )


async def get_pending_scheduled_tryouts() -> list[asyncpg.Record]:
    """Still-waiting sessions, used to refresh the countdown text."""
    return await pool().fetch(
        "SELECT * FROM tryouts WHERE status = 'scheduled' AND scheduled_time > now()"
    )


async def close_tryout_terminated(tryout_id: int, closed_by: int, comment: str | None):
    await pool().execute(
        """
        UPDATE tryouts
        SET status = 'closed_terminated', closed_at = now(), closed_by = $2, end_comment = $3
        WHERE id = $1
        """,
        tryout_id, closed_by, comment,
    )


async def close_tryout_successful(tryout_id: int, closed_by: int, comment: str | None):
    """Finalizes ranks: every participant with an assigned_rank gets their
    players row updated and their lifetime tryout_count bumped."""
    async with pool().acquire() as conn:
        async with conn.transaction():
            ranked = await conn.fetch(
                "SELECT user_id, assigned_rank FROM participants "
                "WHERE tryout_id = $1 AND assigned_rank IS NOT NULL",
                tryout_id,
            )
            for row in ranked:
                await conn.execute(
                    """
                    INSERT INTO players (user_id, current_rank, tryout_count)
                    VALUES ($1, $2, 1)
                    ON CONFLICT (user_id) DO UPDATE
                    SET current_rank = EXCLUDED.current_rank,
                        tryout_count = players.tryout_count + 1
                    """,
                    row["user_id"], row["assigned_rank"],
                )
            await conn.execute(
                """
                UPDATE tryouts
                SET status = 'closed_successful', closed_at = now(), closed_by = $2, end_comment = $3
                WHERE id = $1
                """,
                tryout_id, closed_by, comment,
            )
    return ranked


# ── participants ─────────────────────────────────────────────────────

async def add_participant(tryout_id: int, user_id: int) -> bool:
    """Returns False if the user already joined this tryout."""
    player = await get_player(user_id)
    try:
        await pool().execute(
            """
            INSERT INTO participants (tryout_id, user_id, previous_rank, previous_count)
            VALUES ($1, $2, $3, $4)
            """,
            tryout_id, user_id, player["current_rank"], player["tryout_count"],
        )
        return True
    except asyncpg.UniqueViolationError:
        return False


async def get_participants(tryout_id: int) -> list[asyncpg.Record]:
    return await pool().fetch(
        "SELECT * FROM participants WHERE tryout_id = $1 ORDER BY joined_at ASC", tryout_id
    )


async def set_participant_rank(tryout_id: int, user_id: int, rank: str):
    await pool().execute(
        "UPDATE participants SET assigned_rank = $1 WHERE tryout_id = $2 AND user_id = $3",
        rank, tryout_id, user_id,
    )


async def get_live_count_and_rank(user_id: int) -> tuple[int, str | None]:
    """Real-time lookup used by the Update panel — bypasses any snapshot."""
    row = await get_player(user_id)
    return row["tryout_count"], row["current_rank"]

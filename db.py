"""
db.py — Shared database layer for the MCTiers bot + website
=============================================================
This replaces the in-memory `player_db = {}` dictionary with a real
Postgres database, so both the Discord bot (on Replit) and the
website (on Railway) can read/write the SAME data.

Setup:
  pip install psycopg2-binary python-dotenv
  Add DATABASE_URL to your .env / Replit Secrets / Railway variables
  (Get this connection string from neon.tech or supabase.com)
"""

import os
import psycopg2
import psycopg2.extras
from datetime import datetime, timezone
from contextlib import contextmanager

DATABASE_URL = os.getenv("DATABASE_URL")


@contextmanager
def get_conn():
    """Opens a connection, always closes it afterward — even on error."""
    if not DATABASE_URL:
        raise RuntimeError(
            "DATABASE_URL is not set. Add it to your .env file (locally) "
            "or to Secrets/Variables (Replit/Railway)."
        )
    conn = psycopg2.connect(DATABASE_URL, sslmode="require")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """Creates the tables if they don't exist yet. Safe to call every startup."""
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS players (
                discord_id    BIGINT PRIMARY KEY,
                username      TEXT NOT NULL,
                ign           TEXT,
                tests_taken   INTEGER NOT NULL DEFAULT 0,
                joined        TIMESTAMPTZ NOT NULL,
                last_updated  TIMESTAMPTZ NOT NULL
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS player_tiers (
                discord_id  BIGINT NOT NULL REFERENCES players(discord_id) ON DELETE CASCADE,
                gamemode    TEXT NOT NULL,
                tier_key    TEXT NOT NULL,
                PRIMARY KEY (discord_id, gamemode)
            );
        """)
        cur.close()


def _row_to_player(row, tiers_rows):
    return {
        "discord_id": row["discord_id"],
        "username": row["username"],
        "ign": row["ign"],
        "tests_taken": row["tests_taken"],
        "joined": row["joined"].isoformat(),
        "last_updated": row["last_updated"].isoformat(),
        "tiers": {r["gamemode"]: r["tier_key"] for r in tiers_rows},
    }


def get_or_create_player(discord_id: int, username: str) -> dict:
    """Equivalent of the old get_player() — fetches a player, creating them if new."""
    now = datetime.now(timezone.utc)
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SELECT * FROM players WHERE discord_id = %s", (discord_id,))
        row = cur.fetchone()
        if row is None:
            cur.execute(
                """
                INSERT INTO players (discord_id, username, ign, tests_taken, joined, last_updated)
                VALUES (%s, %s, NULL, 0, %s, %s)
                RETURNING *;
                """,
                (discord_id, username, now, now),
            )
            row = cur.fetchone()
        cur.execute("SELECT gamemode, tier_key FROM player_tiers WHERE discord_id = %s", (discord_id,))
        tiers_rows = cur.fetchall()
        cur.close()
        return _row_to_player(row, tiers_rows)


def set_ign(discord_id: int, ign: str):
    now = datetime.now(timezone.utc)
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "UPDATE players SET ign = %s, last_updated = %s WHERE discord_id = %s",
            (ign, now, discord_id),
        )
        cur.close()


def record_test_result(discord_id: int, gamemode: str, tier_key: str):
    """Saves a tier result and increments tests_taken — replaces the old dict writes."""
    now = datetime.now(timezone.utc)
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO player_tiers (discord_id, gamemode, tier_key)
            VALUES (%s, %s, %s)
            ON CONFLICT (discord_id, gamemode)
            DO UPDATE SET tier_key = EXCLUDED.tier_key;
            """,
            (discord_id, gamemode, tier_key),
        )
        cur.execute(
            """
            UPDATE players
            SET tests_taken = tests_taken + 1, last_updated = %s
            WHERE discord_id = %s;
            """,
            (now, discord_id),
        )
        cur.close()


def get_leaderboard(gamemode: str, limit: int = 10) -> list[dict]:
    """Returns players ranked for a gamemode — used by both /leaderboard and the website."""
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(
            """
            SELECT p.discord_id, p.username, p.ign, pt.tier_key
            FROM player_tiers pt
            JOIN players p ON p.discord_id = pt.discord_id
            WHERE pt.gamemode = %s;
            """,
            (gamemode,),
        )
        rows = cur.fetchall()
        cur.close()
        return [dict(r) for r in rows]


def get_all_players() -> list[dict]:
    """Used by the website to render a full player directory, if needed."""
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SELECT * FROM players;")
        players = cur.fetchall()
        cur.execute("SELECT * FROM player_tiers;")
        all_tiers = cur.fetchall()
        cur.close()
        tiers_by_player = {}
        for t in all_tiers:
            tiers_by_player.setdefault(t["discord_id"], []).append(t)
        return [_row_to_player(p, tiers_by_player.get(p["discord_id"], [])) for p in players]

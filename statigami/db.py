"""SQLite connection and schema for player-game history."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import quote

SCHEMA = """
CREATE TABLE IF NOT EXISTS player_games (
    player_id INTEGER NOT NULL,
    player_name TEXT NOT NULL,
    team_abbreviation TEXT,
    game_id TEXT NOT NULL,
    game_date TEXT NOT NULL,
    season INTEGER NOT NULL,
    season_type TEXT NOT NULL,
    matchup TEXT,
    min INTEGER,
    pts INTEGER NOT NULL,
    reb INTEGER NOT NULL,
    ast INTEGER NOT NULL,
    stl INTEGER NOT NULL,
    blk INTEGER NOT NULL,
    fg3m INTEGER NOT NULL,
    fgm INTEGER,
    fga INTEGER,
    ftm INTEGER,
    fta INTEGER,
    oreb INTEGER,
    dreb INTEGER,
    tov INTEGER,
    pf INTEGER,
    plus_minus INTEGER,
    PRIMARY KEY (player_id, game_id)
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

INDEXES = """
CREATE INDEX IF NOT EXISTS idx_player_games_date ON player_games(game_date);
CREATE INDEX IF NOT EXISTS idx_player_games_player ON player_games(player_id, game_date);
CREATE INDEX IF NOT EXISTS idx_player_games_pts ON player_games(pts);
CREATE INDEX IF NOT EXISTS idx_player_games_fg3m ON player_games(fg3m);
CREATE INDEX IF NOT EXISTS idx_player_games_reb ON player_games(reb);
CREATE INDEX IF NOT EXISTS idx_player_games_stl_blk ON player_games(stl, blk);
"""


def readonly_sqlite_uri(posix_path: str) -> str:
    """Build a SQLite URI that opens an absolute path read-only.

    A Windows path such as ``C:/db.sqlite`` does not start with ``/``. SQLite
    treats ``file:C:/...`` as relative, so the URI needs a leading slash:
    ``file:///C:/db.sqlite``.
    """
    if not posix_path.startswith("/"):
        posix_path = "/" + posix_path
    return "file://" + quote(posix_path, safe="/:") + "?mode=ro"


def connect(path: str | Path, *, readonly: bool = False) -> sqlite3.Connection:
    destination = Path(path)
    if readonly:
        if not destination.exists():
            raise FileNotFoundError(
                f"No database at {destination}. Run: python -m statigami load"
            )
        uri = readonly_sqlite_uri(destination.resolve().as_posix())
        connection = sqlite3.connect(uri, uri=True)
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(destination)
    connection.row_factory = sqlite3.Row
    return connection


def create_schema(connection: sqlite3.Connection, *, indexes: bool = True) -> None:
    connection.executescript(SCHEMA)
    if indexes:
        create_indexes(connection)


def create_indexes(connection: sqlite3.Connection) -> None:
    connection.executescript(INDEXES)


def require_games(connection: sqlite3.Connection) -> None:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'player_games'"
    ).fetchone()
    if row is None:
        raise RuntimeError(
            "This database has no player_games table. Run: python -m statigami load"
        )
    count = connection.execute("SELECT COUNT(*) AS n FROM player_games").fetchone()["n"]
    if count == 0:
        raise RuntimeError(
            "The player_games table is empty. Run: python -m statigami load"
        )


def meta_value(connection: sqlite3.Connection, key: str, default: str = "") -> str:
    try:
        row = connection.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
    except sqlite3.OperationalError:
        return default
    if row is None:
        return default
    return str(row["value"])

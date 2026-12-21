"""SQLite and DuckDB connections for player-game history.

``load`` writes SQLite. ``check`` reads that file, or a DuckDB file of the
same ``player_games`` shape. The DuckDB history is not built or committed here.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any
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


class DuckConnection:
    """DuckDB connection whose rows behave like ``sqlite3.Row`` mappings."""

    is_duckdb = True

    def __init__(self, raw: Any) -> None:
        self.raw = raw

    def execute(self, sql: str, parameters: Any = ()) -> "_DuckResult":
        if parameters is None:
            parameters = ()
        if not isinstance(parameters, (list, tuple)):
            parameters = (parameters,)
        return _DuckResult(self.raw.execute(sql, list(parameters)))

    def close(self) -> None:
        self.raw.close()


class _DuckResult:
    def __init__(self, result: Any) -> None:
        description = result.description or []
        self._columns = [item[0] for item in description]
        self._rows = [dict(zip(self._columns, row)) for row in result.fetchall()]
        self._index = 0

    def fetchone(self) -> dict[str, Any] | None:
        if self._index >= len(self._rows):
            return None
        row = self._rows[self._index]
        self._index += 1
        return row

    def fetchall(self) -> list[dict[str, Any]]:
        rows = self._rows[self._index :]
        self._index = len(self._rows)
        return rows


def open_history(path: str | Path, *, readonly: bool = True) -> sqlite3.Connection | DuckConnection:
    """Open a player-game history file. ``.duckdb`` is DuckDB; anything else is SQLite."""
    destination = Path(path)
    if destination.suffix.lower() == ".duckdb" or _looks_like_duckdb(destination):
        return open_duckdb(destination, readonly=readonly)
    return connect(destination, readonly=readonly)


def open_duckdb(path: str | Path, *, readonly: bool = True) -> DuckConnection:
    destination = Path(path)
    if readonly and not destination.exists():
        raise FileNotFoundError(
            f"No DuckDB history at {destination}. "
            "Pass the path to the player_games file. This checker does not download it."
        )
    import duckdb

    if readonly:
        raw = duckdb.connect(str(destination.resolve()), read_only=True)
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        raw = duckdb.connect(str(destination.resolve()))
    return DuckConnection(raw)


def _looks_like_duckdb(path: Path) -> bool:
    """DuckDB's file header contains ``DUCK``. Used when the suffix was dropped."""
    if not path.is_file():
        return False
    try:
        with path.open("rb") as handle:
            header = handle.read(16)
    except OSError:
        return False
    return b"DUCK" in header


def column_names(connection: sqlite3.Connection | DuckConnection) -> set[str]:
    if getattr(connection, "is_duckdb", False):
        rows = connection.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE lower(table_name) = 'player_games'
              AND lower(table_schema) = 'main'
            """
        ).fetchall()
        return {str(row["column_name"]).lower() for row in rows}
    rows = connection.execute("PRAGMA table_info(player_games)").fetchall()
    return {str(row["name"]).lower() for row in rows}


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


def require_games(connection: sqlite3.Connection | DuckConnection) -> None:
    if getattr(connection, "is_duckdb", False):
        row = connection.execute(
            """
            SELECT COUNT(*) AS n
            FROM information_schema.tables
            WHERE lower(table_name) = 'player_games'
              AND lower(table_schema) = 'main'
            """
        ).fetchone()
        if row is None or int(row["n"]) == 0:
            raise RuntimeError("This DuckDB file has no player_games table.")
        empty_hint = "The player_games table is empty."
    else:
        row = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'player_games'"
        ).fetchone()
        if row is None:
            raise RuntimeError(
                "This database has no player_games table. Run: python -m statigami load"
            )
        empty_hint = "The player_games table is empty. Run: python -m statigami load"
    count = connection.execute("SELECT COUNT(*) AS n FROM player_games").fetchone()
    total = 0 if count is None else int(count["n"])
    if total == 0:
        raise RuntimeError(empty_hint)


def meta_value(connection: sqlite3.Connection | DuckConnection, key: str, default: str = "") -> str:
    try:
        row = connection.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
    except sqlite3.OperationalError:
        return default
    except Exception as exc:
        # A DuckDB history has no meta table. A bad query should still surface.
        if type(exc).__name__ in {"CatalogException", "BinderException", "ParserException"}:
            return default
        raise
    if row is None:
        return default
    return str(row["value"])

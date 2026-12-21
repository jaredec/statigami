"""Download free historical NBA player-game logs and load them into SQLite.

Source: the public SportsDataverse release ``nba_stats_player_game_logs``,
compiled from stats.nba.com league game logs and licensed CC BY 4.0.
The files are cached under data/ and are not committed. stats.nba.com itself
often refuses cloud hosts, so this loader does not call it.
"""

from __future__ import annotations

import csv
import json
import sqlite3
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from statigami.db import connect, create_indexes, create_schema

RELEASE_API = (
    "https://api.github.com/repos/sportsdataverse/sportsdataverse-data"
    "/releases/tags/nba_stats_player_game_logs"
)
RELEASE_PAGE = (
    "https://github.com/sportsdataverse/sportsdataverse-data"
    "/releases/tag/nba_stats_player_game_logs"
)
ASSET_URL = (
    "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
    "nba_stats_player_game_logs/player_game_logs_{year}.csv"
)
USER_AGENT = "statigami/0.1 (historical NBA player-game load)"
ATTRIBUTION = (
    "Data: SportsDataverse (sportsdataverse.org), CC BY 4.0. "
    "Player game logs compiled from stats.nba.com."
)

REQUIRED_COLUMNS = (
    "player_id",
    "player_name",
    "team_abbreviation",
    "game_id",
    "game_date",
    "matchup",
    "season",
    "season_type",
    "min",
    "pts",
    "reb",
    "ast",
    "stl",
    "blk",
    "fg3m",
    "fgm",
    "fga",
    "ftm",
    "fta",
    "oreb",
    "dreb",
    "tov",
    "pf",
    "plus_minus",
)
COUNTING_REQUIRED = ("pts", "reb", "ast", "stl", "blk", "fg3m")
INSERT_SQL = """
INSERT OR IGNORE INTO player_games (
    player_id, player_name, team_abbreviation, game_id, game_date, season,
    season_type, matchup, min, pts, reb, ast, stl, blk, fg3m, fgm, fga, ftm,
    fta, oreb, dreb, tov, pf, plus_minus
) VALUES (
    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
)
"""
EXCLUDED_SEASON_MARKERS = ("preseason", "pre-season", "all-star", "all star", "allstar")


@dataclass(frozen=True)
class SeasonFile:
    year: int
    url: str
    filename: str


@dataclass
class ParseStats:
    rows: list[tuple]
    skipped_bad: int = 0
    skipped_season_type: int = 0
    skipped_types: Counter | None = None

    def __post_init__(self) -> None:
        if self.skipped_types is None:
            self.skipped_types = Counter()


def season_type_included(value: str) -> bool:
    key = value.strip().lower()
    return not any(marker in key for marker in EXCLUDED_SEASON_MARKERS)


def parse_season_spec(spec: str) -> list[int]:
    """Parse ``1997-1999,2011`` into ending years. 1997 is the 1996-97 season file."""
    years: list[int] = []
    for part in spec.split(","):
        piece = part.strip()
        if not piece:
            continue
        if "-" in piece:
            start_text, end_text = piece.split("-", 1)
            start, end = int(start_text), int(end_text)
            if end < start:
                raise ValueError(f"Season range {piece!r} is backwards")
            years.extend(range(start, end + 1))
        else:
            years.append(int(piece))
    if not years:
        raise ValueError("No seasons in --seasons")
    return years


def parse_player_games(handle: Iterable[str], source_name: str) -> ParseStats:
    reader = csv.DictReader(handle)
    if reader.fieldnames is None:
        raise RuntimeError(f"{source_name} has no header row")
    missing = [column for column in REQUIRED_COLUMNS if column not in reader.fieldnames]
    if missing:
        raise RuntimeError(
            f"{source_name} is not a player game log (missing {', '.join(missing)}). "
            "Refusing to load it. Expected SportsDataverse player_game_logs CSV files, "
            "one row per player per game."
        )
    rows: list[tuple] = []
    skipped_bad = 0
    skipped_season_type = 0
    skipped_types: Counter = Counter()
    for raw in reader:
        parsed = _parse_record(raw)
        if parsed is None:
            season_type = (raw.get("season_type") or "").strip()
            if season_type and not season_type_included(season_type):
                skipped_season_type += 1
                skipped_types[season_type] += 1
            else:
                skipped_bad += 1
            continue
        if isinstance(parsed, str):
            skipped_season_type += 1
            skipped_types[parsed] += 1
            continue
        rows.append(parsed)
    if not rows and skipped_bad:
        raise RuntimeError(f"{source_name} produced no usable player-games")
    return ParseStats(
        rows=rows,
        skipped_bad=skipped_bad,
        skipped_season_type=skipped_season_type,
        skipped_types=skipped_types,
    )


def _parse_record(raw: dict[str, str | None]) -> tuple | str | None:
    season_type = (raw.get("season_type") or "").strip()
    if not season_type:
        return None
    if not season_type_included(season_type):
        return season_type
    player_name = (raw.get("player_name") or "").strip()
    game_id = (raw.get("game_id") or "").strip()
    game_date = (raw.get("game_date") or "").strip()
    if not player_name or not game_id or not _is_iso_date(game_date):
        return None
    try:
        player_id = int(float((raw.get("player_id") or "").strip()))
        season = int(float((raw.get("season") or "").strip()))
        counting = {column: _required_int(raw.get(column)) for column in COUNTING_REQUIRED}
    except (TypeError, ValueError):
        return None
    return (
        player_id,
        player_name,
        _blank_to_none(raw.get("team_abbreviation")),
        game_id,
        game_date,
        season,
        season_type,
        _blank_to_none(raw.get("matchup")),
        _optional_int(raw.get("min")),
        counting["pts"],
        counting["reb"],
        counting["ast"],
        counting["stl"],
        counting["blk"],
        counting["fg3m"],
        _optional_int(raw.get("fgm")),
        _optional_int(raw.get("fga")),
        _optional_int(raw.get("ftm")),
        _optional_int(raw.get("fta")),
        _optional_int(raw.get("oreb")),
        _optional_int(raw.get("dreb")),
        _optional_int(raw.get("tov")),
        _optional_int(raw.get("pf")),
        _optional_int(raw.get("plus_minus")),
    )


def _is_iso_date(value: str) -> bool:
    if len(value) != 10 or value[4] != "-" or value[7] != "-":
        return False
    year, month, day = value.split("-")
    if not (year.isdigit() and month.isdigit() and day.isdigit()):
        return False
    return 1 <= int(month) <= 12 and 1 <= int(day) <= 31


def _blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    return text or None


def _optional_int(value: str | None) -> int | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    return int(float(text))


def _required_int(value: str | None) -> int:
    if value is None or not value.strip():
        raise ValueError("blank counting stat")
    return int(float(value.strip()))


def discover_season_files() -> list[SeasonFile]:
    try:
        return _discover_via_github_api()
    except Exception as exc:
        print(
            f"GitHub release listing failed ({exc}). Probing season file URLs.",
            flush=True,
        )
        return _probe_season_files()


def _discover_via_github_api() -> list[SeasonFile]:
    payload = json.loads(_read_url(RELEASE_API, timeout=60))
    release_id = payload["id"]
    assets: list[dict] = []
    page = 1
    while True:
        url = (
            "https://api.github.com/repos/sportsdataverse/sportsdataverse-data"
            f"/releases/{release_id}/assets?per_page=100&page={page}"
        )
        batch = json.loads(_read_url(url, timeout=60))
        if not isinstance(batch, list):
            raise RuntimeError("Unexpected GitHub assets response")
        assets.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    found: list[SeasonFile] = []
    for asset in assets:
        name = str(asset.get("name") or "")
        if not name.startswith("player_game_logs_") or not name.endswith(".csv"):
            continue
        year_text = name[len("player_game_logs_") : -len(".csv")]
        if not year_text.isdigit():
            continue
        url = str(asset.get("browser_download_url") or ASSET_URL.format(year=year_text))
        found.append(SeasonFile(year=int(year_text), url=url, filename=name))
    if not found:
        raise RuntimeError("The release listing had no player_game_logs CSV files")
    return sorted(found, key=lambda item: item.year)


def _probe_season_files() -> list[SeasonFile]:
    today = date.today()
    end = today.year + 1 if today.month >= 10 else today.year
    found: list[SeasonFile] = []
    misses = 0
    for year in range(1997, end + 2):
        url = ASSET_URL.format(year=year)
        if _url_exists(url):
            found.append(
                SeasonFile(
                    year=year,
                    url=url,
                    filename=f"player_game_logs_{year}.csv",
                )
            )
            misses = 0
            continue
        misses += 1
        if found and misses >= 2:
            break
    if not found:
        raise RuntimeError(
            "Could not find SportsDataverse player_game_logs CSV files. "
            f"Expected them at {RELEASE_PAGE}"
        )
    return found


def _url_exists(url: str) -> bool:
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return 200 <= response.status < 300
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        # Some hosts reject HEAD. A later GET will retry.
        if exc.code in {403, 405}:
            return True
        raise


def ensure_cached(season: SeasonFile, cache_dir: Path, *, refresh: bool) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    destination = cache_dir / season.filename
    if destination.exists() and not refresh:
        print(f"cached {season.filename}", flush=True)
        return destination
    print(f"downloading {season.filename}", flush=True)
    _download(season.url, destination)
    return destination


def _download(url: str, destination: Path) -> None:
    temporary = destination.with_suffix(destination.suffix + ".part")
    last_error: Exception | None = None
    for attempt in range(4):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=180) as response, temporary.open("wb") as handle:
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    handle.write(chunk)
            temporary.replace(destination)
            return
        except urllib.error.HTTPError as exc:
            last_error = exc
            if temporary.exists():
                temporary.unlink()
            if exc.code == 404 or attempt == 3 or exc.code not in {429, 500, 502, 503, 504}:
                break
            time.sleep(2**attempt)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if temporary.exists():
                temporary.unlink()
            if attempt == 3:
                break
            time.sleep(2**attempt)
    raise RuntimeError(f"Download failed for {url}") from last_error


def _read_url(url: str, timeout: int) -> str:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8")


def load_history(
    db_path: Path,
    *,
    cache_dir: Path | None = None,
    seasons: list[int] | None = None,
    refresh: bool = False,
    workers: int = 6,
) -> sqlite3.Connection:
    """Rebuild ``db_path`` from the cached or freshly downloaded season files."""
    cache = cache_dir if cache_dir is not None else db_path.parent / "cache"
    available = discover_season_files()
    if seasons is not None:
        wanted = set(seasons)
        chosen = [item for item in available if item.year in wanted]
        missing = sorted(wanted - {item.year for item in chosen})
        if missing:
            raise RuntimeError(
                "Requested seasons are not in the release: " + ", ".join(str(year) for year in missing)
            )
    else:
        chosen = available
    print(
        f"Loading {len(chosen)} seasons ({chosen[0].year}–{chosen[-1].year}) into {db_path}",
        flush=True,
    )
    paths: dict[int, Path] = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {
            pool.submit(ensure_cached, season, cache, refresh=refresh): season for season in chosen
        }
        for future in as_completed(futures):
            season = futures[future]
            paths[season.year] = future.result()

    db_path.parent.mkdir(parents=True, exist_ok=True)
    partial = db_path.with_suffix(db_path.suffix + ".partial")
    if partial.exists():
        partial.unlink()
    connection = connect(partial)
    try:
        connection.execute("PRAGMA journal_mode = OFF")
        connection.execute("PRAGMA synchronous = OFF")
        create_schema(connection, indexes=False)
        inserted = 0
        skipped_bad = 0
        skipped_season = 0
        skipped_duplicate = 0
        season_types: Counter = Counter()
        excluded_types: Counter = Counter()
        loaded_years: list[int] = []
        with connection:
            for season in chosen:
                parsed = _read_season(paths[season.year])
                before = connection.execute("SELECT COUNT(*) AS n FROM player_games").fetchone()["n"]
                connection.executemany(INSERT_SQL, parsed.rows)
                after = connection.execute("SELECT COUNT(*) AS n FROM player_games").fetchone()["n"]
                added = int(after) - int(before)
                duplicates = len(parsed.rows) - added
                inserted += added
                skipped_duplicate += duplicates
                skipped_bad += parsed.skipped_bad
                skipped_season += parsed.skipped_season_type
                excluded_types.update(parsed.skipped_types or {})
                for row in parsed.rows:
                    season_types[row[6]] += 1
                loaded_years.append(season.year)
                print(
                    f"  {season.filename}: {added:,} player-games"
                    f" ({parsed.skipped_bad} bad, {parsed.skipped_season_type} excluded, {duplicates} duplicate)",
                    flush=True,
                )
                if added == 0:
                    raise RuntimeError(f"{season.filename} inserted no rows")
            create_indexes(connection)
            span = connection.execute(
                """
                SELECT COUNT(*) AS n, MIN(game_date) AS min_date, MAX(game_date) AS max_date,
                       MIN(season) AS min_season, MAX(season) AS max_season
                FROM player_games
                """
            ).fetchone()
            meta = {
                "source_name": "SportsDataverse nba_stats_player_game_logs",
                "source_url": RELEASE_PAGE,
                "attribution": ATTRIBUTION,
                "loaded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "seasons": ",".join(str(year) for year in loaded_years),
                "season_types": ",".join(f"{name}:{count}" for name, count in sorted(season_types.items())),
                "excluded_season_types": ",".join(
                    f"{name}:{count}" for name, count in sorted(excluded_types.items())
                ),
                "row_count": str(span["n"]),
                "min_date": str(span["min_date"]),
                "max_date": str(span["max_date"]),
                "min_season": str(span["min_season"]),
                "max_season": str(span["max_season"]),
                "skipped_bad_rows": str(skipped_bad),
                "skipped_duplicate_rows": str(skipped_duplicate),
                "skipped_season_type_rows": str(skipped_season),
            }
            connection.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?)",
                list(meta.items()),
            )
        connection.close()
        connection = None
        partial.replace(db_path)
    except Exception:
        if connection is not None:
            connection.close()
        if partial.exists():
            partial.unlink()
        raise
    print(
        f"Loaded {inserted:,} player-games into {db_path}.",
        flush=True,
    )
    return connect(db_path, readonly=True)


def _read_season(path: Path) -> ParseStats:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return parse_player_games(handle, path.name)


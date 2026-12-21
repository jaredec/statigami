"""Count earlier matches in the player-game database and choose a claim.

The database is the only authority for a count, a player total, or a date.
``evidence_sentence`` fills those numbers into a fixed template. A later
writer can rephrase the template, and it has to keep the numbers.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from statigami.db import meta_value, require_games
from statigami.notable import (
    ALLOWED_COLUMNS,
    DEFAULT_MAX_PARTS,
    DEFAULT_MAX_PRIOR_GAMES,
    REPORT_FLOORS,
    Fact,
    ScoredCombo,
    Selection,
    combinations,
    facts_for_line,
    line_summary,
    phrase,
    select_combo,
    stat_label,
)


@dataclass(frozen=True)
class PlayerLine:
    player_name: str
    game_date: str
    pts: int
    reb: int
    ast: int
    stl: int
    blk: int
    fg3m: int
    ftm: int
    player_id: int | None = None
    game_id: str | None = None
    team_abbreviation: str | None = None
    matchup: str | None = None
    season_type: str | None = None

    def mapping(self) -> dict[str, int]:
        return {
            "pts": self.pts,
            "reb": self.reb,
            "ast": self.ast,
            "stl": self.stl,
            "blk": self.blk,
            "fg3m": self.fg3m,
            "ftm": self.ftm,
        }


@dataclass(frozen=True)
class History:
    player_games: int
    min_date: str
    max_date: str
    min_season: int
    max_season: int
    attribution: str

    @property
    def span(self) -> str:
        return (
            f"{format_season(self.min_season)} through {format_season(self.max_season)}"
            f" ({self.min_date} through {self.max_date},"
            f" {self.player_games:,} player-games)"
        )


@dataclass(frozen=True)
class CheckResult:
    line: PlayerLine
    facts: tuple[Fact, ...]
    scored: tuple[ScoredCombo, ...]
    selection: Selection
    history: History
    sentence: str | None

    @property
    def flag(self) -> bool:
        return self.selection.chosen is not None


def format_season(end_year: int) -> str:
    """1997 -> 1996-97. Season files are named by the ending year."""
    return f"{end_year - 1}-{end_year % 100:02d}"


def history_summary(connection: sqlite3.Connection) -> History:
    require_games(connection)
    row = connection.execute(
        """
        SELECT COUNT(*) AS n,
               MIN(game_date) AS min_date,
               MAX(game_date) AS max_date,
               MIN(season) AS min_season,
               MAX(season) AS max_season
        FROM player_games
        """
    ).fetchone()
    attribution = meta_value(
        connection,
        "attribution",
        "Data: SportsDataverse (sportsdataverse.org), CC BY 4.0.",
    )
    return History(
        player_games=int(row["n"]),
        min_date=str(row["min_date"]),
        max_date=str(row["max_date"]),
        min_season=int(row["min_season"]),
        max_season=int(row["max_season"]),
        attribution=attribution,
    )


def evidence_sentence(
    spoken: str,
    games: int,
    players: int,
    last_player: str | None,
    last_date: str | None,
    last_detail: str | None,
) -> str:
    """Template sentence. Every number and name comes from a query result."""
    if games == 0:
        return f"No earlier game in this database has {spoken}."
    detail = f" ({last_detail})" if last_detail else ""
    if games == 1 and last_player and last_date:
        return (
            f"1 earlier game in this database has {spoken}: "
            f"{last_player} on {last_date}{detail}."
        )
    player_word = "player" if players == 1 else "players"
    text = (
        f"{games} earlier games by {players} {player_word} "
        f"in this database have {spoken}"
    )
    if last_player and last_date:
        text += f", most recently {last_player} on {last_date}{detail}"
    return text + "."


def check_line(
    connection: sqlite3.Connection,
    line: PlayerLine,
    *,
    max_prior: int = DEFAULT_MAX_PRIOR_GAMES,
    max_parts: int = DEFAULT_MAX_PARTS,
) -> CheckResult:
    """Score short combinations of a line's notable stats against earlier games.

    A historical game counts when its date is strictly before ``line.game_date``.
    Same-calendar-day games are left out: on a replay they are the same night,
    not an earlier occurrence.
    """
    history = history_summary(connection)
    facts = facts_for_line(line.mapping())
    if not facts:
        selection = select_combo((), max_prior=max_prior)
        return CheckResult(
            line=line,
            facts=(),
            scored=(),
            selection=selection,
            history=history,
            sentence=None,
        )
    rows = _candidate_rows(connection, facts, line.game_date)
    scored = tuple(
        _score(combo, rows) for combo in combinations(facts, max_parts=max_parts)
    )
    selection = select_combo(scored, max_prior=max_prior)
    sentence = None
    chosen = selection.chosen
    if chosen is not None:
        sentence = evidence_sentence(
            chosen.phrase,
            chosen.prior_games,
            chosen.prior_players,
            chosen.last_player_name,
            chosen.last_date,
            chosen.last_detail,
        )
    return CheckResult(
        line=line,
        facts=facts,
        scored=scored,
        selection=selection,
        history=history,
        sentence=sentence,
    )


def _candidate_rows(
    connection: sqlite3.Connection, facts: Sequence[Fact], before_date: str
) -> list[sqlite3.Row]:
    clauses: list[str] = []
    params: list[object] = [before_date]
    for fact in facts:
        clause, fact_params = fact.sql()
        clauses.append(clause)
        params.extend(fact_params)
    sql = f"""
        SELECT player_id, player_name, team_abbreviation, game_id, game_date,
               season_type, matchup, pts, reb, ast, stl, blk, fg3m, ftm
        FROM player_games
        WHERE game_date < ?
          AND ({" OR ".join(clauses)})
    """
    return list(connection.execute(sql, params))


def _score(facts: tuple[Fact, ...], rows: Sequence[Mapping[str, Any]]) -> ScoredCombo:
    matched = [row for row in rows if all(fact.matches(row) for fact in facts)]
    players = {row["player_id"] for row in matched}
    last = max(matched, key=lambda row: (row["game_date"], row["game_id"])) if matched else None
    return ScoredCombo(
        facts=facts,
        phrase=phrase(facts),
        prior_games=len(matched),
        prior_players=len(players),
        last_date=str(last["game_date"]) if last is not None else None,
        last_player_name=str(last["player_name"]) if last is not None else None,
        last_detail=_last_detail(last) if last is not None else None,
        last_line=line_summary(last) if last is not None else None,
    )


def _last_detail(row: Mapping[str, Any]) -> str:
    parts: list[str] = []
    matchup = row["matchup"]
    if matchup:
        parts.append(str(matchup))
    if str(row["season_type"]) == "playoffs":
        parts.append("playoffs")
    if row["team_abbreviation"] and not matchup:
        parts.append(str(row["team_abbreviation"]))
    return ", ".join(parts)


def base_rate_table(connection: sqlite3.Connection) -> list[tuple[str, int, int]]:
    """Whole-database counts for the floors. These are not 'earlier than' counts."""
    require_games(connection)
    select_bits = []
    for column, threshold in REPORT_FLOORS:
        if column not in ALLOWED_COLUMNS:
            raise ValueError(column)
        select_bits.append(
            f"SUM(CASE WHEN {column} >= {int(threshold)} THEN 1 ELSE 0 END)"
        )
    sql = "SELECT " + ", ".join(select_bits) + " FROM player_games"
    totals = connection.execute(sql).fetchone()
    rows: list[tuple[str, int, int]] = []
    for index, (column, threshold) in enumerate(REPORT_FLOORS):
        games = int(totals[index])
        players = int(
            connection.execute(
                f"""
                SELECT COUNT(DISTINCT player_id) AS n
                FROM player_games
                WHERE {column} >= ?
                """,
                (threshold,),
            ).fetchone()["n"]
        )
        rows.append((stat_label(column, threshold), games, players))
    shape_sql = {
        "a triple-double (10+ in any 3 of points, rebounds, assists, steals, blocks)": (
            "(pts >= 10) + (reb >= 10) + (ast >= 10) + (stl >= 10) + (blk >= 10) >= 3"
        ),
        "a quadruple-double (10+ in any 4 of those)": (
            "(pts >= 10) + (reb >= 10) + (ast >= 10) + (stl >= 10) + (blk >= 10) >= 4"
        ),
        "a five-by-five (5+ in all five)": (
            "pts >= 5 AND reb >= 5 AND ast >= 5 AND stl >= 5 AND blk >= 5"
        ),
    }
    for label, where in shape_sql.items():
        counted = connection.execute(
            f"SELECT COUNT(*) AS games, COUNT(DISTINCT player_id) AS players FROM player_games WHERE {where}"
        ).fetchone()
        rows.append((label, int(counted["games"]), int(counted["players"])))
    return rows


def format_text(result: CheckResult) -> str:
    line = result.line
    where = [bit for bit in (line.team_abbreviation, line.matchup, line.season_type) if bit]
    suffix = f" ({', '.join(where)})" if where else ""
    lines = [
        f"{line.player_name} on {line.game_date}{suffix}",
        f"Line: {line_summary(line.mapping())}",
        "",
    ]
    if result.facts:
        lines.append("Notable: " + "; ".join(fact.label for fact in result.facts))
    else:
        lines.append("Notable: none")
    lines.append("")
    chosen = result.selection.chosen
    if chosen is None:
        lines.append("SKIP")
        lines.append(result.selection.skipped_reason or "Ordinary line.")
    else:
        lines.append("FLAG")
        lines.append(chosen.phrase)
        lines.append(f"earlier games: {chosen.prior_games}")
        lines.append(f"earlier players: {chosen.prior_players}")
        if chosen.last_date and chosen.last_player_name:
            recent = f"{chosen.last_player_name} on {chosen.last_date}"
            if chosen.last_line:
                recent += f" ({chosen.last_line})"
            if chosen.last_detail:
                recent += f" [{chosen.last_detail}]"
            lines.append(f"most recent earlier game: {recent}")
        else:
            lines.append("most recent earlier game: none")
        lines.append(f"sentence: {result.sentence}")
    lines.append("")
    lines.append(f"History: {result.history.span}.")
    lines.append(f"Counted games before {line.game_date} only.")
    lines.append(result.history.attribution)
    audit = _audit_lines(result)
    if audit:
        lines.append("")
        lines.extend(audit)
    return "\n".join(lines)


def _counted(amount: int, singular: str, plural: str) -> str:
    return f"{amount} {singular if amount == 1 else plural}"


def _audit_lines(result: CheckResult) -> list[str]:
    chosen = result.selection.chosen
    rows: list[str] = []
    for combo in result.selection.kept:
        if chosen is not None and combo.phrase == chosen.phrase and combo.prior_games == chosen.prior_games:
            continue
        rows.append(
            f"  also under the cutoff: {combo.phrase} — "
            f"{_counted(combo.prior_games, 'earlier game', 'earlier games')}, "
            f"{_counted(combo.prior_players, 'player', 'players')}"
        )
    for combo, reason in result.selection.dominated:
        rows.append(f"  dropped: {combo.phrase} — {combo.prior_games} earlier games; {reason}")
    if result.selection.ordinary:
        rarest = result.selection.ordinary[0]
        extra = len(result.selection.ordinary)
        rows.append(
            f"  over cutoff: {extra} combination{'s' if extra != 1 else ''}, "
            f"least common \"{rarest.phrase}\" with {rarest.prior_games} earlier games"
        )
    if not rows:
        return []
    return ["Other combinations:"] + rows


def result_to_json(result: CheckResult) -> dict[str, Any]:
    """Machine-readable claim. ``claim`` is the only rarity result a writer may use."""
    chosen = result.selection.chosen
    claim = None
    if chosen is not None:
        claim = {
            "phrase": chosen.phrase,
            "prior_games": chosen.prior_games,
            "prior_players": chosen.prior_players,
            "last_date": chosen.last_date,
            "last_player_name": chosen.last_player_name,
            "last_detail": chosen.last_detail,
            "last_line": chosen.last_line,
            "sentence": result.sentence,
            "thresholds": [_fact_json(fact) for fact in chosen.facts],
        }
    return {
        "flag": result.flag,
        "player_name": result.line.player_name,
        "game_date": result.line.game_date,
        "line": result.line.mapping(),
        "notable": [_fact_json(fact) for fact in result.facts],
        "claim": claim,
        "skipped_reason": result.selection.skipped_reason,
        "history": {
            "player_games": result.history.player_games,
            "min_date": result.history.min_date,
            "max_date": result.history.max_date,
            "min_season": format_season(result.history.min_season),
            "max_season": format_season(result.history.max_season),
            "counted_before": result.line.game_date,
            "attribution": result.history.attribution,
        },
        "audit": _audit_json(result),
    }


def _fact_json(fact: Fact) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "key": fact.key,
        "at_least": fact.threshold,
        "label": fact.label,
    }
    if fact.column:
        payload["stat"] = fact.column
    if fact.shape:
        payload["shape"] = fact.shape
        payload["categories"] = list(fact.columns)
    return payload


def _status(result: CheckResult, combo: ScoredCombo) -> str:
    chosen = result.selection.chosen
    if (
        chosen is not None
        and combo.facts == chosen.facts
        and combo.prior_games == chosen.prior_games
    ):
        return "chosen"
    dominated = {item.facts for item, _reason in result.selection.dominated}
    if combo.facts in dominated:
        return "dropped"
    ordinary = {item.facts for item in result.selection.ordinary}
    if combo.facts in ordinary:
        return "over_cutoff"
    return "eligible"


def _audit_json(result: CheckResult) -> list[dict[str, Any]]:
    payload = []
    for combo in sorted(result.scored, key=lambda item: (item.prior_games, item.parts, item.phrase)):
        payload.append(
            {
                "phrase": combo.phrase,
                "prior_games": combo.prior_games,
                "prior_players": combo.prior_players,
                "last_date": combo.last_date,
                "last_player_name": combo.last_player_name,
                "status": _status(result, combo),
            }
        )
    return payload


def format_json(result: CheckResult) -> str:
    return json.dumps(result_to_json(result), indent=2)


def parse_line(payload: Mapping[str, Any]) -> PlayerLine:
    required = ("player_name", "game_date", "pts", "reb", "ast", "stl", "blk", "fg3m", "ftm")
    missing = [key for key in required if key not in payload]
    if missing:
        raise ValueError("Line JSON is missing: " + ", ".join(missing))
    name = payload["player_name"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("player_name must be a non-empty string")
    game_date = payload["game_date"]
    if not isinstance(game_date, str) or len(game_date) != 10 or game_date[4] != "-" or game_date[7] != "-":
        raise ValueError("game_date must be YYYY-MM-DD")
    # Reject impossible dates without importing a heavier parser path for the digits.
    year, month, day = game_date.split("-")
    if not (year.isdigit() and month.isdigit() and day.isdigit()):
        raise ValueError("game_date must be YYYY-MM-DD")
    if not (1 <= int(month) <= 12 and 1 <= int(day) <= 31):
        raise ValueError("game_date must be YYYY-MM-DD")
    stats = {
        key: _require_count(payload[key], key)
        for key in ("pts", "reb", "ast", "stl", "blk", "fg3m", "ftm")
    }
    player_id = payload.get("player_id")
    if player_id is not None:
        player_id = _require_count(player_id, "player_id")
    game_id = payload.get("game_id")
    if game_id is not None and (not isinstance(game_id, str) or not game_id.strip()):
        raise ValueError("game_id must be a string when it is present")
    return PlayerLine(
        player_name=name.strip(),
        game_date=game_date,
        player_id=player_id,
        game_id=game_id.strip() if isinstance(game_id, str) else None,
        team_abbreviation=_optional_text(payload.get("team_abbreviation")),
        matchup=_optional_text(payload.get("matchup")),
        season_type=_optional_text(payload.get("season_type")),
        **stats,
    )


def _require_count(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Optional text fields must be strings")
    text = value.strip()
    return text or None


def line_from_row(row: Mapping[str, Any]) -> PlayerLine:
    return PlayerLine(
        player_name=str(row["player_name"]),
        game_date=str(row["game_date"]),
        pts=int(row["pts"]),
        reb=int(row["reb"]),
        ast=int(row["ast"]),
        stl=int(row["stl"]),
        blk=int(row["blk"]),
        fg3m=int(row["fg3m"]),
        ftm=int(row["ftm"]),
        player_id=int(row["player_id"]) if row["player_id"] is not None else None,
        game_id=str(row["game_id"]) if row["game_id"] is not None else None,
        team_abbreviation=str(row["team_abbreviation"]) if row["team_abbreviation"] else None,
        matchup=str(row["matchup"]) if row["matchup"] else None,
        season_type=str(row["season_type"]) if row["season_type"] else None,
    )


def load_line_from_db(
    connection: sqlite3.Connection,
    *,
    player_name: str | None = None,
    game_date: str | None = None,
    player_id: int | None = None,
    game_id: str | None = None,
) -> PlayerLine:
    """Load one stored player-game. Refuses to guess when several rows match."""
    require_games(connection)
    if player_id is not None and game_id is not None:
        row = connection.execute(
            "SELECT * FROM player_games WHERE player_id = ? AND game_id = ?",
            (player_id, game_id),
        ).fetchone()
        if row is None:
            raise ValueError(f"No player-game for player_id {player_id} and game_id {game_id}")
        return line_from_row(row)
    if not player_name or not game_date:
        raise ValueError("Pass --json, or --player-id with --game-id, or --player-name with --date")
    ids = connection.execute(
        """
        SELECT DISTINCT player_id, player_name
        FROM player_games
        WHERE player_name = ? COLLATE NOCASE
        ORDER BY player_id
        """,
        (player_name,),
    ).fetchall()
    if not ids:
        raise ValueError(f"No player named {player_name!r} in the database")
    if len(ids) > 1:
        listed = ", ".join(f"{item['player_id']} {item['player_name']}" for item in ids)
        raise ValueError(f"More than one player matches {player_name!r}: {listed}")
    rows = connection.execute(
        """
        SELECT * FROM player_games
        WHERE player_id = ? AND game_date = ?
        ORDER BY game_id
        """,
        (int(ids[0]["player_id"]), game_date),
    ).fetchall()
    if not rows:
        raise ValueError(f"No game for {ids[0]['player_name']} on {game_date}")
    if len(rows) > 1:
        listed = ", ".join(str(item["game_id"]) for item in rows)
        raise ValueError(f"More than one game on {game_date}. Pass --game-id. Candidates: {listed}")
    return line_from_row(rows[0])

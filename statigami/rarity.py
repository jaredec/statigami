"""Count earlier matches in the player-game database and choose a claim.

The database is the only authority for a count, a player total, or a date.
``evidence_sentence`` fills those numbers into a fixed template. A later
writer can rephrase the template, and it has to keep the numbers.
"""

from __future__ import annotations

import itertools
import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from statigami.coverage import PLAY_BY_PLAY_NOTE, Scope, format_season, scope_for
from statigami.db import column_names, meta_value, open_history, require_games
from statigami.notable import (
    ALLOWED_COLUMNS,
    DEFAULT_MAX_PARTS,
    DEFAULT_MAX_PRIOR_GAMES,
    DOUBLE_FIGURE_HITS,
    REPORT_FLOORS,
    Fact,
    ScoredCombo,
    Selection,
    combinations,
    COUNTING_SPECS,
    SPAN_LENGTHS,
    SPAN_PER_GAME,
    SPAN_STATS,
    combined_fact,
    facts_for_line,
    led_fact,
    line_summary,
    mark_stale,
    month_fact,
    phrase,
    return_facts,
    round_mark,
    select_combo,
    stat_label,
    streak_fact,
    teammate_fact,
    window_fact,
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
    tip_time: str | None = None
    fgm: int | None = None
    fga: int | None = None
    fta: int | None = None
    tov: int | None = None
    pf: int | None = None
    minutes: int | None = None
    plus_minus: int | None = None
    oreb: int | None = None
    dreb: int | None = None
    season: int | None = None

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

    def box_score(self) -> dict[str, object]:
        """Counting line plus optional makes and attempts. Missing shots stay missing."""
        values: dict[str, object] = dict(self.mapping())
        values["fgm"] = self.fgm
        values["fga"] = self.fga
        values["fta"] = self.fta
        values["tov"] = self.tov
        values["pf"] = self.pf
        values["min"] = self.minutes
        values["plus_minus"] = self.plus_minus
        values["oreb"] = self.oreb
        values["dreb"] = self.dreb
        return values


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
class SameDay:
    """How games on the live line's date were treated. The check never blocks on this."""

    mode: str
    tip_time: str | None
    note: str


@dataclass(frozen=True)
class CheckResult:
    line: PlayerLine
    facts: tuple[Fact, ...]
    scored: tuple[ScoredCombo, ...]
    selection: Selection
    history: History
    sentence: str | None
    same_day: SameDay
    scope: Scope | None = None

    @property
    def flag(self) -> bool:
        return self.selection.chosen is not None

    @property
    def decision(self) -> str:
        return "FLAG" if self.flag else "SKIP"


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
    if "source" in column_names(connection):
        default_attribution = (
            "Rows in this file. Sources are labeled nbastats, kaggle, and nba_stats. "
            "Counts are this file only."
        )
    else:
        default_attribution = "Data: SportsDataverse (sportsdataverse.org), CC BY 4.0."
    attribution = meta_value(connection, "attribution", default_attribution)
    return History(
        player_games=int(row["n"]),
        min_date=_date_text(row["min_date"]),
        max_date=_date_text(row["max_date"]),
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
    scope_label: str | None = None,
) -> str:
    """Template sentence. Every number and name comes from a query result."""
    where = "in this database"
    if scope_label and scope_label != "in this database":
        where = f"in this database {scope_label}"
    if games == 0:
        return f"No earlier game {where} has {spoken}."
    detail = f" ({last_detail})" if last_detail else ""
    if games == 1 and last_player and last_date:
        return (
            f"1 earlier game {where} has {spoken}: "
            f"{last_player} on {last_date}{detail}."
        )
    player_word = "player" if players == 1 else "players"
    text = (
        f"{games} earlier games by {players} {player_word} "
        f"{where} have {spoken}"
    )
    if last_player and last_date:
        text += f", most recently {last_player} on {last_date}{detail}"
    return text + "."


def check_live_line(
    history: str | Path | sqlite3.Connection | Any,
    line: PlayerLine | Mapping[str, Any],
    *,
    max_prior: int = DEFAULT_MAX_PRIOR_GAMES,
    max_parts: int = DEFAULT_MAX_PARTS,
    same_day_tips: Mapping[str, str] | None = None,
) -> CheckResult:
    """Decide FLAG or SKIP for one live player line.

    ``history`` is an open connection or a path to a SQLite or DuckDB
    ``player_games`` file. The historical rows decide the claim. Nothing here
    posts, polls a game feed, or asks a model whether the line is rare.

    Pass ``tip_time`` on the line (``HH:MM`` or ``HH:MM:SS``, one shared clock)
    to count same-day games that tipped earlier. Without it, only games before
    ``game_date`` count, and the result says so. ``same_day_tips`` maps a
    ``game_id`` to that game's tip when the history file has no tip column.
    """
    parsed = line if isinstance(line, PlayerLine) else parse_line(line)
    if parsed.tip_time:
        parsed = replace(parsed, tip_time=normalize_tip_time(parsed.tip_time))
    if isinstance(history, (str, Path)):
        connection = open_history(history)
        try:
            return check_line(
                connection,
                parsed,
                max_prior=max_prior,
                max_parts=max_parts,
                same_day_tips=same_day_tips,
            )
        finally:
            connection.close()
    return check_line(
        history,
        parsed,
        max_prior=max_prior,
        max_parts=max_parts,
        same_day_tips=same_day_tips,
    )


def check_line(
    connection: Any,
    line: PlayerLine,
    *,
    max_prior: int = DEFAULT_MAX_PRIOR_GAMES,
    max_parts: int = DEFAULT_MAX_PARTS,
    same_day_tips: Mapping[str, str] | None = None,
) -> CheckResult:
    """Score short combinations of a line's notable stats against earlier games.

    Games strictly before ``line.game_date`` count. Same-day games count only
    when a tip time shows they started earlier. A missing historical stat is
    not zero, and a patchy stat narrows the scope instead of saying "in NBA
    history."
    """
    history = history_summary(connection)
    same_day, include_same_day = _same_day_plan(connection, line, same_day_tips)
    earlier_ids = _earlier_same_day_ids(connection, line, include_same_day, same_day_tips)
    facts = _facts_for_checked_line(connection, line, earlier_ids)
    if not facts:
        selection = select_combo((), max_prior=max_prior)
        return CheckResult(
            line=line,
            facts=(),
            scored=(),
            selection=selection,
            history=history,
            sentence=None,
            same_day=same_day,
            scope=None,
        )
    return_cache: dict[int, list[dict[str, Any]]] = {}
    scored = tuple(
        _score_combo(
            connection,
            combo,
            line,
            history.min_season,
            include_same_day=include_same_day,
            same_day_tips=same_day_tips,
            earlier_ids=earlier_ids,
            return_cache=return_cache,
        )
        for combo in combinations(facts, max_parts=max_parts)
    )
    selection = select_combo(scored, max_prior=max_prior)
    sentence = None
    scope = None
    chosen = selection.chosen
    if chosen is not None:
        scope = scope_for(_columns_used(chosen.facts), min_season=history.min_season)
        sentence = evidence_sentence(
            chosen.phrase,
            chosen.prior_games,
            chosen.prior_players,
            chosen.last_player_name,
            chosen.last_date,
            chosen.last_detail,
            scope.label,
        )
    return CheckResult(
        line=line,
        facts=facts,
        scored=scored,
        selection=selection,
        history=history,
        sentence=sentence,
        same_day=same_day,
        scope=scope,
    )


def _facts_for_checked_line(
    connection: Any, line: PlayerLine, earlier_ids: Sequence[str]
) -> tuple[Fact, ...]:
    found = list(facts_for_line(line.box_score()))
    missed = _live_missed_games(connection, line, earlier_ids)
    if missed is not None:
        found.extend(return_facts(line.pts, missed))
    found.extend(_window_facts(connection, line, earlier_ids))
    found.extend(_streak_facts(connection, line, earlier_ids))
    found.extend(_month_facts(connection, line, earlier_ids))
    found.extend(_teammate_facts(connection, line))
    found.extend(_led_facts(connection, line))
    names = column_names(connection)
    found = [fact for fact in found if _fact_columns_exist(fact, names)]
    return tuple(sorted(found, key=lambda fact: (fact.order, fact.key)))


def _fact_columns_exist(fact: Fact, names: set[str]) -> bool:
    used: list[str] = []
    if fact.column:
        used.append(fact.column)
    if fact.attempt_column:
        used.append(fact.attempt_column)
    used.extend(fact.columns)
    return all(column == "absence" or column in names for column in used)


_SIMPLE = frozenset({"stat", "low", "rate", "all"})
_BOX = (
    "player_id", "player_name", "team_abbreviation", "game_id", "game_date",
    "season", "season_type", "matchup", "min", "pts", "reb", "ast", "stl",
    "blk", "fg3m", "ftm", "fgm", "fga", "fta", "tov", "pf", "plus_minus",
)


def _score_combo(
    connection: Any,
    combo: tuple[Fact, ...],
    line: PlayerLine,
    min_season: int,
    *,
    include_same_day: bool,
    same_day_tips: Mapping[str, str] | None,
    earlier_ids: Sequence[str] = (),
    return_cache: dict[int, list[dict[str, Any]]] | None = None,
) -> ScoredCombo:
    scope = scope_for(_columns_used(combo), min_season=min_season)
    kinds = {fact.kind for fact in combo}
    if kinds <= _SIMPLE:
        return _score_table_combo(
            connection, combo, line, scope, include_same_day, same_day_tips, earlier_ids
        )
    if "return" in kinds and kinds <= _SIMPLE | {"return"}:
        return _score_return_combo(
            connection, combo, line, scope, earlier_ids, return_cache
        )
    if len(combo) == 1:
        return _score_special(
            connection, combo[0], line, scope, earlier_ids
        )
    return _empty_score(combo, scope, line)


def _score_table_combo(
    connection: Any,
    combo: tuple[Fact, ...],
    line: PlayerLine,
    scope: Scope,
    include_same_day: bool,
    same_day_tips: Mapping[str, str] | None,
    earlier_ids: Sequence[str],
) -> ScoredCombo:
    names = column_names(connection)
    date_sql, date_params = _history_date_sql(line, earlier_ids)
    fact_sql, fact_params = _fact_sql(combo)
    scope_sql, scope_params = _scope_sql(scope)
    where = " AND ".join(part for part in (date_sql, scope_sql, fact_sql) if part)
    params = [*date_params, *scope_params, *fact_params]
    counted = connection.execute(
        f"SELECT COUNT(*) AS games, COUNT(DISTINCT player_id) AS players FROM player_games WHERE {where}",
        params,
    ).fetchone()
    games = int(counted["games"]) if counted else 0
    players = int(counted["players"]) if counted else 0
    last = None
    season_counts: tuple[tuple[int, int], ...] = ()
    if games:
        selected = [column for column in _BOX if column in names]
        if "tip_time" in names and "tip_time" not in selected:
            selected.append("tip_time")
        order = "game_date DESC, game_id DESC"
        if "tip_time" in names:
            order = "game_date DESC, tip_time DESC, game_id DESC"
        last = _as_dict(
            connection.execute(
                f"""
                SELECT {", ".join(selected)}
                FROM player_games
                WHERE {where}
                ORDER BY {order}
                LIMIT 1
                """,
                params,
            ).fetchone()
        )
        same_day_last = _latest_same_day_match(
            connection, selected, fact_sql, fact_params, scope_sql, scope_params,
            line, earlier_ids, same_day_tips,
        )
        if same_day_last is not None:
            last = same_day_last
        grouped = connection.execute(
            f"SELECT season, COUNT(*) AS n FROM player_games WHERE {where} GROUP BY season",
            params,
        ).fetchall()
        season_counts = tuple(
            (int(row["season"]), int(row["n"]))
            for row in grouped
            if row["season"] is not None
        )
    return _pack(combo, games, players, last, None, line, scope, season_counts=season_counts)


def _score_return_combo(
    connection: Any,
    combo: tuple[Fact, ...],
    line: PlayerLine,
    scope: Scope,
    earlier_ids: Sequence[str],
    return_cache: dict[int, list[dict[str, Any]]] | None = None,
) -> ScoredCombo:
    absence = next(fact for fact in combo if fact.kind == "return")
    others = tuple(fact for fact in combo if fact.kind != "return")
    rows = _return_rows(connection, absence.threshold, line, earlier_ids, return_cache)
    matched = []
    for row in rows:
        if int(row["missed"]) < absence.missed_games:
            continue
        if scope.since_season is not None:
            season = row.get("season")
            if season is None or int(season) < scope.since_season:
                continue
        if others and not all(fact.matches(row) for fact in others):
            continue
        if _is_this_appearance(row, line):
            continue
        matched.append(row)
    last = max(matched, key=_recency_key) if matched else None
    seasons = tuple(int(row["season"]) for row in matched if row.get("season") is not None)
    players = {row["player_id"] for row in matched}
    return _pack(combo, len(matched), len(players), last, seasons, line, scope)


def _score_special(
    connection: Any,
    fact: Fact,
    line: PlayerLine,
    scope: Scope,
    earlier_ids: Sequence[str],
) -> ScoredCombo:
    combo = (fact,)
    if fact.kind == "window":
        return _score_window(connection, fact, line, scope, earlier_ids)
    if fact.kind == "streak":
        return _score_streak(connection, fact, line, scope, earlier_ids)
    if fact.kind == "month":
        return _score_month(connection, fact, line, scope, earlier_ids)
    if fact.kind == "teammates":
        return _score_teammates(connection, fact, line, scope, earlier_ids)
    if fact.kind == "combined":
        return _score_combined(connection, fact, line, scope, earlier_ids)
    if fact.kind == "led":
        return _score_led(connection, fact, line, scope, earlier_ids)
    return _empty_score(combo, scope, line)


def _empty_score(combo: tuple[Fact, ...], scope: Scope, line: PlayerLine) -> ScoredCombo:
    return _pack(combo, 0, 0, None, (), line, scope)


def _pack(
    combo: tuple[Fact, ...],
    games: int,
    players: int,
    last: Mapping[str, Any] | None,
    seasons: tuple[int, ...] | None,
    line: PlayerLine,
    scope: Scope,
    season_counts: tuple[tuple[int, int], ...] | None = None,
) -> ScoredCombo:
    last_date = _date_text(last["game_date"]) if last is not None else None
    last_line = None
    if last is not None and all(
        key in last for key in ("pts", "reb", "ast", "stl", "blk", "fg3m", "ftm")
    ):
        last_line = line_summary(last)
    return ScoredCombo(
        facts=combo,
        phrase=phrase(combo),
        prior_games=games,
        prior_players=players,
        last_date=last_date,
        last_player_name=str(last["player_name"]) if last is not None else None,
        last_detail=_last_detail(last) if last is not None else None,
        last_line=last_line,
        stale=mark_stale(last_date, line.game_date),
        scope_since=scope.since_season,
        match_seasons=seasons,
        season_counts=season_counts,
    )


def _latest_same_day_match(
    connection: Any,
    selected: list[str],
    fact_sql: str,
    fact_params: list[object],
    scope_sql: str,
    scope_params: list[object],
    line: PlayerLine,
    earlier_ids: Sequence[str],
    same_day_tips: Mapping[str, str] | None,
) -> dict[str, Any] | None:
    """The latest same-day game that tipped before this line, if one matches.

    ``earlier_ids`` is already filtered with normalized tip times, so the
    comparison does not depend on how the stored text is padded.
    """
    if not earlier_ids or not line.tip_time:
        return None
    marks = ", ".join("?" for _ in earlier_ids)
    where = " AND ".join(
        part
        for part in (f"game_date = ? AND game_id IN ({marks})", scope_sql, fact_sql)
        if part
    )
    params: list[object] = [line.game_date, *earlier_ids, *scope_params, *fact_params]
    rows = _mapping_rows(
        connection.execute(
            f"SELECT {', '.join(selected)} FROM player_games WHERE {where}",
            params,
        )
    )
    if not rows:
        return None
    tips = _normalize_tip_map(same_day_tips)

    def _tip_of(row: Mapping[str, Any]) -> str:
        stored = row.get("tip_time")
        if stored not in (None, ""):
            try:
                return normalize_tip_time(stored)
            except ValueError:
                return ""
        return tips.get(str(row.get("game_id")), "")

    return max(rows, key=lambda row: (_tip_of(row), str(row.get("game_id") or "")))


def _history_date_sql(line: PlayerLine, earlier_ids: Sequence[str]) -> tuple[str, list[object]]:
    """Games before this date, plus same-day games already known to have tipped earlier."""
    if earlier_ids:
        marks = ", ".join("?" for _ in earlier_ids)
        clause = f"(game_date < ? OR game_id IN ({marks}))"
        params: list[object] = [line.game_date, *earlier_ids]
    else:
        clause, params = "game_date < ?", [line.game_date]
    if line.player_id is not None and line.game_id:
        clause = f"{clause} AND NOT (player_id = ? AND game_id = ?)"
        params.extend([line.player_id, line.game_id])
    return clause, params


def _earlier_same_day_ids(
    connection: Any,
    line: PlayerLine,
    include_same_day: bool,
    same_day_tips: Mapping[str, str] | None,
) -> list[str]:
    """Game ids on this date whose tip is strictly earlier. Times are normalized first."""
    if not include_same_day or not line.tip_time:
        return []
    names = column_names(connection)
    tips = _normalize_tip_map(same_day_tips)
    if "tip_time" not in names and not tips:
        return []
    selected = ["game_id", "player_id"]
    if "tip_time" in names:
        selected.append("tip_time")
    rows = _mapping_rows(
        connection.execute(
            f"SELECT {', '.join(selected)} FROM player_games WHERE game_date = ?",
            (line.game_date,),
        )
    )
    kept: list[str] = []
    for row in rows:
        game_id = row.get("game_id")
        if game_id is None:
            continue
        if line.game_id and str(game_id) == line.game_id:
            continue
        tip = None
        stored = row.get("tip_time")
        if stored not in (None, ""):
            try:
                tip = normalize_tip_time(stored)
            except ValueError:
                tip = None
        if tip is None:
            tip = tips.get(str(game_id))
        if tip and tip < line.tip_time:
            kept.append(str(game_id))
    return kept


def _is_this_appearance(row: Mapping[str, Any], line: PlayerLine) -> bool:
    if line.player_id is None or row.get("player_id") is None:
        return False
    if int(row["player_id"]) != int(line.player_id):
        return False
    if _date_text(row["game_date"]) != line.game_date:
        return False
    if line.game_id:
        return str(row.get("game_id")) == line.game_id
    return True


def _scope_sql(scope: Scope) -> tuple[str, list[object]]:
    if scope.since_season is None:
        return "", []
    return "season >= ?", [scope.since_season]


def _fact_sql(facts: Sequence[Fact]) -> tuple[str, list[object]]:
    clauses: list[str] = []
    params: list[object] = []
    for fact in facts:
        clause, fact_params = fact.sql()
        clauses.append(f"({clause})")
        params.extend(fact_params)
    return " AND ".join(clauses), params


def _previous_games(
    connection: Any, line: PlayerLine, limit: int, earlier_ids: Sequence[str] = ()
) -> list[dict[str, Any]]:
    if line.player_id is None or limit < 1:
        return []
    names = column_names(connection)
    selected = [column for column in _BOX if column in names]
    if "tip_time" in names and "tip_time" not in selected:
        selected.append("tip_time")
    date_sql, date_params = _history_date_sql(line, earlier_ids)
    rows = _mapping_rows(
        connection.execute(
            f"""
            SELECT {", ".join(selected)}
            FROM player_games
            WHERE player_id = ? AND {date_sql}
            ORDER BY game_date DESC, game_id DESC
            LIMIT ?
            """,
            (line.player_id, *date_params, limit),
        )
    )
    return rows


def _stat_from_line(line: PlayerLine, column: str) -> int | None:
    box = line.box_score()
    value = box.get(column)
    if value is None:
        return None
    return int(value)


def _window_facts(connection: Any, line: PlayerLine, earlier_ids: Sequence[str] = ()) -> list[Fact]:
    if line.player_id is None:
        return []
    previous = list(reversed(_previous_games(connection, line, max(SPAN_LENGTHS) - 1, earlier_ids)))
    current = {column: _stat_from_line(line, column) for column in SPAN_STATS}
    games = [*previous, current]
    facts: list[Fact] = []
    for length in SPAN_LENGTHS:
        if len(games) < length:
            continue
        window = games[-length:]
        included: list[tuple[str, int]] = []
        for column in SPAN_STATS:
            if any(game.get(column) is None for game in window):
                continue
            total = sum(int(game[column]) for game in window)
            if total >= SPAN_PER_GAME[column] * length:
                included.append((column, total))
        for column, total in included:
            facts.append(window_fact((column,), (total,), length))
        if len(included) >= 2:
            columns, totals = zip(*included)
            facts.append(window_fact(columns, totals, length))
    return facts


def _streak_facts(connection: Any, line: PlayerLine, earlier_ids: Sequence[str] = ()) -> list[Fact]:
    if line.player_id is None:
        return []
    marks = _line_marks(line)
    if not marks:
        return []
    previous = _previous_games(connection, line, 20, earlier_ids)
    facts: list[Fact] = []
    upper = min(3, len(marks))
    for size in range(1, upper + 1):
        for subset in itertools.combinations(marks, size):
            length = 1
            for game in previous:
                if all(_recorded_at_least(game, column, threshold) for column, threshold in subset):
                    length += 1
                else:
                    break
            if length >= 2:
                columns, thresholds = zip(*subset)
                facts.append(streak_fact(columns, thresholds, length))
    return facts


def _line_marks(line: PlayerLine) -> list[tuple[str, int]]:
    marks: list[tuple[str, int]] = []
    box = line.box_score()
    for column, (floor, step, _low) in COUNTING_SPECS.items():
        if column not in SPAN_STATS or box.get(column) is None:
            continue
        rung = round_mark(int(box[column]), floor, step)
        if rung is not None:
            marks.append((column, rung))
    return marks


def _recorded_at_least(row: Mapping[str, Any], column: str, threshold: int) -> bool:
    value = row.get(column)
    if value is None:
        return False
    return int(value) >= threshold


def _month_facts(connection: Any, line: PlayerLine, earlier_ids: Sequence[str] = ()) -> list[Fact]:
    if line.player_id is None:
        return []
    month = line.game_date[:7]
    names = column_names(connection)
    selected = [column for column in SPAN_STATS if column in names]
    if not selected:
        return []
    date_sql, date_params = _history_date_sql(line, earlier_ids)
    rows = _mapping_rows(
        connection.execute(
            f"""
            SELECT {", ".join(selected)}
            FROM player_games
            WHERE player_id = ? AND {date_sql} AND substr(game_date, 1, 7) = ?
            """,
            (line.player_id, *date_params, month),
        )
    )
    totals: dict[str, int] = {}
    current = {column: _stat_from_line(line, column) for column in selected}
    for column in selected:
        if current[column] is None or any(row.get(column) is None for row in rows):
            continue
        totals[column] = sum(int(row[column]) for row in rows) + int(current[column])
    included = [
        (column, total)
        for column, total in totals.items()
        if total >= SPAN_PER_GAME[column] * 12
    ]
    facts: list[Fact] = []
    for column, total in included:
        facts.append(month_fact((column,), (total,)))
    if len(included) >= 2:
        columns, values = zip(*included)
        facts.append(month_fact(columns, values))
    return facts


def _teammate_facts(connection: Any, line: PlayerLine) -> list[Fact]:
    if line.player_id is None or not line.game_id or not line.team_abbreviation:
        return []
    names = column_names(connection)
    selected = [column for column in _BOX if column in names]
    rows = _mapping_rows(
        connection.execute(
            f"""
            SELECT {", ".join(selected)}
            FROM player_games
            WHERE game_id = ? AND team_abbreviation = ?
            """,
            (line.game_id, line.team_abbreviation),
        )
    )
    others = [
        row for row in rows
        if row.get("player_id") is not None and int(row["player_id"]) != int(line.player_id)
    ]
    facts: list[Fact] = []
    seen: set[tuple[object, ...]] = set()
    for teammate in others:
        for fact in _facts_with_teammate(line, teammate):
            if fact.key in seen:
                continue
            seen.add(fact.key)
            facts.append(fact)
    return facts


def _facts_with_teammate(line: PlayerLine, teammate: Mapping[str, Any]) -> list[Fact]:
    facts: list[Fact] = []
    shared = _shared_marks(line, teammate)
    for column, threshold in shared:
        facts.append(teammate_fact((column,), (threshold,)))
    if len(shared) >= 2:
        columns, thresholds = zip(*shared)
        facts.append(teammate_fact(columns, thresholds))
    combined = _combined_marks(line, teammate)
    for column, threshold in combined:
        facts.append(combined_fact((column,), (threshold,)))
    if len(combined) >= 2:
        columns, thresholds = zip(*combined)
        facts.append(combined_fact(columns, thresholds))
    return facts


def _shared_marks(line: PlayerLine, teammate: Mapping[str, Any]) -> list[tuple[str, int]]:
    shared: list[tuple[str, int]] = []
    for column, (floor, step, _low) in COUNTING_SPECS.items():
        ours = _stat_from_line(line, column)
        theirs = teammate.get(column)
        if ours is None or theirs is None:
            continue
        rung = round_mark(min(ours, int(theirs)), floor, step)
        if rung is not None:
            shared.append((column, rung))
    return shared


_COMBINED_FLOOR = {"pts": 40, "fg3m": 6, "reb": 10, "ast": 8, "ftm": 10, "stl": 4, "blk": 4}


def _combined_marks(line: PlayerLine, teammate: Mapping[str, Any]) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for column, floor in _COMBINED_FLOOR.items():
        ours = _stat_from_line(line, column)
        theirs = teammate.get(column)
        if ours is None or theirs is None:
            continue
        total = ours + int(theirs)
        if total >= floor:
            found.append((column, total))
    return found


_LED_COLUMNS = ("pts", "reb", "ast", "stl", "fg3m", "ftm")


def _led_facts(connection: Any, line: PlayerLine) -> list[Fact]:
    if line.player_id is None or not line.game_id:
        return []
    names = column_names(connection)
    selected = [column for column in ("player_id", *_LED_COLUMNS) if column in names or column == "player_id"]
    rows = _mapping_rows(
        connection.execute(
            f"SELECT {', '.join(selected)} FROM player_games WHERE game_id = ?",
            (line.game_id,),
        )
    )
    others = [
        row for row in rows
        if row.get("player_id") is not None and int(row["player_id"]) != int(line.player_id)
    ]
    if not others:
        return []
    led: list[str] = []
    for column in _LED_COLUMNS:
        ours = _stat_from_line(line, column)
        if ours is None:
            continue
        if any(row.get(column) is None for row in others):
            continue
        if all(int(row[column]) < ours for row in others):
            led.append(column)
    if len(led) < 4:
        return []
    return [led_fact(led)]


def _score_window(
    connection: Any, fact: Fact, line: PlayerLine, scope: Scope, earlier_ids: Sequence[str]
) -> ScoredCombo:
    sums = ", ".join(
        f"SUM(p.{column}) AS {column}" for column in fact.columns
    )
    having = " AND ".join(
        f"SUM(p.{column}) >= ?" for column in fact.columns
    )
    complete = " AND ".join(
        f"COUNT(p.{column}) = COUNT(*)" for column in fact.columns
    )
    scope_sql, scope_params = _scope_sql(scope)
    scope_bit = f"AND {scope_sql}" if scope_sql else ""
    date_sql, date_params = _history_date_sql(line, earlier_ids)
    sql = f"""
        WITH seq AS (
            SELECT player_id, player_name, game_id, game_date, season,
                   {", ".join(fact.columns)},
                   ROW_NUMBER() OVER (
                       PARTITION BY player_id ORDER BY game_date, game_id
                   ) AS rn
            FROM player_games
            WHERE {date_sql}
              {scope_bit}
        )
        SELECT s.player_id AS player_id,
               s.player_name AS player_name,
               s.game_id AS game_id,
               s.game_date AS game_date,
               s.season AS season,
               {sums}
        FROM seq s
        JOIN seq p
          ON p.player_id = s.player_id
         AND p.rn <= s.rn
         AND p.rn > s.rn - ?
        GROUP BY s.player_id, s.player_name, s.game_id, s.game_date, s.season
        HAVING COUNT(*) = ? AND {having} AND {complete}
    """
    params: list[object] = [*date_params, *scope_params, fact.n_games, fact.n_games, *fact.thresholds]
    return _score_aggregate(connection, (fact,), line, scope, sql, params)


def _score_streak(
    connection: Any, fact: Fact, line: PlayerLine, scope: Scope, earlier_ids: Sequence[str]
) -> ScoredCombo:
    hit = " AND ".join(
        f"{column} >= {int(threshold)}" for column, threshold in zip(fact.columns, fact.thresholds)
    )
    scope_sql, scope_params = _scope_sql(scope)
    scope_bit = f"AND {scope_sql}" if scope_sql else ""
    date_sql, date_params = _history_date_sql(line, earlier_ids)
    sql = f"""
        WITH seq AS (
            SELECT player_id, player_name, game_date, season,
                   CASE WHEN {hit} THEN 1 ELSE 0 END AS hit,
                   ROW_NUMBER() OVER (
                       PARTITION BY player_id ORDER BY game_date, game_id
                   ) AS rn
            FROM player_games
            WHERE {date_sql}
              {scope_bit}
        ),
        islands AS (
            SELECT player_id, player_name, game_date, season, hit,
                   rn - ROW_NUMBER() OVER (
                       PARTITION BY player_id, hit ORDER BY rn
                   ) AS grp
            FROM seq
        )
        SELECT player_id,
               MAX(player_name) AS player_name,
               MAX(game_date) AS game_date,
               MAX(season) AS season,
               COUNT(*) AS streak
        FROM islands
        WHERE hit = 1
        GROUP BY player_id, grp
        HAVING COUNT(*) >= ?
    """
    params: list[object] = [*date_params, *scope_params, fact.n_games]
    return _score_aggregate(connection, (fact,), line, scope, sql, params)


def _score_month(
    connection: Any, fact: Fact, line: PlayerLine, scope: Scope, earlier_ids: Sequence[str]
) -> ScoredCombo:
    sums = ", ".join(f"SUM({column}) AS {column}" for column in fact.columns)
    having = " AND ".join(f"SUM({column}) >= ?" for column in fact.columns)
    complete = " AND ".join(f"COUNT({column}) = COUNT(*)" for column in fact.columns)
    scope_sql, scope_params = _scope_sql(scope)
    scope_bit = f"AND {scope_sql}" if scope_sql else ""
    date_sql, date_params = _history_date_sql(line, earlier_ids)
    month = line.game_date[:7]
    sql = f"""
        SELECT player_id,
               MAX(player_name) AS player_name,
               MAX(game_date) AS game_date,
               MAX(season) AS season,
               substr(game_date, 1, 7) AS month,
               {sums}
        FROM player_games
        WHERE {date_sql}
          AND substr(game_date, 1, 7) != ?
          {scope_bit}
        GROUP BY player_id, substr(game_date, 1, 7)
        HAVING {having} AND {complete}
    """
    params = [*date_params, month, *scope_params, *fact.thresholds]
    return _score_aggregate(connection, (fact,), line, scope, sql, params)


def _score_teammates(
    connection: Any, fact: Fact, line: PlayerLine, scope: Scope, earlier_ids: Sequence[str]
) -> ScoredCombo:
    pred = " AND ".join(
        f"{column} >= ?" for column in fact.columns
    )
    scope_sql, scope_params = _scope_sql(scope)
    scope_bit = f"AND {scope_sql}" if scope_sql else ""
    date_sql, date_params = _history_date_sql(line, earlier_ids)
    sql = f"""
        SELECT game_id,
               team_abbreviation,
               MAX(player_name) AS player_name,
               MAX(game_date) AS game_date,
               MAX(season) AS season,
               COUNT(*) AS teammates
        FROM player_games
        WHERE {date_sql}
          AND {pred}
          {scope_bit}
        GROUP BY game_id, team_abbreviation
        HAVING COUNT(*) >= 2
    """
    params = [*date_params, *fact.thresholds, *scope_params]
    return _score_aggregate(connection, (fact,), line, scope, sql, params)


def _score_combined(
    connection: Any, fact: Fact, line: PlayerLine, scope: Scope, earlier_ids: Sequence[str]
) -> ScoredCombo:
    checks = " AND ".join(
        f"(a.{column} + b.{column}) >= ?" for column in fact.columns
    )
    scope_sql, scope_params = _scope_sql(scope)
    scope_bit_a = f"AND a.{scope_sql}" if scope_sql else ""
    date_sql, date_params = _history_date_sql(line, earlier_ids)
    # The date clause is written for an unqualified table. Qualify it for the join.
    qualified = date_sql.replace("game_date", "a.game_date").replace("game_id", "a.game_id").replace("player_id", "a.player_id")
    sql = f"""
        SELECT a.game_id AS game_id,
               a.team_abbreviation AS team_abbreviation,
               a.player_name AS player_name,
               a.game_date AS game_date,
               a.season AS season
        FROM player_games a
        JOIN player_games b
          ON b.game_id = a.game_id
         AND b.team_abbreviation = a.team_abbreviation
         AND b.player_id > a.player_id
        WHERE {checks}
          AND {qualified}
          {scope_bit_a}
    """
    params = [*fact.thresholds, *date_params, *scope_params]
    return _score_aggregate(connection, (fact,), line, scope, sql, params)


def _score_led(
    connection: Any, fact: Fact, line: PlayerLine, scope: Scope, earlier_ids: Sequence[str]
) -> ScoredCombo:
    # A player led each listed stat when they alone hold the game maximum.
    maxes = ", ".join(f"MAX({column}) AS max_{column}" for column in fact.columns)
    joins = []
    preds = []
    for column in fact.columns:
        joins.append(
            f"SUM(CASE WHEN p.{column} = m.max_{column} AND p.{column} IS NOT NULL THEN 1 ELSE 0 END) "
            f"= 1"
        )
        preds.append(f"p.{column} = m.max_{column} AND p.{column} IS NOT NULL")
    scope_sql, scope_params = _scope_sql(scope)
    scope_bit = f"AND {scope_sql}" if scope_sql else ""
    date_sql, date_params = _history_date_sql(line, earlier_ids)
    qualified = (
        date_sql.replace("game_date", "p.game_date")
        .replace("game_id", "p.game_id")
        .replace("player_id", "p.player_id")
    )
    unique = " AND ".join(
        f"(SELECT COUNT(*) FROM player_games q WHERE q.game_id = p.game_id AND q.{column} = p.{column}) = 1"
        for column in fact.columns
    )
    equal = " AND ".join(
        f"p.{column} = (SELECT MAX({column}) FROM player_games q WHERE q.game_id = p.game_id)"
        for column in fact.columns
    )
    known = " AND ".join(
        f"(SELECT COUNT(*) FROM player_games n WHERE n.game_id = p.game_id AND n.{column} IS NULL) = 0"
        for column in fact.columns
    )
    sql = f"""
        SELECT p.player_id AS player_id,
               p.player_name AS player_name,
               p.game_id AS game_id,
               p.game_date AS game_date,
               p.season AS season
        FROM player_games p
        WHERE {qualified}
          {scope_bit}
          AND {equal}
          AND {unique}
          AND {known}
    """
    params = [*date_params, *scope_params]
    del maxes, joins, preds
    return _score_aggregate(connection, (fact,), line, scope, sql, params)


def _score_aggregate(
    connection: Any,
    combo: tuple[Fact, ...],
    line: PlayerLine,
    scope: Scope,
    sql: str,
    params: Sequence[object],
) -> ScoredCombo:
    rows = _mapping_rows(connection.execute(sql, list(params)))
    if not rows:
        return _empty_score(combo, scope, line)
    last = max(rows, key=_recency_key)
    players = {row["player_id"] for row in rows if row.get("player_id") is not None}
    if not players and rows and rows[0].get("game_id") is not None:
        players = {row["game_id"] for row in rows}
    seasons = tuple(int(row["season"]) for row in rows if row.get("season") is not None)
    return _pack(combo, len(rows), len(players), last, seasons, line, scope)


def season_ending_year(game_date: str, season: int | None = None) -> int | None:
    """NBA season's ending year. October 2026 is 2026-27, so 2027.

    July through September are left unknown. The caller can pass ``season``.
    """
    if season is not None:
        return season
    year_text, month_text, _day = game_date.split("-")
    year = int(year_text)
    month = int(month_text)
    if month >= 10:
        return year + 1
    if month <= 6:
        return year
    return None


def _live_missed_games(
    connection: Any, line: PlayerLine, earlier_ids: Sequence[str] = ()
) -> int | None:
    """Team games in this file between this appearance and the previous one.

    The previous appearance has to be the same team and the same season.
    A missing player id or team means the absence cannot be measured.
    """
    if line.player_id is None or not line.team_abbreviation:
        return None
    season = season_ending_year(line.game_date, line.season)
    if season is None:
        return None
    date_sql, date_params = _history_date_sql(line, earlier_ids)
    previous = connection.execute(
        f"""
        SELECT game_date, team_abbreviation
        FROM player_games
        WHERE player_id = ? AND season = ? AND {date_sql}
        ORDER BY game_date DESC, game_id DESC
        LIMIT 1
        """,
        (line.player_id, season, *date_params),
    ).fetchone()
    if previous is None or previous["game_date"] is None:
        return None
    if str(previous["team_abbreviation"] or "") != line.team_abbreviation:
        return None
    between = "game_date > ? AND game_date < ?"
    between_params: list[object] = [_date_text(previous["game_date"]), line.game_date]
    if earlier_ids:
        marks = ", ".join("?" for _ in earlier_ids)
        between = f"({between} OR game_id IN ({marks}))"
        between_params.extend(earlier_ids)
    counted = connection.execute(
        f"""
        SELECT COUNT(DISTINCT game_id) AS n
        FROM player_games
        WHERE team_abbreviation = ?
          AND season = ?
          AND {between}
          AND player_id != ?
        """,
        (
            line.team_abbreviation,
            season,
            *between_params,
            line.player_id,
        ),
    ).fetchone()
    if counted is None:
        return 0
    return int(counted["n"])


def _columns_used(facts: Sequence[Fact]) -> tuple[str, ...]:
    found: list[str] = []
    for fact in facts:
        if fact.column and fact.column not in found:
            found.append(fact.column)
        if fact.attempt_column and fact.attempt_column not in found:
            found.append(fact.attempt_column)
        for column in fact.columns:
            if column not in found:
                found.append(column)
        if fact.shape == "return" and "absence" not in found:
            found.append("absence")
    return tuple(found)


def _same_day_plan(
    connection: Any,
    line: PlayerLine,
    same_day_tips: Mapping[str, str] | None,
) -> tuple[SameDay, bool]:
    tips = _normalize_tip_map(same_day_tips)
    has_column = "tip_time" in column_names(connection)
    if line.tip_time is None:
        if tips:
            raise ValueError(
                "same_day_tips was provided, but the live line has no tip_time to compare them with."
            )
        return (
            SameDay(
                mode="before_date_only",
                tip_time=None,
                note=(
                    f"No tip time was provided, so games on {line.game_date} were not counted. "
                    "Only games before that date were compared."
                ),
            ),
            False,
        )
    if not has_column and not tips:
        return (
            SameDay(
                mode="tip_without_history_times",
                tip_time=line.tip_time,
                note=(
                    f"A tip time ({line.tip_time}) was provided, but this history has no tip times "
                    f"for other games, so games on {line.game_date} were not counted. "
                    "Only games before that date were compared."
                ),
            ),
            False,
        )
    return (
        SameDay(
            mode="earlier_tip",
            tip_time=line.tip_time,
            note=(
                f"Games on {line.game_date} count only when their tip time is earlier than "
                f"{line.tip_time}. Same-day games with no tip time were not counted."
            ),
        ),
        True,
    )



def _return_rows(
    connection: Any,
    point_floor: int,
    line: PlayerLine,
    earlier_ids: Sequence[str],
    cache: dict[int, list[dict[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    """Earlier same-team returns and how many team games sat in the gap.

    Every box-score column that exists is selected, so a return paired with
    turnovers or minutes can see the real value. A missing value stays missing.
    One point floor is scanned once per check; shorter gaps filter that list.
    """
    if cache is not None and point_floor in cache:
        return cache[point_floor]
    names = column_names(connection)
    detail = [
        column
        for column in (
            "team_abbreviation",
            "season_type",
            "matchup",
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
            "tov",
            "pf",
            "min",
            "plus_minus",
            "oreb",
            "dreb",
        )
        if column in names
    ]
    selected = ", ".join(f"g.{column} AS {column}" for column in detail)
    grouped = ", ".join(f"g.{column}" for column in detail)
    date_sql, date_params = _history_date_sql(line, earlier_ids)
    sql = f"""
        WITH appearances AS (
            SELECT player_id, game_id, game_date, season, team_abbreviation, pts,
                   LAG(game_date) OVER (
                       PARTITION BY player_id, season
                       ORDER BY game_date, game_id
                   ) AS prev_date,
                   LAG(team_abbreviation) OVER (
                       PARTITION BY player_id, season
                       ORDER BY game_date, game_id
                   ) AS prev_team
            FROM player_games
            WHERE season IS NOT NULL AND {date_sql}
        ),
        returns AS (
            SELECT player_id, game_id, game_date, season, team_abbreviation, prev_date
            FROM appearances
            WHERE prev_date IS NOT NULL
              AND prev_team = team_abbreviation
              AND team_abbreviation IS NOT NULL
              AND pts >= ?
        )
        SELECT g.player_id AS player_id,
               g.player_name AS player_name,
               g.game_id AS game_id,
               g.game_date AS game_date,
               g.season AS season,
               {selected},
               COUNT(DISTINCT t.game_id) AS missed
        FROM returns r
        JOIN player_games g
          ON g.player_id = r.player_id AND g.game_id = r.game_id
        JOIN player_games t
          ON t.season = r.season
         AND t.team_abbreviation = r.team_abbreviation
         AND t.game_date > r.prev_date
         AND t.game_date < r.game_date
         AND t.player_id != r.player_id
        GROUP BY g.player_id, g.player_name, g.game_id, g.game_date, g.season,
                 {grouped}
    """
    rows = _mapping_rows(connection.execute(sql, (*date_params, point_floor)))
    if cache is not None:
        cache[point_floor] = rows
    return rows


def _as_dict(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    if isinstance(row, dict):
        return row
    return {key: row[key] for key in row.keys()}


def _mapping_rows(cursor: Any) -> list[dict[str, Any]]:
    fetched = cursor.fetchall()
    rows: list[dict[str, Any]] = []
    for row in fetched:
        if isinstance(row, dict):
            rows.append(row)
            continue
        rows.append({key: row[key] for key in row.keys()})
    return rows




def _recency_key(row: Mapping[str, Any]) -> tuple[str, str, str]:
    tip = row.get("tip_time") or ""
    if tip:
        try:
            tip = normalize_tip_time(tip)
        except ValueError:
            tip = str(tip)
    game_id = "" if row.get("game_id") is None else str(row["game_id"])
    return (_date_text(row["game_date"]), str(tip), game_id)


def _last_detail(row: Mapping[str, Any]) -> str:
    parts: list[str] = []
    matchup = row.get("matchup")
    if matchup:
        parts.append(str(matchup))
    if str(row.get("season_type") or "") == "playoffs":
        parts.append("playoffs")
    team = row.get("team_abbreviation")
    if team and not matchup:
        parts.append(str(team))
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
    # sqlite3.Row supports indexes. A DuckDB row here is a dict, in select order.
    total_values = list(totals.values()) if isinstance(totals, dict) else [totals[index] for index in range(len(REPORT_FLOORS))]
    rows: list[tuple[str, int, int]] = []
    for index, (column, threshold) in enumerate(REPORT_FLOORS):
        games = int(total_values[index] or 0)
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
            f"{DOUBLE_FIGURE_HITS} >= 3"
        ),
        "a quadruple-double (10+ in any 4 of those)": (
            f"{DOUBLE_FIGURE_HITS} >= 4"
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
        if result.scope is not None:
            lines.append(f"Scope: {result.scope.label}. {result.scope.note}")
    lines.append("")
    lines.append(f"History: {result.history.span}.")
    lines.append(result.same_day.note)
    lines.append(PLAY_BY_PLAY_NOTE)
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
            "scope": None if result.scope is None else result.scope.to_json(),
        }
    return {
        "decision": result.decision,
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
        "same_day": {
            "mode": result.same_day.mode,
            "tip_time": result.same_day.tip_time,
            "note": result.same_day.note,
        },
        "limits": {
            "nba_history": False,
            "play_by_play": False,
            "note": PLAY_BY_PLAY_NOTE,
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
    if fact.kind == "rate":
        payload["attempted"] = fact.attempt_column
        payload["min_attempts"] = fact.min_attempts
        payload["percent"] = fact.threshold
    if fact.kind == "return":
        payload["missed_team_games"] = fact.missed_games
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
                "scope": (
                    f"since {format_season(combo.scope_since)}"
                    if combo.scope_since
                    else "in this database"
                ),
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
    tip_raw = payload.get("tip_time")
    tip_time = None if tip_raw in (None, "") else normalize_tip_time(tip_raw)
    fgm = _optional_count(payload, "fgm")
    fga = _optional_count(payload, "fga")
    fta = _optional_count(payload, "fta")
    tov = _optional_count(payload, "tov")
    pf = _optional_count(payload, "pf")
    minutes = _optional_count(payload, "min")
    if minutes is None:
        minutes = _optional_count(payload, "minutes")
    plus_minus = _optional_signed(payload, "plus_minus")
    oreb = _optional_count(payload, "oreb")
    dreb = _optional_count(payload, "dreb")
    season = _optional_count(payload, "season")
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
        tip_time=tip_time,
        fgm=fgm,
        fga=fga,
        fta=fta,
        tov=tov,
        pf=pf,
        minutes=minutes,
        plus_minus=plus_minus,
        oreb=oreb,
        dreb=dreb,
        season=season,
        **stats,
    )


def _require_count(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


def _optional_signed(payload: Mapping[str, Any], name: str) -> int | None:
    if name not in payload or payload[name] is None:
        return None
    value = payload[name]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


def _optional_count(payload: Mapping[str, Any], name: str) -> int | None:
    if name not in payload or payload[name] is None:
        return None
    return _require_count(payload[name], name)


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Optional text fields must be strings")
    text = value.strip()
    return text or None


def _row_columns(row: Mapping[str, Any]) -> set[str]:
    """Column names. ``sqlite3.Row`` treats ``in`` as a value search, not a name search."""
    if hasattr(row, "keys"):
        return set(row.keys())
    return set(row)


def line_from_row(row: Mapping[str, Any]) -> PlayerLine:
    columns = _row_columns(row)
    tip_time = None
    if "tip_time" in columns and row["tip_time"] not in (None, ""):
        tip_time = normalize_tip_time(row["tip_time"])
    return PlayerLine(
        player_name=str(row["player_name"]),
        game_date=_date_text(row["game_date"]),
        pts=_required_stat(row, "pts"),
        reb=_required_stat(row, "reb"),
        ast=_required_stat(row, "ast"),
        stl=_required_stat(row, "stl"),
        blk=_required_stat(row, "blk"),
        fg3m=_required_stat(row, "fg3m"),
        ftm=_required_stat(row, "ftm"),
        player_id=int(row["player_id"]) if row["player_id"] is not None else None,
        game_id=str(row["game_id"]) if row["game_id"] is not None else None,
        team_abbreviation=str(row["team_abbreviation"]) if row["team_abbreviation"] else None,
        matchup=str(row["matchup"]) if row["matchup"] else None,
        season_type=str(row["season_type"]) if row["season_type"] else None,
        tip_time=tip_time,
        fgm=_optional_stored_count(row, "fgm"),
        fga=_optional_stored_count(row, "fga"),
        fta=_optional_stored_count(row, "fta"),
        tov=_optional_stored_count(row, "tov"),
        pf=_optional_stored_count(row, "pf"),
        minutes=_optional_stored_count(row, "min"),
        plus_minus=_optional_stored_count(row, "plus_minus"),
        oreb=_optional_stored_count(row, "oreb"),
        dreb=_optional_stored_count(row, "dreb"),
        season=_optional_stored_count(row, "season"),
    )


def _optional_stored_count(row: Mapping[str, Any], column: str) -> int | None:
    if column not in _row_columns(row) or row[column] is None:
        return None
    return int(row[column])


def _required_stat(row: Mapping[str, Any], column: str) -> int:
    value = row[column]
    if value is None:
        raise ValueError(
            f"The stored player-game has no {column}. "
            "A missing stat is not zero, so this row cannot be checked as a line."
        )
    return int(value)


def normalize_tip_time(value: object) -> str:
    """Return ``HH:MM:SS``. Times are compared as text, so they must share one clock."""
    if isinstance(value, datetime):
        value = value.time()
    if isinstance(value, time):
        return value.strftime("%H:%M:%S")
    if not isinstance(value, str):
        raise ValueError("tip_time must be HH:MM or HH:MM:SS")
    text = value.strip()
    parts = text.split(":")
    if len(parts) == 2:
        parts.append("00")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise ValueError("tip_time must be HH:MM or HH:MM:SS")
    hour, minute, second = (int(part) for part in parts)
    if hour > 23 or minute > 59 or second > 59:
        raise ValueError("tip_time must be a 24-hour time")
    return f"{hour:02d}:{minute:02d}:{second:02d}"


def _normalize_tip_map(tips: Mapping[str, str] | None) -> dict[str, str]:
    if not tips:
        return {}
    return {str(game_id): normalize_tip_time(tip) for game_id, tip in tips.items()}


def _date_text(value: object) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value)
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    return text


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

"""Claims about more than one game: stretches, starts, and multi-stat streaks.

These are the shapes a stats account uses most:

* totals over the last N games ("161 points, 52 assists and 37 rebounds in five games")
* averages, and wins, through the first N games of a season
* a rookie's averages through his first N games
* totals in the first N games with a new team
* straight games that each reach several marks at once

Each player in history is counted once, however many overlapping stretches he had.
A claim is only said when it becomes true, not again every night after.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Any

import numpy as np

STAT_NAMES = ("pts", "reb", "ast", "stl", "blk", "fg3m", "win")
NOUN = {
    "pts": "points", "reb": "rebounds", "ast": "assists", "stl": "steals",
    "blk": "blocks", "fg3m": "threes", "win": "wins",
}
SINCE = {"pts": 1947, "win": 1947, "fg3m": 1980, "reb": 1984, "ast": 1984, "stl": 1984, "blk": 1984}
# The most anyone has had in a game, for players we know too little about.
MOST = {"pts": 100, "reb": 55, "ast": 30, "stl": 11, "blk": 17, "fg3m": 14, "win": 1}
OFFICIAL = {"pts": 1947, "win": 1947, "ast": 1947, "reb": 1951, "stl": 1974, "blk": 1974, "fg3m": 1980}
SPANS = (3, 5, 10)
MAX_PLAYERS = 2
MIN_START = 10
MAX_START = 60
ROUND = frozenset({10, 20, 25, 30, 50})
MAX_NEW_TEAM = 25  # Past that, nobody thinks of him as new.


@dataclass(frozen=True)
class Shape:
    """Per-game floors. A claim needs every stat over ``floor`` and one over ``star``."""

    floor: dict[str, float]
    star: dict[str, float]
    parts: tuple[int, int]


SPAN = Shape(
    {"pts": 25, "reb": 7, "ast": 6, "stl": 1.8, "blk": 1, "fg3m": 3.4},
    {"pts": 32, "reb": 15, "ast": 11, "stl": 3.4, "blk": 4, "fg3m": 6},
    (2, 4),
)
START = Shape(
    {"pts": 25, "reb": 8, "ast": 7, "stl": 2, "blk": 2, "fg3m": 3.5, "win": 0.7},
    {"pts": 30, "reb": 13, "ast": 10, "stl": 2.5, "blk": 3, "fg3m": 4.5},
    (1, 3),
)
ROOKIE = Shape(
    {"pts": 18, "reb": 8, "ast": 6, "stl": 1.8, "blk": 1.8, "fg3m": 2.8},
    {"pts": 22, "reb": 11, "ast": 8, "stl": 2.2, "blk": 2.8, "fg3m": 3.5},
    (1, 3),
)
NEW_TEAM = Shape(
    {"pts": 25, "reb": 9, "ast": 7, "stl": 1.6, "blk": 2, "fg3m": 3.2},
    {"pts": 30, "reb": 13, "ast": 10, "stl": 2.4, "blk": 3, "fg3m": 3.3},
    (2, 3),
)

# Marks for straight games. Each streak needs points plus at least one more stat.
MARKS: tuple[tuple[tuple[str, int], ...], ...] = tuple(
    tuple(part for part in (("pts", points), reb, ast, threes) if part is not None)
    for points in (25, 30, 35, 40)
    for reb in (None, ("reb", 5), ("reb", 10))
    for ast in (None, ("ast", 5), ("ast", 10))
    for threes in (None, ("fg3m", 5))
    if (reb, ast, threes) != (None, None, None)
)


@dataclass(frozen=True)
class Found:
    kind: str
    text: str
    players: int
    parts: int
    since: int
    last_row: int | None
    stats: tuple[str, ...] = ()
    older_row: int | None = None
    # Old players who could match but are missing a number. Empty means ruled out.
    gaps: list[str] | None = None
    # His own latest earlier match, from a separate stretch.
    own_row: int | None = None
    # Someone who had the other numbers before steals and blocks were counted. Empty means nobody.
    untracked: str | None = None


class Table:
    """Rows of per-stretch numbers, oldest first, with who and when."""

    def __init__(self, values: np.ndarray, rows: np.ndarray, history: Any, shape: Shape, games: np.ndarray | int) -> None:
        floors = np.array([shape.floor.get(name, np.inf) for name in STAT_NAMES])
        size = np.asarray(games).reshape(-1, 1) if not np.isscalar(games) else games
        reach = (values >= floors * size - 1e-6).sum(axis=1) >= shape.parts[0]
        order = np.argsort(rows[reach], kind="stable")
        self.rows = rows[reach][order]
        self.values = values[reach][order]
        self.players = history.players[self.rows]
        self.seasons = history.seasons[self.rows]
        self.games = None if np.isscalar(games) else np.asarray(games)[reach][order]

    def count(self, wanted: dict[int, float], since: int, cut: int, player: int, number: int | None) -> tuple[int, int | None]:
        end = np.searchsorted(self.rows, cut)
        start = np.searchsorted(self.seasons, since)
        mask = self.players[start:end] != player
        if number is not None and self.games is not None:
            mask &= self.games[start:end] == number
        for column, value in wanted.items():
            mask &= self.values[start:end, column] >= value - 1e-6
        hits = np.flatnonzero(mask)
        if not len(hits):
            return 0, None
        return len(np.unique(self.players[start:end][hits])), int(self.rows[start + hits[-1]])

    def own(self, wanted: dict[int, float], before: int, player: int, number: int | None) -> int | None:
        """His own latest match that ended before this stretch began."""
        end = np.searchsorted(self.rows, before)
        mask = self.players[:end] == player
        if number is not None and self.games is not None:
            mask &= self.games[:end] == number
        for column, value in wanted.items():
            mask &= self.values[:end, column] >= value - 1e-6
        hits = np.flatnonzero(mask)
        return int(self.rows[hits[-1]]) if len(hits) else None

    def possible(self, wanted: dict[int, float], since: int, player: int, number: int | None, after: int | None, history: Any) -> list[str]:
        """Best-case totals from the old seasons. Whoever is not here is ruled out."""
        first = max(OFFICIAL[STAT_NAMES[column]] for column in wanted)
        mask = (self.seasons >= first) & (self.seasons < since) & (self.players != player)
        if after is not None:
            mask &= self.rows > after
        if number is not None and self.games is not None:
            mask &= self.games == number
        for column, value in wanted.items():
            mask &= self.values[:, column] >= value - 1e-6
        hits = np.flatnonzero(mask)
        hits = hits[np.argsort(-self.values[hits, 0], kind="stable")]  # Biggest scorers first.
        out: dict[tuple[int, int], str] = {}
        for row in self.rows[hits]:
            who = (int(history.players[row]), int(history.seasons[row]))
            out.setdefault(who, f"{history.names[row]}, {who[1] - 1}-{who[1] % 100:02d}")
        return list(out.values())

    def older(self, wanted: dict[int, float], since: int, player: int, number: int | None) -> int | None:
        """The latest match from before the trusted seasons. Blanks there count as nothing, so a match is real."""
        end = np.searchsorted(self.seasons, since)
        mask = self.players[:end] != player
        if number is not None and self.games is not None:
            mask &= self.games[:end] == number
        for column, value in wanted.items():
            mask &= self.values[:end, column] >= value - 1e-6
        hits = np.flatnonzero(mask)
        return int(self.rows[hits[-1]]) if len(hits) else None


LATE = tuple(STAT_NAMES.index(name) for name in ("stl", "blk"))


class Untracked:
    """Totals from before steals and blocks were counted, with other blanks at their best case."""

    def __init__(self, best: np.ndarray, known: np.ndarray, rows: np.ndarray, games: np.ndarray | None) -> None:
        self.best, self.known, self.rows, self.games = best, known, rows, games

    def rival(self, wanted: dict[int, float], number: int | None, history: Any) -> str | None:
        if not any(column in LATE for column in wanted) or STAT_NAMES.index("fg3m") in wanted:
            return ""  # Threes came later, so nobody had them before steals and blocks were counted.
        rest = {column: value for column, value in wanted.items() if column not in LATE}
        if not rest:
            return None
        right = np.ones(len(self.rows), bool) if number is None else self.games == number
        possible, sure = right.copy(), right.copy()
        for column, value in rest.items():
            possible &= self.best[:, column] >= value - 1e-6
            sure &= self.known[:, column] >= value - 1e-6
        hits = np.flatnonzero(sure if sure.any() else possible)
        if not len(hits):
            return ""
        row = int(self.rows[hits[np.argmax(self.best[hits, 0])]])
        season = int(history.seasons[row])
        return f"{history.names[row]} {'had' if sure.any() else 'may have had'} the other numbers in {season - 1}-{season % 100:02d},"


class Stretches:
    def __init__(self, history: Any) -> None:
        self.history = history
        rows = np.flatnonzero(history.regular)
        order = rows[np.lexsort((rows, history.players[rows]))]
        self.order = order
        player, season = history.players[order], history.seasons[order]
        codes = history.games["team_abbreviation"].to_numpy()
        self.team_names = np.array(
            [history.franchise.get((str(code), int(year)), str(code)) for code, year in zip(codes, history.seasons)], dtype=object
        )
        team = self.team_names[order].astype(str)
        base = np.column_stack([history.values[name][order] if name != "win" else history.wins[order] for name in STAT_NAMES]).astype("float64")
        index = np.arange(len(order))

        def start_of(change: np.ndarray) -> np.ndarray:
            change[0] = True
            return np.maximum.accumulate(np.where(change, index, 0))

        new_player = np.r_[True, player[1:] != player[:-1]]
        new_season = new_player | np.r_[True, season[1:] != season[:-1]]
        new_team = new_player | np.r_[True, team[1:] != team[:-1]]
        self.season_start = start_of(new_season.copy())
        career_start = start_of(new_player.copy())
        team_start = start_of(new_team.copy())
        total = np.vstack([np.zeros(base.shape[1]), np.nancumsum(base, axis=0)])
        blank = np.vstack([np.zeros(base.shape[1]), np.cumsum(np.isnan(base), axis=0)])

        # The same numbers with every old blank filled at its best case.
        cutoff = max(SINCE.values())
        old = season < cutoff
        best = base.copy()
        unknown = np.zeros(len(order), bool)
        for column, name in enumerate(STAT_NAMES):
            gap = old & (np.isnan(base[:, column]) | ((base[:, column] == 0) & (name in {"reb", "ast", "stl", "blk"})))
            gap &= season >= OFFICIAL[name]
            best[gap, column] = MOST[name]
            if name in history.ceilings:
                best[gap, column] = np.minimum(MOST[name], history.ceilings[name][order][gap])
            unknown |= gap
        self.best_case, self.old = best, old
        best_total = np.vstack([np.zeros(base.shape[1]), np.nancumsum(best, axis=0)])
        gap_count = np.r_[0, np.cumsum(unknown)]

        def best_sums(first: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            return best_total[index + 1] - best_total[first], old & (gap_count[index + 1] > gap_count[first])

        def sums(first: np.ndarray) -> np.ndarray:
            out = total[index + 1] - total[first]
            # A blank kills a recent total. In the gappy old seasons it only lowers
            # it, and those rows are used to find an older match, never to count.
            out[((blank[index + 1] - blank[first]) > 0) & (season >= max(SINCE.values()))[:, None]] = np.nan
            return out

        early = season < OFFICIAL["stl"]

        def before_counting(first: np.ndarray, keep: np.ndarray, number: np.ndarray | None) -> Untracked:
            keep = keep & early
            start, end = first[keep], index[keep] + 1
            return Untracked(
                best_total[end] - best_total[start], total[end] - total[start], order[keep],
                None if number is None else number[keep],
            )

        self.untracked: dict[int, Untracked] = {}
        self.spans = {}
        self.best_tables: dict[int, Table] = {}
        for size in SPANS:
            keep = index - self.season_start >= size - 1
            values = sums(np.maximum(index - size + 1, 0))[keep]
            self.spans[size] = Table(values, order[keep], history, SPAN, size)
            high, gappy = best_sums(np.maximum(index - size + 1, 0))
            self.best_tables[id(self.spans[size])] = Table(high[keep & gappy], order[keep & gappy], history, SPAN, size)
            self.untracked[id(self.spans[size])] = before_counting(np.maximum(index - size + 1, 0), keep, None)

        def opening(first: np.ndarray, keep: np.ndarray, shape: Shape) -> Table:
            number = index - first + 1
            keep = keep & (number >= MIN_START) & (number <= MAX_START)
            table = Table(sums(first)[keep], order[keep], history, shape, number[keep])
            high, gappy = best_sums(first)
            self.best_tables[id(table)] = Table(high[keep & gappy], order[keep & gappy], history, shape, number[keep & gappy])
            self.untracked[id(table)] = before_counting(first, keep, number)
            return table

        self.starts = opening(self.season_start, np.ones(len(order), bool), START)
        rookie = season == season[career_start]
        if history.first_season > 1947:
            rookie &= season > history.first_season  # The first season in the file is not a debut for everyone.
        self.rookies = opening(career_start, rookie, ROOKIE)
        self.new_teams = opening(team_start, team_start != career_start, NEW_TEAM)

        self.streaks = []
        for marks in MARKS:
            hit = np.ones(len(order), bool)
            for name, value in marks:
                hit &= base[:, STAT_NAMES.index(name)] >= value
            last_miss = np.maximum.accumulate(np.where(hit, -1, index))
            length = index - np.maximum(last_miss, self.season_start - 1)
            keep = hit & (length >= 2)
            sort = np.argsort(order[keep], kind="stable")
            self.streaks.append((order[keep][sort], length[keep][sort]))

    def for_line(self, row: Any, won: float, before: np.ndarray, cut: int) -> list[Found]:
        """Every claim that became true with this line. ``before`` is his past rows."""
        history = self.history
        if not row.regular:
            return []
        past = before[history.regular[before]]
        tonight = np.array([won if name == "win" else getattr(row, name) for name in STAT_NAMES], dtype="float64")
        numbers = np.column_stack([history.values[name][past] if name != "win" else history.wins[past] for name in STAT_NAMES]).astype("float64")
        log = np.vstack([numbers, tonight])
        same_season = np.flatnonzero(history.seasons[past] == row.season)
        opened = int(same_season[0]) if len(same_season) else len(past)
        found: list[Found] = []

        def sweep(kind: str, table: Table, shape: Shape, first: int, words: Any, number: int | None) -> None:
            size = len(log) - first
            now = self._best(table, shape, log[first:].sum(axis=0), size, cut, row.player_id, number, kind)
            if now is None:
                return
            if number is None:
                earlier = log[first - 1 : -1] if first - 1 >= opened else None
            else:
                earlier = log[first:-1] if size > MIN_START else None
            if earlier is not None and len(past):
                was = self._best(
                    table, shape, earlier.sum(axis=0), len(earlier), int(past[-1]), row.player_id,
                    None if number is None else number - 1, kind,
                )
                # Just as rare last game, so it is not news tonight. Starts get a
                # reminder every fifth game, because the length is the news.
                if was is not None and was[0] <= now[0] and (number is None or size % 5):
                    return
            players, _score, wanted, since, last = now
            older = table.older(wanted, since, row.player_id, number) if last is None else None
            gaps = untracked = None
            if last is None:
                gaps = self.best_tables[id(table)].possible(wanted, since, row.player_id, number, older, history)
                if older is None:
                    untracked = self.untracked[id(table)].rival(wanted, number, history)
            names = tuple(STAT_NAMES[column] for column in wanted)
            own = table.own(wanted, int(past[first]) if first < len(past) else cut, row.player_id, number)
            found.append(Found(kind, words(wanted, size), players, len(wanted), since, last, names, older, gaps, own, untracked))

        for size in SPANS:
            if len(log) - opened >= size:
                sweep("last few games", self.spans[size], SPAN, len(log) - size, _total_words, None)
        number = len(log) - opened
        if number in ROUND:
            sweep("season start", self.starts, START, opened, _average_words("season"), number)
        debut = len(past) == 0 or history.seasons[past[0]] == row.season
        known_debut = history.first_season <= 1947 or row.season > history.first_season
        if debut and known_debut and len(log) in ROUND:
            sweep("rookie start", self.rookies, ROOKIE, 0, _average_words("career"), len(log))
        mine = history.team_name(row.team_abbreviation, row.season)
        other = np.flatnonzero(self.team_names[past] != mine)
        joined = int(other[-1]) + 1 if len(other) else 0
        if joined and MIN_START <= len(log) - joined <= MAX_NEW_TEAM and (len(log) - joined) % 5 == 0:
            sweep("new team", self.new_teams, NEW_TEAM, joined, _new_team_words, len(log) - joined)
        found.extend(self._streak(log[opened:], cut, row.player_id))
        return found

    def _best(self, table: Table, shape: Shape, sums: np.ndarray, size: int, cut: int, player: int, number: int | None, kind: str):
        """The rarest short claim for these totals: players, score, stats, season, last row."""
        average = sums / size
        usable = [name for name in shape.floor if average[STAT_NAMES.index(name)] >= shape.floor[name]]
        if not any(average[STAT_NAMES.index(name)] >= value for name, value in shape.star.items()):
            return None
        totals = kind in {"last few games", "new team"}
        best = None
        seen: dict[tuple[str, ...], int] = {}
        most = 3 if kind == "last few games" and size == 3 else shape.parts[1]
        for parts in range(shape.parts[0], most + 1):
            for names in itertools.combinations(usable, parts):
                if names == ("win",) or not any(
                    average[STAT_NAMES.index(name)] >= shape.star.get(name, np.inf) for name in names
                ):
                    continue
                if not worth_saying(names, kind, size):
                    continue
                wanted = {}
                for name in names:
                    column = STAT_NAMES.index(name)
                    if totals or name == "win":
                        wanted[column] = float(sums[column])
                    else:
                        step = 1 if name in {"pts", "reb", "ast"} else 0.5
                        wanted[column] = math.floor(average[column] / step + 1e-9) * step * size
                since = max(self.history.first_season, *(SINCE[name] for name in names))
                players, last = table.count(wanted, since, cut, player, number)
                seen[names] = players
                if players > MAX_PLAYERS:
                    continue
                shorter = [seen[part] for n in range(1, parts) for part in itertools.combinations(names, n) if part in seen]
                if shorter and min(shorter) <= MAX_PLAYERS and players >= min(shorter):
                    continue  # The extra stat did not make it any rarer.
                # Steals, blocks and threes make a claim rarer but harder to care about.
                score = -players - 0.6 * parts - 0.3 * len(set(names) & {"stl", "blk"})
                if best is None or score > best[1]:
                    best = (players, score, wanted, since, last)
        return best

    def _streak(self, season_log: np.ndarray, cut: int, player: int) -> list[Found]:
        best: tuple[float, Found] | None = None
        for marks, (rows, lengths) in zip(MARKS, self.streaks):
            hit = np.ones(len(season_log), bool)
            for name, value in marks:
                hit &= season_log[:, STAT_NAMES.index(name)] >= value
            if not hit[-1]:
                continue
            misses = np.flatnonzero(~hit)
            length = len(hit) - (misses[-1] + 1 if len(misses) else 0)
            if length < 3:
                continue
            since = max(self.history.first_season, *(SINCE[name] for name, _value in marks))
            end = np.searchsorted(rows, cut)
            inside = self.history.seasons[rows[:end]] >= since
            mine = self.history.players[rows[:end]] == player

            def who(size: int) -> np.ndarray:
                return np.flatnonzero(inside & (lengths[:end] == size) & ~mine)

            now, before = who(length), who(length - 1)
            players = len(np.unique(self.history.players[rows[now]]))
            earlier = len(np.unique(self.history.players[rows[before]]))
            if players > MAX_PLAYERS or (earlier <= MAX_PLAYERS and (players > 0 or earlier == 0)):
                continue  # Not rare, or it was already this rare a game ago.
            old = np.flatnonzero(~inside & (lengths[:end] == length) & ~mine) if not len(now) else now[:0]
            same = np.flatnonzero((lengths[:end] == length) & mine)  # Only an earlier run got this long.
            words = " / ".join(f"{value}+ {NOUN[name]}" for name, value in marks)
            item = Found(
                "streak", f"{length} straight games with {words}", players, len(marks), since,
                int(rows[now[-1]]) if len(now) else None, tuple(name for name, _value in marks),
                int(rows[old[-1]]) if len(old) else None,
                own_row=int(rows[same[-1]]) if len(same) else None,
            )
            score = -players - 0.3 * len(marks) + 0.2 * length + marks[0][1] / 20
            if best is None or score > best[0]:
                best = (score, item)
        return [best[1]] if best else []


def worth_saying(names: tuple[str, ...], kind: str, size: int) -> bool:
    """Rare is not enough. The mix has to be one a fan would care about."""
    core = "pts" in names or {"reb", "ast"} <= set(names)
    extras = len(set(names) & {"stl", "blk", "fg3m"})
    if kind == "new team":
        return True  # Totals with a new team are read as "look what they got."
    if kind == "last few games" and size == 3 and "pts" not in names:
        return False
    return core and extras <= 1


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _total_words(wanted: dict[int, float], size: int) -> str:
    return f"{_totals(wanted)} over his last {size} games"


def _new_team_words(wanted: dict[int, float], size: int) -> str:
    return f"{_totals(wanted)} in his first {size} games with a team"


def _totals(wanted: dict[int, float]) -> str:
    return _join([f"{int(round(value))} {NOUN[STAT_NAMES[column]]}" for column, value in wanted.items()])


def _average_words(scope: str):
    def words(wanted: dict[int, float], size: int) -> str:
        parts = [
            f"{value / size:g}+ {NOUN[STAT_NAMES[column]]} a game"
            for column, value in wanted.items() if STAT_NAMES[column] != "win"
        ]
        text = f"averaging {_join(parts)} through his first {size} games of {'a season' if scope == 'season' else 'his career'}"
        wins = wanted.get(STAT_NAMES.index("win"))
        return text + (f", with {int(wins)}+ wins" if wins else "")

    return words

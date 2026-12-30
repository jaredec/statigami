"""Scan whole nights of NBA games and list the lines worth a post.

    python -m statigami scan --db PATH --days 14
    python -m statigami scan --db PATH --from 2026-12-07 --to 2026-12-20
    python -m statigami scan --db PATH --live boxscore.json

Speed comes from two choices. The history is read into memory once, and the
context of every past game (streaks, missed games, five-game totals, teammates,
game highs) is worked out once. After that a claim is a lookup, not a query.

Claims come from the line being checked. Each is one short idea, or at most
three stats, and each extra stat has to make the line much rarer. The history
decides how rare a claim is. Nothing here posts.
"""

from __future__ import annotations

import itertools
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from statigami.db import open_history, require_games
from statigami.stretches import Stretches, streak_mark

STATS = (
    "min", "pts", "reb", "ast", "stl", "blk", "fg3m", "fgm", "fga", "ftm",
    "fta", "oreb", "tov", "plus_minus",
)
TEXT = (
    "player_id", "player_name", "team_abbreviation", "game_id", "game_date",
    "season", "season_type", "matchup",
)
BIG5 = ("pts", "reb", "ast", "stl", "blk")

# Ending year of the first season where a count of each stat can be trusted.
# 1984 is 1983-84. Before that, many box scores are missing the stat, and some
# sources store a zero instead of a blank.
COMPLETE_SINCE = {
    "pts": 1947, "ftm": 1947, "fgm": 1947, "fg3m": 1980,
    "reb": 1984, "ast": 1984, "stl": 1984, "blk": 1984, "tov": 1984,
    "fga": 1984, "fta": 1984, "oreb": 1984, "min": 1984, "missed": 1984,
    "plus_minus": 1997, "team": 1997,
}

# A claim is rare when at most this many earlier games match it.
MAX_EARLIER = {1: 40, 2: 20, 3: 6}
MAX_STREAKS = 20
MAX_TEAM = 20
# Teammates matching on several stats: under 30 points each, then 30 or more.
MAX_PAIR = (0, 6)
# Recorded for as long as the stat has existed, so "NBA history" needs no caveat.
ALWAYS_KEPT = frozenset({"pts", "ftm", "fgm", "fg3m"})
# Nobody counted these at first. Threes are not here: before 1979-80 there was no line.
TRACKED_LATE = {
    "stl": "steals", "blk": "blocks", "tov": "turnovers", "oreb": "offensive rebounds", "plus_minus": "plus-minus",
}
# First season each stat was official. Before that there is nothing to look up.
OFFICIAL_SINCE = {
    "pts": 1947, "ftm": 1947, "fgm": 1947, "fga": 1947, "fta": 1947, "ast": 1947, "win": 1947,
    "plus_minus": 1997, "reb": 1951, "min": 1952, "stl": 1974, "blk": 1974, "oreb": 1974, "tov": 1978, "fg3m": 1980,
}
# In old games a zero for one of these usually means nobody wrote it down.
OFTEN_BLANK = frozenset({"reb", "ast", "stl", "blk", "tov", "min", "fga", "fta", "oreb"})
SHOW_GAPS = 12
# A missing number is given its best case: this far above the player's own best game.
BEST_CASE = 1.25
KNOWN_GAMES = 50
NICE = {
    "reb": "rebounds", "ast": "assists", "stl": "steals", "blk": "blocks", "tov": "turnovers",
    "min": "minutes", "fga": "shot attempts", "fta": "free throw attempts", "oreb": "offensive rebounds",
}
RUNS = frozenset({"last few games", "season start", "rookie start", "new team", "streak", "last five games"})
STARTS = frozenset({"season start", "rookie start", "new team"})
START_REPEAT_DAYS = 60
# An average or a running total from a start is only a story when it is this rare:
# nobody in this many years, at a round number of games.
START_YEARS = 20
# The same kind of flag on the same player waits this long, unless it is clearly better.
REPEAT_DAYS = 7
# "Over his last five games" is a slow story, so the same player waits longer.
TOTALS_REPEAT_DAYS = 21
# "First since" someone last month is not a story, unless only one has ever done it.
STALE_DAYS = 365
STALE_BUT_RARE = 8
# A long gap makes a less rare line a story again.
DROUGHT_YEARS = 4
DROUGHT_EARLIER = 40
CLEARLY_BETTER = 1.0
BAD_NIGHT = 3.0
# Averages and totals from the start of a season are slower stories than one night.
START_COST = 0.25
# The best one or two a night, if they are good enough, are marked "post this".
POST_SCORE = 1.0
POST_PER_NIGHT = 2

# An extra stat must cut the count to a third, or it is only decoration.
GAIN = 3

STREAKS: dict[str, tuple[str, float, str]] = {
    "25-point games": ("pts", 25, "pts"),
    "30-point games": ("pts", 30, "pts"),
    "35-point games": ("pts", 35, "pts"),
    "40-point games": ("pts", 40, "pts"),
    "double-doubles": ("tens", 2, "stl"),
    "triple-doubles": ("tens", 3, "stl"),
    "games with 5+ threes": ("fg3m", 5, "fg3m"),
    "games with 10+ assists": ("ast", 10, "ast"),
    "games with 15+ rebounds": ("reb", 15, "reb"),
    "games with 3+ blocks": ("blk", 3, "blk"),
    "games with 3+ steals": ("stl", 3, "stl"),
}
# stat, plural noun, floor worth looking at, rounding step
LAST_FIVE = (
    ("pts", "points", 170, 5), ("reb", "rebounds", 85, 1), ("ast", "assists", 65, 1),
    ("fg3m", "threes", 32, 1), ("blk", "blocks", 24, 1), ("stl", "steals", 19, 1),
)


@dataclass(frozen=True)
class Claim:
    kind: str
    text: str
    conditions: tuple[tuple[str, str, float], ...]
    parts: int = 1
    # True when a later play can undo it, such as zero turnovers.
    final_only: bool = False
    # Wider and narrower ways to say one thing. The widest that is just as rare wins.
    group: str = ""


@dataclass
class Flag:
    game_date: str
    who: str
    team: str
    matchup: str
    line: str
    kind: str
    claim: str
    earlier: int
    since: str
    last_who: str | None
    last_date: str | None
    score: float
    check_url: str | None = None
    last_url: str | None = None
    counts_players: bool = False
    stats: tuple[str, ...] = ()
    # Wording for the post, and a warning when it leans on seasons with gaps.
    wording: str = ""
    check_first: str | None = None
    # Set when the old seasons have gaps but no game in them could match.
    ruled_out: bool = False
    # Why a claim says "on record" and not "NBA history".
    why_record: str | None = None
    # The last time he did it himself, when that is more recent than anyone else.
    own_date: str | None = None
    own_url: str | None = None
    pick: bool = False
    also: list[str] = field(default_factory=list)
    # Families told by the "also" lines, so they count as told too.
    also_families: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        if not self.pick:
            return "maybe"
        return "CHECK, THEN POST" if self.check_first else "POST THIS"

    @property
    def family(self) -> str:
        """Flags in one family tell the same story, so they should not repeat nightly."""
        if self.kind in STARTS:
            return "start"
        if self.kind == "streak":
            return "streak"
        if self.kind in RUNS:
            return "run"
        return self.kind if self.kind == "teammates" else f"{self.kind}:{','.join(self.stats)}"

    def count(self) -> str:
        unit = "other player" if self.counts_players else "earlier case"
        return f"{self.earlier or 'no'} {unit}{'' if self.earlier == 1 else 's'} {self.since}"

    def sentence(self) -> str:
        notes = [self.count()] if self.last_who else []
        if self.check_first:
            notes.append("check before using")
        return f"{self.wording} ({', '.join(notes)})" if notes else self.wording


def ordinal(number: int) -> str:
    tail_word = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{tail_word}"


def long_date(day: str) -> str:
    when = date.fromisoformat(day)
    return f"{when:%B} {when.day}, {when.year}"


def describe(
    history: "History", flag: Flag, stats: set[str], last: tuple[str, str] | None, older: tuple[str, str] | None,
    since: int, gaps: list[str] | None = None, untracked: str | None = None,
) -> Flag:
    """Say who did it last. With nobody to name, say NBA history or on record.

    ``gaps`` lists the old games or players that could match but are missing a
    number. An empty list means the old seasons are ruled out. None means this
    kind of claim cannot be ruled out that way.

    ``untracked`` names someone who had the other numbers before one of these
    stats was counted. Empty means nobody did. None means it is not known.
    """
    flag.stats = tuple(sorted(stats))
    match = last or older
    his_own = flag.own_date is not None and (match is None or flag.own_date > match[1])
    if not his_own:
        flag.own_date = flag.own_url = None
    if match is not None:
        who, day = match
        flag.last_who, flag.last_date = who, day
        own = "they" if flag.kind in {"team", "teammates"} else "he"
        reach = "to reach that " if flag.kind in {"last few games", "new team"} else ""
        flag.wording = f"first {reach}since {own + ' did it' if who == flag.who else who} on {long_date(day)}"
        days = (date.fromisoformat(flag.game_date) - date.fromisoformat(day)).days
        if his_own:
            flag.wording = f"nobody else since {who} on {long_date(day)}. He last did it himself on {long_date(flag.own_date)}"
        elif last is not None and flag.earlier >= 2 and days < STALE_DAYS:
            flag.wording = (
                f"only the {ordinal(flag.earlier + 1)} time in {window_words(stats, since, flag.game_date)}, "
                f"last by {who} on {long_date(day)}"
            )
        if last is None:
            flag.check_first = (
                f"that match is from before {season_label(since)}, when box scores have gaps. "
                "Check that nobody did it in between."
            ) if gaps is None else gap_words(gaps, "since then")
            flag.ruled_out = gaps == []
        return flag
    again = f"to do it. He last did it on {long_date(flag.own_date)}" if his_own else ""
    if history.first_season > 1947:
        flag.wording = f"only player since at least {season_label(since)} {again}" if his_own else f"first since at least {season_label(since)}"
        flag.check_first = "this database does not go back to 1946-47, so do not say NBA history."
        return flag
    late = [noun for stat, noun in TRACKED_LATE.items() if stat in stats]
    if not late or untracked == "":
        flag.wording = f"only player in NBA history {again}" if his_own else "first in NBA history"
    else:
        flag.wording = f"only player on record {again}" if his_own else "only one on record"
        flag.why_record = (
            f"{untracked} before {join(late)} were counted" if untracked
            else f"nobody counted {join(late)} in the early years, so older games cannot be checked"
        )
    if not stats <= ALWAYS_KEPT:
        flag.check_first = (
            f"box scores before {season_label(since)} have gaps. Check older players by hand."
        ) if gaps is None else gap_words(gaps, f"before {season_label(since)}")
        flag.ruled_out = gaps == []
    return flag


def window_words(stats: set[str], since: int, day: str) -> str:
    """How far back a count goes, in words fit for a post."""
    if since <= 1947 or (since <= 1980 and "fg3m" in stats):
        return "NBA history"
    years = int(years_since(day, f"{since - 1}-10-01"))
    return f"more than {years} years" if years > 1 else "the games on file"


def gap_words(gaps: list[str], when: str) -> str | None:
    if not gaps:
        return None
    if len(gaps) <= SHOW_GAPS:
        return f"look up only these. They are missing a number and could match: {'; '.join(gaps)}."
    return (
        f"{len(gaps)} possible matches {when} are missing a number, too many to clear by hand. "
        f"The likeliest: {'; '.join(gaps[:5])}."
    )


# Shooting claims lean on a count that may be missing.
NEEDS = {"fg_miss": "fga", "fg_pct": "fga", "ft_miss": "fta"}


def plain_conditions(conditions: tuple[tuple[str, str, float], ...]) -> list[tuple[str, str, float]] | None:
    """The same claim in box score numbers. None when it is about something else."""
    plain: list[tuple[str, str, float]] = []
    for name, op, value in conditions:
        if name == "triple":
            plain += [("pts", ">=", 10.0), ("reb", ">=", 10.0), ("ast", ">=", 10.0)]
        elif name in OFFICIAL_SINCE or name in NEEDS:
            plain.append((name, op, value))
        else:
            return None
    return plain


def season_label(end_year: int) -> str:
    return f"{end_year - 1}-{end_year % 100:02d}"


def bref_url(matchup: Any, game_date: str, season: int) -> str | None:
    """Basketball-Reference page for a hand check. Built from the team codes, never fetched."""
    if not isinstance(matchup, str) or season < 1997:
        return None
    for mark in (" @ ", " vs. "):
        if mark in matchup:
            own, other = matchup.split(mark)
            home = (other if mark == " @ " else own).strip()
            break
    else:
        return None
    if home == "CHA" and season >= 2015:
        home = "CHO"
    home = {"BKN": "BRK", "PHX": "PHO"}.get(home, home)
    return f"https://www.basketball-reference.com/boxscores/{game_date.replace('-', '')}0{home}.html"


def read_games(path: str | Path) -> pd.DataFrame:
    """Read player_games from SQLite or DuckDB into one tidy frame."""
    connection = open_history(path)
    try:
        require_games(connection)
        sql = f"SELECT {', '.join((*TEXT, *STATS))} FROM player_games"
        if getattr(connection, "is_duckdb", False):
            frame = connection.raw.execute(sql).df()
        else:
            frame = pd.read_sql_query(sql, connection)
    finally:
        connection.close()
    return frame


def tidy(frame: pd.DataFrame) -> pd.DataFrame:
    """Same types whatever the source. A missing stat stays missing, never zero."""
    out = pd.DataFrame(index=frame.index)
    out["player_id"] = pd.to_numeric(frame["player_id"], errors="coerce")
    out["game_date"] = frame["game_date"].astype(str).str.slice(0, 10)
    for name in ("player_name", "team_abbreviation", "game_id", "matchup"):
        out[name] = frame[name].astype(object).where(frame[name].notna(), None)
    kind = frame["season_type"].astype(str).str.lower().str.replace(" ", "-", regex=False)
    out["regular"] = kind.str.startswith("regular")
    out["season"] = pd.to_numeric(frame["season"], errors="coerce")
    for name in STATS:
        source = frame[name] if name in frame else pd.Series(np.nan, index=frame.index)
        out[name] = pd.to_numeric(source, errors="coerce").astype("float32")
    keep = out["player_id"].notna() & out["season"].notna() & ~kind.str.contains("all-star|allstar|pre-?season")
    out = out[keep]
    out["player_id"] = out["player_id"].astype("int64")
    out["season"] = out["season"].astype("int32")
    # NaN >= 10 is False, so a missing stat never counts toward a double-double.
    out["tens"] = (out[list(BIG5)] >= 10).sum(axis=1).astype("float32")
    out["triple"] = (out[["pts", "reb", "ast"]] >= 10).all(axis=1).astype("float32")
    out["fg_miss"] = out["fga"] - out["fgm"]
    out["ft_miss"] = out["fta"] - out["ftm"]
    out["fg_pct"] = (out["fgm"] / out["fga"].where(out["fga"] > 0)).astype("float32")
    return out


class History:
    """Every past game in memory, with its context worked out once."""

    def __init__(self, frame: pd.DataFrame, *, stretches: bool = True) -> None:
        games = tidy(frame).drop_duplicates(["player_id", "game_id"])
        games = games.sort_values(["game_date", "game_id", "player_id"], kind="stable").reset_index(drop=True)
        self.games = games
        self.dates = games["game_date"].to_numpy().astype("U10")
        self.seasons = games["season"].to_numpy()
        self.players = games["player_id"].to_numpy()
        self.names = games["player_name"].to_numpy()
        self.regular = games["regular"].to_numpy()
        self.first_season = int(self.seasons.min())
        self.values: dict[str, np.ndarray] = {
            name: games[name].to_numpy()
            for name in (*STATS, "tens", "triple", "fg_miss", "ft_miss", "fg_pct")
        }
        self.rows_of = games.groupby("player_id").indices
        self._team_dates()
        self._absences()
        self._streaks()
        self._last_five()
        self.values["leads_all"] = leads_all(games)
        self.ceilings = self._ceilings()
        self.teams = team_table(games)
        self.wins = win_column(games, self.teams)
        self.career_points = games.groupby("player_id")["pts"].sum().to_dict()
        self.pairs = pair_table(games)
        self._matches: dict[tuple, np.ndarray] = {}
        self._season_start = {
            int(year): int(np.argmax(self.seasons >= year)) for year in np.unique(self.seasons)
        }
        self.franchise = franchises(games)
        self.teams["franchise"] = [
            self.team_name(code, season) for code, season in zip(self.teams["team_abbreviation"], self.teams["season"])
        ]
        # The slowest part to build, and only the scan command uses it.
        self.stretches = Stretches(self) if stretches else None

    # Context for every past game, all at once.
    def _team_dates(self) -> None:
        regular = self.games[self.games["regular"]]
        pairs = regular[["team_abbreviation", "season", "game_date"]].drop_duplicates()
        self.team_dates = {
            key: np.sort(part.to_numpy().astype("U10"))
            for key, part in pairs.groupby(["team_abbreviation", "season"])["game_date"]
        }

    def _absences(self) -> None:
        regular = self.games.loc[self.games["regular"], ["player_id", "team_abbreviation", "season", "game_date"]]
        order = regular.drop_duplicates(["team_abbreviation", "season", "game_date"]).copy()
        order["number"] = order.groupby(["team_abbreviation", "season"]).cumcount()
        merged = regular.merge(
            order.drop(columns="player_id"), on=["team_abbreviation", "season", "game_date"], how="left"
        )
        merged.index = regular.index
        group = merged.groupby("player_id")
        same = (group["team_abbreviation"].shift() == merged["team_abbreviation"]) & (
            group["season"].shift() == merged["season"]
        )
        missed = np.zeros(len(self.games), dtype="float32")
        missed[merged.index] = np.where(same, merged["number"] - group["number"].shift() - 1, 0)
        self.values["missed"] = missed

    def _streaks(self) -> None:
        regular = self.games[self.games["regular"]]
        keys = [regular["player_id"], regular["season"]]
        self.streaks: dict[str, np.ndarray] = {}
        for name, (stat, floor, _scope) in STREAKS.items():
            hit = regular[stat] >= floor
            block = (~hit).groupby(keys).cumsum()
            full = np.zeros(len(self.games), dtype="int32")
            full[regular.index] = hit.astype("int32").groupby([*keys, block]).cumsum().to_numpy()
            self.streaks[name] = full

    def _last_five(self) -> None:
        regular = self.games[self.games["regular"]]
        for stat, *_rest in LAST_FIVE:
            rolled = regular.groupby(["player_id", "season"])[stat].rolling(5).sum()
            full = np.full(len(self.games), np.nan, dtype="float32")
            full[rolled.index.get_level_values(-1)] = rolled.to_numpy()
            self.values[f"five_{stat}"] = full

    def _ceilings(self) -> dict[str, np.ndarray]:
        """For each row and stat, the most that player could realistically have had."""
        out = {}
        for name in ("reb", "ast", "stl", "blk", "tov", "oreb"):
            known = self.games[name].where(self.games[name] > 0)
            by_player = known.groupby(self.games["player_id"])
            top = np.ceil(by_player.transform("max") * BEST_CASE)
            out[name] = top.where(by_player.transform("count") >= KNOWN_GAMES, np.inf).to_numpy()
        return out

    # Lookups.
    def team_name(self, code: Any, season: int) -> str:
        """The franchise behind a team code. A brand-new season uses the code's latest one."""
        known = self.franchise.get((str(code), int(season)))
        if known is None:
            years = [year for name, year in self.franchise if name == str(code) and year < season]
            known = self.franchise[str(code), max(years)] if years else str(code)
        return known

    def cut(self, day: str) -> int:
        """Rows strictly before this date. Same-day games never count."""
        return int(np.searchsorted(self.dates, day))

    def since(self, stats: set[str]) -> int:
        return max(self.first_season, *(COMPLETE_SINCE[stat] for stat in stats))

    def matches(self, conditions: tuple[tuple[str, str, float], ...]) -> np.ndarray:
        key = tuple(sorted(conditions))
        if key not in self._matches:
            mask: np.ndarray | None = None
            for name, op, value in key:
                column = self.values[name]
                test = column >= value if op == ">=" else column <= value
                mask = test if mask is None else mask & test
            self._matches[key] = np.flatnonzero(mask)
        return self._matches[key]

    def could_match(self, conditions: tuple[tuple[str, str, float], ...], after: int | None, since: int) -> list[str] | None:
        """Old games that meet every number they recorded and are missing at least one.

        Anything not on this list is ruled out. None when the claim is not
        about plain box score numbers.
        """
        plain = plain_conditions(conditions)
        if plain is None:
            return None
        first = max(OFFICIAL_SINCE[NEEDS.get(name, name)] for name, _op, _value in plain)
        low = int(np.searchsorted(self.seasons, first))
        high = int(np.searchsorted(self.seasons, since))
        if after is not None:
            low = max(low, after + 1)
        if low >= high:
            return []
        possible, certain, blanks = self._meets(plain, low, high)
        rows = np.flatnonzero(possible & ~certain)
        rows = rows[np.argsort(-np.nan_to_num(self.values["pts"][low:high][rows]), kind="stable")]
        return [
            f"{self.names[low + r]}, {long_date(str(self.dates[low + r]))} "
            f"({int(np.nan_to_num(self.values['pts'][low + r]))} pts, no {'/'.join(NICE.get(n, n) for n, b in blanks.items() if b[r])})"
            for r in rows
        ]

    def _meets(
        self, plain: list[tuple[str, str, float]], low: int, high: int,
    ) -> tuple[np.ndarray, np.ndarray, dict[str, np.ndarray]]:
        """For old games: could each one match, does it surely match, and what is missing."""
        window = slice(low, high)
        possible, certain = np.ones(high - low, bool), np.ones(high - low, bool)
        blanks: dict[str, np.ndarray] = {}
        for name, op, value in plain:
            column = self.values[name][window]
            base = NEEDS.get(name, name)
            raw = self.values[base][window]
            blank = np.isnan(raw) | ((raw == 0) & (base in OFTEN_BLANK))
            met = (column >= value) if op == ">=" else (column <= value)
            if name == "fga" and op == "<=":
                blank &= ~(self.values["fgm"][window] > value)  # He made more than that.
            if op == ">=" and base in self.ceilings:
                blank &= self.ceilings[base][window] >= value
            possible &= met | blank
            certain &= met & ~blank
            blanks[base] = blank
        return possible, certain, blanks

    def before_tracking(self, conditions: tuple[tuple[str, str, float], ...] | None) -> str | None:
        """Someone who had the other numbers before one of these stats was counted.

        Empty when nobody did, so "NBA history" is true as it stands. None when
        there are no other numbers to go by.
        """
        plain = plain_conditions(conditions or ())
        if not plain:
            return None
        late = [name for name, _op, _value in plain if name in TRACKED_LATE]
        rest = [item for item in plain if item[0] not in TRACKED_LATE]
        low = int(np.searchsorted(self.seasons, 1980)) if any(name == "fg3m" for name, _op, _value in rest) else 0
        high = int(np.searchsorted(self.seasons, max((OFFICIAL_SINCE[name] for name in late), default=0)))
        if low >= high:
            return ""
        if not rest:
            return None
        possible, certain, _blanks = self._meets(rest, low, high)
        for name, op, value in plain:
            if name in late and OFFICIAL_SINCE[name] < max(OFFICIAL_SINCE[other] for other in late):
                # Counted in part of the window, so it can rule a game out there.
                column, kept = self.values[name][low:high], self.seasons[low:high] >= OFFICIAL_SINCE[name]
                missed = (column < value) if op == ">=" else (column > value)
                possible &= ~(kept & missed & ~(column == 0))
        certain &= possible
        rows = np.flatnonzero(certain if certain.any() else possible)
        if not len(rows):
            return ""
        best = low + int(rows[np.argmax(np.nan_to_num(self.values["pts"][low:high][rows]))])
        return f"{self.names[best]} {'had' if certain.any() else 'may have had'} the other numbers on {long_date(str(self.dates[best]))},"

    def earlier(self, found: np.ndarray, since: int, cut: int) -> tuple[np.ndarray, int | None]:
        """Matches inside the trusted window, and the latest one before it."""
        found = found[: np.searchsorted(found, cut)]
        start = np.searchsorted(self.seasons, since)
        split = np.searchsorted(found, start)
        return found[split:], int(found[split - 1]) if split else None


def leads_all(games: pd.DataFrame) -> np.ndarray:
    """1 when a player had the outright game high in all five main stats."""
    alone = np.ones(len(games), dtype=bool)
    for stat in BIG5:
        high = games.groupby("game_id")[stat].transform("max")
        top = games[stat] == high
        shared = top.groupby(games["game_id"]).transform("sum") > 1
        alone &= (top & ~shared & (high > 0)).to_numpy()
    return alone.astype("float32")


def team_table(games: pd.DataFrame) -> pd.DataFrame:
    """One row per team per game: the best few players, totals, and margin."""
    keys = ["game_id", "team_abbreviation"]
    if "line" not in games:
        games = games.assign(line="")
    base = games.groupby(keys, sort=False).agg(
        game_date=("game_date", "first"), season=("season", "first"),
        matchup=("matchup", "first"), score=("pts", "sum"), threes=("fg3m", "sum"),
        players=("player_id", "size"),
    )
    for stat, depth in (("pts", 3), ("reb", 2), ("ast", 2), ("blk", 2), ("tens", 2)):
        ranked = games[[*keys, stat, "player_name", "line"]].sort_values(stat, ascending=False, kind="stable")
        ranked = ranked[ranked[stat].notna()]
        place = ranked.groupby(keys, sort=False).cumcount()
        for rank in range(depth):
            part = ranked[place == rank].set_index(keys)
            base[f"{stat}{rank + 1}"] = part[stat]
            base[f"{stat}{rank + 1}_name"] = part["player_name"]
            base[f"{stat}{rank + 1}_line"] = part["line"]
    base = base.reset_index()
    total = base.groupby("game_id")["score"].transform("sum")
    pair = base.groupby("game_id")["score"].transform("size") == 2
    base["margin"] = np.where(pair, 2 * base["score"] - total, np.nan)
    base["duo"] = base["pts1"] + base["pts2"]
    return base.sort_values(["game_date", "game_id"], kind="stable").reset_index(drop=True)


def win_column(games: pd.DataFrame, teams: pd.DataFrame) -> np.ndarray:
    """1 for a win, 0 for a loss, blank when the game is missing a team."""
    margin = teams.set_index(["game_id", "team_abbreviation"])["margin"]
    margin = margin[~margin.index.duplicated()]
    keys = pd.MultiIndex.from_frame(games[["game_id", "team_abbreviation"]])
    values = margin.reindex(keys).to_numpy()
    return np.where(np.isnan(values), np.nan, values > 0).astype("float32")


def franchises(games: pd.DataFrame) -> dict[tuple[str, int], str]:
    """One name per franchise, so a move or a new abbreviation is not a new team.

    When one team code disappears and a new one shows up the next season with
    much of the same roster, it is the same franchise (Cincinnati to Kansas City,
    Seattle to Oklahoma City, or two sources spelling Phoenix differently).
    """
    rosters: dict[int, dict[str, set[int]]] = {}
    for (season, team), players in games.groupby(["season", "team_abbreviation"])["player_id"]:
        rosters.setdefault(int(season), {})[str(team)] = set(players)
    names: dict[tuple[str, int], str] = {}
    before: dict[str, set[int]] = {}
    last = 0
    for season in sorted(rosters):
        now = rosters[season]
        gone = {team: players for team, players in before.items() if team not in now}
        for team, players in now.items():
            if team in before:
                names[team, season] = names[team, last]
                continue
            old = max(gone, key=lambda code: len(gone[code] & players), default=None)
            same = old is not None and len(gone[old] & players) >= 4
            names[team, season] = names[old, last] if same else f"{team}-{season}"
        before, last = now, season
    return names


PAIR_STATS = ("pts", "reb", "ast", "fg3m", "ftm")


def pair_table(games: pd.DataFrame) -> pd.DataFrame:
    """Teammates who both scored 25+, with the lower of the two numbers in each stat."""
    keep = games[games["pts"] >= 25][["game_id", "team_abbreviation", "game_date", "season", "matchup", "player_id", "player_name", *PAIR_STATS]]
    both = keep.merge(keep[["game_id", "team_abbreviation", "player_id", "player_name", *PAIR_STATS]], on=["game_id", "team_abbreviation"], suffixes=("", "_2"))
    both = both[both["player_id"] < both["player_id_2"]].copy()
    for stat in PAIR_STATS:
        # A blank for either player stays blank.
        both[f"low_{stat}"] = np.minimum(both[stat].to_numpy(), both[f"{stat}_2"].to_numpy())
    return both.sort_values(["game_date", "game_id"], kind="stable").reset_index(drop=True)


def pair_gaps(past: pd.DataFrame, chosen: tuple, points: int, since: int, older: Any) -> list[str]:
    """Old teammate pairs who could match but are missing a number."""
    first = max(OFFICIAL_SINCE[stat] for stat, _v, _n in chosen)
    old = past[(past["season"] < since) & (past["season"] >= first) & (past["low_pts"] >= points)]
    if older is not None:
        old = old[old["game_date"] > str(older["game_date"])]
    possible, certain = np.ones(len(old), bool), np.ones(len(old), bool)
    for stat, value, _noun in chosen:
        for column in (stat, f"{stat}_2"):
            numbers = old[column].to_numpy(dtype="float64")
            blank = np.isnan(numbers) | ((numbers == 0) & (stat in OFTEN_BLANK))
            possible &= (numbers >= value) | blank
            certain &= (numbers >= value) & ~blank
    left = old[possible & ~certain].sort_values("low_pts", ascending=False)
    return [
        f"{pair.player_name} and {pair.player_name_2}, {long_date(str(pair.game_date))} ({int(pair.pts)} and {int(pair.pts_2)} pts)"
        for pair in left.itertuples()
    ]


def pair_line(pair: Any) -> str:
    """Each teammate's own numbers, not the team's."""
    def one(name: str, tail: str) -> str:
        shown = [(int(getattr(pair, stat + tail)), noun) for stat, noun in zip(PAIR_STATS, ("pts", "reb", "ast", "threes", "FT")) if getattr(pair, stat + tail) == getattr(pair, stat + tail)]
        return f"{name}: " + ", ".join(f"{value} {noun}" for value, noun in shown)

    return f"{one(pair.player_name, '')}; {one(pair.player_name_2, '_2')}"


def scan_pairs(history: History, tonight: pd.DataFrame, day: str) -> list[Flag]:
    """Two teammates who both hit the same set of marks."""
    past = history.pairs[history.pairs["game_date"] < day]
    flags: list[Flag] = []
    for pair in tonight.itertuples():
        points = floor_to(pair.low_pts, 5)
        options = [
            (stat, value, noun)
            for stat, value, noun in (
                ("reb", floor_to(pair.low_reb, 5) if pair.low_reb >= 10 else 0, "rebounds"),
                ("ast", floor_to(pair.low_ast, 5) if pair.low_ast >= 5 else 0, "assists"),
                ("fg3m", int(pair.low_fg3m) if pair.low_fg3m >= 4 else 0, "threes"),
                ("ftm", int(pair.low_ftm) if pair.low_ftm >= 7 else 0, "free throws"),
            )
            if value
        ]
        counts: dict[tuple, int] = {}
        for size in range(1, len(options) + 1):
            for chosen in itertools.combinations(options, size):
                since = history.since({"pts", *(stat for stat, _v, _n in chosen)})
                old = past[(past["season"] >= since) & (past["low_pts"] >= points)]
                for stat, value, _noun in chosen:
                    old = old[old[f"low_{stat}"] >= value]
                counts[chosen] = len(old)
                shorter = [counts[part] for n in range(1, size) for part in itertools.combinations(chosen, n)]
                if len(old) > MAX_PAIR[points >= 30] or (shorter and len(old) * GAIN > min(shorter)):
                    continue
                names = {"pts", *(stat for stat, _v, _n in chosen)}
                gone = past[(past["season"] < since) & (past["low_pts"] >= points)]
                for stat, value, _noun in chosen:
                    gone = gone[gone[f"low_{stat}"] >= value]
                last, older = tail(old), tail(gone)
                match = last if last is not None else older

                def named(item: Any) -> tuple[str, str] | None:
                    return None if item is None else (join([item["player_name"], item["player_name_2"]]), str(item["game_date"]))

                known = named(last)
                flag = Flag(
                    day, join([pair.player_name, pair.player_name_2]), pair.team_abbreviation, pair.matchup,
                    pair_line(pair), "teammates",
                    "two teammates each with " + join([f"{points}+ points", *(f"{v}+ {n}" for _s, v, n in chosen)]),
                    len(old), f"since {season_label(since)}", None, None,
                    interest(len(old), 1 + (size - 1) / 2, day, None if known is None else known[1]),
                    bref_url(pair.matchup, day, int(pair.season)),
                    None if match is None else bref_url(match["matchup"], str(match["game_date"]), int(match["season"])),
                )
                gaps = None if last is not None else pair_gaps(past, chosen, points, since, older)
                flags.append(describe(history, flag, names, known, named(older), since, gaps))
    return flags


def tail(frame: pd.DataFrame) -> Any:
    return frame.iloc[-1] if len(frame) else None


def scan_stretches(history: History, row: Any, won: float, cut: int) -> list[Flag]:
    if history.stretches is None:
        return []
    known = history.rows_of.get(row.player_id, np.empty(0, dtype=int))
    before = known[: np.searchsorted(known, cut)]
    flags = []
    for item in history.stretches.for_line(row, won, before, cut):
        flags.append(
            row_flag(
                history, row, item.kind, item.text, item.players, item.since, item.last_row, item.older_row,
                set(item.stats), 1 + (item.parts - 1) / 3, players=True, gaps=item.gaps,
                own=item.own_row, untracked=item.untracked,
            )
        )
    return flags


def margin_words(margin: float) -> str:
    return "unknown" if margin != margin else f"{int(margin):+d}"


def floor_to(value: float, step: int) -> int:
    return int(value // step * step)


def line_context(history: History, row: Any, cut: int) -> dict[str, Any]:
    """The same context as history has, for one new line."""
    known = history.rows_of.get(row.player_id, np.empty(0, dtype=int))
    known = known[: np.searchsorted(known, cut)]
    context: dict[str, Any] = {"missed": 0.0, "streaks": {}, "before": known}
    if not row.regular:
        return context
    known = known[(history.seasons[known] == row.season) & history.regular[known]]
    last = int(known[-1]) if len(known) else None
    for name, (stat, floor, _scope) in STREAKS.items():
        hit = getattr(row, stat) >= floor
        context["streaks"][name] = (1 + (int(history.streaks[name][last]) if last is not None else 0)) if hit else 0
    if last is not None and history.games["team_abbreviation"].iat[last] == row.team_abbreviation:
        dates = history.team_dates.get((row.team_abbreviation, row.season), np.empty(0, dtype="U10"))
        context["missed"] = float(
            np.searchsorted(dates, row.game_date) - np.searchsorted(dates, history.dates[last], side="right")
        )
    if len(known) >= 4:
        for stat, *_rest in LAST_FIVE:
            context[f"five_{stat}"] = float(history.values[stat][known[-4:]].sum() + getattr(row, stat))
    return context


def pieces(row: Any) -> dict[str, tuple[tuple[str, str, float], str, bool]]:
    """Single stats on this line worth combining: condition, words, final only."""
    found: dict[str, tuple[tuple[str, str, float], str, bool]] = {}

    def add(name: str, stat: str, op: str, value: float, words: str, final: bool = False) -> None:
        found[name] = ((stat, op, float(value)), words, final)

    if row.pts >= 30:
        add("pts", "pts", ">=", floor_to(row.pts, 5), f"{floor_to(row.pts, 5)}+ points")
    if row.reb >= 12:
        value = floor_to(row.reb, 5)
        add("reb", "reb", ">=", value, f"{value}+ rebounds")
    if row.ast >= 10:
        value = floor_to(row.ast, 5)
        add("ast", "ast", ">=", value, f"{value}+ assists")
    for stat, noun, floor in (
        ("stl", "steals", 5), ("blk", "blocks", 5), ("fg3m", "threes", 7),
        ("ftm", "free throws", 16), ("oreb", "offensive rebounds", 10), ("tov", "turnovers", 8),
    ):
        value = getattr(row, stat)
        if value >= floor:
            add(stat, stat, ">=", value, f"{int(value)}+ {noun}")
    if row.stl >= 6 or row.blk >= 7:
        # Around a big defensive night, ordinary scoring and passing are part of the story.
        if 20 <= row.pts < 30:
            add("pts", "pts", ">=", floor_to(row.pts, 5), f"{floor_to(row.pts, 5)}+ points")
        if 5 <= row.ast < 10:
            add("ast", "ast", ">=", row.ast, f"{int(row.ast)}+ assists")
    order = ("pts", "reb", "ast")
    found = dict(sorted(found.items(), key=lambda pair: order.index(pair[0]) if pair[0] in order else len(order)))
    if row.triple:
        add("triple", "triple", ">=", 1, "a triple-double")
    if row.tov == 0 and (row.ast >= 10 or row.pts >= 40):
        add("no_tov", "tov", "<=", 0, "0 turnovers", True)
    return found


def stat_scope(name: str) -> set[str]:
    return {
        "tens": {"stl", "blk"}, "triple": {"reb", "ast"}, "fg_miss": {"fga"}, "ft_miss": {"fta"},
        "fg_pct": {"fga"}, "leads_all": {"stl", "blk"},
    }.get(name, {name.removeprefix("five_")})


def line_claims(row: Any, context: dict[str, Any]) -> list[Claim]:
    claims: list[Claim] = []

    def one(kind: str, text: str, *conditions: tuple[str, str, float], final: bool = False, group: str = "") -> None:
        claims.append(Claim(kind, text, tuple(conditions), 1, final, group))

    found = pieces(row)
    for size in (1, 2, 3):
        for names in itertools.combinations(found, size):
            if "triple" in names and names != ("triple",):
                # A triple-double already says 10 rebounds and 10 assists.
                if any(found[n][0][2] <= 10 for n in names if n in {"reb", "ast"}):
                    continue
            claims.append(
                Claim(
                    "stat line", join([found[n][1] for n in names]),
                    tuple(found[n][0] for n in names), size, any(found[n][2] for n in names),
                )
            )
    if row.pts >= 40 and row.reb >= 10 and row.ast >= 10:
        # The line people quote, even when two of the three stats would be just as rare.
        marks = tuple((stat, ">=", float(floor_to(getattr(row, stat), 5))) for stat in ("pts", "reb", "ast"))
        one("stat line", join([f"{int(v)}+ {n}" for (_s, _o, v), n in zip(marks, ("points", "rebounds", "assists"))]), *marks)
    if row.tens >= 4:
        one("stat line", "a quadruple-double", ("tens", ">=", 4))
    if min(getattr(row, stat) for stat in BIG5) >= 5:
        five = tuple((stat, ">=", 5.0) for stat in BIG5)
        one("stat line", "a five-by-five", *five)
        if row.pts >= 20:
            points = floor_to(row.pts, 10)
            one("stat line", f"a {points}-point five-by-five", ("pts", ">=", points), *five[1:])
    if row.fga >= 20 and row.fg_pct >= 0.6:
        for shots in sorted({floor_to(row.fga, 5), int(row.fga)}):
            one("shooting", f"60%+ shooting on {shots}+ shots", ("fga", ">=", shots), ("fg_pct", ">=", 0.6), final=True, group="shooting")
    if row.pts >= 35 and 0 < row.fga <= 16:
        points = floor_to(row.pts, 5)
        one("shooting", f"{points}+ points on {int(row.fga)} shots or fewer", ("pts", ">=", points), ("fga", "<=", row.fga), final=True)
    if row.fga >= 10 and row.fg_miss == 0:
        one("shooting", f"perfect shooting on {int(row.fga)}+ shots", ("fga", ">=", row.fga), ("fg_miss", "<=", 0), final=True)
    if row.fta >= 16 and row.ft_miss == 0:
        one("shooting", f"perfect free throws on {int(row.fta)}+ attempts", ("fta", ">=", row.fta), ("ft_miss", "<=", 0), final=True)
    if row.fga >= 10 and row.fgm == 0:
        one("low number", f"0 made shots on {int(row.fga)}+ tries", ("fga", ">=", row.fga), ("fgm", "<=", 0), final=True)
    if (row.fga >= 11 and row.fgm == 1) or (row.fga >= 15 and row.fgm == 2):
        one("low number", f"{int(row.fgm)} made shot{'s' if row.fgm > 1 else ''} or fewer on {int(row.fga)}+ tries", ("fga", ">=", row.fga), ("fgm", "<=", row.fgm), final=True)
    if row.fta >= 6 and row.ftm == 0:
        one("low number", f"0 made free throws on {int(row.fta)}+ tries", ("fta", ">=", row.fta), ("ftm", "<=", 0), final=True)
    if row.pts == 0 and row.min >= 38:
        one("low number", f"0 points in {int(row.min)}+ minutes", ("min", ">=", row.min), ("pts", "<=", 0), final=True)
    if row.pts >= 25 and row.min <= 20:
        points = floor_to(row.pts, 5)
        one("stat line", f"{points}+ points in 20 minutes or less", ("pts", ">=", points), ("min", "<=", 20), final=True)
    if row.plus_minus >= 45 or row.plus_minus <= -45:
        op, words = (">=", "or better") if row.plus_minus > 0 else ("<=", "or worse")
        one("plus-minus", f"a plus-minus of {int(row.plus_minus):+d} {words}", ("plus_minus", op, row.plus_minus), final=True)
    if context["missed"] >= 5 and row.pts >= 25:
        points = floor_to(row.pts, 5)
        for games in (5, 9, 20):
            if context["missed"] >= games:
                one("return", f"{points}+ points in the first game back after missing {games}+ team games", ("missed", ">=", games), ("pts", ">=", points), group="return")
    if getattr(row, "leads_all", 0):
        one("game high", "led everyone in points, rebounds, assists, steals and blocks", ("leads_all", ">=", 1), final=True)
    for stat, noun, floor, step in LAST_FIVE:
        value = context.get(f"five_{stat}", math.nan)
        if value >= floor:
            value = floor_to(value, step)
            one("last five games", f"{value}+ {noun} over five games", (f"five_{stat}", ">=", value))
    return claims


def without_plus(text: str) -> str:
    """'161+ points' to '161 points', for numbers that are exactly what he had."""
    return re.sub(r"(\d)\+ ", r"\1 ", text)


def join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def years_since(day: str, then: str | None) -> float:
    if then is None:
        return 0.0
    return (date.fromisoformat(day) - date.fromisoformat(then)).days / 365.25


def interest(earlier: int, parts: int, day: str, last: str | None) -> float:
    """Higher is better: rare first, then long ago, minus a price for each extra stat."""
    value = -math.log2(earlier + 1) - 1.5 * (parts - 1)
    return value + (3.0 if earlier == 0 else min(years_since(day, last), 20) / 10)


def widest(history: History, claims: list[Claim], cut: int) -> list[Claim]:
    """Of several ways to say one thing, keep the widest that is as rare as the narrowest.

    "After missing 5+ games" says more than "after missing 9+ games" when
    nobody has done either.
    """
    kept: list[Claim] = []
    groups: dict[str, list[Claim]] = {}
    for claim in claims:
        if claim.group:
            groups.setdefault(claim.group, []).append(claim)
        else:
            kept.append(claim)
    for options in groups.values():  # Listed widest first.
        found = [history.matches(claim.conditions) for claim in options]
        counts = [int(np.searchsorted(rows, cut)) for rows in found]
        kept.append(options[counts.index(min(counts))])
    return kept


def scan_line(history: History, row: Any, cut: int, *, final: bool = True) -> list[Flag]:
    context = line_context(history, row, cut)
    kept: dict[frozenset, int] = {}
    flags: list[Flag] = []

    def flag(kind: str, text: str, inside: np.ndarray, older: int | None, since: int, parts: int, stats: set[str],
             conditions: tuple | None = None) -> None:
        last = int(inside[-1]) if len(inside) else None
        gaps = history.could_match(conditions, older, since) if last is None and conditions else None
        untracked = history.before_tracking(conditions) if last is None and older is None else None
        flags.append(
            row_flag(history, row, kind, text, len(inside), since, last, older, stats, float(parts), gaps=gaps, untracked=untracked)
        )

    for claim in widest(history, line_claims(row, context), cut):
        stats = set().union(*(stat_scope(name) for name, _op, _value in claim.conditions))
        since = history.since(stats)
        inside, older = history.earlier(history.matches(claim.conditions), since, cut)
        if any(op == "<=" and name in {"tov", "min", "fga"} for name, op, _value in claim.conditions):
            older = None  # Some old sources store a zero for a stat nobody kept.
        count = len(inside)
        kept[frozenset(claim.conditions)] = count
        if claim.final_only and not final:
            continue
        drought = count and years_since(row.game_date, str(history.dates[inside[-1]])) >= DROUGHT_YEARS
        if count > (DROUGHT_EARLIER if drought else MAX_EARLIER[claim.parts]):
            continue
        if claim.kind == "stat line" and claim.parts > 1:
            simpler = min(
                kept[frozenset(part)]
                for size in range(1, claim.parts)
                for part in itertools.combinations(claim.conditions, size)
                if frozenset(part) in kept
            )
            if count * GAIN > simpler or simpler < GAIN:
                continue
        # A plus sign means the number was rounded down to a mark. If every
        # number is his real one, say it plainly.
        exact = all(
            value == (getattr(row, name) if hasattr(row, name) else context.get(name))
            for name, op, value in claim.conditions if op == ">="
        )
        text = without_plus(claim.text) if exact else claim.text
        flag(claim.kind, text, inside, older, since, claim.parts, stats, claim.conditions)
        # On a tie, lead with what people notice first.
        used = {name for name, _op, _value in claim.conditions}
        flags[-1].score += 0.5 * bool(used & {"pts", "triple"}) - 0.5 * len(used & {"ftm", "oreb"})
        if {"pts", "reb", "ast"} <= used:
            flags[-1].score += 0.6
        # A strange bad night is as good a story as a great one.
        bad = claim.kind == "low number" or any(name == "tov" and op == ">=" for name, op, _v in claim.conditions)
        if bad or (claim.kind == "plus-minus" and row.plus_minus < 0):
            flags[-1].score += BAD_NIGHT + 1.5 * (claim.parts - 1)  # The pile-up is the point.
        elif claim.parts == 2 and count > 10 and not drought:
            flags.pop()  # Two stats together should be rarer than this.
            continue
        # A huge night beats a season average.
        if used & {"pts", "fgm", "fg_pct", "triple"}:
            size = float(np.nansum([row.pts, 0.7 * row.reb, row.ast]))
            flags[-1].score += max(0.0, min(3.0, (size - 50) / 8))
    for name, length in context["streaks"].items():
        if not streak_mark(length):
            continue
        since = history.since({STREAKS[name][2]})
        inside, older = history.earlier(np.flatnonzero(history.streaks[name] == length), since, cut)
        if len(inside) > MAX_STREAKS:
            continue
        flag("streak", f"{length} straight {name} in one season", inside, older, since, 1, {STREAKS[name][2]})
    return flags


def row_flag(
    history: History, row: Any, kind: str, text: str, earlier: int, since: int, last: int | None,
    older: int | None, stats: set[str], parts: float, *, players: bool = False,
    gaps: list[str] | None = None, own: int | None = None, untracked: str | None = None,
) -> Flag:
    """One player's flag, scored by how rare it is, who did it last, and how good tonight was."""
    match = last if last is not None else older

    def named(index: int | None) -> tuple[str, str] | None:
        return None if index is None else (history.names[index], str(history.dates[index]))

    known = named(last)
    if own is not None and (match is None or own > match):
        # He has done this before, so it is one step less rare and not as fresh.
        score = interest(earlier + 1, parts, row.game_date, str(history.dates[own]))
    else:
        own = None
        score = interest(earlier, parts, row.game_date, None if known is None else known[1])
    if match is not None and history.players[match] != row.player_id:
        score += 1.5 * min(history.career_points.get(int(history.players[match]), 0) / 20000, 1)
    if kind in RUNS:
        score += float(max(-1.0, min(1.0, (row.pts + 0.7 * row.reb + row.ast - 38) / 15))) if row.pts == row.pts else 0
        score -= 0.4 * len(stats & {"stl", "blk"})
        score -= START_COST * (kind in {"season start", "rookie start", "new team"})
    flag = Flag(
        row.game_date, row.player_name, row.team_abbreviation, row.matchup, box_line(row), kind, text,
        earlier, f"since {season_label(since)}", None, None, score,
        bref_url(row.matchup, row.game_date, row.season),
        None if match is None else bref_url(
            history.games["matchup"].iat[match], str(history.dates[match]), int(history.seasons[match])
        ),
        counts_players=players,
        own_date=None if own is None else str(history.dates[own]),
        own_url=None if own is None else bref_url(
            history.games["matchup"].iat[own], str(history.dates[own]), int(history.seasons[own])
        ),
    )
    return describe(history, flag, stats, known, named(older), since, gaps, untracked)


def box_line(row: Any) -> str:
    def show(value: float) -> str:
        return "?" if value != value else str(int(value))

    return (
        f"{show(row.pts)} pts, {show(row.reb)} reb, {show(row.ast)} ast, {show(row.stl)} stl, "
        f"{show(row.blk)} blk, {show(row.fgm)}-{show(row.fga)} FG, {show(row.tov)} TO"
    )


def scan_teams(history: History, tonight: pd.DataFrame, day: str, *, final: bool = True) -> list[Flag]:
    """Teammates in the same game, and the team result."""
    past = history.teams[history.teams["game_date"] < day]
    flags: list[Flag] = []
    for team in tonight.itertuples():
        tests: list[tuple[str, str, tuple[tuple[str, str, float], ...], str, str, bool]] = []

        def add(kind: str, text: str, tests_: tuple, who: str, scope: str, only_final: bool = False) -> None:
            tests.append((kind, text, tests_, who, scope, only_final))

        def names(stat: str, count: int) -> str:
            return join([str(getattr(team, f"{stat}{rank + 1}_name")) for rank in range(count)])

        if team.pts2 >= 35:
            value = floor_to(team.pts2, 5)
            add("teammates", f"two teammates with {value}+ points each", (("pts2", ">=", value),), names("pts", 2), "pts")
        if team.duo >= 80:
            value = floor_to(team.duo, 5)
            add("teammates", f"two teammates combining for {value}+ points", (("duo", ">=", value),), names("pts", 2), "pts")
        if team.pts3 >= 25:
            value = floor_to(team.pts3, 5)
            add("teammates", f"three teammates with {value}+ points each", (("pts3", ">=", value),), names("pts", 3), "pts")
        for stat, noun, floor in (("reb", "rebounds", 18), ("ast", "assists", 13), ("blk", "blocks", 6)):
            value = getattr(team, f"{stat}2")
            if value >= floor:
                add("teammates", f"two teammates with {int(value)}+ {noun} each", ((f"{stat}2", ">=", value),), names(stat, 2), stat)
        if team.tens2 >= 3:
            add("teammates", "two teammates with triple-doubles", (("tens2", ">=", 3),), names("tens", 2), "stl")
        if team.score >= 145:
            add("team", f"a team scoring {int(team.score)}+ points", (("score", ">=", team.score),), team.team_abbreviation, "team")
        if team.threes >= 24:
            add("team", f"a team making {int(team.threes)}+ threes", (("threes", ">=", team.threes),), team.team_abbreviation, "team")
        if team.margin >= 45:
            add("team", f"a win by {int(team.margin)}+ points", (("margin", ">=", team.margin),), team.team_abbreviation, "team", True)
        if team.score <= 75:
            add("team", f"a team held to {int(team.score)} points or fewer", (("score", "<=", team.score),), team.team_abbreviation, "team", True)
        if final and team.players >= 7:
            flags.extend(franchise_records(history, team, past, day))
        for kind, text, conditions, who, scope, only_final in tests:
            if kind == "team":
                text = without_plus(text)
            if only_final and not final:
                continue
            if kind == "team" and team.players < 7:
                continue  # A half-loaded game is not a record low.
            since = history.since({scope})
            mask = past["season"] >= since
            if scope == "team":
                mask &= past["players"] >= 7
            for name, op, value in conditions:
                mask &= past[name] >= value if op == ">=" else past[name] <= value
            old = past[mask]
            if len(old) > MAX_TEAM:
                continue
            gone = past[past["season"] < since]
            for name, op, value in conditions:
                gone = gone[gone[name] >= value] if op == ">=" else gone.iloc[:0]
            last, older = tail(old), tail(gone)
            match = last if last is not None else older

            def named(item: Any) -> tuple[str, str] | None:
                if item is None:
                    return None
                if kind == "team":
                    return str(item["team_abbreviation"]), str(item["game_date"])
                stem = "pts" if conditions[0][0] == "duo" else conditions[0][0][:-1]
                count = 3 if conditions[0][0] == "pts3" else 2
                return join([str(item[f"{stem}{rank + 1}_name"]) for rank in range(count)]), str(item["game_date"])

            known = named(last)
            shown = f"{team.team_abbreviation} {int(team.score)}, margin {margin_words(team.margin)}"
            if kind == "teammates":
                stem = "pts" if conditions[0][0] == "duo" else conditions[0][0][:-1]
                count = 3 if conditions[0][0] == "pts3" else 2
                shown = "; ".join(f"{getattr(team, f'{stem}{n + 1}_name')}: {getattr(team, f'{stem}{n + 1}_line')}" for n in range(count))
            flag = Flag(
                day, who, team.team_abbreviation, team.matchup, shown,
                kind, text, len(old), f"since {season_label(since)}", None, None,
                interest(len(old), 1, day, None if known is None else known[1]),
                bref_url(team.matchup, day, int(team.season)),
                None if match is None else bref_url(match["matchup"], str(match["game_date"]), int(match["season"])),
            )
            flags.append(describe(history, flag, {scope}, known, named(older), since))
    return flags


def contrived(item: Flag) -> bool:
    """A pace stat somebody matched a few years ago is a stat nobody asked for."""
    if item.kind not in STARTS:
        return False
    last = max(filter(None, (item.last_date, item.own_date)), default=None)
    recent = last is not None and years_since(item.game_date, last) < START_YEARS
    return recent or item.score < POST_SCORE


def too_recent(item: Flag) -> bool:
    if item.last_date is None or item.earlier < 2 or (item.earlier <= STALE_BUT_RARE and item.kind not in RUNS):
        return False
    return (date.fromisoformat(item.game_date) - date.fromisoformat(item.last_date)).days < STALE_DAYS


TEAM_MARKS = (
    ("margin", 40, 1, "the biggest win in {team} {span}, by {value}"),
    ("score", 145, 1, "the most points in {team} {span}, {value}"),
    ("threes", 24, 1, "the most threes in {team} {span}, {value}"),
    ("score", 72, -1, "the fewest points in {team} {span}, {value}"),
)


def franchise_records(history: History, team: Any, past: pd.DataFrame, day: str) -> list[Flag]:
    """Best or worst ever for that team, following it through moves."""
    marks = [
        mark for mark in TEAM_MARKS
        if getattr(team, mark[0]) == getattr(team, mark[0]) and getattr(team, mark[0]) * mark[2] >= mark[1] * mark[2]
    ]
    if not marks:
        return []
    own = past[past["franchise"] == history.team_name(team.team_abbreviation, team.season)]
    own = own[own["players"] >= 7]
    if len(own) < 800:
        return []  # Ten seasons, so a young or half-loaded team does not set records nightly.
    span = "history" if history.first_season <= 1947 else f"games since {season_label(history.first_season)}"
    flags = []
    for stat, _floor, sign, text in marks:
        value = getattr(team, stat)
        if not (own[stat].dropna() * sign < value * sign).all():
            continue
        flag = Flag(
            day, team.team_abbreviation, team.team_abbreviation, team.matchup,
            f"{team.team_abbreviation} {int(team.score)}, margin {margin_words(team.margin)}", "franchise record",
            text.format(team=team.team_abbreviation, span=span, value=int(value)), 0, f"since {season_label(int(own['season'].min()))}",
            None, None, 3.0, bref_url(team.matchup, day, int(team.season)),
        )
        best = own.loc[(own[stat] * sign).idxmax()]
        flag.stats = (stat,)
        flag.wording = f"old mark: {int(best[stat])} on {long_date(str(best['game_date']))}"
        flag.check_first = "team records come from adding up player lines. Check the team's record book."
        flags.append(flag)
    return flags


def rank(flags: list[Flag], top: int) -> list[Flag]:
    """Best claim per player or group, the next two as extras, best stories first."""
    best: dict[tuple[str, str], Flag] = {}
    flags = [item for item in flags if not too_recent(item) and not contrived(item)]
    for item in sorted(flags, key=lambda flag: (-flag.score, flag.who, flag.claim)):
        key = (item.team, item.who)
        if key not in best:
            best[key] = item
        elif len(best[key].also) < 2 and item.kind != best[key].kind:
            best[key].also.append(f"{item.claim}: {item.sentence()}")
            best[key].also_families.append(item.family)
    ranked = sorted(best.values(), key=lambda flag: (-flag.score, flag.who))[:top]
    for item in ranked[:POST_PER_NIGHT]:
        item.pick = bool(item.score >= POST_SCORE)
    return ranked


class Memory:
    """What was already flagged, so the same story does not run every night."""

    def __init__(self) -> None:
        self.told: dict[tuple[str, str], tuple[str, float]] = {}

    def fresh(self, flags: list[Flag]) -> list[Flag]:
        kept = []
        for item in flags:
            day, score = self.told.get((item.who, item.family), ("", 0.0))
            wait = {"start": START_REPEAT_DAYS, "run": TOTALS_REPEAT_DAYS}.get(item.family, REPEAT_DAYS)
            recent = day and (date.fromisoformat(item.game_date) - date.fromisoformat(day)).days < wait
            upgraded = item.score >= POST_SCORE > score  # A "maybe" never blocks a real one.
            if not recent or upgraded or item.score >= score + CLEARLY_BETTER:
                kept.append(item)
        return kept

    def remember(self, shown: list[Flag]) -> None:
        for item in shown:
            for family in (item.family, *item.also_families):
                self.told[item.who, family] = (item.game_date, item.score)


def scan_games(history: History, games: pd.DataFrame, *, final: bool = True) -> list[Flag]:
    """All flags for one date. ``games`` is a tidy frame of that date's lines."""
    if games.empty:
        return []
    day = str(games["game_date"].iloc[0])
    cut = history.cut(day)
    games = games.copy()
    games["leads_all"] = leads_all(games)
    flags: list[Flag] = []
    games["line"] = [
        ", ".join(f"{int(value)} {noun}" for value, noun in zip(numbers, ("pts", "reb", "ast")) if value == value)
        for numbers in games[["pts", "reb", "ast"]].itertuples(index=False)
    ]
    teams = team_table(games)
    wins = win_column(games, teams)
    for row, won in zip(games.itertuples(), wins):
        flags.extend(scan_line(history, row, cut, final=final))
        if final:  # Totals and averages move until the game ends.
            flags.extend(scan_stretches(history, row, float(won), cut))
    flags.extend(scan_teams(history, teams, day, final=final))
    flags.extend(scan_pairs(history, pair_table(games), day))
    return flags


def scan_range(history: History, start: str, end: str, *, top: int = 5) -> dict[str, list[Flag]]:
    """Flags for each night. The weeks before are scanned too, so repeats are caught on day one."""
    warm = str(date.fromisoformat(start) - timedelta(days=START_REPEAT_DAYS))
    memory, nights = Memory(), {}
    for day in (str(day) for day in np.unique(history.dates) if warm <= day <= end):
        shown = rank(memory.fresh(scan_games(history, history.games[history.dates == day])), top)
        memory.remember(shown)
        if day >= start:
            nights[day] = shown
    return nights


def season_of(day: str) -> int:
    """Season files are named by the ending year. October starts the next one."""
    when = date.fromisoformat(day)
    return when.year + 1 if when.month >= 9 else when.year


def live_games(payload: dict[str, Any]) -> tuple[pd.DataFrame, bool]:
    """Turn one NBA live box score into tidy lines. Returns the lines and whether it is final."""
    game = payload["game"]
    day = str(game.get("gameEt") or game["gameTimeUTC"])[:10]
    teams = (game["awayTeam"], game["homeTeam"])
    rows = []
    for team, other, mark in ((*teams, "@"), (*teams[::-1], "vs.")):
        for player in team["players"]:
            if str(player.get("played")) != "1":
                continue
            stats = player["statistics"]
            clock = str(stats.get("minutes") or "PT0M")
            rows.append({
                "player_id": player["personId"], "player_name": player["name"],
                "team_abbreviation": team["teamTricode"], "game_id": game["gameId"], "game_date": day,
                "season": season_of(day), "season_type": "regular-season",
                "matchup": f"{team['teamTricode']} {mark} {other['teamTricode']}",
                "min": minutes(clock), "pts": stats.get("points"), "reb": stats.get("reboundsTotal"),
                "ast": stats.get("assists"), "stl": stats.get("steals"), "blk": stats.get("blocks"),
                "fg3m": stats.get("threePointersMade"), "fgm": stats.get("fieldGoalsMade"),
                "fga": stats.get("fieldGoalsAttempted"), "ftm": stats.get("freeThrowsMade"),
                "fta": stats.get("freeThrowsAttempted"), "oreb": stats.get("reboundsOffensive"),
                "tov": stats.get("turnovers"), "plus_minus": stats.get("plusMinusPoints"),
            })
    frame = pd.DataFrame(rows, columns=[*TEXT, *STATS])
    return tidy(frame), int(game.get("gameStatus", 0)) == 3


def minutes(clock: str) -> float:
    """PT34M12.00S is 34 minutes."""
    whole, _, rest = clock.removeprefix("PT").partition("M")
    return round(float(whole or 0) + float(rest.rstrip("S") or 0) / 60)


def format_flags(by_day: dict[str, list[Flag]], lines: dict[str, int] | None = None) -> str:
    out: list[str] = []
    for day, flags in by_day.items():
        size = f" ({lines[day]} player lines)" if lines else ""
        if not flags:
            out.append(f"{day}{size}: nothing worth a post")
            continue
        out.append(f"{day}{size}")
        for item in flags:
            out.append(f"  {item.label}: {item.who} ({item.matchup}), {item.claim}")
            out.append(f"      {item.wording}")
            out.append(f"      {item.line} | {item.count()}")
            if item.ruled_out:
                out.append("      older games ruled out: nobody missing a number could realistically have done it")
            if item.why_record:
                out.append(f"      why not NBA history: {item.why_record}")
            if item.check_first:
                out.append(f"      CHECK: {item.check_first}")
            for extra in item.also:
                out.append(f"      also: {extra}")
            if item.check_url:
                out.append(f"      check: {item.check_url}")
            if item.last_url:
                out.append(f"      last:  {item.last_url}")
            if item.own_url:
                out.append(f"      his own last: {item.own_url}")
    return "\n".join(out)


def run(
    db: Path, *, start: str | None, end: str | None, days: int, top: int,
    live: list[Path] | None = None, as_json: bool = False,
) -> str:
    history = History(read_games(db))
    if live:
        by_day: dict[str, list[Flag]] = {}
        for path in live:
            games, final = live_games(json.loads(path.read_text(encoding="utf-8")))
            by_day[path.stem] = rank(scan_games(history, games, final=final), top)
        lines = None
    else:
        last = str(history.dates[-1])
        end = end or last
        start = start or str(date.fromisoformat(end) - timedelta(days=days - 1))
        by_day = scan_range(history, start, end, top=top)
        lines = {day: int((history.dates == day).sum()) for day in by_day}
    if as_json:
        return json.dumps(
            {day: [{**item.__dict__, "sentence": item.sentence()} for item in flags] for day, flags in by_day.items()},
            indent=2, ensure_ascii=False,
        )
    total = sum(len(flags) for flags in by_day.values())
    span = f"History: {len(history.games):,} player-games, {history.dates[0]} to {history.dates[-1]}."
    picks = sum(item.pick for flags in by_day.values() for item in flags)
    return format_flags(by_day, lines) + f"\n\n{total} flags, {picks} worth posting. {span}\nCheck each one by hand before posting."

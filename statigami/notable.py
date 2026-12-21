"""Notable single-game stats, and which combination is short enough to say.

A previous hard-coded list of stat pairings cannot keep up with the number of
ways a box score can be unusual. This module only lists thresholds for one
stat at a time, plus a few named shapes (triple-double, quadruple-double,
five-by-five), a shooting-percentage line when the volume is already high,
and a return from a same-team absence when the caller measured one. Combinations
are generated from whatever a line actually cleared. Rarity is filled in later
by the database; nothing here decides it.
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

# Round scoring, rebound, and assist lines are what a person would say.
# Steals, blocks, and threes step by one because the spoken line is the integer.
STAT_LADDERS: dict[str, tuple[int, ...]] = {
    "pts": (30, 40, 50, 60, 70, 80, 90, 100),
    "reb": (15, 20, 25, 30, 35, 40),
    "ast": (15, 20, 25, 30),
    "stl": tuple(range(5, 13)),
    "blk": tuple(range(5, 16)),
    "fg3m": tuple(range(8, 17)),
    "ftm": tuple(range(20, 46)),
}

# If a steal, block, three, or free-throw total beats the top rung, say that total.
EXACT_IF_HIGHER = frozenset({"stl", "blk", "fg3m", "ftm"})

STAT_ORDER = {
    "pts": 0, "ftm": 1, "fg3m": 2, "reb": 3, "ast": 4, "stl": 5, "blk": 6,
    "fgm": 12, "fga": 13, "fta": 14, "tov": 15, "pf": 16, "min": 17,
    "plus_minus": 18, "oreb": 19, "dreb": 20,
}
STAT_NOUN = {
    "pts": "point",
    "reb": "rebound",
    "ast": "assist",
    "stl": "steal",
    "blk": "block",
    "fg3m": "three",
    "ftm": "free throw",
    "fgm": "field goal",
    "fga": "field-goal attempt",
    "fta": "free-throw attempt",
    "tov": "turnover",
    "pf": "foul",
    "min": "minute",
    "plus_minus": "plus-minus",
    "oreb": "offensive rebound",
    "dreb": "defensive rebound",
}

# floor, step, low_max. A line at or above floor produces the exact total and
# every step at or below it. low_max emits ``stat <= value`` for a small total.
# None means this stat has no low-number candidate.
COUNTING_SPECS: dict[str, tuple[int, int, int | None]] = {
    "pts": (20, 5, None),
    "reb": (10, 5, None),
    "ast": (8, 2, None),
    "stl": (3, 1, None),
    "blk": (3, 1, None),
    "fg3m": (5, 1, None),
    "ftm": (8, 2, None),
    "fgm": (12, 2, None),
    "fga": (20, 5, None),
    "fta": (10, 5, None),
    "tov": (8, 1, 0),
    "pf": (5, 1, 0),
    "min": (40, 1, None),
    "plus_minus": (15, 5, -10),
    "oreb": (6, 2, None),
    "dreb": (10, 5, None),
}

# Last match this many calendar years before the line is old enough to say,
# even when the raw count is past the cutoff. 2006 is old for a 2026 game.
STALE_YEARS = 10

SPAN_STATS = ("pts", "reb", "ast", "stl", "blk", "fg3m", "ftm")
SPAN_PER_GAME = {"pts": 20, "reb": 6, "ast": 6, "stl": 1, "blk": 1, "fg3m": 3, "ftm": 5}
SPAN_LENGTHS = (2, 3, 5, 6, 10)

DOUBLE_CATEGORIES = ("pts", "reb", "ast", "stl", "blk")
CATEGORY_LABEL = {
    "pts": "points",
    "reb": "rebounds",
    "ast": "assists",
    "stl": "steals",
    "blk": "blocks",
}

# NULL comparisons must not be added as booleans. A missing stat is not a
# category that reached 10, and it must not wipe out the ones that did.
DOUBLE_FIGURE_HITS = " + ".join(
    f"(CASE WHEN {column} >= 10 THEN 1 ELSE 0 END)" for column in DOUBLE_CATEGORIES
)

ALLOWED_COLUMNS = frozenset({
    "pts", "reb", "ast", "stl", "blk", "fg3m", "ftm",
    "fgm", "fga", "fta", "tov", "pf", "min", "plus_minus", "oreb", "dreb",
})
RATE_COLUMNS = frozenset({"fgm", "fga", "ftm", "fta"})

# Percentage is only said on top of a volume floor. Attempts then step by one,
# the way steals do. 60.5% is said as 60%.
RATE_SPECS: tuple[tuple[str, str, int, tuple[int, ...], int, str], ...] = (
    ("fgm", "fga", 20, tuple(range(50, 101, 5)), 8, "field goal"),
    ("ftm", "fta", 15, tuple(range(85, 101, 5)), 9, "free throw"),
)

# A return uses finer point rungs than a plain scoring line. 47 points is still
# "40 points" on its own, and "45 points" only once an absence makes it worth saying.
RETURN_POINT_RUNGS = (30, 35, 40, 45, 50, 60, 70, 80, 90, 100)
MIN_MISSED_TEAM_GAMES = 5

# A combination with more earlier games than this is too ordinary to say.
DEFAULT_MAX_PRIOR_GAMES = 25
DEFAULT_MAX_PARTS = 3

# An extra stat has to cut the historical count to a third or less, and by
# at least this many games, unless it turns the line into a first.
COMPLEXITY_GAIN_RATIO = 3
COMPLEXITY_GAIN_MIN_GAMES = 3

# Floors shown in the sample note so the ladders are visible next to real counts.
REPORT_FLOORS: tuple[tuple[str, int], ...] = (
    ("pts", 30),
    ("pts", 40),
    ("pts", 50),
    ("pts", 60),
    ("pts", 70),
    ("pts", 80),
    ("reb", 15),
    ("reb", 20),
    ("reb", 25),
    ("ast", 15),
    ("ast", 20),
    ("stl", 5),
    ("stl", 8),
    ("blk", 5),
    ("blk", 8),
    ("fg3m", 8),
    ("fg3m", 10),
    ("fg3m", 12),
    ("ftm", 20),
    ("ftm", 25),
    ("ftm", 30),
)


def stat_label(column: str, threshold: int, *, low: bool = False) -> str:
    if column == "plus_minus":
        if low:
            return f"a plus-minus of {threshold} or worse"
        return f"a plus-minus of at least {threshold}"
    noun = STAT_NOUN[column]
    shown = threshold
    if low and threshold == 0:
        word = noun + "s" if not noun.endswith("s") else noun
        return f"0 {word}"
    word = noun if shown == 1 else noun + "s"
    if low:
        return f"{shown} or fewer {word}"
    return f"{shown} {word}"


def join_words(parts: Sequence[str]) -> str:
    items = list(parts)
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + ", and " + items[-1]


@dataclass(frozen=True)
class Fact:
    """One speakable threshold taken from a single player-game."""

    key: str
    kind: str  # "stat" or "all"
    threshold: int
    label: str
    order: int
    column: str | None = None
    columns: tuple[str, ...] = ()
    shape: str | None = None  # "td", "qd", "five", "return"
    attempt_column: str | None = None
    min_attempts: int = 0
    missed_games: int = 0
    # False: score this fact alone. True: it may also join other facts.
    in_combo_pool: bool = True
    # Parallel to ``columns`` for window, streak, teammate, combined, and month facts.
    thresholds: tuple[int, ...] = ()
    n_games: int = 0

    def sql(self) -> tuple[str, list[int]]:
        if self.kind == "stat":
            if self.column not in ALLOWED_COLUMNS:
                raise ValueError(f"Unexpected stat column: {self.column}")
            return f"{self.column} >= ?", [self.threshold]
        if self.kind == "rate":
            made = self.column
            attempted = self.attempt_column
            if made not in RATE_COLUMNS or attempted not in RATE_COLUMNS:
                raise ValueError(f"Unexpected shooting columns: {made}, {attempted}")
            # Integer comparison so a NULL make or attempt cannot become zero.
            return (
                f"({attempted} >= ? AND {made} * 100 >= ? * {attempted})",
                [self.min_attempts, self.threshold],
            )
        if self.kind == "return":
            if self.missed_games < 1:
                raise ValueError(f"Return fact has no absence: {self.key}")
            return "pts >= ?", [self.threshold]
        if self.kind == "low":
            if self.column not in ALLOWED_COLUMNS:
                raise ValueError(f"Unexpected stat column: {self.column}")
            return f"({self.column} IS NOT NULL AND {self.column} <= ?)", [self.threshold]
        if self.kind != "all" or not self.columns:
            raise ValueError(f"Unexpected fact: {self.key}")
        for column in self.columns:
            if column not in ALLOWED_COLUMNS:
                raise ValueError(f"Unexpected stat column: {column}")
        clause = "(" + " AND ".join(f"{column} >= ?" for column in self.columns) + ")"
        return clause, [self.threshold] * len(self.columns)

    def matches(self, row: Mapping[str, object]) -> bool:
        if self.kind == "stat":
            return _reached(_cell(row, self.column), self.threshold)
        if self.kind == "rate":
            return _rate_reached(row, self)
        if self.kind == "return":
            if not _reached(_cell(row, "pts"), self.threshold):
                return False
            missed = _cell(row, "missed_team_games")
            if missed is None:
                return False
            return int(missed) >= self.missed_games
        if self.kind == "low":
            value = _cell(row, self.column)
            if value is None:
                return False
            return int(value) <= self.threshold
        return all(_reached(_cell(row, column), self.threshold) for column in self.columns)


@dataclass(frozen=True)
class ScoredCombo:
    facts: tuple[Fact, ...]
    phrase: str
    prior_games: int
    prior_players: int
    last_date: str | None = None
    last_player_name: str | None = None
    last_detail: str | None = None
    last_line: str | None = None
    # The last earlier match is old enough to say even when the count is large.
    stale: bool = False
    # Ending year of the coverage window this count used. None is the whole file.
    scope_since: int | None = None
    # Seasons of the games included in ``prior_games``. None means the caller
    # did not record them, and comparisons fall back to ``prior_games``.
    match_seasons: tuple[int, ...] | None = None
    # Compact season histogram. Used when the match list would be huge.
    season_counts: tuple[tuple[int, int], ...] | None = None

    @property
    def parts(self) -> int:
        return len(self.facts)


@dataclass(frozen=True)
class Selection:
    chosen: ScoredCombo | None
    kept: tuple[ScoredCombo, ...]
    dominated: tuple[tuple[ScoredCombo, str], ...]
    ordinary: tuple[ScoredCombo, ...]
    skipped_reason: str | None


def facts_for_line(line: Mapping[str, object]) -> tuple[Fact, ...]:
    """Thresholds the line actually cleared, plus shapes and shooting lines.

    Each counting stat contributes its exact total and the round steps at or
    below that total, once the total is high enough to say. A zero in a stat
    where zero is the achievement (turnovers, fouls) is a low-number candidate.
    The database, not this list, decides which of those is rare.
    """
    found = [*_counting_facts(line), *_shape_facts(line), *_rate_facts(line)]
    return tuple(sorted(found, key=lambda fact: (fact.order, fact.key)))


def _counting_facts(line: Mapping[str, object]) -> list[Fact]:
    found: list[Fact] = []
    for column, (floor, step, low_max) in COUNTING_SPECS.items():
        if column not in line or line[column] is None:
            continue
        value = int(line[column])
        if low_max is not None and value <= low_max:
            found.append(
                Fact(
                    key=f"{column}<={value}",
                    kind="low",
                    threshold=value,
                    label=stat_label(column, value, low=True),
                    order=STAT_ORDER[column],
                    column=column,
                    in_combo_pool=True,
                )
            )
        rungs = _high_rungs(value, floor, step)
        if not rungs:
            continue
        exact = rungs[-1]
        round_rung = max((rung for rung in rungs if rung != exact and (rung - floor) % step == 0), default=exact)
        if exact == value and any((rung - floor) % step == 0 and rung <= value for rung in rungs):
            round_candidates = [rung for rung in rungs if (rung - floor) % step == 0]
            if round_candidates:
                round_rung = max(round_candidates)
        pool = {exact, round_rung}
        for rung in rungs:
            found.append(
                Fact(
                    key=f"{column}>={rung}",
                    kind="stat",
                    threshold=rung,
                    label=stat_label(column, rung),
                    order=STAT_ORDER[column],
                    column=column,
                    in_combo_pool=rung in pool,
                )
            )
    return found


def round_mark(value: int, floor: int, step: int) -> int | None:
    """Highest round step at or below ``value``, or None when ``value`` is under the floor."""
    aligned = [rung for rung in _high_rungs(value, floor, step) if (rung - floor) % step == 0]
    if not aligned:
        return None
    return max(aligned)


def _high_rungs(value: int, floor: int, step: int) -> list[int]:
    if step < 1 or value < floor:
        return []
    rungs = list(range(floor, value + 1, step))
    if not rungs or rungs[-1] != value:
        rungs.append(value)
    # Preserve order and drop duplicates when the exact total is already a step.
    unique: list[int] = []
    for rung in rungs:
        if rung not in unique:
            unique.append(rung)
    return unique


def _rate_facts(line: Mapping[str, object]) -> list[Fact]:
    """Highest percentage rung at the line's own attempt total, once volume is real."""
    found: list[Fact] = []
    for made_column, attempt_column, floor, percents, order, name in RATE_SPECS:
        if made_column not in line or attempt_column not in line:
            continue
        made = line[made_column]
        attempted = line[attempt_column]
        if made is None or attempted is None:
            continue
        makes = int(made)
        attempts = int(attempted)
        if attempts < floor:
            continue
        crossed = [percent for percent in percents if makes * 100 >= percent * attempts]
        if not crossed:
            continue
        percent = max(crossed)
        found.append(
            Fact(
                key=f"{attempt_column}>={attempts}@{percent}",
                kind="rate",
                threshold=percent,
                label=f"{percent}% or better on at least {attempts} {name} attempts",
                order=order,
                column=made_column,
                attempt_column=attempt_column,
                min_attempts=attempts,
            )
        )
    return found


def mark_stale(last_date: str | None, as_of: str | None) -> bool:
    """True when the last earlier match is at least ``STALE_YEARS`` before ``as_of``.

    The comparison is the calendar date, not the year numbers. A match on
    2016-12-31 is not yet 10 years before 2026-01-02.
    """
    if not last_date or not as_of or len(last_date) < 10 or len(as_of) < 10:
        return False
    try:
        last = date.fromisoformat(last_date[:10])
        current = date.fromisoformat(as_of[:10])
        cutoff = current.replace(year=current.year - STALE_YEARS)
    except ValueError:
        try:
            current = date.fromisoformat(as_of[:10])
            cutoff = current.replace(year=current.year - STALE_YEARS, day=28)
            last = date.fromisoformat(last_date[:10])
        except ValueError:
            return False
    return last <= cutoff


def window_fact(columns: Sequence[str], thresholds: Sequence[int], n_games: int) -> Fact:
    bits = [stat_label(column, threshold) for column, threshold in zip(columns, thresholds)]
    label = f"{join_words(bits)} in the last {n_games} games"
    key = f"window:{n_games}:" + "+".join(
        f"{column}>={threshold}" for column, threshold in zip(columns, thresholds)
    )
    return Fact(
        key=key,
        kind="window",
        threshold=thresholds[0],
        label=label,
        order=30,
        columns=tuple(columns),
        thresholds=tuple(thresholds),
        n_games=n_games,
        in_combo_pool=False,
    )


def streak_fact(columns: Sequence[str], thresholds: Sequence[int], n_games: int) -> Fact:
    bits = [stat_label(column, threshold) for column, threshold in zip(columns, thresholds)]
    label = f"{join_words(bits)} in {n_games} straight games"
    key = f"streak:{n_games}:" + "+".join(
        f"{column}>={threshold}" for column, threshold in zip(columns, thresholds)
    )
    return Fact(
        key=key,
        kind="streak",
        threshold=thresholds[0],
        label=label,
        order=31,
        columns=tuple(columns),
        thresholds=tuple(thresholds),
        n_games=n_games,
        in_combo_pool=False,
    )


def teammate_fact(columns: Sequence[str], thresholds: Sequence[int]) -> Fact:
    bits = [stat_label(column, threshold) for column, threshold in zip(columns, thresholds)]
    label = f"two teammates with {join_words(bits)} in the same game"
    key = "teammates:" + "+".join(
        f"{column}>={threshold}" for column, threshold in zip(columns, thresholds)
    )
    return Fact(
        key=key,
        kind="teammates",
        threshold=thresholds[0],
        label=label,
        order=32,
        columns=tuple(columns),
        thresholds=tuple(thresholds),
        in_combo_pool=False,
    )


def combined_fact(columns: Sequence[str], thresholds: Sequence[int]) -> Fact:
    bits = [stat_label(column, threshold) for column, threshold in zip(columns, thresholds)]
    label = f"two teammates combining for {join_words(bits)}"
    key = "combined:" + "+".join(
        f"{column}>={threshold}" for column, threshold in zip(columns, thresholds)
    )
    return Fact(
        key=key,
        kind="combined",
        threshold=thresholds[0],
        label=label,
        order=33,
        columns=tuple(columns),
        thresholds=tuple(thresholds),
        in_combo_pool=False,
    )


def month_fact(columns: Sequence[str], thresholds: Sequence[int]) -> Fact:
    bits = [stat_label(column, threshold) for column, threshold in zip(columns, thresholds)]
    label = f"{join_words(bits)} in a calendar month"
    key = "month:" + "+".join(
        f"{column}>={threshold}" for column, threshold in zip(columns, thresholds)
    )
    return Fact(
        key=key,
        kind="month",
        threshold=thresholds[0],
        label=label,
        order=34,
        columns=tuple(columns),
        thresholds=tuple(thresholds),
        in_combo_pool=False,
    )


def led_fact(columns: Sequence[str]) -> Fact:
    labels = [CATEGORY_LABEL.get(column, STAT_NOUN.get(column, column) + "s") for column in columns]
    label = f"led the game in {join_words(labels)}"
    return Fact(
        key="led:" + "+".join(columns),
        kind="led",
        threshold=0,
        label=label,
        order=35,
        columns=tuple(columns),
        in_combo_pool=False,
    )


def return_facts(points: int, missed_team_games: int) -> tuple[Fact, ...]:
    """Every absence from 5 up to the actual gap, at the same point rung.

    A 9-game absence is also a 5-game absence. The looser claim stays in the
    comparison so an equal count keeps the shorter gap.
    """
    found: list[Fact] = []
    for gap in range(MIN_MISSED_TEAM_GAMES, missed_team_games + 1):
        fact = return_fact(points, gap)
        if fact is not None:
            found.append(fact)
    return tuple(found)


def return_fact(points: int, missed_team_games: int) -> Fact | None:
    """One fact for a scoring line in the first game back after a same-team absence.

    The absence steps by one from 5, like steals. The points use the return
    rungs, which include 45, because that is the spoken line once the absence
    is what makes the night unusual. A plain scoring line does not use those
    extra rungs.
    """
    if missed_team_games < MIN_MISSED_TEAM_GAMES:
        return None
    crossed = [step for step in RETURN_POINT_RUNGS if points >= step]
    if not crossed:
        return None
    point_rung = max(crossed)
    return Fact(
        key=f"return:pts>={point_rung}:missed>={missed_team_games}",
        kind="return",
        threshold=point_rung,
        label=(
            f"{point_rung} points in the first game back after missing "
            f"at least {missed_team_games} team games"
        ),
        order=11,
        column="pts",
        shape="return",
        missed_games=missed_team_games,
    )


def _shape_facts(line: Mapping[str, object]) -> list[Fact]:
    hit = tuple(category for category in DOUBLE_CATEGORIES if int(line[category]) >= 10)
    facts: list[Fact] = []
    if len(hit) >= 4:
        facts.append(_double_figure("qd", hit))
    elif len(hit) >= 3:
        facts.append(_double_figure("td", hit))
    if all(int(line[category]) >= 5 for category in DOUBLE_CATEGORIES):
        facts.append(
            Fact(
                key="five-by-five",
                kind="all",
                threshold=5,
                label="a five-by-five",
                order=9,
                columns=DOUBLE_CATEGORIES,
                shape="five",
            )
        )
    return facts


def _double_figure(shape: str, categories: tuple[str, ...]) -> Fact:
    name = "a triple-double" if shape == "td" else "a quadruple-double"
    labels = [CATEGORY_LABEL[category] for category in categories]
    return Fact(
        key=f"{shape}:{'+'.join(categories)}",
        kind="all",
        threshold=10,
        label=f"{name} ({join_words(labels)})",
                order=7 if shape == "td" else 8,
        columns=categories,
        shape=shape,
    )


def combinations(
    facts: Sequence[Fact], max_parts: int = DEFAULT_MAX_PARTS
) -> tuple[tuple[Fact, ...], ...]:
    if max_parts < 1:
        raise ValueError("max_parts must be at least 1")
    ordered = tuple(sorted(facts, key=lambda fact: (fact.order, fact.key)))
    singles = [(fact,) for fact in ordered]
    pool = [fact for fact in ordered if fact.in_combo_pool]
    multi: list[tuple[Fact, ...]] = []
    upper = min(max_parts, len(pool))
    for size in range(2, upper + 1):
        for combo in itertools.combinations(pool, size):
            if _combo_conflict(combo):
                continue
            multi.append(combo)
    return tuple(singles + multi)


def _combo_conflict(combo: Sequence[Fact]) -> bool:
    """Two rungs of one stat in one phrase say the same thing twice."""
    seen: set[tuple[str, str]] = set()
    has_return = False
    for fact in combo:
        if fact.kind == "return":
            if has_return or ("stat", "pts") in seen:
                return True
            has_return = True
            continue
        if fact.kind in {"stat", "low"} and fact.column:
            token = (fact.kind, fact.column)
            if token in seen:
                return True
            if fact.column == "pts" and fact.kind == "stat" and has_return:
                return True
            seen.add(token)
    return False


def phrase(facts: Sequence[Fact]) -> str:
    """Join thresholds the way the claim would be spoken."""
    ordered = tuple(sorted(facts, key=lambda fact: (fact.order, fact.key)))
    points = next(
        (fact for fact in ordered if fact.kind == "stat" and fact.column == "pts"),
        None,
    )
    shape = next((fact for fact in ordered if fact.shape in {"td", "qd"}), None)
    bits: list[str] = []
    used: set[str] = set()
    if points is not None and shape is not None and "pts" in shape.columns:
        others = [CATEGORY_LABEL[column] for column in shape.columns if column != "pts"]
        name = "triple-double" if shape.shape == "td" else "quadruple-double"
        bits.append(f"a {points.threshold}-point {name} ({join_words(others)})")
        used.add(points.key)
        used.add(shape.key)
    for fact in ordered:
        if fact.key not in used:
            bits.append(fact.label)
    return join_words(bits)


def _cell(row: Mapping[str, object], column: str | None) -> object:
    if column is None or column not in row:
        return None
    return row[column]


def _rate_reached(row: Mapping[str, object], fact: Fact) -> bool:
    made = _cell(row, fact.column)
    attempted = _cell(row, fact.attempt_column)
    if made is None or attempted is None:
        return False
    attempts = int(attempted)
    if attempts < fact.min_attempts:
        return False
    return int(made) * 100 >= fact.threshold * attempts


def _reached(value: object, threshold: int) -> bool:
    """True when a stored stat meets the threshold.

    NULL is missing, not zero. A threshold of 0 matches a recorded 0 and does
    not match a NULL. Coercing NULL with ``value or 0`` would hide that.
    """
    if value is None:
        return False
    return int(value) >= threshold


def gain_worth_it(simpler_games: int, richer_games: int) -> bool:
    """Whether a longer combination is rare enough to say instead of a shorter one.

    A longer line replaces a shorter one when it has never happened in the
    database and the shorter one has, or when it cuts the count to a third or
    less and by at least ``COMPLEXITY_GAIN_MIN_GAMES``. Equal counts keep the
    shorter line.
    """
    if richer_games >= simpler_games:
        return False
    if richer_games == 0 and simpler_games >= 1:
        return True
    drop = simpler_games - richer_games
    return (
        simpler_games >= richer_games * COMPLEXITY_GAIN_RATIO
        and drop >= COMPLEXITY_GAIN_MIN_GAMES
    )


def _is_proper_subset(smaller: ScoredCombo, larger: ScoredCombo) -> bool:
    """True when ``smaller`` is a claim we would say instead of ``larger``.

    That includes the same facts with a lower bar, a shared fact plus an extra
    stat, and a shorter absence plus an extra stat. A 5-game return is the
    shorter claim for a 10-game return with 0 turnovers.
    """
    if not smaller.facts or len(smaller.facts) > len(larger.facts):
        return False
    used = [False] * len(larger.facts)
    richer = len(smaller.facts) < len(larger.facts)
    for fact in smaller.facts:
        match_at = None
        for index, other in enumerate(larger.facts):
            if used[index] or not _weaker_or_same(fact, other):
                continue
            match_at = index
            break
        if match_at is None:
            return False
        used[match_at] = True
        if not _same_claim(fact, larger.facts[match_at]):
            richer = True
    return richer


def _weaker_or_same(weaker: Fact, stronger: Fact) -> bool:
    if weaker.key == stronger.key:
        return True
    return _same_threshold_family(weaker, stronger) and _as_loose_as(weaker, stronger)


def _same_claim(left: Fact, right: Fact) -> bool:
    if left.key == right.key:
        return True
    return _same_threshold_family(left, right) and _same_bar(left, right)


def _same_threshold_family(left: Fact, right: Fact) -> bool:
    if left.kind != right.kind or left.column != right.column:
        return False
    if left.kind in {"stat", "low"}:
        return True
    if left.kind == "return":
        return left.threshold == right.threshold
    return False


def _same_bar(left: Fact, right: Fact) -> bool:
    if left.kind == "return":
        return left.missed_games == right.missed_games
    return left.threshold == right.threshold


def _as_loose_as(weaker: Fact, stronger: Fact) -> bool:
    if weaker.kind == "stat":
        return weaker.threshold <= stronger.threshold
    if weaker.kind == "low":
        return weaker.threshold >= stronger.threshold
    if weaker.kind == "return":
        return weaker.missed_games <= stronger.missed_games
    return False


def select_combo(
    scored: Sequence[ScoredCombo], max_prior: int = DEFAULT_MAX_PRIOR_GAMES
) -> Selection:
    """Pick the rarest short combination that is still simple to say.

    Combinations above ``max_prior`` earlier games are ordinary. Among the
    rest, an extra stat is kept only when ``gain_worth_it`` says the drop in
    the historical count earns the extra words. That comparison is against the
    shorter claim that itself survives, not against a longer phrasing that was
    already refused, and it uses the longer claim's coverage window when the
    two counts do not cover the same seasons. Ties go to the shorter phrase.
    """
    if max_prior < 0:
        raise ValueError("max_prior must be zero or greater")
    ordinary = tuple(sorted(
        (combo for combo in scored if not _rare_enough(combo, max_prior)),
        key=lambda combo: (combo.prior_games, combo.parts, combo.phrase),
    ))
    eligible = sorted(
        (combo for combo in scored if _rare_enough(combo, max_prior)),
        key=lambda combo: (combo.parts, combo.prior_games, _looseness(combo), combo.phrase),
    )
    kept: list[ScoredCombo] = []
    dominated: list[tuple[ScoredCombo, str]] = []
    for combo in eligible:
        # Shorter lines are decided first, so a subset here is one we would say.
        subsets = [other for other in kept if _is_proper_subset(other, combo)]
        if subsets:
            best = min(
                subsets,
                key=lambda other: (_comparison_games(other, combo), other.parts, other.phrase),
            )
            baseline = _comparison_games(best, combo)
            if not gain_worth_it(baseline, combo.prior_games):
                dominated.append((combo, _dominate_reason(combo, best, baseline)))
                continue
        elif not _earns_narrow_window(combo, scored, max_prior):
            wider = _window_baselines(combo, scored, max_prior)
            best, baseline = min(
                wider,
                key=lambda item: (item[1], item[0].parts, item[0].phrase),
            )
            dominated.append((combo, _dominate_reason(combo, best, baseline)))
            continue
        kept.append(combo)
    chosen = None
    reason = None
    if kept:
        chosen = min(
            kept,
            key=lambda combo: (combo.prior_games, combo.parts, combo.phrase),
        )
    elif not scored:
        reason = "No stat on this line clears a notable threshold."
    elif not eligible:
        rarest = min(scored, key=lambda combo: (combo.prior_games, combo.parts, combo.phrase))
        reason = (
            f"No combination is rare enough to flag. The rarest was "
            f"\"{rarest.phrase}\" with {rarest.prior_games} earlier games "
            f"(cutoff is {max_prior})."
        )
    else:
        combo, why = dominated[0]
        reason = (
            "No combination is rare enough to flag. "
            f'"{combo.phrase}" was not rarer, inside its coverage window, than a shorter line: {why}.'
        )
    return Selection(
        chosen=chosen,
        kept=tuple(sorted(kept, key=lambda combo: (combo.prior_games, combo.parts, combo.phrase))),
        dominated=tuple(dominated),
        ordinary=ordinary,
        skipped_reason=reason,
    )


def _looseness(combo: ScoredCombo) -> tuple[int, ...]:
    """Smaller means a less strict bar, so it is decided before a tighter phrase."""
    bits: list[int] = []
    for fact in sorted(combo.facts, key=lambda item: (item.order, item.key)):
        if fact.kind == "low":
            bits.append(-fact.threshold)
        elif fact.kind == "return":
            bits.append(fact.missed_games)
        else:
            bits.append(fact.threshold)
    return tuple(bits)


def _rare_enough(combo: ScoredCombo, max_prior: int) -> bool:
    """Never, only a few times, or the last time was years ago."""
    return combo.prior_games <= max_prior or combo.stale


def _comparison_games(simpler: ScoredCombo, richer: ScoredCombo) -> int:
    """How many of the shorter line's games sit inside the longer line's window.

    A steal claim starts in 1983-84. Points do not. Comparing the raw counts
    would treat that cutoff as if the extra stat had made the line rarer.
    """
    floor = richer.scope_since
    if floor is None:
        return simpler.prior_games
    if simpler.scope_since is not None and simpler.scope_since >= floor:
        return simpler.prior_games
    if simpler.season_counts is not None:
        return sum(count for season, count in simpler.season_counts if season >= floor)
    if simpler.match_seasons is None:
        return simpler.prior_games
    return sum(1 for season in simpler.match_seasons if season >= floor)


def _narrower_scope(longer: ScoredCombo, shorter: ScoredCombo) -> bool:
    if longer.scope_since is None:
        return False
    if shorter.scope_since is None:
        return True
    return longer.scope_since > shorter.scope_since


def _window_baselines(
    combo: ScoredCombo, scored: Sequence[ScoredCombo], max_prior: int
) -> list[tuple[ScoredCombo, int]]:
    """Shorter lines that would themselves be sayable inside this window."""
    found: list[tuple[ScoredCombo, int]] = []
    for other in scored:
        if not _is_proper_subset(other, combo) or not _narrower_scope(combo, other):
            continue
        baseline = _comparison_games(other, combo)
        if baseline <= max_prior:
            found.append((other, baseline))
    return found


def _earns_narrow_window(
    combo: ScoredCombo, scored: Sequence[ScoredCombo], max_prior: int
) -> bool:
    """Whether a longer line still earns its words when no shorter line survived.

    A common all-time line must not block a pair that is genuinely rare. A
    longer line does not earn the extra stat when, inside its own narrower
    window, a shorter line is already under the cutoff and just as common.
    """
    baselines = _window_baselines(combo, scored, max_prior)
    if not baselines:
        return True
    _best, baseline = min(baselines, key=lambda item: (item[1], item[0].parts, item[0].phrase))
    return gain_worth_it(baseline, combo.prior_games)


def _dominate_reason(
    combo: ScoredCombo, simpler: ScoredCombo, simpler_games: int | None = None
) -> str:
    baseline = simpler.prior_games if simpler_games is None else simpler_games
    window = ""
    if simpler_games is not None and simpler_games != simpler.prior_games:
        window = " inside this coverage window"
    if baseline == combo.prior_games:
        return f'same count as "{simpler.phrase}" ({baseline} earlier games{window})'
    drop = baseline - combo.prior_games
    return (
        f'{drop} fewer earlier games than "{simpler.phrase}" '
        f"({baseline} earlier{window}), not enough of a drop to add another stat"
    )


def _shown_stat(value: object) -> str:
    if value is None:
        return "NA"
    return str(int(value))


def line_summary(row: Mapping[str, object]) -> str:
    text = (
        f"{_shown_stat(row['pts'])} pts, {_shown_stat(row['reb'])} reb, "
        f"{_shown_stat(row['ast'])} ast, {_shown_stat(row['stl'])} stl, "
        f"{_shown_stat(row['blk'])} blk, {_shown_stat(row['fg3m'])} threes, "
        f"{_shown_stat(row['ftm'])} FT"
    )
    if "fgm" in row and "fga" in row and row["fgm"] is not None and row["fga"] is not None:
        text += f", {int(row['fgm'])}-for-{int(row['fga'])} FG"
    return text

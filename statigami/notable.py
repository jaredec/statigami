"""Notable single-game stats, and which combination is short enough to say.

A previous hard-coded list of stat pairings cannot keep up with the number of
ways a box score can be unusual. This module only lists thresholds for one
stat at a time, plus a few named shapes (triple-double, quadruple-double,
five-by-five). Combinations are generated from whatever a line actually
cleared. Rarity is filled in later by the database; nothing here decides it.
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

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

STAT_ORDER = {"pts": 0, "ftm": 1, "fg3m": 2, "reb": 3, "ast": 4, "stl": 5, "blk": 6}
STAT_NOUN = {
    "pts": "point",
    "reb": "rebound",
    "ast": "assist",
    "stl": "steal",
    "blk": "block",
    "fg3m": "three",
    "ftm": "free throw",
}

DOUBLE_CATEGORIES = ("pts", "reb", "ast", "stl", "blk")
CATEGORY_LABEL = {
    "pts": "points",
    "reb": "rebounds",
    "ast": "assists",
    "stl": "steals",
    "blk": "blocks",
}

ALLOWED_COLUMNS = frozenset({"pts", "reb", "ast", "stl", "blk", "fg3m", "ftm"})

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


def stat_label(column: str, threshold: int) -> str:
    noun = STAT_NOUN[column]
    word = noun if threshold == 1 else noun + "s"
    return f"{threshold} {word}"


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
    shape: str | None = None  # "td", "qd", "five"

    def sql(self) -> tuple[str, list[int]]:
        if self.kind == "stat":
            if self.column not in ALLOWED_COLUMNS:
                raise ValueError(f"Unexpected stat column: {self.column}")
            return f"{self.column} >= ?", [self.threshold]
        if self.kind != "all" or not self.columns:
            raise ValueError(f"Unexpected fact: {self.key}")
        for column in self.columns:
            if column not in ALLOWED_COLUMNS:
                raise ValueError(f"Unexpected stat column: {column}")
        clause = "(" + " AND ".join(f"{column} >= ?" for column in self.columns) + ")"
        return clause, [self.threshold] * len(self.columns)

    def matches(self, row: Mapping[str, object]) -> bool:
        if self.kind == "stat":
            return int(row[self.column]) >= self.threshold  # type: ignore[index]
        return all(int(row[column]) >= self.threshold for column in self.columns)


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
    """Highest speakable threshold per stat, plus a named shape when one fits."""
    found: list[Fact] = []
    for column, ladder in STAT_LADDERS.items():
        value = int(line[column])
        crossed = [step for step in ladder if value >= step]
        if not crossed:
            continue
        step = max(crossed)
        if column in EXACT_IF_HIGHER and value > step:
            step = value
        found.append(
            Fact(
                key=f"{column}>={step}",
                kind="stat",
                threshold=step,
                label=stat_label(column, step),
                order=STAT_ORDER[column],
                column=column,
            )
        )
    found.extend(_shape_facts(line))
    return tuple(sorted(found, key=lambda fact: (fact.order, fact.key)))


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
    combos: list[tuple[Fact, ...]] = []
    upper = min(max_parts, len(ordered))
    for size in range(1, upper + 1):
        combos.extend(itertools.combinations(ordered, size))
    return tuple(combos)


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
    left = {fact.key for fact in smaller.facts}
    right = {fact.key for fact in larger.facts}
    return left < right


def select_combo(
    scored: Sequence[ScoredCombo], max_prior: int = DEFAULT_MAX_PRIOR_GAMES
) -> Selection:
    """Pick the rarest short combination that is still simple to say.

    Combinations above ``max_prior`` earlier games are ordinary. Among the
    rest, an extra stat is kept only when ``gain_worth_it`` says the drop in
    the historical count earns the extra words. That comparison is against the
    shorter claim that itself survives, not against a longer phrasing that was
    already refused. Ties go to the shorter phrase.
    """
    if max_prior < 0:
        raise ValueError("max_prior must be zero or greater")
    ordinary = tuple(sorted(
        (combo for combo in scored if combo.prior_games > max_prior),
        key=lambda combo: (combo.prior_games, combo.parts, combo.phrase),
    ))
    eligible = sorted(
        (combo for combo in scored if combo.prior_games <= max_prior),
        key=lambda combo: (combo.parts, combo.prior_games, combo.phrase),
    )
    kept: list[ScoredCombo] = []
    dominated: list[tuple[ScoredCombo, str]] = []
    for combo in eligible:
        # Shorter lines are decided first, so a subset here is one we would say.
        subsets = [other for other in kept if _is_proper_subset(other, combo)]
        if subsets:
            best = min(subsets, key=lambda other: (other.prior_games, other.parts, other.phrase))
            if not gain_worth_it(best.prior_games, combo.prior_games):
                dominated.append((combo, _dominate_reason(combo, best)))
                continue
        kept.append(combo)
    chosen = None
    reason = None
    if kept:
        chosen = min(kept, key=lambda combo: (combo.prior_games, combo.parts, combo.phrase))
    elif not scored:
        reason = "No stat on this line clears a notable threshold."
    else:
        rarest = min(scored, key=lambda combo: (combo.prior_games, combo.parts, combo.phrase))
        reason = (
            f"No combination is rare enough to flag. The rarest was "
            f"\"{rarest.phrase}\" with {rarest.prior_games} earlier games "
            f"(cutoff is {max_prior})."
        )
    return Selection(
        chosen=chosen,
        kept=tuple(sorted(kept, key=lambda combo: (combo.prior_games, combo.parts, combo.phrase))),
        dominated=tuple(dominated),
        ordinary=ordinary,
        skipped_reason=reason,
    )


def _dominate_reason(combo: ScoredCombo, simpler: ScoredCombo) -> str:
    if simpler.prior_games == combo.prior_games:
        return (
            f"same count as \"{simpler.phrase}\" "
            f"({simpler.prior_games} earlier games)"
        )
    drop = simpler.prior_games - combo.prior_games
    return (
        f"{drop} fewer earlier games than \"{simpler.phrase}\" "
        f"({simpler.prior_games} earlier), not enough of a drop to add another stat"
    )


def line_summary(row: Mapping[str, object]) -> str:
    return (
        f"{int(row['pts'])} pts, {int(row['reb'])} reb, {int(row['ast'])} ast, "
        f"{int(row['stl'])} stl, {int(row['blk'])} blk, {int(row['fg3m'])} threes, "
        f"{int(row['ftm'])} FT"
    )

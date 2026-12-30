"""Find stories the way a stats desk does, not only the rarest line of the night.

    python -m statigami ideas --db PATH --from 2026-12-22 --to 2026-12-29

A good stat post is easy to say and puts a player people know next to somebody
they remember. So each night this looks at the players people are watching, over
the stretches people talk about: the last few games, the season so far, this
month, a career through a round number of games, Christmas Day. It rounds the
numbers down, keeps to a few stats, and asks who else has done it. One famous
name beats "nobody ever".

It also counts big games, all-time lists and ages, in counts.py.

The output is a menu for an editor to choose from. Counts come from the history.
"""

from __future__ import annotations

import itertools
import json
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from statigami.scan import (
    ALWAYS_KEPT, RUNS, History, box_line, bref_url, long_date, read_games, scan_games, season_label,
)

NAMES = ("pts", "reb", "ast", "stl", "blk", "fg3m")
WORDS = {"pts": "points", "reb": "rebounds", "ast": "assists", "stl": "steals", "blk": "blocks", "fg3m": "threes"}
SPANS = (2, 3, 5, 10)
CAREER_MARKS = (50, 75, 100, 150, 200, 250, 300, 400, 500, 600, 700, 800, 900, 1000)
SEASON_MARKS = (10, 15, 20, 25, 30, 40, 50, 60, 70)
# How much each stat counts toward being a name people know.
WEIGHT = np.array([1.0, 1.0, 1.5, 2.0, 2.0, 0.5])
MOST_NAMES = 4      # "Only four others" is still a story. Ten is a list.
DROUGHT = 15        # Many have done it, but nobody in this many years. Then it is "first since".
WATCHED = 30        # Players looked at each night, by how good their season is.
MENU = 10
COMMON, RARE = 0.80, 0.99  # A stat has to beat this share of all stretches to be used, or to stand alone.
WORTH = 0.50        # Below this an idea is filler, so a quiet night can be empty.
PER_PLAYER = 3
QUIET_DAYS = 14     # The same angle on the same player waits this long.
RUN_QUIET_DAYS = 21  # "Over his last few games", whatever the stats.
COUNT_QUIET_DAYS = 30  # A count goes up every week. Let it ride.
RUN_WORTH = 0.60    # Those need to be better than the rest, since there is one to be found every week.


@dataclass
class Idea:
    game_date: str
    who: str
    team: str
    kind: str
    claim: str
    company: list[str]
    wording: str
    line: str
    score: float
    stats: tuple[str, ...]
    check_url: str | None
    check: str | None = None
    actual: str = ""
    himself: str = ""
    links: list[str] = field(default_factory=list)


def nice(value: float, coarse: int) -> int:
    """Round down to a number people would say out loud."""
    ladder = (
        (2000, (500, 250, 100)), (1000, (250, 100, 50)), (300, (100, 50, 25)), (100, (50, 25, 10)),
        (40, (10, 5, 5)), (15, (5, 5, 5)), (10, (5, 1, 1)), (0, (1, 1, 1)),
    )
    step = next(steps for floor, steps in ladder if value >= floor)[coarse]
    return int(value // step * step)


class Desk:
    """Everything the night's questions need, worked out once."""

    def __init__(self, history: History) -> None:
        self.h = history
        games = history.games
        self.order = np.flatnonzero(history.regular)
        order = self.order[np.lexsort((self.order, history.seasons[self.order], history.players[self.order]))]
        self.order = order
        self.player, self.season = history.players[order], history.seasons[order]
        self.date = history.dates[order]
        raw = np.column_stack([history.values[name][order].astype("float64") for name in NAMES])
        self.raw = raw
        self.total = np.vstack([np.zeros(len(NAMES)), np.cumsum(np.nan_to_num(raw), axis=0)])
        index = np.arange(len(order))
        new_player = np.r_[True, self.player[1:] != self.player[:-1]]
        new_season = new_player | np.r_[True, self.season[1:] != self.season[:-1]]
        self.career_first = np.maximum.accumulate(np.where(new_player, index, 0))
        self.season_first = np.maximum.accumulate(np.where(new_season, index, 0))
        self.career_game = index - self.career_first + 1
        self.season_game = index - self.season_first + 1
        # The date as a plain number, so 2015.5 is the middle of 2015.
        self.when = np.array([int(day[:4]) + (int(day[5:7]) - 1) / 12 + int(day[8:10]) / 372 for day in self.date])
        self.spot_of = np.full(len(history.games), -1)
        self.spot_of[order] = index
        self.month = np.array([day[:7] for day in self.date])
        new_month = new_season | np.r_[True, self.month[1:] != self.month[:-1]]
        self.month_first = np.maximum.accumulate(np.where(new_month, index, 0))
        self.where = {int(row): i for i, row in enumerate(order)}
        self.fame = self._fame()
        self.births: dict[int, date] = {}
        self._cutoffs: dict[str, np.ndarray] = {}
        self._nights: dict[tuple[str, int], tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        self.none = np.zeros(0, dtype=np.int64)
        self._spans: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        self.shots = np.vstack([np.zeros(4), np.cumsum(np.nan_to_num(np.column_stack(
            [history.values[name][order].astype("float64") for name in ("fgm", "fga", "ftm", "fta")]
        )), axis=0)])
        rookie = self.season[self.career_first] == self.season
        codes, self.number = np.unique(self.player, return_inverse=True)
        self.people, self.number_of = len(codes), {int(code): i for i, code in enumerate(codes)}
        self.fame_of = np.array([self.fame.get(int(code), 0.0) for code in codes])
        self.stamp = self.order  # History is in date order, so a later row is a later game.
        self.rookie = rookie & (self.season > history.first_season)
        self.team = games["team_abbreviation"].to_numpy()[order]
        self.last_of_season = np.r_[self.season_first[1:] != self.season_first[:-1], True]
        self.fame_name = {}
        for number, name in zip(self.player, history.names[order]):
            self.fame_name[str(name)] = max(self.fame.get(int(number), 0), self.fame_name.get(str(name), 0))

    def span(self, day: str, size: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Everybody's strong stretches of this many games up to tonight, and all the totals sorted.

        A claim only uses stats a player stands out at, so a stretch that is
        high in one stat at most can never match one. Those are dropped here.
        """
        if size not in self._spans:
            ends = np.flatnonzero(self.season_game >= size)
            totals = self.sums(ends - size + 1, ends)
            ranked = np.sort(totals, axis=0)
            many, few = (ranked[int(cut * (len(ranked) - 1))] for cut in (COMMON, RARE))
            keep = ((totals >= many) & (totals > 0)).sum(axis=1) >= 2
            keep |= (totals >= few).any(axis=1)
            self._spans[size] = ends[keep], totals[keep], ranked
        if (day, size) not in self._nights:
            ends, totals, ranked = self._spans[size]
            early = self.date[ends] <= day
            self._nights = {key: kept for key, kept in self._nights.items() if key[0] == day}
            self._nights[day, size] = ends[early], totals[early], ranked
        return self._nights[day, size]

    def by_date(self, limit: str) -> np.ndarray:
        """Everybody's last game before this date, in each season."""
        if limit not in self._cutoffs:
            years = (self.season - 1).astype("U4")
            early = np.char.add(years, f"-{limit}") > self.date
            next_late = np.r_[~early[1:], True] | self.last_of_season
            self._cutoffs[limit] = np.flatnonzero(early & next_late)
        return self._cutoffs[limit]

    def _fame(self) -> dict[int, float]:
        """0 to 1. Best seasons and a long career. A stand-in for how many people know the name."""
        worth = np.nan_to_num(self.raw) @ WEIGHT
        frame = pd.DataFrame({"p": self.player, "s": self.season, "w": worth})
        seasons = frame.groupby(["p", "s"])["w"].sum().reset_index().sort_values("w", ascending=False)
        best = seasons.groupby("p").head(6).groupby("p")["w"].sum()
        whole = frame.groupby("p")["w"].sum()
        points = (best + 0.35 * whole).sort_values(ascending=False)
        place = np.arange(len(points))
        # The top 60 are household names. Interest fades out by about 500th.
        return dict(zip(points.index.astype(int), np.clip(1.15 - 0.42 * np.log10(1 + place / 12), 0, 1)))

    def sums(self, first: np.ndarray, last: np.ndarray) -> np.ndarray:
        # A missing number adds nothing, so an old player who still gets there surely did it.
        return self.total[last + 1] - self.total[first]

    def watched(self, day: str, tonight: pd.DataFrame) -> dict[int, float]:
        """Who people are watching, 0 to 1: this season's play, and the name itself."""
        season = int(tonight["season"].iloc[0])
        start = np.flatnonzero((self.season == season) & (self.date < day))
        worth = pd.Series(np.nan_to_num(self.raw[start]) @ WEIGHT).groupby(self.player[start]).agg(["mean", "count"])
        worth = worth[worth["count"] >= 5]["mean"].sort_values(ascending=False)
        form = {int(p): max(0.0, 1 - i / 60) for i, p in enumerate(worth.index)}
        out = {}
        for player in tonight["player_id"]:
            player = int(player)
            out[player] = min(1.0, 0.75 * form.get(player, 0) + 0.45 * self.fame.get(player, 0))
        return dict(sorted(out.items(), key=lambda item: -item[1])[:WATCHED])


# How surprising each count of others is. One or two names is the best story.
COMPANY = {0: 0.9, 1: 1.0, 2: 0.9, 3: 0.7, 4: 0.55}
KIND = {
    "career": 1.0, "season so far": 0.85, "before Christmas": 1.0, "before New Year's": 0.95, "month": 0.9,
    "last 2 games": 0.9, "last 3 games": 0.85, "last 5 games": 0.9, "last 10 games": 0.85,
}
# Extra stats make anything unique, so each one past two costs a little.
SIMPLE = {1: 1.0, 2: 1.0, 3: 0.92, 4: 0.75, 5: 0.6}


SETS = 1 << len(NAMES)
MEMBERS = [tuple(i for i in range(len(NAMES)) if code >> i & 1) for code in range(SETS)]
# COVERS[a, b] is true when a player who did everything in a also did everything in b.
COVERS = np.array([[a & b == b for b in range(SETS)] for a in range(SETS)])


def standing_of(desk: Desk, people: np.ndarray, years: float, last: int | None) -> float | None:
    """How good the company is, 0 to 1. None when too many have done it too lately.

    ``people`` are the other players who did it, ``last`` is the latest of them
    and ``years`` is how long ago that was.
    """
    if len(people) > MOST_NAMES:
        if years < DROUGHT or last is None:
            return None
        return float((0.55 + 0.35 * min(1.0, (years - DROUGHT) / 25)) * (0.4 + 0.6 * desk.fame_of[last]))
    if not len(people):
        # "Nobody ever" only means that much when the history goes all the way back.
        return 0.5 if desk.h.first_season > 1947 else 0.75
    known = desk.fame_of[people]
    return float(COMPANY[len(people)] * (0.25 + 0.6 * known.max() + 0.15 * known.min()))


def best_claims(
    desk: Desk, player: int, mine: np.ndarray, others: np.ndarray, rows: np.ndarray, kind: str, star: float,
    exact: bool, now: float, most: int = 4, ranked: np.ndarray | None = None,
) -> list[tuple[float, dict[int, int], list[int], list[int], bool]]:
    """The clearest way to say it, with the rows of everybody else who did it.

    Every mix of stats is counted at once: for each player, which mixes did he
    ever reach in one stretch?
    """
    good = {i for i in range(len(NAMES)) if mine[i] >= 1}
    if not good or not len(rows):
        return []
    season = int(desk.season[rows].max())
    if ranked is not None:
        # Most nights nobody is close to anything. Find that out before the long search.
        finest = [int(mine[i]) if exact else nice(mine[i], 2) for i in range(len(NAMES))]
        share = [np.searchsorted(ranked[:, i], finest[i]) / len(ranked) for i in range(len(NAMES))]
        usable = [i for i in good if share[i] >= COMMON]
        alone = [i for i in usable if i <= 2 and share[i] >= RARE]
        if len(usable) < 2 and not alone:
            return []
        close = np.zeros(len(rows), dtype=np.int8)
        for i in usable:
            close += others[:, i] >= nice(mine[i], 0)
        near = close >= 2
        for i in alone:
            near |= others[:, i] >= max(nice(mine[i], 0), ranked[int(RARE * (len(ranked) - 1)), i])
        rows, others, good = rows[near], others[near], set(usable)
        if not len(rows):
            rows, others = desk.none, np.zeros((0, len(NAMES)))
    who = desk.number[rows]
    own = desk.number_of[player]
    best: tuple[float, dict[int, int], np.ndarray, bool] | None = None
    other = who != own
    for level in range(4 if exact else 3):
        marks = [int(mine[i]) if level == 3 else nice(mine[i], level) for i in range(len(NAMES))]
        met = np.zeros(len(rows), dtype=np.int64)
        share = np.zeros(len(NAMES))
        for i in good:
            hit = others[:, i] >= marks[i]
            share[i] = 1 - hit.mean() if ranked is None else np.searchsorted(ranked[:, i], marks[i]) / len(ranked)
            met |= hit.astype(np.int64) << i
        seen = np.bincount(who * SETS + met, minlength=desk.people * SETS).reshape(desk.people, SETS) > 0
        did = seen.astype(np.float32) @ COVERS.astype(np.float32) > 0
        himself = seen_before(who, own, met, desk.season[rows], season) @ COVERS.astype(np.float32) > 0
        did[own] = False
        counts = did.sum(axis=0)
        # The latest game in which anybody else reached each mix.
        newest = np.full(SETS, -1, dtype=np.int64)
        np.maximum.at(newest, met[other], desk.stamp[rows[other]])
        newest = np.where(COVERS, newest[:, None], -1).max(axis=0)
        for code in range(1, SETS):
            chosen = MEMBERS[code]
            if len(chosen) > most or not good.issuperset(chosen):
                continue
            if len(chosen) == 1 and chosen[0] > 2:
                continue
            if any(marks[i] < 1 or share[i] < COMMON for i in chosen) or (len(chosen) == 1 and share[chosen[0]] < RARE):
                continue
            last = int(desk.spot_of[newest[code]]) if newest[code] >= 0 else None
            people = np.flatnonzero(did[:, code]) if counts[code] <= MOST_NAMES else np.zeros(MOST_NAMES + 1, int)
            company = standing_of(desk, people, 0 if last is None else now - desk.when[last], None if last is None else int(desk.number[last]))
            if company is None:
                continue
            # A stat he is ordinary at is padding. He has to stand out at each one.
            stand = np.clip((min(share[i] for i in chosen) - COMMON) / 0.17, 0, 1)
            score = (
                (0.35 + 0.65 * star) * company
                * SIMPLE[len(chosen)] * (1.0, 0.97, 0.9, 0.86)[level] * KIND.get(kind, 0.85) * (0.45 + 0.55 * stand)
                * (0.8 if himself[code] else 1.0)  # He has done it in another season, so it is less of a surprise.
            )
            if best is None or score > best[0]:
                since = counts[code] > MOST_NAMES
                best = (float(score), {i: marks[i] for i in chosen}, desk.number[[last]] if since else people, since)
    if best is None:
        return []
    score, wanted, people, since = best
    reached = np.ones(len(rows), bool)
    for i, value in wanted.items():
        reached &= others[:, i] >= value
    before = np.unique(desk.season[rows[reached & (who == own)]])
    before = before[before < season]
    fits = reached & np.isin(who, people)
    rows, who = rows[fits], who[fits]
    # The latest time each of them did it.
    latest = [int(rows[who == person][np.argmax(desk.stamp[rows[who == person]])]) for person in people]
    return [(score, wanted, latest, [int(year) for year in before], since)]


def seen_before(who: np.ndarray, own: int, met: np.ndarray, seasons: np.ndarray, season: int) -> np.ndarray:
    """Which mixes he reached himself in an earlier season."""
    mine = (who == own) & (seasons < season)
    return (np.bincount(met[mine], minlength=SETS) > 0).astype(np.float32)


def total_words(wanted: dict[int, int], plus: str = "+") -> str:
    parts = [f"{value:,}{plus} {WORDS[NAMES[i]]}" for i, value in wanted.items()]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + f" and {parts[-1]}"


def big_night(row: Any) -> bool:
    """A stretch is only worth bringing up on a night he added something to it."""
    return bool(
        row.pts >= 35 or row.triple == 1 or row.ast >= 15 or row.reb >= 20 or row.blk >= 6 or row.stl >= 6
        or (row.pts >= 28 and (row.reb >= 12 or row.ast >= 10))
    )


def player_ideas(desk: Desk, history: History, row: Any, star: float) -> list[Idea]:
    """Every stretch worth asking about for one player who played tonight."""
    spot = desk.where.get(int(row.Index))
    if spot is None:
        return []
    day, player = row.game_date, int(row.player_id)
    index = np.arange(len(desk.order))
    past = desk.date <= day
    out = []

    def ask(
        kind: str, ends: np.ndarray, firsts: np.ndarray | None, start: int, when: Any, exact: bool, most: int = 4,
        others: np.ndarray | None = None, ranked: np.ndarray | None = None,
    ) -> None:
        mine = desk.sums(np.array([start]), np.array([spot]))[0]
        if others is None:
            others = desk.sums(firsts, ends)
        if not len(ends):
            return
        for score, wanted, company, before, since_only in best_claims(
            desk, player, mine, others, ends, kind, star, exact, float(desk.when[spot]), most, ranked,
        ):
            stats = {NAMES[i] for i in wanted}
            since = history.since(stats)
            names = sorted(company, key=lambda i: desk.date[i], reverse=True)
            people = [f"{history.names[desk.order[i]]} ({when(i)})" for i in names]
            # Exact totals are said as they are. Only a rounded number gets a plus.
            as_is = all(int(mine[i]) == value for i, value in wanted.items())
            claim = f"{total_words(wanted, '' if as_is else '+')} {phrase(kind)}"
            idea = finish(
                history, row, kind, claim, people, score, stats, total_words({i: int(mine[i]) for i in wanted}, ""),
                since_only,
            )
            if before:
                times = {1: "once", 2: "twice"}.get(len(before), f"{len(before)} times")
                idea.himself = f"he has also done it {times} in earlier seasons, last in {season_label(before[-1])}"
            out.append(idea)

    def phrase(kind: str) -> str:
        if kind.startswith("last "):
            return f"over his {kind}"
        if kind == "career":
            return f"through {desk.career_game[spot]} career games"
        if kind == "season so far":
            return f"through {desk.season_game[spot]} games of a season"
        return f"{kind} in a season"

    in_season = lambda i: season_label(int(desk.season[i]))
    on_day = lambda i: long_date(desk.date[i])
    for size in SPANS if big_night(row) else ():
        if desk.season_game[spot] >= size:
            ends, totals, ranked = desk.span(day, size)
            # Two games can be said exactly. Longer ones get round numbers, or anything can be made to fit.
            ask(f"last {size} games", ends, None, spot - size + 1, on_day, size == 2, 3, totals, ranked)
    number = int(desk.season_game[spot])
    if number in SEASON_MARKS:
        ends = index[past & (desk.season_game == number)]
        ask("season so far", ends, desk.season_first[ends], int(desk.season_first[spot]), in_season, False)
    number = int(desk.career_game[spot])
    if number in CAREER_MARKS and desk.season[desk.career_first[spot]] > history.first_season:
        ends = index[past & (desk.career_game == number) & (desk.season[desk.career_first] > history.first_season)]
        ask("career", ends, desk.career_first[ends], int(desk.career_first[spot]), in_season, False)
    for name, first, last in (("before Christmas", "12-21", "12-24"), ("before New Year's", "12-29", "12-31")):
        if first <= day[5:] <= last:
            ends = desk.by_date("12-25" if "Christmas" in name else "12-32")
            ends = ends[desk.season[ends] <= row.season]
            ends = ends[ends != spot]
            ask(name, ends, desk.season_first[ends], int(desk.season_first[spot]), in_season, False, 5)
    return out


MONTH_MARKS = {
    "pts": (40, 38, 35, 33, 30, 28, 25), "reb": (18, 15, 14, 13, 12, 11, 10), "ast": (13, 12, 11, 10, 9, 8), "stl": (3, 2.5, 2),
    "blk": (4, 3.5, 3, 2.5, 2), "fg3m": (6, 5, 4), "fg": (0.65, 0.6, 0.55, 0.5), "ft": (0.95, 0.9),
}
MONTH_WORDS = {**WORDS, "fg": "from the field", "ft": "from the line"}


def month_ideas(desk: Desk, history: History, row: Any, star: float) -> list[Idea]:
    """His averages for the month, once it is almost over."""
    spot, day = desk.where.get(int(row.Index)), row.game_date
    if spot is None or (date.fromisoformat(day) + timedelta(days=3)).month == int(day[5:7]):
        return []
    if spot - desk.month_first[spot] + 1 < 8:
        return []
    if "month" not in desk.__dict__ or desk.__dict__.get("_month_day") != day:
        ends = np.flatnonzero((np.r_[desk.month_first[1:] != desk.month_first[:-1], True]) & (desk.date < day[:8] + "00"))
        games = ends - desk.month_first[ends] + 1
        ends, games = ends[games >= 5], games[games >= 5]
        shots = desk.shots[ends + 1] - desk.shots[desk.month_first[ends]]
        with np.errstate(invalid="ignore", divide="ignore"):
            table = np.column_stack([
                desk.sums(desk.month_first[ends], ends) / games[:, None], shots[:, 0] / shots[:, 1], shots[:, 2] / shots[:, 3],
            ])
        desk._month_day, desk._month_table = day, (ends, table)  # type: ignore[attr-defined]
    ends, table = desk._month_table  # type: ignore[attr-defined]
    start = int(desk.month_first[spot])
    games = spot - start + 1
    shots = desk.shots[spot + 1] - desk.shots[start]
    mine = [*(desk.sums(np.array([start]), np.array([spot]))[0] / games), shots[0] / max(shots[1], 1), shots[2] / max(shots[3], 1)]
    if shots[3] < 3 * games:
        mine[7] = 0.0
    columns = list(MONTH_MARKS)
    marks = {i: next((m for m in MONTH_MARKS[name] if mine[i] >= m), None) for i, name in enumerate(columns)}
    good = [i for i, mark in marks.items() if mark is not None]
    best = None
    for size in range(1, 5):
        for chosen in itertools.combinations(good, size):
            if 0 not in chosen or (size > 1 and not set(chosen) & {1, 2, 3, 4, 5} and size < 3):
                continue
            hits = np.ones(len(ends), bool)
            for i in chosen:
                hits &= table[:, i] >= marks[i]
            hits &= desk.player[ends] != desk.player[spot]
            people = np.unique(desk.player[ends[hits]])
            if len(people) > MOST_NAMES:
                continue
            names = max((desk.fame.get(int(p), 0) for p in people), default=0.5)
            score = (0.35 + 0.65 * star) * COMPANY[len(people)] * (0.4 + 0.6 * names) * SIMPLE[size] * KIND["month"]
            if best is None or score > best[0]:
                rows = [int(ends[hits][desk.player[ends[hits]] == p][-1]) for p in people]
                best = (score, chosen, rows)
    if best is None:
        return []
    score, chosen, rows = best
    month = date.fromisoformat(day).strftime("%B")

    def words(i: int, value: float, plus: str) -> str:
        name = columns[i]
        if name in ("fg", "ft"):
            return f"{100 * value:.1f}%{plus} {MONTH_WORDS[name]}" if not plus else f"{100 * value:.0f}%+ {MONTH_WORDS[name]}"
        return f"{value:g}{plus} {MONTH_WORDS[name]}" if plus else f"{value:.1f} {MONTH_WORDS[name]}"

    people = [
        f"{history.names[desk.order[i]]} ({date.fromisoformat(desk.date[i]).strftime('%B %Y')})"
        for i in sorted(rows, key=lambda i: desk.date[i], reverse=True)
    ]
    stats = {name for name in (columns[i] for i in chosen) if name in WORDS} | ({"fga"} if set(chosen) & {6, 7} else set())
    return [finish(
        history, row, "month", f"a month averaging {join_words([words(i, marks[i], '+') for i in chosen])} (min. 5 games)",
        people, score, stats, f"{month}: {join_words([words(i, mine[i], '') for i in chosen])} in {games} games",
    )]


def join_words(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + f" and {parts[-1]}"


def finish(
    history: History, row: Any, kind: str, claim: str, people: list[str], score: float, stats: set[str], actual: str,
    since_only: bool = False,
) -> Idea:
    """Fill in who else did it and what still needs a check."""
    limited = history.first_season > 1947
    if not people:
        wording = f"first since at least {season_label(history.first_season)}" if limited else "nobody else on file"
    elif since_only:
        wording = f"first since {people[0]}"
    elif len(people) == 1:
        wording = f"the only other player: {people[0]}"
    else:
        wording = f"one of {len(people) + 1} players: {', '.join(people)}"
    check = None
    if limited:
        check = f"this database starts in {season_label(history.first_season)}, so there may be older names"
    elif not stats <= ALWAYS_KEPT:
        check = f"box scores before {season_label(history.since(stats))} have gaps, so there may be older names"
    return Idea(
        row.game_date, row.player_name, row.team_abbreviation, kind, claim, people, wording, box_line(row), float(score),
        tuple(sorted(stats)), bref_url(row.matchup, row.game_date, int(row.season)), check, actual,
    )


CHRISTMAS = (
    ("40-point game", lambda v: v["pts"] >= 40), ("20-point triple-double", lambda v: (v["triple"] == 1) & (v["pts"] >= 20)),
    ("triple-double", lambda v: v["triple"] == 1), ("30-point game", lambda v: v["pts"] >= 30),
    ("30-point, 10-rebound game", lambda v: (v["pts"] >= 30) & (v["reb"] >= 10)),
    ("30-point, 10-assist game", lambda v: (v["pts"] >= 30) & (v["ast"] >= 10)),
)


def christmas_ideas(desk: Desk, history: History, row: Any, star: float) -> list[Idea]:
    """How often he has done this on Christmas Day, and who else has."""
    day = row.game_date
    if day[5:] != "12-25":
        return []
    rows = np.flatnonzero((np.char.str_len(history.dates) == 10) & (np.char.endswith(history.dates, "12-25")) & (history.dates <= day))
    values = {name: history.values[name][rows] for name in ("pts", "reb", "ast", "triple")}
    out = []
    for words, test in CHRISTMAS:
        hits = rows[test(values)]
        if int(row.Index) not in hits:
            continue
        times = pd.Series(history.players[hits]).value_counts()
        mine = int(times[int(row.player_id)])
        rivals = [int(p) for p, n in times.items() if n >= mine and int(p) != int(row.player_id)]
        if mine < 2 or len(rivals) > 3:
            continue
        latest = {int(p): str(n) for p, n in zip(history.players[hits], history.names[hits])}
        people = [f"{latest[p]} ({int(times[p])})" for p in rivals]
        names = max((desk.fame.get(p, 0) for p in rivals), default=0.6)
        score = (0.35 + 0.65 * star) * COMPANY[len(rivals)] * (0.4 + 0.6 * names) * 0.95
        out.append(finish(history, row, "Christmas", f"{mine} career {words}s on Christmas Day", people, score, {"pts", "reb", "ast"}, ""))
    return out[:1]


def leader_ideas(desk: Desk, history: History, row: Any, star: float) -> list[Idea]:
    """A rookie leading his team in points, rebounds and assists."""
    spot = desk.where.get(int(row.Index))
    if spot is None or not desk.rookie[spot] or desk.season_game[spot] < 25:
        return []
    if not hasattr(desk, "_leaders"):
        frame = pd.DataFrame({
            "p": desk.player, "s": desk.season, "t": desk.team, "r": desk.rookie, "d": desk.date,
            **{name: desk.raw[:, i] for i, name in enumerate(NAMES[:3])},
        })
        desk._leaders = frame  # type: ignore[attr-defined]
    frame = desk._leaders  # type: ignore[attr-defined]

    def leads(part: pd.DataFrame) -> pd.DataFrame:
        totals = part.groupby(["s", "t", "p"])[list(NAMES[:3])].sum(min_count=1).reset_index()
        for name in NAMES[:3]:
            most = totals.groupby(["s", "t"])[name].transform("max")
            tied = (totals[name] == most).groupby([totals["s"], totals["t"]]).transform("sum")
            totals[name + "_top"] = (totals[name] == most) & (tied == 1)  # Outright, so a tie does not count.
        return totals[totals[[name + "_top" for name in NAMES[:3]]].all(axis=1)]

    now = frame[(frame["s"] == row.season) & (frame["t"] == row.team_abbreviation) & (frame["d"] <= row.game_date)]
    if int(row.player_id) not in set(leads(now)["p"]):
        return []
    if not hasattr(desk, "_led"):
        rookies = {(int(p), int(s)) for p, s in zip(desk.player[desk.rookie], desk.season[desk.rookie])}
        every = leads(frame)
        desk._led = [  # type: ignore[attr-defined]
            (int(s), int(p)) for s, p in zip(every["s"], every["p"]) if (int(p), int(s)) in rookies
        ]
    done = [(s, p) for s, p in desk._led if s < row.season]  # type: ignore[attr-defined]
    names = {int(p): str(n) for p, n in zip(history.players, history.names)}
    people = [f"{names[p]} ({season_label(s)})" for s, p in sorted(done, reverse=True)][:4]
    known = max((desk.fame.get(p, 0) for _s, p in done), default=0.5)
    score = (0.55 + 0.45 * star) * COMPANY[len(people)] * (0.4 + 0.6 * known)
    return [finish(history, row, "leading his team", "a rookie leading his team outright in total points, rebounds and assists", people, score, {"pts", "reb", "ast"}, "")]


def game_ideas(
    desk: Desk, history: History, tonight: pd.DataFrame, stars: dict[int, float], *, final: bool = True,
) -> list[Idea]:
    """The single-game finds from the scanner, judged by the same taste."""
    who = {str(row.player_name): row for row in tonight.itertuples()}
    out = []
    for flag in scan_games(history, tonight, final=final):
        row = who.get(flag.who)
        if flag.kind in RUNS or row is None or flag.earlier > 12:
            continue
        star = stars.get(int(row.player_id), 0.25)
        # With nobody to name, the night itself has to carry it.
        known = desk.fame_name.get(str(flag.last_who), 0) if flag.last_who else 0.9 if row.pts >= 45 or row.triple else 0.7
        old = 1.0 if flag.last_date is None else min(1.0, 0.55 + (date.fromisoformat(flag.game_date) - date.fromisoformat(flag.last_date)).days / 365 / 25)
        extra = max(0, flag.claim.count(",") + flag.claim.count(" and ") - 1)
        # One wild night is a story whoever it was.
        score = (0.55 + 0.45 * star) * COMPANY[min(4, flag.earlier)] * (0.35 + 0.65 * known) * old * 0.88 ** extra
        score *= 1.12 if "triple-double" in flag.claim else 1.0
        people = [f"{flag.last_who} ({long_date(flag.last_date)})"] if flag.last_who else []
        out.append(Idea(
            flag.game_date, flag.who, flag.team, "tonight", flag.claim, people, flag.wording, flag.line, float(score),
            flag.stats, flag.check_url, flag.check_first, links=[flag.last_url] if flag.last_url else [],
        ))
    out.sort(key=lambda idea: -idea.score)
    seen: set[str] = set()
    return [idea for idea in out if not (idea.who in seen or seen.add(idea.who))]


def team_ideas(desk: Desk, history: History, day: str) -> list[Idea]:
    """Long winning and losing streaks, overall and at home."""
    if not hasattr(desk, "_streaks"):
        counted = set(history.games.loc[history.games["regular"], "game_id"])
        teams = history.teams[history.teams["game_id"].isin(counted) & history.teams["margin"].notna()]
        teams = teams.sort_values(["franchise", "season", "game_date"]).copy()
        teams["won"] = teams["margin"] > 0
        teams["home"] = teams["matchup"].astype(str).str.contains(" vs. ", regex=False)
        for name, part in (("", teams), ("home_", teams[teams["home"]]), ("road_", teams[~teams["home"]])):
            block = part.groupby(["franchise", "season"])["won"].transform(lambda won: (won != won.shift()).cumsum())
            teams[name + "run"] = part.groupby(["franchise", "season", block]).cumcount() + 1
        desk._streaks = teams  # type: ignore[attr-defined]
    teams = desk._streaks  # type: ignore[attr-defined]
    out = []
    # Codes move between franchises, so show the one on tonight's jersey.
    for row in teams[teams["game_date"] == day].itertuples(index=False):
        for name, least in (("", 10), ("home_", 10), ("road_", 8)):
            run = getattr(row, name + "run")
            if np.isnan(run) or run < least or (run % 5 and run != least):
                continue
            result = "win" if row.won else "loss"
            past = teams[(teams["franchise"] == row.franchise) & (teams["won"] == row.won) & (teams["game_date"] < day) & (teams["season"] < row.season)]
            last = past[past[name + "run"] >= run]
            when = None if last.empty else str(last["game_date"].iloc[-1])
            years = 40.0 if when is None else (date.fromisoformat(day) - date.fromisoformat(when)).days / 365
            if years < 5:
                continue
            people = [] if when is None else [f"{season_label(int(last['season'].iloc[-1]))}"]
            wording = "longest in franchise history on file" if when is None else f"the franchise's first since {people[0]}"
            out.append(Idea(
                day, row.team_abbreviation, row.team_abbreviation, "team streak", f"{int(run)} straight {name.replace('_', ' ')}{'wins' if row.won else 'losses'}",
                people, wording, "", float(min(0.75, 0.4 + years / 80)), (result,), bref_url(row.matchup, day, int(row.season)),
                "check it against the team's record book",
            ))
    return out


# These can come up again with a different stat.
BY_STAT = {"tonight", "big games", "all-time list", "streak", "fastest", "age", "birthday"}


def days_apart(day: str, before: str) -> int:
    return (date.fromisoformat(day) - date.fromisoformat(before)).days


def names_only(company: list[str]) -> frozenset[str]:
    return frozenset(name.split(" (")[0] for name in company)


def menu(
    history: History, desk: Desk, day: str, told: dict[tuple, str], only: set[str] | None = None,
) -> list[Idea]:
    """The night's stories, best first. ``only`` keeps it to games that just ended."""
    from statigami.counts import age_pair_ideas, count_ideas
    tonight = history.games[(history.dates == day) & history.regular]
    if tonight.empty:
        return []
    stars = desk.watched(day, tonight)
    everybody = tonight
    if only is not None:
        tonight = tonight[tonight["game_id"].astype(str).isin(only)]
        stars = {player: star for player, star in stars.items() if player in set(tonight["player_id"].astype(int))}
        if tonight.empty:
            return []
    found = []
    for row in tonight.itertuples():
        if int(row.player_id) in stars:
            star = stars[int(row.player_id)]
            for look in (player_ideas, month_ideas, christmas_ideas, leader_ideas, count_ideas):
                found += look(desk, history, row, star)
    found += game_ideas(desk, history, tonight, stars) + team_ideas(desk, history, day)
    found += age_pair_ideas(desk, history, everybody)
    found.sort(key=lambda idea: -idea.score)
    shown: list[Idea] = []
    for idea in found:
        if idea.score < WORTH or len(shown) >= MENU:
            break
        rolling = idea.kind.startswith("last ")
        if rolling and idea.score < RUN_WORTH:
            continue
        angle = "run" if rolling else idea.kind
        key = (idea.who, angle, idea.stats if angle in BY_STAT else ())
        before, wait = told.get(key), {"run": RUN_QUIET_DAYS, "big games": COUNT_QUIET_DAYS}.get(angle, QUIET_DAYS)
        if before and days_apart(day, before) < wait:
            continue
        # The same comparison again a few days later is the same post.
        twin = (idea.who, "company", names_only(idea.company))
        if rolling and idea.company and twin in told and days_apart(day, told[twin]) < RUN_QUIET_DAYS:
            continue
        mine = [other for other in shown if other.who == idea.who]
        same = any(
            (other.company and other.company == idea.company) or other.kind == idea.kind
            or (rolling and other.kind.startswith("last "))
            for other in mine
        )
        if len(mine) >= PER_PLAYER or same:
            continue
        told[key] = told[twin] = day
        shown.append(idea)
    return shown


def format_ideas(nights: dict[str, list[Idea]]) -> str:
    out: list[str] = []
    for title, ideas in nights.items():
        out.append(f"{title}: {'nothing strong enough' if not ideas else f'{len(ideas)} to choose from, best first'}")
        out += [line for place, idea in enumerate(ideas, 1) for line in idea_lines(idea, place)]
    return "\n".join(out)


def idea_lines(idea: Idea, place: int) -> list[str]:
    out = [
        f"  {place}. {idea.who}{f' ({idea.team})' if idea.team else ''}, {idea.claim}",
        f"      {idea.wording}",
    ]
    if idea.actual:
        out.append(f"      exact: {idea.actual}")
    if idea.himself:
        out.append(f"      note: {idea.himself}")
    if idea.line:
        out.append(f"      that night: {idea.line}")
    if idea.check:
        out.append(f"      CHECK: {idea.check}")
    return out + [f"      {link}" for link in filter(None, (idea.check_url, *idea.links))]


def warm_up(history: History, desk: Desk, day: str) -> dict[tuple, str]:
    """What the last month would have said, so old stories do not come back."""
    told: dict[tuple, str] = {}
    first = str(date.fromisoformat(day) - timedelta(days=COUNT_QUIET_DAYS))
    for past in (str(past) for past in np.unique(history.dates) if first <= past < day):
        menu(history, desk, past, told)
    return told


def run(db: Path, *, start: str | None, end: str | None, as_json: bool = False, fetch: Any = None) -> str:
    from statigami.counts import read_births
    from statigami.watch import Roster, add_missing, fetch_json, tonight

    end = end or tonight()
    start = start or end
    frame = read_games(db)
    notes: list[str] = []
    # Reads the nights the database is missing, tonight's finished games included. Nothing is saved.
    after = str(date.fromisoformat(end) + timedelta(days=1))
    frame = add_missing(frame, after, fetch or fetch_json, Roster(frame), notes.append)
    history = History(frame, stretches=False)
    desk = Desk(history)
    desk.births = read_births(db)
    if not desk.births:
        notes.append("No birthdates found, so there are no age stats. Add a table called players with player_id and birthdate.")
    told = warm_up(history, desk, start)
    nights = {
        day: menu(history, desk, day, told) for day in (str(day) for day in np.unique(history.dates) if start <= day <= end)
    }
    if as_json:
        return json.dumps({day: [asdict(idea) for idea in ideas] for day, ideas in nights.items()}, indent=2, ensure_ascii=False)
    notes.append("Every count is regular season only.")
    return "\n".join([*notes, format_ideas(nights) or f"No games from {start} to {end}."])

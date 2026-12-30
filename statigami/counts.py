"""Stories that come from counting big games, and from how old a player is.

How many 40-point games he has, and who he just tied. How many he had in his
first 25 games. How many in a row to open a season. How fast he reached 10,000
points. The youngest and the oldest to do it.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from statigami.db import open_history
from statigami.ideas import NAMES, WORDS, Desk, Idea, finish, join_words, standing_of
from statigami.scan import History, ordinal, season_label

Lines = dict[str, np.ndarray]
# What people call it, how it is tested, the stats behind it, and how many make a career list.
BIG: tuple[tuple[str, Callable[[Lines], np.ndarray], frozenset[str]], ...] = (
    ("50-point game", lambda v: v["pts"] >= 50, frozenset({"pts"})),
    ("45-point game", lambda v: v["pts"] >= 45, frozenset({"pts"})),
    ("40-point game", lambda v: v["pts"] >= 40, frozenset({"pts"})),
    ("35-point game", lambda v: v["pts"] >= 35, frozenset({"pts"})),
    ("30-point game", lambda v: v["pts"] >= 30, frozenset({"pts"})),
    ("triple-double", lambda v: v["triple"] == 1, frozenset({"pts", "reb", "ast"})),
    ("30-point triple-double", lambda v: (v["triple"] == 1) & (v["pts"] >= 30), frozenset({"pts", "reb", "ast"})),
    ("40-point triple-double", lambda v: (v["triple"] == 1) & (v["pts"] >= 40), frozenset({"pts", "reb", "ast"})),
    ("20-point, 20-rebound game", lambda v: (v["pts"] >= 20) & (v["reb"] >= 20), frozenset({"pts", "reb"})),
    ("30-point, 10-assist game", lambda v: (v["pts"] >= 30) & (v["ast"] >= 10), frozenset({"pts", "ast"})),
    ("15-assist game", lambda v: v["ast"] >= 15, frozenset({"ast"})),
    ("game with 5+ blocks", lambda v: v["blk"] >= 5, frozenset({"blk"})),
    ("game with 5+ steals", lambda v: v["stl"] >= 5, frozenset({"stl"})),
    ("game with 10+ threes", lambda v: v["fg3m"] >= 10, frozenset({"fg3m"})),
    ("double-double", lambda v: v["tens"] >= 2, frozenset({"pts", "reb", "ast"})),
    ("20-point game", lambda v: v["pts"] >= 20, frozenset({"pts"})),
)
START_MARKS = (5, 10, 15, 20, 25, 30, 40, 50, 60, 75, 100)
# How long a streak has to be, and the numbers past that worth stopping on. Nobody posts 22.
STREAKS = {
    "40-point game": (3, 1), "30-point game": (5, 5), "triple-double": (5, 5), "20-point game": (20, 10), "double-double": (20, 10),
}
PASS_YEARS = 10  # Going past somebody matters when nobody else has been there in this long.
LISTS = {
    "50-point game", "40-point game", "30-point game", "triple-double", "30-point triple-double",
    "20-point, 20-rebound game", "game with 10+ threes",
}
FASTEST = {"pts": (5000, 10000, 15000, 20000, 25000, 30000), "ast": (5000, 10000), "reb": (5000, 10000), "fg3m": (1000, 2000, 3000)}
# Below these a career total is not a list anybody reads.
LIST_FLOOR = {"pts": 10000, "reb": 5000, "ast": 4000, "stl": 1000, "blk": 1000, "fg3m": 1000}
YOUNG, OLD = 23, 36
MOST_OLDER = 2
MOST_UNKNOWN = 0.15  # With more birthdates missing than this, nobody can say youngest or oldest.


def spell(number: int) -> str:
    """Eight 40-point games reads better than 8 40-point games."""
    words = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
    return words[number] if number < len(words) else str(number)


def plural(name: str, count: int) -> str:
    if count == 1:
        return name
    return name.replace("game with", "games with") if name.startswith("game with") else f"{name}s"


class Tally:
    """Running counts of every kind of big game, for every player."""

    def __init__(self, desk: Desk, history: History) -> None:
        order = desk.order
        lines = {name: history.values[name][order] for name in ("pts", "reb", "ast", "stl", "blk", "fg3m", "triple", "tens")}
        self.did = np.column_stack([test(lines) for _name, test, _stats in BIG])
        self.running = np.cumsum(self.did, axis=0, dtype=np.int32)
        before = np.vstack([np.zeros(len(BIG), np.int32), self.running])
        self.career = self.running - before[desk.career_first]
        self.season = self.running - before[desk.season_first]
        self.last_game = np.r_[desk.career_first[1:] != desk.career_first[:-1], True]
        self.whole = desk.season[desk.career_first] > (0 if history.first_season <= 1947 else history.first_season)
        self._through: dict[tuple[str, int], np.ndarray] = {}
        self._streaks: dict[int, np.ndarray] = {}
        self._latest: tuple[str, np.ndarray] | None = None

    def streak(self, desk: Desk, k: int) -> np.ndarray:
        """How many in a row within the season, at every game."""
        if k not in self._streaks:
            index = np.arange(len(self.did))
            miss = np.maximum.accumulate(np.where(self.did[:, k], -1, index))
            self._streaks[k] = np.where(self.did[:, k], index - np.maximum(miss, desk.season_first - 1), 0)
        return self._streaks[k]

    def by_now(self, desk: Desk, scope: str, games: int, day: str) -> np.ndarray:
        """The same, as things stood on this night. Matters when an old night is replayed."""
        rows = self.through(desk, scope, games)
        late = rows[desk.date[rows] > day]
        if not len(late):
            return rows
        first = desk.career_first if scope == "career" else desk.season_first
        now = self.standing(desk, day)
        return np.concatenate([rows[desk.date[rows] <= day], now[np.isin(first[now], first[late])]])

    def through(self, desk: Desk, scope: str, games: int) -> np.ndarray:
        """Each player's row at this game number, or his last one if he never got there."""
        if (scope, games) not in self._through:
            if scope == "career":
                rows = (desk.career_game == games) | (self.last_game & (desk.career_game < games))
                rows &= self.whole
            else:
                rows = (desk.season_game == games) | (desk.last_of_season & (desk.season_game < games))
            self._through[scope, games] = np.flatnonzero(rows)
        return self._through[scope, games]

    def standing(self, desk: Desk, day: str) -> np.ndarray:
        """Each player's latest row as of this night."""
        if self._latest is None or self._latest[0] != day:
            past = desk.date <= day
            self._latest = day, np.flatnonzero(past & np.r_[(desk.player[1:] != desk.player[:-1]) | ~past[1:], True])
        return self._latest[1]


def tally(desk: Desk, history: History) -> Tally:
    if not hasattr(desk, "_tally"):
        desk._tally = Tally(desk, history)  # type: ignore[attr-defined]
    return desk._tally  # type: ignore[attr-defined]


def company(desk: Desk, history: History, rows: np.ndarray, own: int, now: float, when: Callable[[int], str]):
    """Who else is on the list, how good that is, and whether to say "first since"."""
    rows = rows[(desk.player[rows] != own) & (desk.when[rows] <= now)]
    if len(rows) == 0:
        return standing_of(desk, np.zeros(0, int), 0, None), [], False
    rows = rows[np.argsort(desk.stamp[rows])]
    people = np.unique(desk.number[rows])
    last = int(rows[-1])
    worth = standing_of(desk, people, now - desk.when[last], int(desk.number[last]))
    if worth is None:
        return None, [], False
    if len(people) > 4:
        return worth, [f"{history.names[desk.order[last]]} ({when(last)})"], True
    newest = {int(desk.number[row]): int(row) for row in rows}
    names = [f"{history.names[desk.order[row]]} ({when(row)})" for row in sorted(newest.values(), key=lambda r: -desk.stamp[r])]
    return worth, names, False


def count_ideas(desk: Desk, history: History, row: Any, star: float) -> list[Idea]:
    spot = desk.where.get(int(row.Index))
    if spot is None:
        return []
    book = tally(desk, history)
    own, now, day = int(row.player_id), float(desk.when[spot]), row.game_date
    appeal = 0.35 + 0.65 * star
    out: list[Idea] = []

    def season_of(i: int) -> str:
        return season_label(int(desk.season[i]))

    def add(kind: str, claim: str, worth: float, people: list[str], stats: frozenset[str], since: bool = False, tag: str = "") -> Idea:
        idea = finish(history, row, kind, claim, people, appeal * worth, set(stats), "", since)
        idea.stats = (tag or claim,)
        out.append(idea)
        return idea

    for k, (name, _test, stats) in enumerate(BIG):
        if not book.did[spot, k]:
            continue
        # The start of a career, and the season so far.
        for scope, number, counts, least in (
            ("career", int(desk.career_game[spot]), book.career, 2), ("season", int(desk.season_game[spot]), book.season, 3),
        ):
            mine = int(counts[spot, k])
            games = next((mark for mark in START_MARKS if mark >= number), None)
            if games is None or mine < least or (scope == "career" and not book.whole[spot]):
                continue
            if games >= 40 and number < 0.85 * games:
                continue  # Too early to call it his first 100 games.
            rows = book.by_now(desk, scope, games, day)
            share = float((counts[rows, k] >= mine).mean())
            if share > 0.03 and len(rows) > 500:
                continue
            worth, people, since = company(desk, history, rows[counts[rows, k] >= mine], own, now, season_of)
            if worth is not None:
                words = f"{spell(mine)} {plural(name, mine)} in his first {games} {'career games' if scope == 'career' else 'games of a season'}"
                add("big games", words, worth * 0.95, people, stats, since, f"{scope} {name}")
        # Where the count stands all time, when tonight tied or passed somebody.
        if name in LISTS:
            rows = book.standing(desk, day)
            rows = rows[desk.player[rows] != own]
            mine, theirs = int(book.career[spot, k]), book.career[rows, k]
            place = 1 + int((theirs > mine).sum())
            tied, passed = rows[theirs == mine], rows[theirs == mine - 1]
            for word, group in (("tied", tied), ("passed", passed)):
                known = desk.fame_of[desk.number[group]] if len(group) else np.zeros(0)
                if place <= 15 and mine >= 5 and len(known) and known.max() >= 0.75 and len(group) <= 3:
                    names = [str(history.names[desk.order[i]]) for i in group[np.argsort(-known)]]
                    idea = add(
                        "all-time list", f"{spell(mine)} career {plural(name, mine)}", (1 - 0.02 * place) * (0.3 + 0.7 * known.max()),
                        names, stats, tag=name,
                    )
                    spotted = "the most" if place == 1 else f"the {ordinal(place)} most"
                    idea.wording = (
                        f"tied with {join_words(names)} for {spotted} ever" if word == "tied"
                        else f"passed {join_words(names)} for {spotted} ever"
                    )
                    break
    out += streak_ideas(desk, history, row, spot, appeal, book)
    out += total_ideas(desk, history, row, spot, appeal, book)
    out += age_ideas(desk, history, row, spot, appeal, book)
    out += birthday_ideas(desk, history, row, spot, appeal, book)
    return out


def streak_ideas(desk: Desk, history: History, row: Any, spot: int, appeal: float, book: Tally) -> list[Idea]:
    """A streak, on the night it means something.

    That is a round number, or the night he goes past the last person anybody
    was comparing him to. Any other night it can ride.
    """
    out: list[Idea] = []
    own, now = int(row.player_id), float(desk.when[spot])
    number_now = int(desk.season_game[spot])

    def season_of(i: int) -> str:
        return season_label(int(desk.season[i]))

    for k, (name, _test, stats) in enumerate(BIG):
        if name not in STREAKS or not book.did[spot, k]:
            continue
        length = book.streak(desk, k)
        mine = int(length[spot])
        least, step = STREAKS[name]
        opening = mine == number_now
        if mine < (max(5, least // 2) if opening else least):
            continue
        reached = length == mine
        before = length == mine - 1
        if opening:  # To start a season is its own list.
            first = desk.season_game == mine
            reached, before = reached & first, before & (desk.season_game == mine - 1)
        past = (desk.when <= now) & (desk.player != own)
        reached, before = np.flatnonzero(reached & past), np.flatnonzero(before & past)
        # Who he was level with last night, if that man never got this far.
        level = before[~np.isin(desk.season_first[before], desk.season_first[reached])]
        passed = None
        if len(level):
            latest = int(level[np.argmax(desk.stamp[level])])
            newer = len(reached) and desk.when[reached].max() >= desk.when[latest]
            stale = not len(reached) or now - desk.when[reached].max() >= PASS_YEARS
            if not newer and stale and desk.fame_of[desk.number[latest]] >= 0.5:
                passed = latest
        if not (mine >= least and mine % step == 0) and passed is None:
            continue
        worth, people, since = company(desk, history, reached, own, now, season_of)
        if worth is None:
            continue
        what = f"{name.split('-')[0]}+ points" if name.endswith("point game") else f"a {name}"
        claim = f"{what} in each of his first {mine} games of a season" if opening else f"{mine} straight games with {what}"
        idea = finish(history, row, "streak", claim, people, appeal * max(worth, 0.7 if passed is not None else 0), set(stats), "", since)
        if people and not since:
            newest = people[0]
            idea.wording = f"the longest since {newest}" if len(people) <= 4 else idea.wording
        if passed is not None:
            idea.wording = f"passed {history.names[desk.order[passed]]} ({mine - 1} in {season_of(passed)}), {idea.wording}"
        idea.stats = (name, str(mine))
        out.append(idea)
    return out


def total_ideas(desk: Desk, history: History, row: Any, spot: int, appeal: float, book: Tally) -> list[Idea]:
    """Passing somebody on an all-time list, or reaching a round number quickly."""
    out: list[Idea] = []
    own = int(row.player_id)
    rows = book.standing(desk, row.game_date)
    rows = rows[desk.player[rows] != own]
    first = int(desk.career_first[spot])
    for i, name in enumerate(NAMES):
        mine = float(desk.total[spot + 1, i] - desk.total[first, i])
        before = mine - float(np.nan_to_num(desk.raw[spot, i]))
        theirs = desk.total[rows + 1, i] - desk.total[desk.career_first[rows], i]
        place = 1 + int((theirs > mine).sum())
        passed = rows[(theirs >= before) & (theirs < mine)]
        if place <= 30 and len(passed) and mine >= LIST_FLOOR[name]:
            known = desk.fame_of[desk.number[passed]]
            if known.max() >= 0.75:
                names = [str(history.names[desk.order[j]]) for j in passed[np.argsort(-known)][:2]]
                idea = finish(
                    history, row, "all-time list", f"{int(mine):,} career {WORDS[name]}", names,
                    appeal * (1 - 0.012 * place) * (0.25 + 0.7 * known.max()), {name}, "",
                )
                idea.wording, idea.stats = f"passed {join_words(names)} for {ordinal(place)} all time", (name,)
                out.append(idea)
        for mark in FASTEST.get(name, ()):
            if not before < mark <= mine or not book.whole[spot]:
                continue
            total = desk.total[1:, i] - desk.total[desk.career_first, i]
            there = np.flatnonzero((total >= mark) & (desk.when <= desk.when[spot]) & book.whole)
            reached = there[np.unique(desk.player[there], return_index=True)[1]]
            quicker = reached[(desk.career_game[reached] < desk.career_game[spot]) & (desk.player[reached] != own)]
            if len(quicker) <= 4:
                people = [
                    f"{history.names[desk.order[j]]} ({int(desk.career_game[j])} games)"
                    for j in quicker[np.argsort(desk.career_game[quicker])]
                ]
                worth = standing_of(desk, desk.number[quicker], 0, None) or 0
                idea = finish(
                    history, row, "fastest", f"{mark:,} career {WORDS[name]} in {int(desk.career_game[spot])} games", people,
                    appeal * worth, {name}, "",
                )
                idea.wording = "the fastest ever" if not people else f"only {join_words(people)} got there faster"
                idea.stats = (name, str(mark))
                out.append(idea)
    return out


# Ages ------------------------------------------------------------------------

AGE_LINES = ("50-point game", "45-point game", "40-point game", "35-point game", "40-point triple-double", "30-point triple-double",
             "triple-double", "30-point, 10-assist game", "20-point, 20-rebound game", "15-assist game")


def read_births(db: str | Path) -> dict[int, date]:
    """Birthdates from any table that has a player id and a birthdate."""
    connection = open_history(db)
    try:
        duck = getattr(connection, "is_duckdb", False)
        run = (lambda sql: connection.raw.execute(sql).fetchall()) if duck else (lambda sql: connection.execute(sql).fetchall())
        names = "SELECT table_name FROM information_schema.tables" if duck else "SELECT name FROM sqlite_master WHERE type = 'table'"
        for (table,) in [tuple(item) for item in run(names)]:
            quoted = '"' + str(table).replace('"', '""') + '"'
            columns = [str(item[1]) for item in run(f"PRAGMA table_info({quoted})")]
            plain = {column.lower().replace("_", ""): column for column in columns}
            who = next((plain[key] for key in ("playerid", "personid") if key in plain), None)
            born = next((plain[key] for key in ("birthdate", "dateofbirth", "birthday") if key in plain), None)
            if who and born:
                return clean_births(run(f'SELECT "{who}", "{born}" FROM {quoted}'))
        return {}
    finally:
        connection.close()


def clean_births(rows: list[Any]) -> dict[int, date]:
    out: dict[int, date] = {}
    for number, born in rows:
        try:
            day = date.fromisoformat(str(born)[:10])
            if 1900 < day.year < 2015:
                out[int(number)] = day
        except (TypeError, ValueError):
            continue
    return out


def age_words(born: date, day: str) -> str:
    years, now = years_old(born, day), date.fromisoformat(day)
    try:
        birthday = born.replace(year=born.year + years)
    except ValueError:  # February 29.
        birthday = date(born.year + years, 3, 1)
    return f"{years} years, {(now - birthday).days} days"


def years_old(born: date, day: str) -> int:
    now = date.fromisoformat(day)
    return now.year - born.year - ((now.month, now.day) < (born.month, born.day))


def ages(desk: Desk) -> np.ndarray:
    """Every player's age in days at every game. Blank when his birthdate is not on file."""
    if not hasattr(desk, "_ages"):
        born = {code: day.toordinal() for code, day in desk.births.items()}
        births = np.array([born.get(int(code), np.nan) for code in desk.player], dtype="float64")
        days = np.array(desk.date, dtype="datetime64[D]").astype("int64") + date(1970, 1, 1).toordinal()
        desk._ages, desk._born = days - births, births  # type: ignore[attr-defined]
    return desk._ages  # type: ignore[attr-defined]


def unknown_note(desk: Desk, history: History, rows: np.ndarray) -> str | None:
    names = sorted({str(history.names[desk.order[i]]) for i in rows})
    if not names:
        return None
    shown = ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
    return f"no birthdate on file for {shown}, who also did this"


def age_ideas(desk: Desk, history: History, row: Any, spot: int, appeal: float, book: Tally) -> list[Idea]:
    """The youngest or the oldest to have a night like this."""
    if not desk.births:
        return []
    age = ages(desk)
    mine = age[spot]
    if np.isnan(mine) or YOUNG * 365.25 <= mine < OLD * 365.25:
        return []
    young = mine < YOUNG * 365.25
    out: list[Idea] = []
    for k, (name, _test, stats) in enumerate(BIG):
        if name not in AGE_LINES or not book.did[spot, k]:
            continue
        hits = np.flatnonzero(book.did[:, k] & (desk.when <= desk.when[spot]))
        others = hits[desk.player[hits] != desk.player[spot]]
        if young and (age[hits[desk.player[hits] == desk.player[spot]]] < mine).any():
            continue  # He was younger the first time.
        beyond = others[age[others] < mine] if young else others[age[others] > mine]
        people = np.unique(desk.number[beyond])
        if len(others) and np.isnan(age[others]).mean() > MOST_UNKNOWN:
            continue
        if len(people) > MOST_OLDER:
            continue
        edge = {}
        for i in beyond:
            code = int(desk.number[i])
            if code not in edge or (age[i] < age[edge[code]]) == young:
                edge[code] = int(i)
        names = [f"{history.names[desk.order[i]]} ({age_words(desk.births[int(desk.player[i])], str(desk.date[i]))})" for i in sorted(edge.values(), key=lambda i: age[i])]
        known = desk.fame_of[people].max() if len(people) else 0.85
        rare = 1 - 0.12 * len(people)
        idea = finish(
            history, row, "age", f"a {name} at {years_old(desk.births[int(row.player_id)], row.game_date)}", names,
            appeal * rare * (0.45 + 0.55 * known), set(stats), age_words(desk.births[int(row.player_id)], row.game_date) + " old",
        )
        word = "youngest" if young else "oldest"
        idea.wording = f"the {word} ever" if not names else f"only {join_words(names)} {'was' if len(names) == 1 else 'were'} {'younger' if young else 'older'}"
        note = unknown_note(desk, history, others[np.isnan(age[others])])
        idea.check = "; ".join(filter(None, (idea.check, note))) or None
        idea.stats = (name,)
        out.append(idea)
    out.sort(key=lambda idea: -idea.score)
    return out[:1]


def birthday_ideas(desk: Desk, history: History, row: Any, spot: int, appeal: float, book: Tally) -> list[Idea]:
    """A big game on his birthday."""
    born = desk.births.get(int(row.player_id))
    if born is None or (born.month, born.day) != (int(row.game_date[5:7]), int(row.game_date[8:10])):
        return []
    if not hasattr(desk, "_birthday"):
        marks = {code: day.strftime("%m-%d") for code, day in desk.births.items()}
        cake = np.array([marks.get(int(code), "-") for code in desk.player])
        desk._birthday = np.array([day[5:] for day in desk.date]) == cake  # type: ignore[attr-defined]
    cakes = desk._birthday  # type: ignore[attr-defined]
    out: list[Idea] = []
    for k, (name, _test, stats) in enumerate(BIG):
        if not book.did[spot, k] or name in {"double-double", "20-point game"}:
            continue
        rows = np.flatnonzero(cakes & book.did[:, k])
        worth, people, since = company(
            desk, history, rows, int(row.player_id), float(desk.when[spot]), lambda i: str(desk.date[i])[:4],
        )
        if worth is None:
            continue
        turned = years_old(born, row.game_date)
        idea = finish(
            history, row, "birthday", f"a {name} on his birthday", people, appeal * max(worth, 0.6), set(stats),
            f"turned {turned}", since,
        )
        idea.stats = (name,)
        idea.check = "; ".join(filter(None, (idea.check, "only counts players whose birthdate is on file")))
        out.append(idea)
    out.sort(key=lambda idea: -idea.score)
    return out[:1]


def age_pair_ideas(desk: Desk, history: History, tonight: Any) -> list[Idea]:
    """Two players born far apart having the same kind of night."""
    if not desk.births:
        return []
    ages(desk)
    born = desk._born  # type: ignore[attr-defined]
    book = tally(desk, history)
    spots = [desk.where[int(i)] for i in tonight.index if int(i) in desk.where]
    day = str(tonight["game_date"].iloc[0])
    games = history.games["game_id"].to_numpy()[desk.order]
    out: list[Idea] = []
    for name, together in (("triple-double", "day"), ("30-point triple-double", "day"), ("40-point game", "game"), ("40-point game", "day"), ("30-point game", "game")):
        k = next(i for i, item in enumerate(BIG) if item[0] == name)
        mine = [i for i in spots if book.did[i, k] and not np.isnan(born[i])]
        groups: dict[Any, list[int]] = {}
        for i in mine:
            groups.setdefault(games[i] if together == "game" else day, []).append(i)
        for group in groups.values():
            old, new = min(group, key=lambda i: born[i]), max(group, key=lambda i: born[i])
            apart = int((born[new] - born[old]) / 365.25 // 5 * 5)
            if apart < 15:
                continue
            hits = np.flatnonzero(book.did[:, k] & (desk.date < day))
            if len(hits) and np.isnan(born[hits]).mean() > MOST_UNKNOWN:
                continue
            labels = games[hits] if together == "game" else desk.date[hits]
            if not len(hits):
                continue
            _codes, place = np.unique(labels.astype(str), return_inverse=True)
            low, high = np.full(place.max() + 1, np.inf), np.full(place.max() + 1, -np.inf)
            known = ~np.isnan(born[hits])
            np.minimum.at(low, place[known], born[hits][known])
            np.maximum.at(high, place[known], born[hits][known])
            if (high - low >= apart * 365.25).any():
                continue

            pair = [str(history.names[desk.order[i]]) for i in (old, new)]
            fame = float(np.mean([desk.fame_of[desk.number[i]] for i in (old, new)]))
            idea = Idea(
                day, " and ".join(pair), "", "born apart",
                f"two players born {apart}+ years apart each with a {name} {'in the same game' if together == 'game' else 'on the same day'}",
                [], "the first time ever", "", 0.62 + 0.3 * fame, (name, together), None,
                unknown_note(desk, history, hits[~known]),
            )
            if history.first_season > 1947:
                idea.wording = f"the first time since at least {season_label(history.first_season)}"
            out.append(idea)

    out.sort(key=lambda idea: -idea.score)
    return out[:1]

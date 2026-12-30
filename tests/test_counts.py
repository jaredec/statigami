from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

from statigami.counts import age_pair_ideas, count_ideas, plural, read_births, years_old
from statigami.ideas import Desk, Idea, menu
from statigami.scan import History
from test_ideas import crowd, season
from test_scan import game

OLD = [game("1946-11-01", season=1947, player_id=900, player_name="First")]


def desk_for(*rows: dict, births: dict[int, date] | None = None) -> tuple[Desk, History]:
    history = History(pd.DataFrame([*OLD, *rows]))
    desk = Desk(history)
    desk.births = births or {}
    return desk, history


def counted(*rows: dict, day: str, births: dict[int, date] | None = None) -> list[Idea]:
    desk, history = desk_for(*rows, births=births)
    row = next(row for row in history.games[history.dates == day].itertuples() if row.player_name == "Now")
    return count_ideas(desk, history, row, 1.0)


class CountTests(unittest.TestCase):
    def test_tying_a_star_on_an_all_time_list(self) -> None:
        star = season(2, "Star", 2010, 7, pts=41) + season(2, "Star", 2011, 60, pts=25, reb=9)
        now = season(1, "Now", 2015, 7, pts=42)
        found = counted(*star, *crowd(2015), *now, day=now[-1]["game_date"])
        idea = next(idea for idea in found if idea.kind == "all-time list" and "40-point" in idea.claim)
        self.assertEqual(idea.claim, "seven career 40-point games")
        self.assertEqual(idea.wording, "tied with Star for the most ever")

    def test_start_of_a_career(self) -> None:
        rival = season(2, "Rival", 1997, 3, pts=36) + season(2, "Rival", 1998, 30, pts=20)
        late = season(3, "Late", 2005, 25, pts=10) + season(3, "Late", 2006, 5, pts=36)
        now = season(1, "Now", 2015, 20, pts=10) + season(1, "Now", 2015, 3, start="2015-01-10", pts=36)
        found = counted(*rival, *late, *crowd(2005, 40), *crowd(2015), *now, day=now[-1]["game_date"])
        idea = next(idea for idea in found if idea.kind == "big games" and "35-point" in idea.claim and "career" in idea.claim)
        self.assertEqual(idea.claim, "three 35-point games in his first 25 career games")
        self.assertEqual(idea.company, ["Rival (1997-98)"])  # His 25th game. Late did it after his.

    def test_replaying_a_night_counts_seasons_in_progress(self) -> None:
        now = season(1, "Now", 2015, 6, pts=41)
        rival = season(2, "Rival", 2015, 30, pts=42)  # Still going long after tonight.
        found = counted(*rival, *crowd(2015), *now, day=now[-1]["game_date"])
        idea = next(idea for idea in found if idea.kind == "big games" and "40-point" in idea.claim and "season" in idea.claim)
        self.assertEqual(idea.company, ["Rival (2014-15)"])

    def test_every_game_to_open_a_season(self) -> None:
        rival = season(2, "Rival", 1977, 16, pts=18, reb=12)
        broken = season(3, "Broken", 2000, 14, pts=18, reb=12) + season(3, "Broken", 2000, 1, start="1999-12-20", pts=8)
        now = season(1, "Now", 2015, 15, pts=18, reb=12)
        found = counted(*rival, *broken, *crowd(2015), *now, day=now[-1]["game_date"])
        idea = next(idea for idea in found if idea.kind == "streak")
        self.assertEqual(idea.claim, "a double-double in each of his first 15 games of a season")
        self.assertEqual(idea.company, ["Rival (1976-77)"])

    def test_first_since_when_many_did_it_long_ago(self) -> None:
        past = [row for p in range(10, 16) for row in season(p, f"Old {p}", 1960 + p, 10, pts=36)]
        now = season(1, "Now", 2015, 10, pts=36)
        found = counted(*past, *crowd(1975), *crowd(2015), *now, day=now[-1]["game_date"])
        idea = next(idea for idea in found if idea.kind == "big games" and "season" in idea.claim)
        self.assertEqual(idea.wording, "first since Old 15 (1974-75)")
        recent = [row for p in range(10, 16) for row in season(p, f"New {p}", 2005, 10, pts=36)]
        found = counted(*recent, *crowd(2005), *crowd(2015), *now, day=now[-1]["game_date"])
        self.assertFalse(any(idea.kind == "big games" and "35-point" in idea.claim for idea in found))

    def test_streaks_ride_until_they_mean_something(self) -> None:
        rival = season(2, "Rival", 2000, 21, pts=30, reb=12) + season(2, "Rival", 2000, 1, start="1999-12-28", pts=8)
        best = season(3, "Best", 1977, 34, pts=30, reb=12)

        def said(games: int) -> str | None:
            now = season(1, "Now", 2015, games, pts=22, reb=12)
            found = counted(*rival, *best, *crowd(2015), *now, day=now[-1]["game_date"])
            return next((idea.wording for idea in found if idea.kind == "streak" and "double-double" in idea.claim), None)

        self.assertIsNotNone(said(20))
        self.assertIsNone(said(21))
        self.assertEqual(said(22), "passed Rival (21 in 1999-00), the longest since Best (1976-77)")
        self.assertIsNone(said(23))
        self.assertIsNotNone(said(30))

    def test_a_big_game_on_his_birthday(self) -> None:
        now = season(1, "Now", 2015, 10, pts=44)
        day = date.fromisoformat(now[-1]["game_date"])
        births = {1: date(1988, day.month, day.day)}
        found = counted(*crowd(2015), *now, day=now[-1]["game_date"], births=births)
        idea = next(idea for idea in found if idea.kind == "birthday")
        self.assertIn("on his birthday", idea.claim)
        self.assertEqual(idea.actual, "turned 26")
        self.assertFalse(any(i.kind == "birthday" for i in counted(*crowd(2015), *now, day=now[-2]["game_date"], births=births)))

    def test_no_age_claims_without_the_birthdates(self) -> None:
        unknown = [game(f"20{y:02d}-01-01", season=2000 + y, player_id=50 + y, player_name=f"U{y}", pts=43) for y in range(1, 9)]
        now = season(1, "Now", 2015, 10, pts=44)
        found = counted(*unknown, *crowd(2015), *now, day=now[-1]["game_date"], births={1: date(1976, 1, 1)})
        self.assertFalse(any(idea.kind == "age" for idea in found))

    def test_fastest_to_a_round_number(self) -> None:
        slow = season(2, "Slow", 2000, 200, pts=26)
        now = season(1, "Now", 2015, 143, start="2013-01-01", pts=35)
        found = counted(*slow, *crowd(2015), *now, day=now[-1]["game_date"])
        idea = next(idea for idea in found if idea.kind == "fastest")
        self.assertEqual((idea.claim, idea.wording), ("5,000 career points in 143 games", "the fastest ever"))

    def test_oldest_and_youngest(self) -> None:
        older = game("2003-01-01", season=2003, player_id=2, player_name="Older", pts=43)
        nobody = game("2004-01-01", season=2004, player_id=3, player_name="Unknown", pts=43)
        now = season(1, "Now", 2015, 10, pts=44)
        younger = [game(f"2005-01-{d:02d}", season=2005, player_id=30 + d, player_name=f"Y{d}", pts=43) for d in range(1, 9)]
        births = {1: date(1976, 1, 1), 2: date(1962, 1, 1), **{30 + d: date(1980, 1, 1) for d in range(1, 9)}}
        found = counted(older, nobody, *younger, *crowd(2015), *now, day=now[-1]["game_date"], births=births)
        idea = next(idea for idea in found if idea.kind == "age")
        self.assertEqual(idea.claim, "a 40-point game at 38")
        self.assertEqual(idea.wording, "only Older (41 years, 0 days) was older")
        self.assertIn("no birthdate on file for Unknown", idea.check or "")
        # He was younger the first time, so tonight is not a youngest.
        births[1] = date(1995, 1, 1)
        found = counted(older, *crowd(2015), *now, day=now[-1]["game_date"], births=births)
        self.assertFalse(any(idea.kind == "age" for idea in found))

    def test_two_players_born_far_apart(self) -> None:
        def night(day: str, year: int, *people: int) -> list[dict]:
            return [game(day, season=year, player_id=p, player_name=f"P{p}", team_abbreviation=f"T{p}", pts=20, reb=10, ast=10) for p in people]

        births = {1: date(1984, 12, 30), 2: date(2006, 12, 21), 3: date(1980, 1, 1), 4: date(1990, 1, 1)}
        desk, history = desk_for(*night("2010-01-01", 2010, 3, 4), *night("2026-12-29", 2027, 1, 2), births=births)
        tonight = history.games[history.dates == "2026-12-29"]
        idea = age_pair_ideas(desk, history, tonight)[0]
        self.assertEqual(idea.claim, "two players born 20+ years apart each with a triple-double on the same day")
        self.assertEqual(idea.who, "P1 and P2")
        births[3] = date(1960, 1, 1)
        desk, history = desk_for(*night("2010-01-01", 2010, 3, 4), *night("2026-12-29", 2027, 1, 2), births=births)
        self.assertEqual(age_pair_ideas(desk, history, tonight), [])

    def test_birthdates_from_either_database(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            light, duck = Path(folder) / "a.sqlite", Path(folder) / "b.duckdb"
            rows = [(1, "1984-12-30"), (2, "2006-12-21 00:00:00"), (3, None), (4, "")]
            with sqlite3.connect(light) as connection:
                connection.execute("CREATE TABLE players (player_id INTEGER, birthdate TEXT)")
                connection.executemany("INSERT INTO players VALUES (?, ?)", rows)
            connection.close()
            big = duckdb.connect(str(duck))
            big.execute('CREATE TABLE people ("personId" BIGINT, "birthDate" VARCHAR)')
            big.executemany("INSERT INTO people VALUES (?, ?)", rows)
            big.close()
            for path in (light, duck):
                self.assertEqual(read_births(path), {1: date(1984, 12, 30), 2: date(2006, 12, 21)})

    def test_small_words(self) -> None:
        self.assertEqual([plural("triple-double", 2), plural("game with 5+ blocks", 3)], ["triple-doubles", "games with 5+ blocks"])
        self.assertEqual([years_old(date(1984, 12, 30), day) for day in ("2026-12-29", "2026-12-30")], [41, 42])

    def test_the_same_comparison_is_not_repeated(self) -> None:
        rival = season(2, "Rival", 2000, 10, pts=40, blk=5)
        now = season(1, "Now", 2015, 18, pts=40, blk=5)
        desk, history = desk_for(*rival, *crowd(2000), *crowd(2015), *now)
        told: dict = {}
        first = menu(history, desk, now[-4]["game_date"], told)
        again = menu(history, desk, now[-1]["game_date"], told)
        runs = [[idea for idea in night if idea.who == "Now" and idea.kind.startswith("last ")] for night in (first, again)]
        self.assertTrue(runs[0])
        self.assertEqual(runs[1], [])


if __name__ == "__main__":
    unittest.main()

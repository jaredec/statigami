from __future__ import annotations

import unittest
from datetime import date, timedelta

import pandas as pd

from statigami.ideas import Desk, Idea, format_ideas, menu, nice, player_ideas, total_words
from statigami.scan import History
from test_scan import game


def season(player: int, name: str, year: int, games: int, start: str | None = None, **stats: float) -> list[dict]:
    """One player's games, every other day."""
    first = date.fromisoformat(start or f"{year - 1}-10-25")
    return [
        game(str(first + timedelta(days=2 * n)), season=year, player_id=player, player_name=name, team_abbreviation=f"T{player}", **stats)
        for n in range(games)
    ]


def crowd(year: int, games: int = 30) -> list[dict]:
    """Ordinary players, so standing out means something."""
    return [row for p in range(500, 530) for row in season(p, f"Crowd {p}", year, games, pts=10 + p % 7, reb=4, ast=2)]


def ideas(*rows: dict, day: str) -> list[Idea]:
    history = History(pd.DataFrame(rows))
    return menu(history, Desk(history), day, {})


def asked(*rows: dict, day: str) -> dict[str, Idea]:
    """Everything it considered for the player called Now, by kind."""
    history = History(pd.DataFrame(rows))
    row = next(row for row in history.games[history.dates == day].itertuples() if row.player_name == "Now")
    return {idea.kind: idea for idea in player_ideas(Desk(history), history, row, 1.0)}


class IdeaTests(unittest.TestCase):
    old = [game("1946-11-01", season=1947, player_id=900, player_name="First")]

    def test_one_famous_name_leads(self) -> None:
        great = [row for year in range(1990, 2000) for row in season(23, "Great", year, 70, pts=33, reb=11, ast=5)]
        now = season(1, "Now", 2015, 25, pts=36, reb=12, ast=4)
        top = asked(*self.old, *great, *crowd(1995), *crowd(2015), *now, day=now[-1]["game_date"])["season so far"]
        self.assertIn("through 25 games of a season", top.claim)
        self.assertEqual(top.himself, "")

    def test_his_own_earlier_seasons_are_noted(self) -> None:
        before = season(1, "Now", 2014, 25, pts=36, reb=12)
        now = season(1, "Now", 2015, 25, pts=36, reb=12)
        top = asked(*self.old, *crowd(2014), *crowd(2015), *before, *now, day=now[-1]["game_date"])["season so far"]
        self.assertEqual(top.wording, "nobody else on file")
        self.assertEqual(top.himself, "he has also done it once in earlier seasons, last in 2013-14")

    def test_career_mark(self) -> None:
        rival = season(2, "Rival", 2010, 60, pts=30, ast=8)
        now = season(1, "Now", 2015, 50, pts=31, ast=9)
        top = asked(*self.old, *crowd(2010, 60), *crowd(2015, 60), *rival, *now, day=now[-1]["game_date"])["career"]
        self.assertIn("through 50 career games", top.claim)
        self.assertEqual(top.company, ["Rival (2009-10)"])

    def test_leading_a_team_must_be_outright(self) -> None:
        def night(mate_assists: int) -> list[Idea]:
            star = season(1, "Rookie", 2015, 30, pts=25, reb=10, ast=6)
            mate = [{**row, "team_abbreviation": "T1"} for row in season(2, "Mate", 2015, 30, pts=9, reb=3, ast=mate_assists)]
            veteran = season(2, "Mate", 2014, 5)
            return ideas(*self.old, *crowd(2015), *veteran, *star, *mate, day=star[-1]["game_date"])

        self.assertTrue(any(idea.kind == "leading his team" and idea.who == "Rookie" for idea in night(4)))
        self.assertFalse(any(idea.kind == "leading his team" and idea.who == "Rookie" for idea in night(6)))

    def test_christmas_counts(self) -> None:
        rows = [
            game(f"{year}-12-25", season=year + 1, player_id=1, player_name="Now", pts=25, reb=11, ast=12)
            for year in (2012, 2013, 2014)
        ]
        lead = [row for row in season(1, "Now", 2015, 20, pts=25, reb=11, ast=12)]
        found = ideas(*self.old, *crowd(2015), *lead, *rows, day="2014-12-25")
        top = next(idea for idea in found if idea.kind == "Christmas")
        self.assertEqual(top.claim, "3 career 20-point triple-doubles on Christmas Day")

    def test_quiet_night_is_empty(self) -> None:
        rows = crowd(2015, 12)
        self.assertEqual(ideas(*self.old, *rows, day=rows[-1]["game_date"]), [])
        self.assertIn("nothing strong enough", format_ideas({"2015-01-01": []}))

    def test_the_same_angle_waits(self) -> None:
        now = season(1, "Now", 2015, 25, pts=36, reb=12, ast=4)
        history = History(pd.DataFrame([*self.old, *crowd(2015), *now]))
        desk, told = Desk(history), {}
        first = menu(history, desk, now[-1]["game_date"], told)
        self.assertTrue(first)
        again = menu(history, desk, now[-1]["game_date"], told)
        said = [{(idea.who, idea.kind, idea.stats) for idea in night} for night in (first, again)]
        self.assertFalse(said[0] & said[1])

    def test_numbers_people_would_say(self) -> None:
        self.assertEqual([nice(917, 0), nice(367, 0), nice(28, 2), nice(2313, 1)], [900, 300, 25, 2250])
        self.assertEqual(total_words({0: 2250, 2: 550}), "2,250+ points and 550+ assists")


if __name__ == "__main__":
    unittest.main()

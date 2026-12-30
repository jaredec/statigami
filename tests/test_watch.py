from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from statigami.watch import Roster, Watcher, box_lines, games_on, plain_name, tonight
from test_scan import game

KEYS = [
    "minutes", "points", "fieldGoalsMade-fieldGoalsAttempted", "threePointFieldGoalsMade-threePointFieldGoalsAttempted",
    "freeThrowsMade-freeThrowsAttempted", "rebounds", "assists", "turnovers", "steals", "blocks", "offensiveRebounds", "plusMinus",
]


def side(team: str, where: str, score: int) -> dict[str, Any]:
    return {"homeAway": where, "team": {"abbreviation": team}, "score": str(score)}


def person(number: int, name: str, pts: int, blk: int = 0) -> dict[str, Any]:
    stats = ["30", str(pts), f"{pts // 2}-20", "0-1", "0-0", "5", "2", "1", "0", str(blk), "0", "+4"]
    return {"athlete": {"id": str(number), "displayName": name}, "stats": stats}


class Feed:
    """A pretend scoreboard with one or two games."""

    def __init__(self, day: str = "2015-01-02", blk: int = 12) -> None:
        self.day, self.blk, self.state, self.score, self.calls = day, blk, "in", 110, []
        self.kind = 2

    def __call__(self, url: str) -> dict[str, Any]:
        self.calls.append(url)
        sides = [side("NY", "home", self.score), side("BOS", "away", 100)]
        if "/scoreboard" in url:
            if self.day.replace("-", "") not in url:
                return {"events": []}
            return {"events": [{
                "id": "77", "date": f"{self.day}T23:00Z", "season": {"type": self.kind},
                "status": {"period": 4, "type": {"state": self.state, "completed": self.state == "post", "shortDetail": "Q4"}},
                "competitions": [{"competitors": sides}],
            }]}
        home = [person(900, "Nikola Big", 20, self.blk), *(person(n, f"Home {n}", 18) for n in range(1, 6))]
        away = [person(n, f"Away {n}", 20) for n in range(11, 16)]
        away.append({"athlete": {"id": "99", "displayName": "Bench"}, "didNotPlay": True, "stats": []})
        return {
            "header": {"competitions": [{"competitors": sides}]},
            "boxscore": {"players": [
                {"team": {"abbreviation": team}, "statistics": [{"keys": KEYS, "athletes": people}]}
                for team, people in (("NY", home), ("BOS", away))
            ]},
        }


def past(last: str = "2015-01-01") -> pd.DataFrame:
    """A star having a big season, so his nights get looked at."""
    days = [f"2014-11-{day:02d}" for day in range(1, 27, 2)] + [last]
    return pd.DataFrame([
        game("2014-01-01", season=2014, player_id=5, player_name="Nikola Bíg Jr.", team_abbreviation="NYK"),
        *(game(day, player_id=5, player_name="Nikola Bíg Jr.", team_abbreviation="NYK", pts=26, reb=9) for day in days),
    ])


class WatchTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name) / "state.json"
        self.said: list[str] = []

    def watcher(self, feed: Feed, **extra: Any) -> Watcher:
        return Watcher(past(), "2015-01-02", self.state, fetch=feed, say=self.said.append, **extra)

    def test_each_game_is_scanned_once_when_it_ends(self) -> None:
        feed = Feed()
        watcher = self.watcher(feed, early=False)
        self.assertEqual(watcher.poll(), [])
        self.assertFalse(watcher.finished())
        feed.state = "post"
        picks = watcher.poll()
        self.assertEqual({item.who for item in picks}, {"Nikola Bíg Jr."})  # The name on file, not ESPN's.
        self.assertIn("FINAL BOS 100, NYK 110", self.said[-1])
        self.assertTrue(watcher.finished())
        self.assertEqual(watcher.poll(), [])
        # Stopping and starting again does not repeat it.
        self.assertEqual(self.watcher(feed).poll(), [])
        self.assertEqual(sum("FINAL" in line for line in self.said), 1)

    def test_heads_up_is_said_once_and_the_final_still_comes(self) -> None:
        feed = Feed()
        watcher = self.watcher(feed)
        self.assertEqual(len(watcher.poll()), 1)
        self.assertIn("HEADS UP", self.said[-1])
        self.assertEqual(watcher.poll(), [])
        feed.state = "post"
        self.assertTrue(watcher.poll())
        self.assertIn("FINAL", self.said[-1])

    def test_waits_until_the_box_score_adds_up(self) -> None:
        feed = Feed()
        feed.state, feed.score = "post", 112
        watcher = self.watcher(feed)
        self.assertEqual(watcher.poll(), [])
        self.assertFalse(watcher.finished())
        feed.score = 110
        self.assertTrue(watcher.poll())
        self.assertEqual(len(watcher.history.games[watcher.history.games["game_date"] == "2015-01-02"]), 11)

    def test_quiet_game_still_gets_a_line(self) -> None:
        feed = Feed(blk=0)
        feed.state = "post"
        self.assertEqual(self.watcher(feed).poll(), [])
        self.assertIn("nothing strong enough", self.said[-1])

    def test_missing_nights_are_filled_in(self) -> None:
        feed = Feed(day="2015-01-02")
        feed.state = "post"
        watcher = Watcher(past(), "2015-01-04", self.state, fetch=feed, say=self.said.append)
        mine = watcher.history.games[watcher.history.games["player_id"] == 5]
        self.assertEqual(list(mine["game_date"])[-2:], ["2015-01-01", "2015-01-02"])
        self.assertIn("Added 1 newer games", self.said[0])
        with self.assertRaises(ValueError):
            Watcher(past(), "2015-06-01", self.state, fetch=feed, say=self.said.append)

    def test_preseason_is_left_out(self) -> None:
        feed = Feed()
        feed.kind = 1
        self.assertEqual(games_on("2015-01-02", feed), [])

    def test_box_score_columns(self) -> None:
        feed = Feed()
        lines, adds_up = box_lines(feed("summary"), games_on("2015-01-02", feed)[0], "2015-01-02")
        big = lines.iloc[0]
        self.assertTrue(adds_up)
        self.assertEqual((big.pts, big.fgm, big.fga, big.fg3m, big.blk, big.plus_minus), (20, 10, 20, 0, 12, 4))
        self.assertEqual((big.matchup, len(lines)), ("NYK vs. BOS", 11))

    def test_names_match_across_sources(self) -> None:
        self.assertEqual(plain_name("Nikola Jokić"), plain_name("Nikola Jokic"))
        roster = Roster(pd.DataFrame([
            game("2015-01-01", player_id=1, player_name="Nic Claxton", team_abbreviation="BKN"),
            game("2015-01-01", player_id=2, player_name="Jaylin Williams", team_abbreviation="OKC"),
            game("2015-01-01", player_id=3, player_name="Jalen Williams", team_abbreviation="OKC"),
        ]))
        self.assertEqual(roster.find("Nicolas Claxton", "BKN"), (1, "Nic Claxton"))
        self.assertEqual(roster.find("Jalen Williams", "OKC"), (3, "Jalen Williams"))
        self.assertIsNone(roster.find("Jay Williams", "OKC"))
        self.assertIsNone(roster.find("Somebody Else", "OKC"))

    def test_after_midnight_is_still_last_night(self) -> None:
        self.assertEqual(tonight(datetime(2026, 12, 22, 6, 30, tzinfo=timezone.utc)), "2026-12-21")
        self.assertEqual(tonight(datetime(2026, 12, 22, 20, 0, tzinfo=timezone.utc)), "2026-12-22")


if __name__ == "__main__":
    unittest.main()

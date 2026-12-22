from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from statigami.db import create_schema
from statigami.scan import Flag, History, Memory, live_games, rank, read_games, run, scan_games, scan_range, tidy

BASE = {
    "player_id": 1, "player_name": "Player 1", "team_abbreviation": "BOS", "season": 2015,
    "season_type": "regular-season", "matchup": "BOS vs. NYK", "min": 30, "pts": 12, "reb": 4,
    "ast": 3, "stl": 1, "blk": 0, "fg3m": 1, "fgm": 5, "fga": 11, "ftm": 1, "fta": 2, "oreb": 1,
    "tov": 2, "plus_minus": 0,
}


def game(day: str, **changes: object) -> dict[str, object]:
    row = {**BASE, "game_date": day, **changes}
    row.setdefault("game_id", f"g-{day}-{row['team_abbreviation']}")
    return row


def history(*rows: dict[str, object]) -> History:
    return History(pd.DataFrame(rows))


def flags(past: History, *rows: dict[str, object], final: bool = True):
    return scan_games(past, tidy(pd.DataFrame(rows)), final=final)


def find(found, words: str):
    # Plus signs depend on rounding, which has its own test.
    return next((item for item in found if words.replace("+", "") in item.claim.replace("+", "")), None)


# Plenty of games with two of the three numbers, so all three together is the story.
NEAR = [
    game(f"2010-0{month}-{n:02d}", season=2010, player_id=50 + 10 * month + n, **{"pts": 52, "ast": 11, "tov": 0, **short})
    for month, short in ((1, {"pts": 9}), (2, {"ast": 2}), (3, {"tov": 3})) for n in range(1, 5)
]


class ScanTests(unittest.TestCase):
    def test_counts_only_earlier_dates_and_names_the_last_one(self) -> None:
        past = history(
            game("2015-01-01", player_id=2, player_name="First", blk=12),
            game("2015-01-05", player_id=3, player_name="Second", blk=11),
            game("2015-01-09", player_id=4, player_name="Same Day", blk=14),
        )
        item = find(flags(past, game("2015-01-09", blk=11)), "11+ blocks")
        self.assertEqual((item.earlier, item.last_who, item.last_date), (2, "Second", "2015-01-05"))

    def test_common_line_is_skipped(self) -> None:
        past = history(*(game(f"2014-{m:02d}-{d:02d}", player_id=2, pts=33) for m in (1, 2) for d in range(1, 29)))
        self.assertEqual(flags(past, game("2015-01-01", pts=33)), [])

    def test_missing_stat_is_not_zero(self) -> None:
        past = history(game("2014-01-01", player_id=2, player_name="Blank", pts=50, ast=12, tov=None))
        line = game("2015-01-01", pts=50, ast=12, tov=0)
        self.assertEqual(find(flags(past, line), "0 turnovers").earlier, 0)
        blank = game("2015-01-01", pts=50, ast=12, tov=None, stl=None)
        self.assertIsNone(find(flags(past, blank), "0 turnovers"))

    def test_old_gappy_seasons_do_not_count_but_are_mentioned(self) -> None:
        past = history(game("1978-01-01", season=1978, player_id=2, player_name="Old Timer", blk=12))
        item = find(flags(past, game("2015-01-01", blk=12)), "12+ blocks")
        self.assertEqual((item.earlier, item.since), (0, "since 1983-84"))
        self.assertIn("first since Old Timer on January 1, 1978", item.sentence())

    def test_return_from_missed_games(self) -> None:
        team = [game(f"2015-01-{d:02d}", player_id=9, player_name="Teammate") for d in range(1, 13)]
        past = history(game("2015-01-01"), *team)
        self.assertIsNotNone(find(flags(past, game("2015-01-13", pts=41)), "after missing 5+ team games"))  # He missed 11, but five says more.
        traded = game("2015-01-13", pts=41, team_abbreviation="NYK")
        self.assertIsNone(find(flags(past, traded), "after missing"))
        # Someone already did it after a short absence, so the longer one is the story.
        others = [game(f"2010-01-{d:02d}", season=2010, player_id=8, player_name="Mate", team_abbreviation="LAL") for d in range(1, 8)]
        short = [game(day, season=2010, player_id=7, player_name="Short", team_abbreviation="LAL", pts=pts) for day, pts in (("2010-01-01", 10), ("2010-01-08", 45))]
        found = flags(history(game("2015-01-01"), *team, *others, *short), game("2015-01-13", pts=41))
        self.assertIsNotNone(find(found, "after missing 9+ team games"))
        self.assertIsNone(find(found, "after missing 5+ team games"))

    def test_streaks_are_said_at_round_numbers(self) -> None:
        def past(length: int) -> History:
            other = [
                game(f"2014-{m:02d}-{d:02d}", season=2014, player_id=100 + m, pts=36 if d <= 3 else 10)
                for m in range(1, 13) for d in range(1, 5)
            ] * 1
            more = [
                game(f"2013-{m:02d}-{d:02d}", season=2013, player_id=200 + m, pts=36 if d <= 3 else 10)
                for m in range(1, 13) for d in range(1, 5)
            ]
            return history(*other, *more, *(game(f"2015-01-{d:02d}", pts=36) for d in range(1, length)))

        def said(length: int) -> bool:
            return find(flags(past(length), game("2015-01-20", pts=36)), f"{length} straight 35-point") is not None

        self.assertEqual([said(n) for n in (3, 4, 5, 6, 10, 15, 19)], [False, False, True, False, True, True, False])

    def test_streaks_do_not_cross_seasons(self) -> None:
        past = history(*(game(f"2014-04-{d:02d}", season=2014, pts=45) for d in range(1, 9)))
        self.assertIsNone(find(flags(past, game("2014-11-01", pts=45)), "straight"))

    def test_undoable_claims_wait_for_the_final(self) -> None:
        past = history(game("2014-01-01", player_id=2))
        cold = game("2015-01-01", fgm=0, fga=14, pts=3, ftm=3, fg3m=0)
        self.assertIsNone(find(flags(past, cold, final=False), "0 made shots"))
        self.assertIsNotNone(find(flags(past, cold), "0 made shots"))
        big = game("2015-01-01", blk=12)
        self.assertIsNotNone(find(flags(past, big, final=False), "12+ blocks"))

    def test_teammates(self) -> None:
        past = history(
            game("2014-01-01", player_id=5, player_name="A", pts=44, game_id="x"),
            game("2014-01-01", player_id=6, player_name="B", pts=41, game_id="x"),
        )
        found = flags(
            past, game("2015-01-01", pts=43, player_name="C"), game("2015-01-01", player_id=2, player_name="D", pts=42)
        )
        item = find(found, "two teammates with 40+ points each")
        self.assertEqual((item.who, item.earlier, item.last_who), ("C and D", 1, "A and B"))

    def test_leading_every_category_needs_no_ties(self) -> None:
        past = history(game("2014-01-01", player_id=2))
        star = game("2015-01-01", pts=30, reb=12, ast=11, stl=4, blk=3)
        other = game("2015-01-01", player_id=3, team_abbreviation="NYK", game_id=star["game_id"], stl=3)
        self.assertIsNotNone(find(flags(past, star, other), "led everyone"))
        self.assertIsNone(find(flags(past, star, {**other, "stl": 4}), "led everyone"))

    def test_an_extra_stat_has_to_earn_its_place(self) -> None:
        past = history(*(game(f"2014-01-{d:02d}", player_id=2, blk=12, ast=10) for d in range(1, 6)))
        found = flags(past, game("2015-01-01", blk=12, ast=10))
        self.assertIsNotNone(find(found, "12+ blocks"))
        self.assertIsNone(find(found, "10+ assists and 12+ blocks"))

    def test_one_flag_per_player_and_a_nightly_cap(self) -> None:
        past = history(game("2014-01-01", player_id=2))
        found = flags(past, *(game("2015-01-01", player_id=i, player_name=f"P{i}", blk=12, stl=8) for i in range(20, 29)))
        top = rank(found, 5)
        self.assertEqual(len(top), 5)
        self.assertEqual(len({item.who for item in top}), 5)

    def test_wording(self) -> None:
        start = game("1946-11-01", season=1947, player_id=90)
        kobe = game("2006-01-22", season=2006, player_id=8, player_name="Kobe Bryant", pts=81)
        item = find(flags(history(start, kobe), game("2015-01-01", pts=82)), "80+ points")
        self.assertEqual(item.wording, "first since Kobe Bryant on January 22, 2006")
        self.assertIsNone(item.check_first)
        item = find(flags(history(start), game("2015-01-01", pts=82)), "80+ points")
        self.assertEqual((item.wording, item.check_first), ("first in NBA history", None))
        self.assertEqual(item.sentence(), "first in NBA history")
        item = find(flags(history(start), game("2015-01-01", blk=12)), "12+ blocks")
        self.assertEqual(item.wording, "only one on record")
        self.assertIsNone(item.check_first)
        item = find(flags(history(game("2010-01-01", season=2010)), game("2015-01-01", pts=82)), "80+ points")
        self.assertNotIn("history", item.wording)

    def test_a_huge_game_beats_a_season_average(self) -> None:
        start = game("1946-11-01", season=1947, player_id=90)
        mine = [game(f"2015-01-{d:02d}", pts=38, ast=12, reb=11) for d in range(1, 10)]
        past = history(start, *mine)
        top = rank(flags(past, game("2015-01-10", pts=56, reb=16, ast=15, ftm=22, fta=23)), 5)[0]
        self.assertEqual(top.claim, "55+ points, 15+ rebounds and 15+ assists")
        self.assertTrue(top.pick)
        self.assertIn("streak", top.also_families)

    def test_label_says_check_when_it_needs_checking(self) -> None:
        def label(**changes: object) -> str:
            return Flag("2015-01-01", "A", "T", "T vs. U", "", "x", "x", 0, "since", None, None, 3.0, **changes).label

        self.assertEqual(label(), "maybe")
        self.assertEqual(label(pick=True), "POST THIS")
        self.assertEqual(label(pick=True, check_first="gaps"), "CHECK, THEN POST")

    def test_teammate_flags_show_their_own_numbers(self) -> None:
        past = history(game("2014-01-01", player_id=5))
        found = flags(
            past, game("2015-01-01", player_name="C", pts=43, ast=14),
            game("2015-01-01", player_id=2, player_name="D", pts=12, ast=15),
        )
        self.assertEqual(find(found, "14+ assists each").line, "D: 12 pts, 4 reb, 15 ast; C: 43 pts, 4 reb, 14 ast")

    def test_a_bad_night_can_be_the_post(self) -> None:
        past = history(*(game(f"2012-01-{d:02d}", season=2012, player_id=d, player_name=f"P{d}", tov=11) for d in range(1, 4)))
        top = rank(flags(past, game("2015-01-01", tov=11)), 5)[0]
        self.assertEqual((top.claim, top.pick), ("11 turnovers", True))

    def test_plus_sign_only_when_rounded(self) -> None:
        past = history(game("2014-01-01", player_id=2))
        claims = {item.claim for item in flags(past, game("2015-01-01", pts=56, reb=16, ast=15, blk=12))}
        self.assertIn("12 blocks", claims)
        self.assertIn("55+ points, 15+ rebounds and 15+ assists", claims)
        self.assertIn("50 points", {i.claim for i in flags(past, game("2015-01-01", pts=50))})

    def test_old_games_are_ruled_out_or_listed(self) -> None:
        def result(*old: dict):
            start = game("1946-11-01", season=1947, player_id=90)
            return find(flags(history(start, *old), game("2015-01-01", pts=56, reb=16, ast=15)), "55+ points, 15+ rebounds and 15+ assists")

        def wilt(**stats: object) -> dict:
            return game("1968-01-01", season=1968, player_id=13, player_name="Wilt", **stats)

        # He is missing rebounds, but he only scored 40, or only had 3 assists.
        self.assertTrue(result(wilt(pts=40, reb=None, ast=15)).ruled_out)
        self.assertTrue(result(wilt(pts=60, reb=None, ast=3)).ruled_out)
        self.assertIsNone(result(wilt(pts=60, reb=None, ast=3)).check_first)
        # This one could have been it. A stored zero is treated as a blank too.
        for blank in (None, 0):
            item = result(wilt(pts=60, reb=blank, ast=16))
            self.assertFalse(item.ruled_out)
            self.assertIn("Wilt, January 1, 1968 (60 pts, no rebounds)", item.check_first)

    def test_old_games_work_without_points(self) -> None:
        start = game("1946-11-01", season=1947, player_id=90)
        busy = [game(f"2010-01-{d:02d}", season=2010, player_id=d, reb=26, ast=2) for d in range(1, 12)]
        busy += [game(f"2011-01-{d:02d}", season=2011, player_id=d, reb=2, ast=16) for d in range(1, 12)]

        def result(ast: int):
            old = game("1970-01-01", season=1970, player_id=13, player_name="Old", pts=8, reb=None, ast=ast)
            return find(flags(history(start, *busy, old), game("2015-01-01", pts=8, reb=25, ast=15)), "25 rebounds and 15 assists")

        self.assertTrue(result(14).ruled_out)
        self.assertIn("Old, January 1, 1970", result(15).check_first)

    def test_missing_number_is_judged_by_the_players_own_best(self) -> None:
        start = game("1946-11-01", season=1947, player_id=90)
        def result(best: int):
            known = [game(f"1967-{m:02d}-{d:02d}", season=1967, player_id=13, player_name="Old", reb=best) for m in (1, 2) for d in range(1, 28)]
            gap = game("1968-01-01", season=1968, player_id=13, player_name="Old", pts=60, reb=None, ast=16)
            return find(flags(history(start, *known, gap), game("2015-01-01", pts=56, reb=16, ast=15)), "55+ points, 15+ rebounds and 15+ assists")

        self.assertTrue(result(6).ruled_out)
        self.assertIsNotNone(result(12).check_first)

    def test_old_zeros_for_turnovers_are_not_a_match(self) -> None:
        start = game("1946-11-01", season=1947, player_id=90)
        wilt = game("1968-01-01", season=1968, player_id=13, player_name="Wilt", pts=53, ast=14, tov=0)
        item = find(flags(history(start, *NEAR, wilt), game("2015-01-01", pts=52, ast=11, tov=0)), "assists and 0 turnovers")
        self.assertEqual(item.wording, "only one on record")
        self.assertIn("Wilt had the other numbers on January 1, 1968, before turnovers were counted", item.why_record)

    def test_nba_history_when_nobody_had_the_other_numbers(self) -> None:
        start = game("1946-11-01", season=1947, player_id=90)
        short = game("1968-01-01", season=1968, player_id=13, player_name="Short", pts=53, ast=9, tov=0)
        item = find(flags(history(start, *NEAR, short), game("2015-01-01", pts=52, ast=11, tov=0)), "assists and 0 turnovers")
        self.assertEqual((item.wording, item.why_record), ("first in NBA history", None))
        # A missing assist count means nobody can rule him out.
        blank = {**short, "player_name": "Blank", "ast": None}
        item = find(flags(history(start, *NEAR, blank), game("2015-01-01", pts=52, ast=11, tov=0)), "assists and 0 turnovers")
        self.assertEqual(item.wording, "only one on record")
        self.assertIn("Blank may have had", item.why_record)

    def test_threes_never_need_a_tracking_caveat(self) -> None:
        start = game("1946-11-01", season=1947, player_id=90)
        zero = game("1968-01-01", season=1968, player_id=13, pts=60, fg3m=0)
        past = history(start, zero)
        self.assertEqual(past.before_tracking((("stl", ">=", 6.0), ("fg3m", ">=", 9.0))), "")
        self.assertIn("had the other numbers", past.before_tracking((("stl", ">=", 6.0), ("pts", ">=", 40.0))))
        self.assertIsNone(past.before_tracking((("stl", ">=", 6.0),)))

    def test_repeats_wait_a_week_unless_better(self) -> None:
        def item(day: str, score: float) -> Flag:
            return Flag(day, "A", "T", "T vs. U", "", "streak", "x", 0, "since", None, None, score)

        memory = Memory()
        memory.remember([item("2015-01-01", 1.5)])
        self.assertEqual(memory.fresh([item("2015-01-04", 2.0)]), [])
        self.assertEqual(len(memory.fresh([item("2015-01-04", 2.6)])), 1)
        self.assertEqual(len(memory.fresh([item("2015-01-08", 0.0)])), 1)
        memory.remember([item("2015-01-09", 0.2)])
        self.assertEqual(len(memory.fresh([item("2015-01-10", 1.1)])), 1)

    def test_running_totals_wait_longer_than_streaks(self) -> None:
        def item(kind: str, day: str) -> Flag:
            return Flag(day, "A", "T", "T vs. U", "", kind, "x", 0, "since", None, None, 1.5)

        memory = Memory()
        memory.remember([item("last few games", "2015-01-01")])
        self.assertEqual(memory.fresh([item("last few games", "2015-01-15")]), [])
        self.assertEqual(len(memory.fresh([item("last few games", "2015-01-22")])), 1)
        self.assertEqual(len(memory.fresh([item("streak", "2015-01-02")])), 1)

    def test_first_since_last_month_is_dropped(self) -> None:
        past = history(*(game(f"2014-12-{d:02d}", player_id=d, player_name=f"P{d}", blk=12, reb=1) for d in range(2, 12)))
        self.assertEqual([i.claim for i in rank(flags(past, game("2015-01-01", blk=12, reb=1, stl=0)), 5)], [])

    def test_rare_but_recent_says_how_rare(self) -> None:
        past = history(*(game(f"2014-12-{d:02d}", player_id=d, player_name=f"P{d}", blk=12) for d in (2, 3)))
        item = find(flags(past, game("2015-01-01", blk=12)), "12 blocks")
        self.assertEqual(item.wording, "only the 3rd time in the games on file, last by P3 on December 3, 2014")
        long_ago = game("1995-01-01", season=1995, player_id=90)
        past = history(long_ago, *(game(f"2014-12-{d:02d}", player_id=d, player_name=f"P{d}", blk=12) for d in (2, 3)))
        item = find(flags(past, game("2015-01-01", blk=12)), "12 blocks")
        self.assertEqual(item.wording, "only the 3rd time in more than 20 years, last by P3 on December 3, 2014")

    def test_scoring_on_few_shots(self) -> None:
        past = history(game("1999-11-19", season=2000, player_id=34, player_name="Shaq", pts=41, fga=13, fgm=12))
        item = find(flags(past, game("2015-01-01", pts=40, fga=13, fgm=11)), "points on 13 shots or fewer")
        self.assertEqual(item.last_who, "Shaq")

    def test_biggest_win_in_team_history(self) -> None:
        def night(day: str, year: int, mine: int) -> list[dict]:
            return [
                game(day, season=year, game_id=day, player_id=p + (100 if team == "NYK" else 0), team_abbreviation=team,
                     pts=mine if team == "BOS" else 12)
                for team in ("BOS", "NYK") for p in range(8)
            ]

        import datetime
        first = datetime.date(2010, 11, 1)
        old = [row for n in range(850) for row in night(str(first + datetime.timedelta(days=n)), 2011 + n // 365, 13)]
        self.assertIsNotNone(find(flags(history(*old), *night("2014-01-01", 2014, 18)), "biggest win in BOS games since 2010-11"))
        past = history(game("1946-11-01", season=1947, player_id=500, team_abbreviation="XXX"), *old)
        item = find(flags(past, *night("2014-01-01", 2014, 18)), "biggest win in BOS history")
        self.assertEqual(item.claim, "the biggest win in BOS history, by 48")
        self.assertIsNotNone(item.check_first)
        self.assertIsNone(find(flags(past, *night("2014-01-01", 2014, 13)), "biggest win"))

    def test_reads_a_database_file(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "games.sqlite"
        raw = sqlite3.connect(path)
        create_schema(raw)
        rows = [game("2014-01-01", player_id=2), game("2015-01-01", blk=13)]
        for row in rows:
            raw.execute(f"INSERT INTO player_games ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
        raw.commit()
        raw.close()
        self.assertIn("13 blocks", run(path, start="2015-01-01", end="2015-01-02", days=1, top=5))
        printed = json.loads(run(path, start="2015-01-01", end="2015-01-02", days=1, top=5, as_json=True))
        self.assertIn("13 blocks", printed["2015-01-01"][0]["claim"])
        by_day = scan_range(History(read_games(path)), "2014-01-01", "2015-12-31")
        self.assertEqual(list(by_day), ["2014-01-01", "2015-01-01"])

    def test_reads_a_live_box_score(self) -> None:
        stats = {"minutes": "PT34M40.00S", "points": 20, "reboundsTotal": 5, "blocks": 12, "steals": None}
        team = {"teamTricode": "BOS", "players": [
            {"personId": 1, "name": "Live", "played": "1", "statistics": stats},
            {"personId": 2, "name": "Bench", "played": "0", "statistics": {}},
        ]}
        box = {"game": {
            "gameId": "live", "gameEt": "2026-12-21T19:00:00-05:00", "gameStatus": 2,
            "awayTeam": team, "homeTeam": {"teamTricode": "NYK", "players": []},
        }}
        games, final = live_games(box)
        self.assertFalse(final)
        self.assertEqual((len(games), int(games["min"].iloc[0]), int(games["season"].iloc[0])), (1, 35, 2027))
        self.assertTrue(games["stl"].isna().all())
        found = scan_games(history(game("2014-01-01", player_id=2)), games, final=final)
        self.assertIsNotNone(find(found, "12+ blocks"))


if __name__ == "__main__":
    unittest.main()

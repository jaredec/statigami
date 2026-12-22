from __future__ import annotations

import unittest

from statigami.scan import rank
from test_scan import find, flags, game, history


def run_of(player: int, name: str, season: int, count: int, month: int = 1, **stats: object):
    return [
        game(f"{season}-{month:02d}-{d:02d}", season=season, player_id=player, player_name=name,
             team_abbreviation=stats.get("team", f"T{player}"), **{k: v for k, v in stats.items() if k != "team"})
        for d in range(1, count + 1)
    ]


class StretchTests(unittest.TestCase):
    def test_five_game_totals_count_each_player_once(self) -> None:
        old = run_of(2, "Old Star", 2010, 9, pts=34, ast=12, reb=5)
        mine = run_of(1, "Now", 2015, 4, pts=33, ast=11, reb=5)
        found = flags(history(*old, *mine), game("2015-01-05", pts=33, ast=11, reb=5, team_abbreviation="T1", player_name="Now"))
        item = find(found, "over his last 5 games")
        self.assertEqual(item.claim, "165 points and 55 assists over his last 5 games")
        self.assertEqual((item.earlier, item.last_who), (1, "Old Star"))
        self.assertIn("1 other player", item.sentence())

    def test_the_same_run_is_not_news_again_the_next_night(self) -> None:
        mine = run_of(1, "Now", 2015, 5, pts=33, ast=11)
        found = flags(history(*mine), game("2015-01-06", pts=33, ast=11, team_abbreviation="T1"))
        self.assertIsNone(find(found, "over his last 5 games"))

    def test_stretches_wait_for_the_final_and_stay_in_one_season(self) -> None:
        mine = run_of(1, "Now", 2015, 4, pts=33, ast=11)
        line = game("2015-01-05", pts=33, ast=11, team_abbreviation="T1")
        self.assertIsNone(find(flags(history(*mine), line, final=False), "over his last"))
        next_year = {**line, "game_date": "2016-01-05", "season": 2016}
        self.assertIsNone(find(flags(history(*mine), next_year), "over his last"))

    def test_blank_stats_never_support_a_total(self) -> None:
        mine = run_of(1, "Now", 2015, 4, pts=33, ast=11)
        mine[1]["ast"] = None
        found = flags(history(*mine), game("2015-01-05", pts=33, ast=11, team_abbreviation="T1"))
        self.assertIsNone(find(found, "assists over his last 5"))

    def test_season_start_with_wins(self) -> None:
        mine = run_of(1, "Now", 2015, 9, pts=36)
        rivals = [
            game(row["game_date"], game_id=row["game_id"], season=2015, player_id=50, team_abbreviation="OPP", pts=5)
            for row in mine
        ]
        others = [row for p in range(10, 16) for row in run_of(p, f"P{p}", 2010, 10, pts=36)]
        tonight = game("2015-01-10", pts=36, team_abbreviation="T1", game_id="n")
        rival = game("2015-01-10", player_id=50, team_abbreviation="OPP", game_id="n", pts=5)
        item = find(flags(history(*others, *mine, *rivals), tonight, rival), "first 10 games of a season")
        self.assertIn("with 10+ wins", item.claim)
        self.assertEqual(item.earlier, 0)

    def test_rookie_start_ignores_veterans(self) -> None:
        early = run_of(9, "Filler", 2005, 1)
        veteran = run_of(2, "Vet", 2009, 10, pts=5) + run_of(2, "Vet", 2010, 10, pts=30)
        mine = run_of(1, "Kid", 2015, 9, pts=26)
        found = flags(history(*early, *veteran, *mine), game("2015-01-10", pts=26, team_abbreviation="T1"))
        self.assertEqual(find(found, "first 10 games of his career").earlier, 0)

    def test_new_team(self) -> None:
        before = run_of(1, "Mover", 2014, 3, team="OLD")
        mine = run_of(1, "Mover", 2015, 9, team="NEW", fg3m=5, stl=3)
        found = flags(history(*before, *mine), game("2015-01-10", team_abbreviation="NEW", fg3m=5, stl=3))
        self.assertEqual(find(found, "with a team").claim, "30 steals and 50 threes in his first 10 games with a team")

    def test_a_team_that_moved_is_not_a_new_team(self) -> None:
        roster = [row for p in range(1, 7) for row in run_of(p, f"P{p}", 2014, 3, team="SEA")]
        moved = [row for p in range(1, 7) for row in run_of(p, f"P{p}", 2015, 9, team="OKC", fg3m=5, stl=3)]
        found = flags(history(*roster, *moved), game("2015-01-10", team_abbreviation="OKC", fg3m=5, stl=3))
        self.assertIsNone(find(found, "with a team"))

    def test_streak_of_several_marks(self) -> None:
        others = [row for p in range(10, 16) for row in run_of(p, f"P{p}", 2010, 4, pts=36, reb=6, ast=6)]

        def said(length: int) -> bool:
            mine = run_of(1, "Now", 2015, length - 1, pts=36, reb=6, ast=6)
            found = flags(history(*others, *mine), game(f"2015-01-{length:02d}", pts=36, reb=6, ast=6, team_abbreviation="T1"))
            return find(found, f"{length} straight games with 35+ points /") is not None

        self.assertEqual([said(n) for n in (4, 5, 6, 10, 19, 20)], [False, True, False, True, False, True])

    def test_teammates_matching_on_several_stats(self) -> None:
        past = history(
            game("2014-01-01", player_id=5, player_name="A", pts=36, fg3m=5, ftm=8, game_id="x"),
            game("2014-01-01", player_id=6, player_name="B", pts=37, fg3m=2, ftm=9, game_id="x"),
        )
        found = flags(
            past, game("2015-01-01", pts=42, fg3m=8, ftm=8, player_name="C"),
            game("2015-01-01", player_id=2, player_name="D", pts=35, fg3m=5, ftm=8),
        )
        item = find(found, "two teammates each with 35+ points, 5+ threes")
        self.assertEqual((item.who, item.earlier), ("C and D", 0))

    def test_three_game_claims_use_at_most_three_stats(self) -> None:
        mine = run_of(1, "Now", 2015, 2, pts=40, reb=12, ast=12, stl=4, blk=4)
        line = game("2015-01-03", pts=40, reb=12, ast=12, stl=4, blk=4, team_abbreviation="T1")
        item = find(flags(history(*mine), line), "over his last 3 games")
        self.assertLessEqual(len(item.stats), 3)

    def test_an_old_great_is_named_before_saying_nba_history(self) -> None:
        def start(name: str, season: int, count: int, **stats: object):
            return run_of(1 if name == "Now" else 7, name, season, count, **stats)

        # Plenty of scorers, so points alone are common and the rebounds matter.
        scorers = [row for p in range(20, 24) for row in run_of(p, f"P{p}", 2010, 10, pts=36)]
        first_ever = [*run_of(90, "First", 1947, 1), *scorers]
        mine = start("Now", 2015, 9, pts=32, reb=13)
        tonight = game("2015-01-10", pts=32, reb=13, team_abbreviation="T1", player_name="Now")
        item = find(flags(history(*first_ever, *mine), tonight), "first 10 games of a season")
        self.assertEqual(item.wording, "first in NBA history")
        self.assertTrue(item.ruled_out)
        # Someone whose missing rebounds could have got him there is named.
        maybe = start("Could Be", 1970, 10, pts=33, reb=12)
        maybe[3]["reb"] = None
        item = find(flags(history(*first_ever, *maybe, *mine), tonight), "first 10 games of a season")
        self.assertIn("Could Be, 1969-70", item.check_first)
        # Thirty points in all is not enough, whatever he rebounded.
        never = start("Never", 1970, 10, pts=3, reb=12)
        never[3]["reb"] = None
        item = find(flags(history(*first_ever, *never, *mine), tonight), "first 10 games of a season")
        self.assertTrue(item.ruled_out)
        # A blank rebound total in one old game must not hide him.
        kareem = start("Old Great", 1972, 10, pts=35, reb=17)
        kareem[4]["reb"] = None
        item = find(flags(history(*first_ever, *kareem, *mine), tonight), "first 10 games of a season")
        self.assertEqual(item.wording, "first since Old Great on January 10, 1972")
        self.assertIsNone(item.check_first)

    def test_his_own_earlier_stretch_counts(self) -> None:
        harden = run_of(2, "Harden", 2010, 5, pts=34, ast=12)
        before = run_of(1, "Now", 2012, 5, pts=35, ast=12)
        mine = run_of(1, "Now", 2015, 4, pts=33, ast=11)
        tonight = game("2015-01-05", pts=33, ast=11, team_abbreviation="T1", player_name="Now")
        item = find(flags(history(*harden, *before, *mine), tonight), "over his last 5 games")
        self.assertEqual(
            item.wording, "nobody else since Harden on January 5, 2010. He last did it himself on January 5, 2012"
        )
        fresh = find(flags(history(*harden, *mine), tonight), "over his last 5 games")
        self.assertEqual(fresh.wording, "first to reach that since Harden on January 5, 2010")
        self.assertLess(item.score, fresh.score)
        # When the other man did it last, his own older one changes nothing.
        later = run_of(2, "Harden", 2013, 5, pts=34, ast=12)
        item = find(flags(history(*before, *later, *mine), tonight), "over his last 5 games")
        self.assertEqual((item.wording, item.own_date), ("first to reach that since Harden on January 5, 2013", None))
        # Nobody else at all.
        first_ever = run_of(90, "First", 1947, 1)
        item = find(flags(history(*first_ever, *before, *mine), tonight), "over his last 5 games")
        self.assertEqual(item.wording, "only player in NBA history to do it. He last did it on January 5, 2012")

    def test_his_own_earlier_streak_counts(self) -> None:
        others = [row for p in range(20, 24) for row in run_of(p, f"P{p}", 2010, 9, pts=31, reb=6, ast=6)]
        harden = run_of(2, "Harden", 2011, 10, pts=31, reb=6, ast=6)
        before = run_of(1, "Now", 2012, 11, pts=31, reb=6, ast=6)
        mine = run_of(1, "Now", 2015, 9, pts=31, reb=6, ast=6)
        tonight = game("2015-01-10", pts=31, reb=6, ast=6, team_abbreviation="T1", player_name="Now")
        item = find(flags(history(*others, *harden, *before, *mine), tonight), "10 straight games")
        self.assertEqual(
            item.wording, "nobody else since Harden on January 10, 2011. He last did it himself on January 10, 2012"
        )

    def test_blocks_over_a_stretch_say_on_record_only_when_needed(self) -> None:
        first_ever = run_of(90, "First", 1947, 1)
        mine = run_of(1, "Now", 2015, 4, pts=36, blk=5)
        tonight = game("2015-01-05", pts=36, blk=5, team_abbreviation="T1", player_name="Now")
        item = find(flags(history(*first_ever, *mine), tonight), "blocks over his last 5 games")
        self.assertEqual(item.wording, "first in NBA history")
        wilt = run_of(13, "Wilt", 1962, 5, pts=50, blk=None)
        item = find(flags(history(*first_ever, *wilt, *mine), tonight), "blocks over his last 5 games")
        self.assertEqual(item.wording, "only one on record")
        self.assertIn("Wilt had the other numbers in 1961-62, before blocks were counted", item.why_record)

    def test_contrived_averages_are_dropped(self) -> None:
        recent = [*run_of(90, "First", 2005, 1), *run_of(2, "Recent", 2012, 10, pts=36)]
        mine = run_of(1, "Now", 2015, 9, pts=36)
        tonight = game("2015-01-10", pts=36, team_abbreviation="T1", player_name="Now")
        shown = rank(flags(history(*recent, *mine), tonight), 5)
        self.assertFalse(any("averaging" in item.claim for item in shown))
        threes = run_of(1, "Now", 2015, 9, fg3m=6)
        line = game("2015-01-10", fg3m=6, team_abbreviation="T1")
        self.assertIsNone(find(flags(history(*threes), line), "averaging"))
        # Eleven games is not a number anyone would pick.
        mine = run_of(1, "Now", 2015, 10, pts=36)
        odd = game("2015-01-11", pts=36, team_abbreviation="T1")
        self.assertIsNone(find(flags(history(*mine), odd), "averaging"))

    def test_no_career_highs(self) -> None:
        mine = [row for month in (1, 2, 3, 4) for row in run_of(1, "Now", 2014, 28, month=month)]
        found = flags(history(*run_of(9, "F", 2005, 1), *mine), game("2015-01-01", pts=44))
        self.assertFalse(any("career" in item.claim for item in found))


if __name__ == "__main__":
    unittest.main()

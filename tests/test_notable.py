"""Thresholds, phrases, and which combination is short enough to say."""

from __future__ import annotations

import unittest

from statigami.notable import (
    Fact,
    ScoredCombo,
    facts_for_line,
    gain_worth_it,
    phrase,
    mark_stale,
    return_fact,
    return_facts,
    select_combo,
)


def line(**stats: int) -> dict[str, int]:
    base = {"pts": 0, "reb": 0, "ast": 0, "stl": 0, "blk": 0, "fg3m": 0, "ftm": 0}
    base.update(stats)
    return base


def scored(text: str, games: int, keys: list[str]) -> ScoredCombo:
    facts = tuple(
        Fact(key=key, kind="stat", threshold=1, label=key, order=index, column="pts")
        for index, key in enumerate(keys)
    )
    return ScoredCombo(facts=facts, phrase=text, prior_games=games, prior_players=games)


class FactTests(unittest.TestCase):
    def test_exact_total_and_round_steps(self) -> None:
        keys = [fact.key for fact in facts_for_line(line(pts=81, reb=6, ast=2, stl=3, blk=1, fg3m=7))]
        self.assertIn("pts>=80", keys)
        self.assertIn("pts>=81", keys)
        self.assertIn("fg3m>=7", keys)
        self.assertIn("stl>=3", keys)

    def test_exact_total_above_100(self) -> None:
        keys = [fact.key for fact in facts_for_line(line(pts=105))]
        self.assertIn("pts>=100", keys)
        self.assertIn("pts>=105", keys)

    def test_free_throws_are_their_own_threshold(self) -> None:
        keys = [fact.key for fact in facts_for_line(line(pts=83, ftm=36, fg3m=7, reb=9, ast=3, stl=2, blk=2))]
        self.assertIn("pts>=80", keys)
        self.assertIn("ftm>=36", keys)

    def test_threes_can_say_the_actual_total(self) -> None:
        keys = [fact.key for fact in facts_for_line(line(fg3m=18))]
        self.assertIn("fg3m>=18", keys)
        self.assertIn("fg3m>=5", keys)

    def test_plain_47_points_include_45_and_the_exact_total(self) -> None:
        keys = [fact.key for fact in facts_for_line(line(pts=47))]
        self.assertIn("pts>=40", keys)
        self.assertIn("pts>=45", keys)
        self.assertIn("pts>=47", keys)

    def test_field_goal_percentage_uses_the_attempt_total(self) -> None:
        facts = facts_for_line(line(pts=54, fgm=23, fga=38))
        keys = [fact.key for fact in facts]
        self.assertIn("pts>=50", keys)
        self.assertIn("fga>=38@60", keys)
        rate = next(fact for fact in facts if fact.kind == "rate")
        self.assertEqual(rate.label, "60% or better on at least 38 field goal attempts")
        self.assertTrue(rate.matches({"fgm": 28, "fga": 46}))
        self.assertFalse(rate.matches({"fgm": None, "fga": 46}))
        self.assertFalse(rate.matches({"fgm": 28, "fga": None}))
        self.assertFalse(rate.matches({"fgm": 18, "fga": 40}))
        self.assertFalse(rate.matches({"fgm": 16, "fga": 20}))

    def test_low_volume_shooting_is_not_a_percentage_fact(self) -> None:
        facts = facts_for_line(line(pts=30, fgm=12, fga=15))
        self.assertFalse(any(fact.kind == "rate" for fact in facts))

    def test_return_fact_starts_at_five_missed_games_and_45_points(self) -> None:
        fact = return_fact(47, 5)
        assert fact is not None
        self.assertEqual(fact.threshold, 45)
        self.assertEqual(fact.missed_games, 5)
        self.assertIn("at least 5 team games", fact.label)
        self.assertIsNone(return_fact(47, 4))
        self.assertIsNone(return_fact(20, 9))
        longer = return_fact(47, 9)
        assert longer is not None
        self.assertEqual(longer.missed_games, 9)
        self.assertFalse(fact.matches({"pts": 47, "missed_team_games": None}))
        self.assertFalse(fact.matches({"pts": 44, "missed_team_games": 5}))
        self.assertTrue(fact.matches({"pts": 46, "missed_team_games": 6}))

    def test_quiet_line_has_no_facts(self) -> None:
        self.assertEqual(facts_for_line(line(pts=12, reb=4, ast=3, stl=1, blk=1, fg3m=2, ftm=4)), ())

    def test_plain_triple_double(self) -> None:
        keys = [fact.key for fact in facts_for_line(line(pts=12, reb=11, ast=10, stl=1, blk=0, fg3m=2))]
        self.assertIn("td:pts+reb+ast", keys)
        self.assertIn("reb>=10", keys)
        self.assertIn("ast>=10", keys)

    def test_quadruple_double_replaces_triple_double(self) -> None:
        facts = facts_for_line(line(pts=10, reb=10, ast=10, stl=10, blk=3))
        keys = [fact.key for fact in facts]
        self.assertIn("qd:pts+reb+ast+stl", keys)
        self.assertIn("stl>=10", keys)
        self.assertFalse(any(key.startswith("td:") for key in keys))

    def test_five_by_five_without_double_digits(self) -> None:
        facts = facts_for_line(line(pts=9, reb=9, ast=9, stl=9, blk=9))
        keys = [fact.key for fact in facts]
        self.assertIn("stl>=9", keys)
        self.assertIn("blk>=9", keys)
        self.assertIn("five-by-five", keys)


class PhraseTests(unittest.TestCase):
    def test_points_fold_into_a_triple_double(self) -> None:
        facts = facts_for_line(line(pts=44, reb=16, ast=12, stl=1, blk=0, fg3m=9))
        points = next(fact for fact in facts if fact.column == "pts" and fact.threshold == 40)
        shape = next(fact for fact in facts if fact.shape == "td")
        self.assertEqual(
            phrase((points, shape)),
            "a 40-point triple-double (rebounds and assists)",
        )

    def test_two_stats(self) -> None:
        facts = facts_for_line(line(pts=52, reb=18))
        points = next(fact for fact in facts if fact.key == "pts>=50")
        rebounds = next(fact for fact in facts if fact.key == "reb>=15")
        self.assertEqual(phrase((points, rebounds)), "50 points and 15 rebounds")

    def test_triple_double_label_lists_the_categories(self) -> None:
        facts = facts_for_line(line(pts=12, reb=11, ast=10))
        shape = next(fact for fact in facts if fact.shape == "td")
        self.assertEqual(
            shape.label,
            "a triple-double (points, rebounds, and assists)",
        )


class SelectionTests(unittest.TestCase):
    def test_first_in_the_database_earns_the_extra_stat(self) -> None:
        chosen = select_combo(
            [
                scored("50 points", 1, ["pts>=50"]),
                scored("50 points and 15 rebounds", 0, ["pts>=50", "reb>=15"]),
            ],
            max_prior=25,
        ).chosen
        self.assertIsNotNone(chosen)
        assert chosen is not None
        self.assertEqual(chosen.phrase, "50 points and 15 rebounds")

    def test_equal_count_keeps_the_lower_mark(self) -> None:
        low = ScoredCombo(
            facts=(Fact(key="blk>=3", kind="stat", threshold=3, label="3 blocks", order=0, column="blk"),),
            phrase="3 blocks",
            prior_games=1,
            prior_players=1,
        )
        high = ScoredCombo(
            facts=(Fact(key="blk>=10", kind="stat", threshold=10, label="10 blocks", order=0, column="blk"),),
            phrase="10 blocks",
            prior_games=1,
            prior_players=1,
        )
        selection = select_combo([high, low], max_prior=25)
        assert selection.chosen is not None
        self.assertEqual(selection.chosen.phrase, "3 blocks")

    def test_stale_uses_the_full_date(self) -> None:
        self.assertFalse(mark_stale("2016-12-31", "2026-01-02"))
        self.assertTrue(mark_stale("2016-01-02", "2026-01-02"))
        self.assertFalse(mark_stale("2016-01-03", "2026-01-02"))

    def test_equal_return_count_keeps_the_shorter_absence(self) -> None:
        def returned(gap: int) -> ScoredCombo:
            fact = return_fact(47, gap)
            assert fact is not None
            return ScoredCombo(
                facts=(fact,),
                phrase=fact.label,
                prior_games=1,
                prior_players=1,
            )

        selection = select_combo([returned(10), returned(5)], max_prior=25)
        assert selection.chosen is not None
        self.assertIn("at least 5 team games", selection.chosen.phrase)
        self.assertEqual(len(selection.dominated), 1)

    def test_longer_return_with_an_extra_stat_uses_the_shorter_return(self) -> None:
        short = return_fact(47, 5)
        long = return_fact(47, 10)
        assert short is not None and long is not None
        turnover = Fact(
            key="tov<=0", kind="low", threshold=0, label="0 turnovers", order=1, column="tov"
        )
        small_drop = ScoredCombo(
            facts=(long, turnover),
            phrase=f"{long.label} and 0 turnovers",
            prior_games=6,
            prior_players=3,
        )
        worth_it = ScoredCombo(
            facts=(long, turnover),
            phrase=f"{long.label} and 0 turnovers",
            prior_games=0,
            prior_players=0,
        )
        short_combo = ScoredCombo(
            facts=(short,), phrase=short.label, prior_games=8, prior_players=4
        )
        long_combo = ScoredCombo(
            facts=(long,), phrase=long.label, prior_games=8, prior_players=4
        )
        skipped = select_combo([long_combo, small_drop, short_combo], max_prior=25)
        assert skipped.chosen is not None
        self.assertIn("at least 5 team games", skipped.chosen.phrase)
        self.assertNotIn("0 turnovers", skipped.chosen.phrase)
        kept = select_combo([long_combo, worth_it, short_combo], max_prior=25)
        assert kept.chosen is not None
        self.assertIn("0 turnovers", kept.chosen.phrase)
        self.assertEqual(kept.chosen.prior_games, 0)

    def test_return_facts_include_the_shorter_gaps(self) -> None:
        gaps = [fact.missed_games for fact in return_facts(47, 7)]
        self.assertEqual(gaps, [5, 6, 7])

    def test_equal_rarity_keeps_the_shorter_line(self) -> None:
        selection = select_combo(
            [
                scored("8 threes", 0, ["fg3m>=8"]),
                scored("50 points and 8 threes", 0, ["pts>=50", "fg3m>=8"]),
            ],
            max_prior=25,
        )
        assert selection.chosen is not None
        self.assertEqual(selection.chosen.phrase, "8 threes")
        self.assertEqual(len(selection.dominated), 1)

    def test_small_drop_does_not_add_a_stat(self) -> None:
        selection = select_combo(
            [
                scored("40 points", 8, ["pts>=40"]),
                scored("40 points and 5 steals", 6, ["pts>=40", "stl>=5"]),
            ],
            max_prior=25,
        )
        assert selection.chosen is not None
        self.assertEqual(selection.chosen.phrase, "40 points")

    def test_ordinary_lines_are_skipped(self) -> None:
        selection = select_combo([scored("30 points", 100, ["pts>=30"])], max_prior=25)
        self.assertIsNone(selection.chosen)
        self.assertIn("100", selection.skipped_reason or "")
        self.assertIn("30 points", selection.skipped_reason or "")

    def test_no_notable_stats(self) -> None:
        selection = select_combo([], max_prior=25)
        self.assertIn("No stat", selection.skipped_reason or "")

    def test_common_single_stat_does_not_block_a_rare_pair(self) -> None:
        selection = select_combo(
            [
                scored("50 points", 100, ["pts>=50"]),
                scored("50 points and 10 blocks", 4, ["pts>=50", "blk>=10"]),
            ],
            max_prior=25,
        )
        assert selection.chosen is not None
        self.assertEqual(selection.chosen.phrase, "50 points and 10 blocks")

    def test_longer_line_is_judged_against_the_claim_we_would_keep(self) -> None:
        # The two-stat line is not rare enough to replace "40 points", so it is
        # refused. The three-stat line is much rarer than "40 points" and should
        # still be said.
        selection = select_combo(
            [
                scored("40 points", 20, ["pts>=40"]),
                scored("40 points and 5 steals", 8, ["pts>=40", "stl>=5"]),
                scored(
                    "40 points, 5 steals, and 8 threes",
                    3,
                    ["pts>=40", "stl>=5", "fg3m>=8"],
                ),
            ],
            max_prior=25,
        )
        assert selection.chosen is not None
        self.assertEqual(selection.chosen.phrase, "40 points, 5 steals, and 8 threes")
        refused = [combo.phrase for combo, _reason in selection.dominated]
        self.assertIn("40 points and 5 steals", refused)

    def test_gain_rule_boundaries(self) -> None:
        self.assertFalse(gain_worth_it(0, 0))
        self.assertTrue(gain_worth_it(1, 0))
        self.assertFalse(gain_worth_it(8, 6))
        self.assertTrue(gain_worth_it(9, 3))
        self.assertFalse(gain_worth_it(3, 2))

    def test_null_does_not_count_as_zero(self) -> None:
        zero = Fact(
            key="stl>=0", kind="stat", threshold=0, label="0 steals", order=5, column="stl"
        )
        self.assertFalse(zero.matches({"stl": None}))
        self.assertTrue(zero.matches({"stl": 0}))
        five = Fact(
            key="stl>=5", kind="stat", threshold=5, label="5 steals", order=5, column="stl"
        )
        self.assertFalse(five.matches({"stl": None}))
        self.assertFalse(five.matches({"stl": 0}))
        self.assertTrue(five.matches({"stl": 5}))
        shape = Fact(
            key="five-by-five",
            kind="all",
            threshold=5,
            label="a five-by-five",
            order=9,
            columns=("pts", "reb", "ast", "stl", "blk"),
            shape="five",
        )
        self.assertFalse(
            shape.matches({"pts": 5, "reb": 5, "ast": 5, "stl": None, "blk": 5})
        )
        self.assertTrue(shape.matches({"pts": 5, "reb": 5, "ast": 5, "stl": 5, "blk": 5}))

    def test_coverage_window_does_not_invent_rarity(self) -> None:
        # Eighteen of the twenty 40-point games are outside the block window.
        # Inside that window the pair is no rarer than 40 points, so the blocks
        # are not part of the claim.
        points = ScoredCombo(
            facts=(Fact(key="pts>=40", kind="stat", threshold=40, label="40 points", order=0, column="pts"),),
            phrase="40 points",
            prior_games=20,
            prior_players=10,
            scope_since=None,
            match_seasons=tuple([1965] * 18 + [1990, 1991]),
        )
        pair = ScoredCombo(
            facts=(
                Fact(key="pts>=40", kind="stat", threshold=40, label="40 points", order=0, column="pts"),
                Fact(key="blk>=5", kind="stat", threshold=5, label="5 blocks", order=1, column="blk"),
            ),
            phrase="40 points and 5 blocks",
            prior_games=2,
            prior_players=2,
            scope_since=1984,
            match_seasons=(1990, 1991),
        )
        chosen = select_combo([points, pair], max_prior=25).chosen
        assert chosen is not None
        self.assertEqual(chosen.phrase, "40 points")

    def test_window_change_alone_does_not_flag(self) -> None:
        points = ScoredCombo(
            facts=(Fact(key="pts>=40", kind="stat", threshold=40, label="40 points", order=0, column="pts"),),
            phrase="40 points",
            prior_games=100,
            prior_players=40,
            scope_since=None,
            match_seasons=tuple([1965] * 98 + [1990, 1991]),
        )
        pair = ScoredCombo(
            facts=(
                Fact(key="pts>=40", kind="stat", threshold=40, label="40 points", order=0, column="pts"),
                Fact(key="blk>=5", kind="stat", threshold=5, label="5 blocks", order=1, column="blk"),
            ),
            phrase="40 points and 5 blocks",
            prior_games=2,
            prior_players=2,
            scope_since=1984,
            match_seasons=(1990, 1991),
        )
        selection = select_combo([points, pair], max_prior=25)
        self.assertIsNone(selection.chosen)
        self.assertIn("coverage window", selection.skipped_reason or "")

    def test_rare_pair_still_flags_when_the_short_line_is_common_inside_the_window(self) -> None:
        points = ScoredCombo(
            facts=(Fact(key="pts>=50", kind="stat", threshold=50, label="50 points", order=0, column="pts"),),
            phrase="50 points",
            prior_games=100,
            prior_players=40,
            scope_since=None,
            match_seasons=tuple([1995] * 100),
        )
        pair = ScoredCombo(
            facts=(
                Fact(key="pts>=50", kind="stat", threshold=50, label="50 points", order=0, column="pts"),
                Fact(key="blk>=10", kind="stat", threshold=10, label="10 blocks", order=1, column="blk"),
            ),
            phrase="50 points and 10 blocks",
            prior_games=4,
            prior_players=4,
            scope_since=1984,
            match_seasons=(1995, 1996, 1997, 1998),
        )
        chosen = select_combo([points, pair], max_prior=25).chosen
        assert chosen is not None
        self.assertEqual(chosen.phrase, "50 points and 10 blocks")


if __name__ == "__main__":
    unittest.main()

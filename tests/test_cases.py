"""Opta-style claims the player-game table can actually support.

Synthetic rows only. Names are labels for the pattern, not a lookup table.
"""

from __future__ import annotations

import unittest

from statigami.rarity import check_live_line, season_ending_year
from test_live import HistoryCase, game, live


def _many(count: int, prefix: str, **stats: object) -> list[dict[str, object]]:
    rows = []
    for index in range(count):
        rows.append(
            game(
                player_id=1000 + index,
                player_name=f"{prefix} {index}",
                game_id=f"{prefix}-{index}",
                game_date=f"2024-{(index % 9) + 1:02d}-{(index % 27) + 1:02d}",
                season=2024,
                **stats,
            )
        )
    return rows


class SeasonTests(unittest.TestCase):
    def test_october_belongs_to_the_season_that_ends_the_next_year(self) -> None:
        self.assertEqual(season_ending_year("2026-12-07"), 2027)
        self.assertEqual(season_ending_year("2027-04-15"), 2027)
        self.assertIsNone(season_ending_year("2026-08-01"))


class BarnesEfficiencyTests(HistoryCase):
    def test_high_volume_shooting_flags_when_points_do_not(self) -> None:
        rows = _many(30, "barnes", pts=55, fgm=24, fga=50, reb=4, ast=3)
        rows.append(
            game(
                player_id=24,
                player_name="Kobe Bryant",
                game_id="g-kobe",
                game_date="2006-01-22",
                season=2006,
                pts=81,
                fgm=28,
                fga=46,
                reb=6,
                ast=2,
            )
        )
        rows.append(
            game(
                player_id=25,
                player_name="Recent Scorer",
                game_id="g-recent",
                game_date="2025-12-01",
                season=2026,
                pts=60,
                fgm=None,
                fga=None,
                reb=None,
                ast=None,
                stl=None,
                blk=None,
                fg3m=None,
                ftm=None,
            )
        )
        connection = self.open_sqlite(rows)
        result = check_live_line(
            connection,
            live(
                player_name="Scottie Barnes",
                game_date="2026-12-07",
                pts=54,
                fgm=23,
                fga=38,
                reb=6,
                ast=4,
            ),
        )
        self.assertEqual(result.decision, "FLAG")
        chosen = result.selection.chosen
        assert chosen is not None
        assert result.scope is not None
        self.assertIn("60%", chosen.phrase)
        self.assertIn("38", chosen.phrase)
        self.assertEqual(chosen.prior_games, 1)
        self.assertEqual(chosen.last_player_name, "Kobe Bryant")
        self.assertEqual(chosen.last_date, "2006-01-22")
        self.assertFalse(result.scope.nba_history)
        self.assertNotIn("NBA history", result.sentence or "")


class CurryReturnTests(HistoryCase):
    def test_return_from_five_missed_team_games(self) -> None:
        rows = _many(30, "curry", pts=50, reb=5, ast=4)
        rows.append(
            game(
                player_id=30,
                player_name="Stephen Curry",
                team_abbreviation="GSW",
                game_id="g-prev",
                game_date="2026-11-11",
                season=2027,
                pts=20,
            )
        )
        for index, day in enumerate((13, 15, 17, 19, 21)):
            rows.append(
                game(
                    player_id=31,
                    player_name="Teammate",
                    team_abbreviation="GSW",
                    game_id=f"g-miss-{index}",
                    game_date=f"2026-11-{day:02d}",
                    season=2027,
                    pts=11,
                    reb=None,
                    stl=None,
                    fgm=None,
                )
            )
        # Missed only two team games, then scored 60. Not a 5-game return.
        rows.extend(
            [
                game(
                    player_id=40,
                    player_name="Short Absence",
                    team_abbreviation="BOS",
                    game_id="short-prev",
                    game_date="2024-12-01",
                    season=2025,
                    pts=12,
                ),
                game(
                    player_id=41,
                    player_name="Boston",
                    team_abbreviation="BOS",
                    game_id="short-1",
                    game_date="2024-12-03",
                    season=2025,
                    pts=8,
                ),
                game(
                    player_id=41,
                    player_name="Boston",
                    team_abbreviation="BOS",
                    game_id="short-2",
                    game_date="2024-12-05",
                    season=2025,
                    pts=8,
                ),
                game(
                    player_id=40,
                    player_name="Short Absence",
                    team_abbreviation="BOS",
                    game_id="short-back",
                    game_date="2024-12-10",
                    season=2025,
                    pts=60,
                ),
            ]
        )
        # Missed six, scored 44. Under the 45-point return rung.
        rows.append(
            game(
                player_id=42,
                player_name="Low Score",
                team_abbreviation="MIA",
                game_id="low-prev",
                game_date="2024-11-01",
                season=2025,
                pts=10,
            )
        )
        for index in range(6):
            rows.append(
                game(
                    player_id=43,
                    player_name="Heat",
                    team_abbreviation="MIA",
                    game_id=f"low-miss-{index}",
                    game_date=f"2024-11-{3 + index * 2:02d}",
                    season=2025,
                    pts=9,
                )
            )
        rows.append(
            game(
                player_id=42,
                player_name="Low Score",
                team_abbreviation="MIA",
                game_id="low-back",
                game_date="2024-11-20",
                season=2025,
                pts=44,
            )
        )
        connection = self.open_sqlite(rows)
        result = check_live_line(
            connection,
            live(
                player_name="Stephen Curry",
                player_id=30,
                team_abbreviation="GSW",
                game_date="2026-12-07",
                pts=47,
                reb=5,
                ast=6,
            ),
        )
        self.assertEqual(result.decision, "FLAG")
        chosen = result.selection.chosen
        assert chosen is not None
        self.assertIn("45 points", chosen.phrase)
        self.assertIn("at least 5 team games", chosen.phrase)
        self.assertEqual(chosen.prior_games, 0)
        self.assertIsNone(chosen.last_player_name)
        assert result.scope is not None
        self.assertFalse(result.scope.nba_history)
        self.assertIn("team games in this file", result.scope.note)

        without_identity = check_live_line(
            connection,
            live(player_name="Stephen Curry", game_date="2026-12-07", pts=47),
        )
        self.assertEqual(without_identity.decision, "SKIP")


class CadeTurnoverTests(HistoryCase):
    def test_zero_turnovers_with_points_and_assists(self) -> None:
        rows = _many(30, "cade-pts", pts=52, ast=4, tov=3)
        rows.extend(_many(30, "cade-ast", pts=18, ast=12, tov=2))
        rows.extend(_many(30, "cade-tov", pts=24, ast=5, tov=0))
        rows.extend(_many(8, "cade-pair", pts=51, ast=3, tov=0))
        rows.extend(_many(8, "cade-ast-clean", pts=22, ast=12, tov=0))
        rows.extend(_many(8, "cade-score-pass", pts=55, ast=12, tov=4))
        connection = self.open_sqlite(rows)
        result = check_live_line(
            connection,
            live(
                player_name="Cade Cunningham",
                game_date="2026-12-10",
                pts=50,
                ast=11,
                tov=0,
                reb=6,
            ),
        )
        self.assertEqual(result.decision, "FLAG")
        chosen = result.selection.chosen
        assert chosen is not None
        self.assertIn("0 turnovers", chosen.phrase)
        self.assertIn("points", chosen.phrase)
        self.assertIn("assists", chosen.phrase)
        self.assertEqual(chosen.prior_games, 0)


class FlaggSpanTests(HistoryCase):
    def test_five_game_total(self) -> None:
        rows: list[dict[str, object]] = []
        # Earlier five-game runs that clear one stat in the Flagg line, not all of them.
        for player, name, stats in (
            (70, "Volume Scorer", {"pts": 40, "reb": 2, "ast": 2, "stl": 0, "blk": 0}),
            (71, "Board Runner", {"pts": 12, "reb": 12, "ast": 1, "stl": 0, "blk": 0}),
            (72, "Assist Runner", {"pts": 12, "reb": 2, "ast": 12, "stl": 0, "blk": 0}),
            (73, "Steal Runner", {"pts": 12, "reb": 2, "ast": 1, "stl": 4, "blk": 0}),
            (74, "Block Runner", {"pts": 12, "reb": 2, "ast": 1, "stl": 0, "blk": 2}),
        ):
            for index, day in enumerate((1, 3, 5, 7, 9)):
                rows.append(
                    game(
                        player_id=player,
                        player_name=name,
                        game_id=f"span-{player}-{index}",
                        game_date=f"2023-{(player % 5) + 1:02d}-{day:02d}",
                        season=2023,
                        **stats,
                    )
                )
        for index, day in enumerate((2, 4, 6, 8)):
            rows.append(
                game(
                    player_id=7,
                    player_name="Cooper Flagg",
                    game_id=f"flagg-{index}",
                    game_date=f"2026-12-{day:02d}",
                    season=2027,
                    pts=32,
                    reb=8,
                    ast=10,
                    stl=3,
                    blk=1,
                )
            )
        connection = self.open_sqlite(rows)
        result = check_live_line(
            connection,
            live(
                player_name="Cooper Flagg",
                player_id=7,
                game_date="2026-12-10",
                pts=33,
                reb=5,
                ast=12,
                stl=2,
                blk=1,
            ),
        )
        # 32*4 + 33 = 161 points, 8*4+5 = 37 reb, 10*4+12 = 52 ast, 3*4+2 = 14 stl, 1*4+1 = 5 blk.
        self.assertEqual(result.decision, "FLAG")
        chosen = result.selection.chosen
        assert chosen is not None
        self.assertIn("last 5 games", chosen.phrase)
        self.assertIn("161 points", chosen.phrase)
        self.assertEqual(chosen.prior_games, 0)


class WembanyamaStreakTests(HistoryCase):
    def test_two_straight_games_with_the_same_line(self) -> None:
        rows = []
        for index, (player, name) in enumerate(
            (
                (1, "Points Only"),
                (2, "Points Boards"),
                (3, "Points Blocks"),
                (4, "Boards Blocks"),
            )
        ):
            for game_index, day in enumerate((1, 3)):
                pts, reb, blk = {
                    1: (42, 2, 0),
                    2: (41, 16, 0),
                    3: (43, 2, 4),
                    4: (18, 16, 4),
                }[player]
                rows.append(
                    game(
                        player_id=player,
                        player_name=name,
                        game_id=f"streak-{player}-{game_index}",
                        game_date=f"2025-02-{day + index:02d}",
                        season=2025,
                        pts=pts,
                        reb=reb,
                        blk=blk,
                        ast=2,
                    )
                )
        rows.append(
            game(
                player_id=8,
                player_name="Victor Wembanyama",
                game_id="wemby-1",
                game_date="2026-12-08",
                season=2027,
                pts=42,
                reb=16,
                blk=4,
                ast=3,
            )
        )
        connection = self.open_sqlite(rows)
        result = check_live_line(
            connection,
            live(
                player_name="Victor Wembanyama",
                player_id=8,
                game_date="2026-12-10",
                pts=41,
                reb=15,
                blk=3,
                ast=2,
            ),
        )
        self.assertEqual(result.decision, "FLAG")
        chosen = result.selection.chosen
        assert chosen is not None
        self.assertIn("straight games", chosen.phrase)
        self.assertIn("40 points", chosen.phrase)
        self.assertIn("15 rebounds", chosen.phrase)
        self.assertIn("3 blocks", chosen.phrase)
        self.assertEqual(chosen.prior_games, 0)


class TeammateTests(HistoryCase):
    def test_two_teammates_and_their_combined_line(self) -> None:
        rows = []
        for index in range(30):
            rows.append(
                game(
                    player_id=200 + index,
                    player_name=f"A {index}",
                    team_abbreviation="LAL",
                    game_id=f"pair-{index}",
                    game_date=f"2024-03-{(index % 27) + 1:02d}",
                    season=2024,
                    pts=36,
                    reb=2,
                    ast=2,
                    fg3m=1,
                    ftm=2,
                )
            )
            rows.append(
                game(
                    player_id=400 + index,
                    player_name=f"B {index}",
                    team_abbreviation="LAL",
                    game_id=f"pair-{index}",
                    game_date=f"2024-03-{(index % 27) + 1:02d}",
                    season=2024,
                    pts=36,
                    reb=2,
                    ast=2,
                    fg3m=1,
                    ftm=2,
                )
            )
        rows.extend(
            [
                game(
                    player_id=77,
                    player_name="Luka Doncic",
                    team_abbreviation="LAL",
                    game_id="g-luka",
                    game_date="2026-12-17",
                    season=2027,
                    pts=48,
                    reb=8,
                    ast=6,
                    fg3m=8,
                    ftm=10,
                ),
                game(
                    player_id=78,
                    player_name="Austin Reaves",
                    team_abbreviation="LAL",
                    game_id="g-luka",
                    game_date="2026-12-17",
                    season=2027,
                    pts=35,
                    reb=4,
                    ast=4,
                    fg3m=7,
                    ftm=8,
                ),
            ]
        )
        connection = self.open_sqlite(rows)
        result = check_live_line(
            connection,
            live(
                player_name="Luka Doncic",
                player_id=77,
                team_abbreviation="LAL",
                game_id="g-luka",
                game_date="2026-12-17",
                pts=48,
                reb=8,
                ast=6,
                fg3m=8,
                ftm=10,
            ),
        )
        phrases = [combo.phrase for combo in result.scored]
        shared = next(
            combo for combo in result.scored
            if combo.phrase.startswith("two teammates with") and "threes" in combo.phrase and "free throws" in combo.phrase
        )
        combined = next(
            combo for combo in result.scored
            if combo.phrase.startswith("two teammates combining for") and "points" in combo.phrase and "threes" in combo.phrase
        )
        self.assertEqual(shared.prior_games, 0)
        self.assertEqual(combined.prior_games, 0)
        self.assertTrue(result.flag)
        self.assertTrue(
            (result.selection.chosen is not None)
            and (
                result.selection.chosen.phrase.startswith("two teammates")
                or shared.prior_games == 0
            )
        )
        del phrases


if __name__ == "__main__":
    unittest.main()

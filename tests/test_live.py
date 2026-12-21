"""Live FLAG/SKIP decisions against a small offline history.

The history is synthetic. Nothing here reads the real DuckDB file or the network.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from statigami.coverage import RELIABLE_SINCE, scope_for
from statigami.db import connect, open_history
from statigami.rarity import PlayerLine, base_rate_table, check_live_line, line_from_row, season_ending_year


BASE_COLUMNS = (
    "player_id",
    "player_name",
    "team_abbreviation",
    "game_id",
    "game_date",
    "season",
    "season_type",
    "matchup",
    "min",
    "pts",
    "reb",
    "ast",
    "stl",
    "blk",
    "fg3m",
    "fgm",
    "fga",
    "ftm",
    "fta",
    "oreb",
    "dreb",
    "tov",
    "pf",
    "plus_minus",
    "source",
)


def schema(*, tip_column: bool) -> str:
    tip = ",\n    tip_time TEXT" if tip_column else ""
    return f"""
    CREATE TABLE player_games (
        player_id INTEGER,
        player_name TEXT,
        team_abbreviation TEXT,
        game_id TEXT,
        game_date TEXT,
        season INTEGER,
        season_type TEXT,
        matchup TEXT,
        min INTEGER,
        pts INTEGER,
        reb INTEGER,
        ast INTEGER,
        stl INTEGER,
        blk INTEGER,
        fg3m INTEGER,
        fgm INTEGER,
        fga INTEGER,
        ftm INTEGER,
        fta INTEGER,
        oreb INTEGER,
        dreb INTEGER,
        tov INTEGER,
        pf INTEGER,
        plus_minus INTEGER,
        source TEXT
        {tip}
    );
    """


def game(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "player_id": 1,
        "player_name": "Past Player",
        "team_abbreviation": "BOS",
        "game_id": "g1",
        "game_date": "2015-01-02",
        "season": 2015,
        "season_type": "regular-season",
        "matchup": "BOS vs. NYK",
        "min": 36,
        "pts": 10,
        "reb": 4,
        "ast": 3,
        "stl": 1,
        "blk": 0,
        "fg3m": 1,
        "fgm": 4,
        "fga": 10,
        "ftm": 1,
        "fta": 2,
        "oreb": 1,
        "dreb": 3,
        "tov": 2,
        "pf": 2,
        "plus_minus": 4,
        "source": "nba_stats",
    }
    row.update(overrides)
    return row


def live(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "player_name": "Live Player",
        "game_date": "2026-12-21",
        "pts": 10,
        "reb": 3,
        "ast": 2,
        "stl": 0,
        "blk": 0,
        "fg3m": 1,
        "ftm": 2,
    }
    payload.update(overrides)
    return payload


class HistoryCase(unittest.TestCase):
    def open_sqlite(self, rows: list[dict[str, object]], *, tip_column: bool = False):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        path = Path(self.directory.name) / "games.sqlite"
        connection = connect(path)
        self.addCleanup(connection.close)
        connection.executescript(schema(tip_column=tip_column))
        columns = list(BASE_COLUMNS)
        if tip_column:
            columns.append("tip_time")
        sql = f"INSERT INTO player_games ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})"
        for row in rows:
            connection.execute(sql, tuple(row.get(column) for column in columns))
        connection.commit()
        self.connection = connection
        return connection


class LiveDecisionTests(HistoryCase):
    def test_rare_live_line_flags_with_the_rarity_facts(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=7,
                    player_name="Past Player",
                    game_id="g-past",
                    game_date="2019-02-01",
                    season=2019,
                    pts=18,
                    blk=12,
                    matchup="BOS @ LAL",
                )
            ]
        )
        result = check_live_line(
            connection,
            live(pts=15, blk=12, player_name="Live Player"),
        )
        self.assertEqual(result.decision, "FLAG")
        self.assertTrue(result.flag)
        chosen = result.selection.chosen
        assert chosen is not None
        self.assertIn("blocks", chosen.phrase)
        self.assertEqual(chosen.prior_games, 1)
        self.assertEqual(chosen.prior_players, 1)
        self.assertEqual(chosen.last_date, "2019-02-01")
        self.assertEqual(chosen.last_player_name, "Past Player")
        assert result.scope is not None
        self.assertEqual(result.scope.label, "in this database")
        self.assertFalse(result.scope.nba_history)
        self.assertEqual(result.same_day.mode, "before_date_only")
        self.assertIn("2026-12-21", result.same_day.note)
        self.assertIn("were not counted", result.same_day.note)

    def test_ordinary_line_is_skipped(self) -> None:
        rows = [
            game(
                player_id=index + 1,
                player_name=f"Ordinary {index}",
                game_id=f"ord-{index}",
                game_date=f"2024-01-{index + 1:02d}",
                season=2024,
                pts=22,
                reb=4,
                ast=3,
            )
            for index in range(30)
        ]
        connection = self.open_sqlite(rows)
        result = check_live_line(connection, live(pts=22, reb=4, ast=3, game_date="2024-03-01"))
        self.assertEqual(result.decision, "SKIP")
        self.assertFalse(result.flag)
        self.assertIsNone(result.selection.chosen)

    def test_common_scoring_line_is_skipped(self) -> None:
        rows = [
            game(
                player_id=index + 1,
                player_name=f"Scorer {index}",
                game_id=f"g-{index}",
                game_date=f"2001-01-{index + 1:02d}",
                season=2001,
                pts=30,
            )
            for index in range(26)
        ]
        connection = self.open_sqlite(rows)
        result = check_live_line(connection, live(pts=30, game_date="2001-02-01"))
        self.assertEqual(result.decision, "SKIP")
        self.assertIn("26", result.selection.skipped_reason or "")
        self.assertIn("cutoff", result.selection.skipped_reason or "")

    def test_null_historical_stat_does_not_count_as_zero(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=1,
                    player_name="Null Player",
                    game_id="g-null",
                    game_date="2010-01-01",
                    season=2010,
                    pts=40,
                    reb=None,
                    ast=None,
                    stl=None,
                    blk=None,
                    fg3m=None,
                    ftm=None,
                    source="nbastats",
                ),
                game(
                    player_id=2,
                    player_name="Zero Player",
                    game_id="g-zero",
                    game_date="2011-01-01",
                    season=2011,
                    pts=12,
                    stl=0,
                    source="kaggle",
                ),
                game(
                    player_id=3,
                    player_name="Steal Player",
                    game_id="g-steal",
                    game_date="2012-03-03",
                    season=2012,
                    pts=14,
                    stl=5,
                ),
            ]
        )
        steals = check_live_line(connection, live(pts=11, stl=5, game_date="2020-01-01"))
        assert steals.selection.chosen is not None
        five = next(combo for combo in steals.scored if combo.phrase == "5 steals")
        self.assertEqual(five.prior_games, 1)
        self.assertEqual(five.last_player_name, "Steal Player")
        self.assertNotEqual(five.last_player_name, "Null Player")
        self.assertIn("steals", steals.selection.chosen.phrase)

        points = check_live_line(connection, live(pts=40, game_date="2020-01-01"))
        forty = next(combo for combo in points.scored if combo.phrase == "40 points")
        self.assertEqual(forty.prior_games, 1)
        self.assertEqual(forty.last_player_name, "Null Player")
        assert points.selection.chosen is not None
        self.assertIn("points", points.selection.chosen.phrase)
        self.assertEqual(points.selection.chosen.last_player_name, "Null Player")

    def test_patchy_blocks_carry_a_scope_and_drop_the_shaky_seasons(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=1,
                    player_name="Early",
                    game_id="g-early",
                    game_date="1983-03-01",
                    season=1983,
                    pts=12,
                    blk=10,
                    source="nbastats",
                ),
                game(
                    player_id=2,
                    player_name="Reliable",
                    game_id="g-reliable",
                    game_date="1983-11-15",
                    season=1984,
                    pts=14,
                    blk=10,
                    source="nbastats",
                ),
            ]
        )
        result = check_live_line(
            connection,
            live(pts=11, blk=10, game_date="2026-01-01"),
        )
        self.assertEqual(result.decision, "FLAG")
        chosen = result.selection.chosen
        assert chosen is not None
        assert result.scope is not None
        self.assertEqual(chosen.phrase, "3 blocks")
        self.assertEqual(chosen.prior_games, 1)
        self.assertEqual(chosen.prior_players, 1)
        self.assertEqual(chosen.last_player_name, "Reliable")
        self.assertEqual(chosen.last_date, "1983-11-15")
        self.assertEqual(result.scope.label, "since 1983-84")
        self.assertEqual(result.scope.since_season, 1984)
        self.assertIn("shaky before 1983-84", result.scope.note)
        self.assertIn("not an NBA-history claim", result.scope.note)
        self.assertFalse(result.scope.nba_history)
        self.assertIn("since 1983-84", result.sentence or "")

    def test_patchy_rebounds_are_scoped_from_1970_71(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=1,
                    player_name="Wiltish",
                    game_id="g-1969",
                    game_date="1969-02-01",
                    season=1969,
                    pts=20,
                    reb=25,
                    source="nbastats",
                ),
                game(
                    player_id=2,
                    player_name="Modern",
                    game_id="g-1971",
                    game_date="1970-11-01",
                    season=1971,
                    pts=18,
                    reb=22,
                    source="nbastats",
                ),
            ]
        )
        result = check_live_line(connection, live(pts=12, reb=20, game_date="2026-01-15"))
        chosen = result.selection.chosen
        assert chosen is not None
        assert result.scope is not None
        self.assertIn("rebounds", chosen.phrase)
        self.assertEqual(chosen.prior_games, 1)
        self.assertEqual(chosen.last_player_name, "Modern")
        self.assertEqual(chosen.last_date, "1970-11-01")
        self.assertEqual(result.scope.label, "since 1970-71")
        self.assertIn("patchy in the 1950s and 1960s", result.scope.note)
        self.assertFalse(result.scope.nba_history)

    def test_points_stay_in_scope_for_the_whole_file(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=1,
                    player_name="Wilt",
                    game_id="g-1962",
                    game_date="1962-03-02",
                    season=1962,
                    pts=73,
                    source="nbastats",
                )
            ]
        )
        result = check_live_line(connection, live(pts=60, game_date="2026-01-01"))
        chosen = result.selection.chosen
        assert chosen is not None
        assert result.scope is not None
        self.assertIn("points", chosen.phrase)
        self.assertEqual(chosen.prior_games, 1)
        self.assertEqual(chosen.last_player_name, "Wilt")
        self.assertEqual(chosen.last_date, "1962-03-02")
        self.assertEqual(result.scope.label, "in this database")
        self.assertIn("Points are recorded across this database.", result.scope.note)
        self.assertFalse(result.scope.nba_history)


class SameDayTests(HistoryCase):
    def test_without_a_tip_time_same_day_games_do_not_count(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=1,
                    player_name="Same Day",
                    game_id="g-today",
                    game_date="2026-12-21",
                    season=2027,
                    blk=12,
                ),
                game(
                    player_id=2,
                    player_name="Earlier Year",
                    game_id="g-old",
                    game_date="2010-01-01",
                    season=2010,
                    blk=12,
                ),
            ]
        )
        result = check_live_line(connection, live(blk=12, game_date="2026-12-21"))
        chosen = result.selection.chosen
        assert chosen is not None
        self.assertEqual(chosen.prior_games, 1)
        self.assertEqual(chosen.last_player_name, "Earlier Year")
        self.assertEqual(result.same_day.mode, "before_date_only")
        self.assertIn("No tip time was provided", result.same_day.note)

    def test_earlier_tip_on_the_same_day_counts(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=1,
                    player_name="Morning",
                    game_id="g-morning",
                    game_date="2026-12-21",
                    season=2027,
                    blk=12,
                    tip_time="13:00",
                ),
                game(
                    player_id=2,
                    player_name="Night",
                    game_id="g-night",
                    game_date="2026-12-21",
                    season=2027,
                    blk=12,
                    tip_time="22:00:00",
                ),
            ],
            tip_column=True,
        )
        result = check_live_line(
            connection,
            live(blk=12, game_date="2026-12-21", tip_time="19:30"),
        )
        chosen = result.selection.chosen
        assert chosen is not None
        self.assertEqual(result.same_day.mode, "earlier_tip")
        self.assertEqual(result.same_day.tip_time, "19:30:00")
        self.assertEqual(chosen.prior_games, 1)
        self.assertEqual(chosen.prior_players, 1)
        self.assertEqual(chosen.last_player_name, "Morning")
        self.assertEqual(chosen.last_date, "2026-12-21")
        self.assertIn("earlier than 19:30:00", result.same_day.note)

    def test_tip_time_without_history_times_still_returns_a_decision(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=1,
                    player_name="Same Day",
                    game_id="g-today",
                    game_date="2026-12-21",
                    season=2027,
                    blk=12,
                )
            ]
        )
        result = check_live_line(
            connection,
            live(blk=12, game_date="2026-12-21", tip_time="19:30"),
        )
        self.assertEqual(result.decision, "FLAG")
        chosen = result.selection.chosen
        assert chosen is not None
        self.assertEqual(chosen.prior_games, 0)
        self.assertIsNone(chosen.last_player_name)
        self.assertEqual(result.same_day.mode, "tip_without_history_times")
        self.assertIn("no tip times", result.same_day.note)
        self.assertIn("were not counted", result.same_day.note)

    def test_caller_can_pass_same_day_tips_when_the_file_has_none(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=1,
                    player_name="Early Tip",
                    game_id="g-early",
                    game_date="2026-12-21",
                    season=2027,
                    blk=12,
                ),
                game(
                    player_id=2,
                    player_name="Late Tip",
                    game_id="g-late",
                    game_date="2026-12-21",
                    season=2027,
                    blk=12,
                ),
            ]
        )
        result = check_live_line(
            connection,
            live(blk=12, game_date="2026-12-21", tip_time="19:00"),
            same_day_tips={"g-early": "18:00", "g-late": "21:00"},
        )
        chosen = result.selection.chosen
        assert chosen is not None
        self.assertEqual(result.same_day.mode, "earlier_tip")
        self.assertEqual(chosen.prior_games, 1)
        self.assertEqual(chosen.last_player_name, "Early Tip")

    def test_later_same_day_tip_is_the_most_recent_match(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=1,
                    player_name="Early Id",
                    game_id="g-z",
                    game_date="2026-12-21",
                    season=2027,
                    blk=12,
                ),
                game(
                    player_id=2,
                    player_name="Later Tip",
                    game_id="g-a",
                    game_date="2026-12-21",
                    season=2027,
                    blk=12,
                ),
            ]
        )
        result = check_live_line(
            connection,
            PlayerLine(
                player_name="Live",
                game_date="2026-12-21",
                pts=10,
                reb=2,
                ast=2,
                stl=0,
                blk=12,
                fg3m=0,
                ftm=0,
                tip_time="9:30",
            ),
            same_day_tips={"g-z": "08:00", "g-a": "09:00"},
        )
        chosen = result.selection.chosen
        assert chosen is not None
        self.assertEqual(result.same_day.tip_time, "09:30:00")
        self.assertEqual(chosen.last_player_name, "Later Tip")

    def test_unpadded_stored_tip_sorts_as_a_clock_time(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=1,
                    player_name="Morning",
                    game_id="g-morning",
                    game_date="2026-12-21",
                    season=2027,
                    pts=40,
                    tip_time="9:05",
                ),
                game(
                    player_id=2,
                    player_name="Evening",
                    game_id="g-evening",
                    game_date="2026-12-21",
                    season=2027,
                    pts=40,
                    tip_time="19:00",
                ),
            ],
            tip_column=True,
        )
        result = check_live_line(
            connection,
            live(pts=40, game_date="2026-12-21", tip_time="20:00"),
        )
        matched = [
            combo
            for combo in result.scored
            if combo.phrase == "40 points"
        ]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0].prior_games, 2)
        self.assertEqual(matched[0].last_player_name, "Evening")

    def test_missing_stat_in_a_window_does_not_count_as_zero(self) -> None:
        rows = []
        for index in range(5):
            rows.append(
                game(
                    player_id=7,
                    player_name="Gap Player",
                    game_id=f"gap-{index}",
                    game_date=f"2024-01-{index + 1:02d}",
                    season=2024,
                    pts=None if index == 4 else 50,
                    stl=0,
                    fg3m=0,
                    ftm=0,
                )
            )
        for index in range(4):
            rows.append(
                game(
                    player_id=8,
                    player_name="Live",
                    game_id=f"live-{index}",
                    game_date=f"2026-12-{index + 1:02d}",
                    season=2027,
                    pts=40,
                    stl=0,
                    fg3m=0,
                    ftm=0,
                )
            )
        connection = self.open_sqlite(rows)
        result = check_live_line(
            connection,
            PlayerLine(
                player_name="Live",
                player_id=8,
                game_date="2026-12-21",
                pts=40,
                reb=2,
                ast=2,
                stl=0,
                blk=0,
                fg3m=0,
                ftm=0,
            ),
        )
        windows = [
            combo
            for combo in result.scored
            if "last 5 games" in combo.phrase and "200 points" in combo.phrase
        ]
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0].prior_games, 0)

    def test_return_paired_with_zero_turnovers_sees_the_historical_total(self) -> None:
        rows = [
            game(
                player_id=4,
                player_name="Came Back",
                team_abbreviation="GSW",
                game_id="before",
                game_date="2026-11-01",
                season=2027,
                pts=12,
                tov=1,
            )
        ]
        for index in range(5):
            rows.append(
                game(
                    player_id=90 + index,
                    player_name=f"Teammate {index}",
                    team_abbreviation="GSW",
                    game_id=f"miss-{index}",
                    game_date=f"2026-11-{index + 10:02d}",
                    season=2027,
                    pts=10,
                )
            )
        rows.append(
            game(
                player_id=4,
                player_name="Came Back",
                team_abbreviation="GSW",
                game_id="return",
                game_date="2026-11-20",
                season=2027,
                pts=48,
                ast=4,
                tov=0,
            )
        )
        rows.append(
            game(
                player_id=5,
                player_name="Also Back",
                team_abbreviation="BOS",
                game_id="bos-before",
                game_date="2026-11-01",
                season=2027,
                pts=11,
                tov=2,
            )
        )
        for index in range(5):
            rows.append(
                game(
                    player_id=80 + index,
                    player_name=f"Celtic {index}",
                    team_abbreviation="BOS",
                    game_id=f"bos-miss-{index}",
                    game_date=f"2026-11-{index + 10:02d}",
                    season=2027,
                    pts=9,
                )
            )
        rows.append(
            game(
                player_id=5,
                player_name="Also Back",
                team_abbreviation="BOS",
                game_id="bos-return",
                game_date="2026-11-20",
                season=2027,
                pts=46,
                ast=3,
                tov=3,
            )
        )
        rows.append(
            game(
                player_id=30,
                player_name="Live",
                team_abbreviation="NYK",
                game_id="nyk-prev",
                game_date="2026-11-01",
                season=2027,
                pts=15,
                tov=2,
            )
        )
        for index in range(5):
            rows.append(
                game(
                    player_id=70 + index,
                    player_name=f"Knick {index}",
                    team_abbreviation="NYK",
                    game_id=f"nyk-miss-{index}",
                    game_date=f"2026-11-{index + 10:02d}",
                    season=2027,
                    pts=10,
                )
            )
        connection = self.open_sqlite(rows)
        result = check_live_line(
            connection,
            PlayerLine(
                player_name="Live",
                player_id=30,
                team_abbreviation="NYK",
                game_date="2026-12-07",
                pts=47,
                reb=3,
                ast=4,
                stl=1,
                blk=0,
                fg3m=5,
                ftm=6,
                tov=0,
                season=2027,
            ),
        )
        paired = [
            combo
            for combo in result.scored
            if combo.phrase
            == "45 points in the first game back after missing at least 5 team games and 0 turnovers"
        ]
        self.assertEqual(len(paired), 1)
        self.assertEqual(paired[0].prior_games, 1)
        self.assertEqual(paired[0].last_player_name, "Came Back")

    def test_a_line_stat_missing_from_the_table_does_not_abort(self) -> None:
        connection = self.open_sqlite([game()])
        connection.execute("ALTER TABLE player_games DROP COLUMN tov")
        connection.commit()
        result = check_live_line(
            connection,
            live(pts=18, tov=0, game_date="2026-12-21"),
        )
        self.assertIn(result.decision, {"FLAG", "SKIP"})

    def test_a_lower_scoring_teammate_can_share_the_rare_mark(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=10,
                    player_name="Star",
                    team_abbreviation="LAL",
                    game_id="g-live",
                    game_date="2026-12-17",
                    season=2027,
                    pts=38,
                    fg3m=1,
                ),
                game(
                    player_id=11,
                    player_name="Shooter",
                    team_abbreviation="LAL",
                    game_id="g-live",
                    game_date="2026-12-17",
                    season=2027,
                    pts=14,
                    fg3m=8,
                ),
            ]
        )
        result = check_live_line(
            connection,
            PlayerLine(
                player_name="Luka",
                player_id=12,
                team_abbreviation="LAL",
                game_id="g-live",
                game_date="2026-12-17",
                pts=40,
                reb=5,
                ast=6,
                stl=1,
                blk=0,
                fg3m=8,
                ftm=4,
            ),
        )
        shared = [
            combo
            for combo in result.scored
            if "teammates" in combo.phrase and "threes" in combo.phrase
        ]
        self.assertTrue(shared)
        self.assertTrue(any(combo.prior_games == 0 for combo in shared))

    def test_null_player_id_on_the_live_game_does_not_abort(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=None,
                    player_name="Unknown",
                    game_id="g-live",
                    game_date="2026-12-21",
                    season=2027,
                    pts=12,
                    tip_time="18:00",
                ),
                game(
                    player_id=2,
                    player_name="Morning",
                    game_id="g-morning",
                    game_date="2026-12-21",
                    season=2027,
                    pts=40,
                    tip_time="9:05",
                ),
            ],
            tip_column=True,
        )
        result = check_live_line(
            connection,
            live(pts=40, player_id=9, game_id="g-live", game_date="2026-12-21", tip_time="20:00"),
        )
        self.assertIn(result.decision, {"FLAG", "SKIP"})
        matched = [combo for combo in result.scored if combo.phrase == "40 points"]
        self.assertEqual(matched[0].last_player_name, "Morning")

    def test_return_gaps_scan_the_history_once(self) -> None:
        rows = [
            game(
                player_id=1000 + index,
                player_name=f"Scorer {index}",
                game_id=f"filler-{index}",
                game_date=f"2024-01-{(index % 28) + 1:02d}",
                season=2024,
                pts=50,
            )
            for index in range(30)
        ]
        rows.append(
            game(
                player_id=30,
                player_name="Live",
                team_abbreviation="NYK",
                game_id="prev",
                game_date="2026-10-01",
                season=2027,
                pts=12,
            )
        )
        for index in range(8):
            rows.append(
                game(
                    player_id=80 + index,
                    player_name=f"Knick {index}",
                    team_abbreviation="NYK",
                    game_id=f"miss-{index}",
                    game_date=f"2026-10-{index + 3:02d}",
                    season=2027,
                    pts=10,
                )
            )
        connection = self.open_sqlite(rows)

        class _CountingConnection:
            def __init__(self, inner):
                self._inner = inner
                self.scans = 0

            def execute(self, sql, params=()):
                if "LAG(game_date)" in str(sql):
                    self.scans += 1
                return self._inner.execute(sql, params)

            def __getattr__(self, name):
                return getattr(self._inner, name)

        counted = _CountingConnection(connection)
        result = check_live_line(
            counted,
            PlayerLine(
                player_name="Live",
                player_id=30,
                team_abbreviation="NYK",
                game_date="2026-12-07",
                pts=47,
                reb=3,
                ast=4,
                stl=0,
                blk=0,
                fg3m=1,
                ftm=2,
                season=2027,
            ),
        )
        self.assertEqual(result.decision, "FLAG")
        self.assertEqual(counted.scans, 1)
        chosen = result.selection.chosen
        assert chosen is not None
        self.assertIn("at least 5 team games", chosen.phrase)


class DuckDBHistoryTests(unittest.TestCase):
    def test_live_line_reads_a_duckdb_file(self) -> None:
        import duckdb

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "nba_history.duckdb"
        raw = duckdb.connect(str(path))
        raw.execute(
            """
            CREATE TABLE player_games (
                player_id BIGINT,
                player_name VARCHAR,
                team_abbreviation VARCHAR,
                game_id VARCHAR,
                game_date DATE,
                season INTEGER,
                season_type VARCHAR,
                matchup VARCHAR,
                min INTEGER,
                pts INTEGER NOT NULL,
                reb INTEGER,
                ast INTEGER,
                stl INTEGER,
                blk INTEGER,
                fg3m INTEGER,
                fgm INTEGER,
                fga INTEGER,
                ftm INTEGER,
                fta INTEGER,
                oreb INTEGER,
                dreb INTEGER,
                tov INTEGER,
                pf INTEGER,
                plus_minus INTEGER,
                source VARCHAR
            )
            """
        )
        raw.execute(
            """
            INSERT INTO player_games VALUES (
                1, 'Null Player', 'BOS', 'g-null', DATE '2010-01-01', 2010,
                'regular-season', 'BOS vs. NYK', 30, 40,
                NULL, NULL, NULL, NULL, NULL,
                15, 28, NULL, NULL, NULL, NULL, NULL, NULL, 0, 'nba_stats'
            )
            """
        )
        raw.execute(
            """
            INSERT INTO player_games VALUES (
                2, 'Blocker', 'DEN', 'g-block', DATE '2015-01-02', 2015,
                'regular-season', 'DEN @ LAL', 34, 16,
                8, 1, 0, 12, 0,
                6, 12, 4, 6, 2, 6, 1, 3, 5, 'nba_stats'
            )
            """
        )
        raw.close()

        blocks = check_live_line(path, live(pts=14, blk=12, game_date="2026-02-01"))
        self.assertEqual(blocks.decision, "FLAG")
        assert blocks.selection.chosen is not None
        self.assertIn("blocks", blocks.selection.chosen.phrase)
        self.assertEqual(blocks.selection.chosen.prior_games, 1)
        self.assertEqual(blocks.selection.chosen.prior_players, 1)
        self.assertEqual(blocks.selection.chosen.last_date, "2015-01-02")
        self.assertEqual(blocks.selection.chosen.last_player_name, "Blocker")

        steals = check_live_line(path, live(pts=9, stl=5, game_date="2026-02-01"))
        assert steals.selection.chosen is not None
        self.assertIn("steals", steals.selection.chosen.phrase)
        self.assertEqual(steals.selection.chosen.prior_games, 0)
        self.assertIsNone(steals.selection.chosen.last_player_name)

        points = check_live_line(path, live(pts=40, game_date="2026-02-01"))
        assert points.selection.chosen is not None
        forty = next(combo for combo in points.scored if combo.phrase == "40 points")
        self.assertEqual(forty.prior_games, 1)
        self.assertEqual(forty.last_player_name, "Null Player")
        self.assertIn("points", points.selection.chosen.phrase)
        self.assertEqual(points.selection.chosen.last_player_name, "Null Player")
        self.assertIn("nba_stats", blocks.history.attribution)
        history = open_history(path)
        try:
            rates = base_rate_table(history)
        finally:
            history.close()
        self.assertTrue(any(label.startswith("30 ") for label, _games, _players in rates))

    def test_missing_duckdb_file_is_an_error(self) -> None:
        missing = Path(tempfile.mkdtemp()) / "absent.duckdb"
        with self.assertRaises(FileNotFoundError):
            check_live_line(missing, live(pts=40))
        self.assertFalse(missing.exists())


class StoredLineTests(HistoryCase):
    def test_sqlite_row_keeps_tip_time_and_makes(self) -> None:
        connection = self.open_sqlite(
            [
                game(
                    player_id=9,
                    player_name="Stored",
                    game_id="g-stored",
                    game_date="2026-12-21",
                    fgm=23,
                    fga=38,
                    tip_time="9:05",
                )
            ],
            tip_column=True,
        )
        row = connection.execute("SELECT * FROM player_games").fetchone()
        loaded = line_from_row(row)
        self.assertEqual(loaded.tip_time, "09:05:00")
        self.assertEqual(loaded.fgm, 23)
        self.assertEqual(loaded.fga, 38)


class CoverageRuleTests(unittest.TestCase):
    def test_known_limits(self) -> None:
        self.assertIsNone(RELIABLE_SINCE["pts"])
        self.assertEqual(RELIABLE_SINCE["reb"], 1971)
        self.assertEqual(RELIABLE_SINCE["ast"], 1971)
        self.assertEqual(RELIABLE_SINCE["min"], 1971)
        self.assertEqual(RELIABLE_SINCE["stl"], 1984)
        self.assertEqual(RELIABLE_SINCE["blk"], 1984)
        self.assertEqual(RELIABLE_SINCE["fg3m"], 1980)

        old_blocks = scope_for(("blk",), min_season=1947)
        self.assertEqual(old_blocks.label, "since 1983-84")
        self.assertFalse(old_blocks.nba_history)

        modern_steals = scope_for(("stl", "blk"), min_season=1997)
        self.assertEqual(modern_steals.label, "in this database")
        self.assertIsNone(modern_steals.since_season)

        five = scope_for(("pts", "reb", "ast", "stl", "blk"), min_season=1947)
        self.assertEqual(five.label, "since 1983-84")
        self.assertIn("shaky before 1983-84", five.note)
        self.assertIn("patchy in the 1950s and 1960s", five.note)


if __name__ == "__main__":
    unittest.main()

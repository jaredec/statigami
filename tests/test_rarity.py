"""Database counts, including games that must not count as earlier."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from statigami.__main__ import main
from statigami.db import connect, create_schema
from statigami.load_history import INSERT_SQL
from statigami.rarity import (
    check_line,
    evidence_sentence,
    load_line_from_db,
    parse_line,
)
from statigami.sample import render_sample


def insert(connection, **overrides: object) -> None:
    row = {
        "player_id": 1,
        "player_name": "A",
        "team_abbreviation": "ATL",
        "game_id": "g1",
        "game_date": "2000-01-01",
        "season": 2000,
        "season_type": "regular-season",
        "matchup": "ATL vs. BOS",
        "min": 30,
        "pts": 10,
        "reb": 2,
        "ast": 2,
        "stl": 1,
        "blk": 0,
        "fg3m": 1,
        "fgm": 4,
        "fga": 10,
        "ftm": 2,
        "fta": 2,
        "oreb": 0,
        "dreb": 2,
        "tov": 1,
        "pf": 2,
        "plus_minus": 5,
    }
    row.update(overrides)
    columns = (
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
    )
    connection.execute(INSERT_SQL, tuple(row[column] for column in columns))


class RarityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.db_path = Path(self.directory.name) / "games.sqlite"
        self.connection = connect(self.db_path)
        create_schema(self.connection)
        insert(
            self.connection,
            player_id=1,
            player_name="A",
            game_id="g-a",
            game_date="2000-01-01",
            pts=50,
        )
        insert(
            self.connection,
            player_id=2,
            player_name="B",
            game_id="g-b",
            game_date="2001-01-01",
            pts=50,
            reb=15,
        )
        insert(
            self.connection,
            player_id=6,
            player_name="F",
            game_id="g-f",
            game_date="1999-05-01",
            season_type="playoffs",
            matchup="SAS vs. LAL",
            pts=12,
            reb=11,
            ast=10,
        )
        insert(
            self.connection,
            player_id=4,
            player_name="D",
            game_id="g-d",
            game_date="2010-01-01",
            pts=50,
        )
        insert(
            self.connection,
            player_id=5,
            player_name="E",
            game_id="g-e",
            game_date="2010-01-02",
            pts=80,
        )
        self.connection.commit()

    def tearDown(self) -> None:
        self.connection.close()
        self.directory.cleanup()

    def test_counts_match_sql_and_skip_same_day_and_later_games(self) -> None:
        result = check_line(
            self.connection,
            parse_line(
                {
                    "player_name": "C",
                    "game_date": "2010-01-01",
                    "pts": 50,
                    "reb": 16,
                    "ast": 11,
                    "stl": 2,
                    "blk": 1,
                    "fg3m": 8,
                    "ftm": 0,
                }
            ),
        )
        assert result.selection.chosen is not None
        self.assertEqual(result.selection.chosen.phrase, "8 threes")
        self.assertEqual(result.selection.chosen.prior_games, 0)
        self.assertEqual(
            result.sentence,
            "No earlier game in this database has 8 threes.",
        )
        sql_threes = self.connection.execute(
            "SELECT COUNT(*) AS n FROM player_games WHERE fg3m >= 8 AND game_date < ?",
            ("2010-01-01",),
        ).fetchone()["n"]
        self.assertEqual(result.selection.chosen.prior_games, sql_threes)

        pair = next(combo for combo in result.scored if combo.phrase == "50 points and 15 rebounds")
        sql_pair = self.connection.execute(
            """
            SELECT COUNT(*) AS n FROM player_games
            WHERE pts >= 50 AND reb >= 15 AND game_date < ?
            """,
            ("2010-01-01",),
        ).fetchone()["n"]
        self.assertEqual(pair.prior_games, 1)
        self.assertEqual(pair.prior_games, sql_pair)
        self.assertEqual(pair.last_player_name, "B")
        self.assertEqual(pair.last_date, "2001-01-01")

        fifty = next(combo for combo in result.scored if combo.phrase == "50 points")
        self.assertEqual(fifty.prior_games, 2)
        self.assertEqual(fifty.prior_players, 2)

        triple = next(combo for combo in result.scored if combo.phrase.startswith("a triple-double"))
        self.assertEqual(triple.prior_games, 1)
        self.assertEqual(triple.last_player_name, "F")
        self.assertIn("playoffs", triple.last_detail or "")

    def test_a_stored_game_does_not_count_itself(self) -> None:
        stored = load_line_from_db(
            self.connection, player_name="A", game_date="2000-01-01"
        )
        result = check_line(self.connection, stored)
        assert result.selection.chosen is not None
        self.assertEqual(result.selection.chosen.phrase, "50 points")
        self.assertEqual(result.selection.chosen.prior_games, 0)

    def test_same_day_other_player_is_not_earlier(self) -> None:
        result = check_line(
            self.connection,
            parse_line(
                {
                    "player_name": "Nightcap",
                    "game_date": "2010-01-01",
                    "pts": 50,
                    "reb": 3,
                    "ast": 3,
                    "stl": 0,
                    "blk": 0,
                    "fg3m": 1,
                    "ftm": 0,
                }
            ),
        )
        assert result.selection.chosen is not None
        self.assertEqual(result.selection.chosen.prior_games, 2)
        self.assertEqual(result.selection.chosen.last_player_name, "B")

    def test_ambiguous_lookup_refuses_to_guess(self) -> None:
        insert(
            self.connection,
            player_id=4,
            player_name="D",
            game_id="g-d2",
            game_date="2010-01-01",
            pts=12,
        )
        self.connection.commit()
        with self.assertRaises(ValueError):
            load_line_from_db(self.connection, player_name="D", game_date="2010-01-01")

    def test_sentence_templates(self) -> None:
        self.assertEqual(
            evidence_sentence("80 points", 0, 0, None, None, None),
            "No earlier game in this database has 80 points.",
        )
        self.assertEqual(
            evidence_sentence("50 points", 1, 1, "B", "2001-01-01", "ATL vs. BOS"),
            "1 earlier game in this database has 50 points: B on 2001-01-01 (ATL vs. BOS).",
        )
        self.assertIn(
            "4 earlier games by 3 players",
            evidence_sentence("5 blocks", 4, 3, "B", "2001-01-01", None),
        )

    def test_sample_note_renders(self) -> None:
        text = render_sample(self.connection)
        self.assertIn("# Sample rarity check", text)
        self.assertIn("Would flag", text)
        self.assertIn("E", text)

    def test_check_cli(self) -> None:
        payload = {
            "player_name": "C",
            "game_date": "2010-01-01",
            "pts": 50,
            "reb": 16,
            "ast": 11,
            "stl": 2,
            "blk": 1,
            "fg3m": 8,
            "ftm": 0,
        }
        path = Path(self.directory.name) / "line.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main(
                [
                    "check",
                    "--db",
                    str(self.db_path),
                    "--json",
                    str(path),
                    "--format",
                    "json",
                ]
            )
        self.assertEqual(code, 0)
        body = json.loads(buffer.getvalue())
        self.assertTrue(body["flag"])
        self.assertEqual(body["decision"], "FLAG")
        self.assertEqual(body["claim"]["prior_games"], 0)
        self.assertEqual(body["claim"]["phrase"], "8 threes")
        self.assertEqual(body["claim"]["scope"]["label"], "in this database")
        self.assertFalse(body["claim"]["scope"]["nba_history"])
        self.assertEqual(body["history"]["counted_before"], "2010-01-01")
        self.assertEqual(body["same_day"]["mode"], "before_date_only")
        self.assertIn("were not counted", body["same_day"]["note"])
        self.assertFalse(body["limits"]["play_by_play"])
        self.assertFalse(body["limits"]["nba_history"])


if __name__ == "__main__":
    unittest.main()

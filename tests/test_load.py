"""CSV parsing for the historical loader. No network."""

from __future__ import annotations

import csv
import io
import unittest

from statigami.load_history import (
    INSERT_SQL,
    REQUIRED_COLUMNS,
    parse_player_games,
    parse_season_spec,
    season_type_included,
)


def csv_text(rows: list[dict[str, str]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(REQUIRED_COLUMNS))
    writer.writeheader()
    for row in rows:
        full = {column: "" for column in REQUIRED_COLUMNS}
        full.update(row)
        writer.writerow(full)
    return buffer.getvalue()


def base_row(**overrides: str) -> dict[str, str]:
    row = {
        "player_id": "17",
        "player_name": "Nikola Jokić",
        "team_abbreviation": "DEN",
        "game_id": "0020000001",
        "game_date": "2000-12-01",
        "matchup": "DEN vs. LAL",
        "season": "2001",
        "season_type": "regular-season",
        "min": "36",
        "pts": "21.0",
        "reb": "8",
        "ast": "6",
        "stl": "1",
        "blk": "1",
        "fg3m": "2",
        "plus_minus": "-4",
    }
    row.update(overrides)
    return row


class LoadParseTests(unittest.TestCase):
    def test_parses_a_player_game_and_skips_the_rest(self) -> None:
        text = csv_text(
            [
                base_row(),
                base_row(game_id="pre", season_type="preseason", player_name="Camp"),
                base_row(game_id="star", season_type="all-star", player_name="Star"),
                base_row(game_id="blank", pts="", player_name="Blank"),
                base_row(game_id="playin", season_type="play-in", player_name="Play In"),
            ]
        )
        parsed = parse_player_games(io.StringIO(text), "player_game_logs_2001.csv")
        self.assertEqual(len(parsed.rows), 2)
        self.assertEqual(parsed.rows[0][1], "Nikola Jokić")
        self.assertEqual(parsed.rows[0][9], 21)
        self.assertEqual(parsed.rows[0][23], -4)
        self.assertEqual(parsed.skipped_season_type, 2)
        self.assertEqual(parsed.skipped_bad, 1)
        self.assertEqual(parsed.rows[1][1], "Play In")
        self.assertEqual(len(parsed.rows[0]), INSERT_SQL.count("?"))

    def test_team_log_header_is_refused(self) -> None:
        with self.assertRaises(RuntimeError) as caught:
            parse_player_games(io.StringIO("team_id,pts\n1,10\n"), "team.csv")
        self.assertIn("player game log", str(caught.exception))

    def test_season_spec_and_filters(self) -> None:
        self.assertEqual(parse_season_spec("1997-1999,2011"), [1997, 1998, 1999, 2011])
        with self.assertRaises(ValueError):
            parse_season_spec("2011-1997")
        self.assertTrue(season_type_included("playoffs"))
        self.assertTrue(season_type_included("play-in"))
        self.assertFalse(season_type_included("Preseason"))
        self.assertFalse(season_type_included("All-Star"))


if __name__ == "__main__":
    unittest.main()

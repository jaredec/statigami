"""SQLite URI construction, including a Windows drive path."""

from __future__ import annotations

import unittest

from statigami.db import readonly_sqlite_uri


class ReadonlyUriTests(unittest.TestCase):
    def test_posix_absolute_path(self) -> None:
        self.assertEqual(
            readonly_sqlite_uri("/tmp/player_games.sqlite"),
            "file:///tmp/player_games.sqlite?mode=ro",
        )

    def test_windows_drive_path_is_absolute_in_the_uri(self) -> None:
        self.assertEqual(
            readonly_sqlite_uri("C:/Users/me/player_games.sqlite"),
            "file:///C:/Users/me/player_games.sqlite?mode=ro",
        )

    def test_spaces_are_encoded_and_the_drive_colon_is_kept(self) -> None:
        uri = readonly_sqlite_uri("C:/Users/me/My Games/player_games.sqlite")
        self.assertTrue(uri.startswith("file:///C:/"))
        self.assertIn("My%20Games", uri)
        self.assertTrue(uri.endswith("?mode=ro"))


if __name__ == "__main__":
    unittest.main()

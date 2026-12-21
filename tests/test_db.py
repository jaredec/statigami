"""SQLite URI construction, including a Windows drive path."""

from __future__ import annotations

import unittest

import tempfile
from pathlib import Path

from statigami.db import _looks_like_duckdb, readonly_sqlite_uri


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

    def test_duckdb_probe_reads_the_header_only(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "history.bin"
        path.write_bytes(b"xxDUCKyyyyyyyy" + b"\x00" * 64)
        self.assertTrue(_looks_like_duckdb(path))
        path.write_bytes(b"SQLite format 3\x00" + b"\x00" * 64)
        self.assertFalse(_looks_like_duckdb(path))


if __name__ == "__main__":
    unittest.main()

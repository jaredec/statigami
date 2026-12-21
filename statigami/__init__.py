"""Checker for unusual NBA player box-score lines.

The historical database decides whether a line is rare. Import
``statigami.rarity.check_live_line`` with one live line and a path to a
SQLite or DuckDB history. It returns FLAG or SKIP. It does not post.
"""

__version__ = "0.2.0"

"""How far back each stat in this history file can support a claim.

Points are recorded across the file. Rebounds, assists, and minutes are patchy
in the 1950s and 1960s. Steals and blocks are shaky before 1983-84. Made threes
start with the 1979-80 season. The file has no play-by-play.

These seasons describe the stitched logs. They are not a scrape of
Basketball-Reference or the NBA Official Guide. A later manual check against
those can upgrade a claim to "in NBA history." Until then the writer uses the
scope on the result, and the count stays inside that scope.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


def format_season(end_year: int) -> str:
    """1997 -> 1996-97. Season files are named by the ending year."""
    return f"{end_year - 1}-{end_year % 100:02d}"


# Ending year of the first season a stat is reliable in this file.
# None means the whole file. 1971 is 1970-71. 1980 is 1979-80. 1984 is 1983-84.
RELIABLE_SINCE: dict[str, int | None] = {
    "pts": None,
    "ftm": None,
    "reb": 1971,
    "ast": 1971,
    "min": 1971,
    "fg3m": 1980,
    "stl": 1984,
    "blk": 1984,
}

PATCHY_EARLY = frozenset({"reb", "ast", "min"})
SHAKY_BEFORE_OFFICIAL = frozenset({"stl", "blk"})

PLAY_BY_PLAY_NOTE = (
    "No play-by-play is in this database. "
    "This is not an NBA-history claim. A later manual check against the NBA Official Guide "
    "or Basketball-Reference can upgrade one. This checker does not scrape either."
)


@dataclass(frozen=True)
class Scope:
    """What a writer may say about the count. ``nba_history`` stays false."""

    label: str
    since_season: int | None
    note: str
    nba_history: bool = False

    def to_json(self) -> dict[str, object]:
        return {
            "label": self.label,
            "since_season": format_season(self.since_season) if self.since_season else None,
            "since_season_end_year": self.since_season,
            "note": self.note,
            "nba_history": self.nba_history,
        }


def scope_for(columns: Sequence[str], *, min_season: int) -> Scope:
    """Narrowest reliable window for these stats, given where the file starts.

    A stat whose reliable season is at or before ``min_season`` does not narrow
    the count: every row in the file is already inside that window.
    """
    ordered: list[str] = []
    for column in columns:
        if column not in RELIABLE_SINCE:
            raise ValueError(f"No coverage rule for {column}")
        if column not in ordered:
            ordered.append(column)
    narrowing = [
        column
        for column in ordered
        if RELIABLE_SINCE[column] is not None and RELIABLE_SINCE[column] > min_season  # type: ignore[operator]
    ]
    if not narrowing:
        return Scope(
            label="in this database",
            since_season=None,
            note=_whole_file_note(ordered, min_season),
        )
    binding = max(narrowing, key=lambda column: RELIABLE_SINCE[column] or 0)
    since_year = RELIABLE_SINCE[binding]
    if since_year is None:
        raise RuntimeError(f"{binding} was marked as narrowing without a season")
    reasons = [
        _stat_reason(column)
        for column in sorted(narrowing, key=lambda column: RELIABLE_SINCE[column] or 0, reverse=True)
    ]
    note = (
        " ".join(reasons)
        + " Missing values are not counted as zero."
        + " This count is not an NBA-history claim."
    )
    return Scope(
        label=f"since {format_season(since_year)}",
        since_season=since_year,
        note=note,
    )


def _stat_reason(column: str) -> str:
    since = RELIABLE_SINCE[column]
    if since is None:
        if column == "pts":
            return "Points are recorded across this database."
        if column == "ftm":
            return "Free throws are treated as recorded across this database."
        return f"{column} is treated as recorded across this database."
    season = format_season(since)
    if column in PATCHY_EARLY:
        noun = {"reb": "Rebounds", "ast": "Assists", "min": "Minutes"}[column]
        return (
            f"{noun} are patchy in the 1950s and 1960s, so this claim is scoped from {season}."
        )
    if column in SHAKY_BEFORE_OFFICIAL:
        noun = "Steals" if column == "stl" else "Blocks"
        return f"{noun} are shaky before {season}, so this claim is scoped from that season."
    if column == "fg3m":
        return (
            f"Made threes start with the {season} season, so this claim is scoped from that season."
        )
    return f"{column} is scoped from {season}."


def _whole_file_note(columns: Sequence[str], min_season: int) -> str:
    solid = [_stat_reason(column) for column in columns if RELIABLE_SINCE[column] is None]
    guarded = [_stat_reason(column) for column in columns if RELIABLE_SINCE[column] is not None]
    parts: list[str] = []
    if guarded:
        parts.append("This count uses the whole file.")
        parts.append(
            " ".join(guarded)
            + f" The file starts in {format_season(min_season)}, inside that coverage."
        )
    if solid:
        parts.append(" ".join(solid))
    if not parts:
        parts.append("This count uses the whole file.")
    parts.append("Missing values are not counted as zero. This count is not an NBA-history claim.")
    return " ".join(parts)

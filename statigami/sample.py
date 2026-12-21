"""Write a short note of what the checker would flag on a few real player-games.

Every name, date, and count in the note is read from the loaded database.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from statigami.db import meta_value
from statigami.notable import DEFAULT_MAX_PARTS, DEFAULT_MAX_PRIOR_GAMES, DOUBLE_FIGURE_HITS
from statigami.rarity import (
    CheckResult,
    base_rate_table,
    check_line,
    history_summary,
    line_from_row,
    line_summary,
)

# A stored line can be checked only when the box-score columns are present.
# DuckDB sorts NULL before every number in DESC, so a missing cell would
# otherwise come back as the "most" of that stat.
_PRESENT = (
    "pts IS NOT NULL AND reb IS NOT NULL AND ast IS NOT NULL "
    "AND stl IS NOT NULL AND blk IS NOT NULL AND fg3m IS NOT NULL AND ftm IS NOT NULL"
)

# Recent lines are ordered newest-first so they resemble a live check.
# Extremes are replays of the night they happened.
CASES: tuple[tuple[str, str, str], ...] = (
    (
        "Highest point total",
        "Replay of the highest-scoring player-game in the loaded history.",
        f"""
        SELECT * FROM player_games
        WHERE {_PRESENT}
        ORDER BY pts DESC, game_date, game_id
        LIMIT 1
        """,
    ),
    (
        "Most threes",
        "Replay of the player-game with the most made threes.",
        f"""
        SELECT * FROM player_games
        WHERE {_PRESENT}
        ORDER BY fg3m DESC, pts DESC, game_date, game_id
        LIMIT 1
        """,
    ),
    (
        "Most blocks",
        "Replay of the player-game with the most blocks.",
        f"""
        SELECT * FROM player_games
        WHERE {_PRESENT}
        ORDER BY blk DESC, pts DESC, game_date, game_id
        LIMIT 1
        """,
    ),
    (
        "Most recent quadruple-double",
        "10 or more in at least four of points, rebounds, assists, steals, and blocks.",
        f"""
        SELECT * FROM player_games
        WHERE {DOUBLE_FIGURE_HITS} >= 4
          AND {_PRESENT}
        ORDER BY game_date DESC, game_id DESC
        LIMIT 1
        """,
    ),
    (
        "Most recent 50-point game",
        "A modern scoring night, checked the way a live run would check it.",
        f"""
        SELECT * FROM player_games
        WHERE pts >= 50
          AND {_PRESENT}
        ORDER BY game_date DESC, game_id DESC
        LIMIT 1
        """,
    ),
    (
        "Most recent 40-point triple-double",
        "40 points with a points, rebounds, and assists triple-double.",
        f"""
        SELECT * FROM player_games
        WHERE pts >= 40 AND reb >= 10 AND ast >= 10
          AND {_PRESENT}
        ORDER BY game_date DESC, game_id DESC
        LIMIT 1
        """,
    ),
    (
        "Most recent 5-steal, 5-block game",
        "A defensive combination, if the history contains one.",
        f"""
        SELECT * FROM player_games
        WHERE stl >= 5 AND blk >= 5
          AND {_PRESENT}
        ORDER BY game_date DESC, game_id DESC
        LIMIT 1
        """,
    ),
    (
        "Most recent plain triple-double",
        "10–19 points, 10–14 rebounds, 10–14 assists, and nothing else notable. Expected to be ordinary.",
        f"""
        SELECT * FROM player_games
        WHERE pts BETWEEN 10 AND 19
          AND reb BETWEEN 10 AND 14
          AND ast BETWEEN 10 AND 14
          AND stl < 5 AND blk < 5 AND fg3m < 8
          AND {DOUBLE_FIGURE_HITS} = 3
          AND {_PRESENT}
        ORDER BY game_date DESC, game_id DESC
        LIMIT 1
        """,
    ),
    (
        "Most recent bare 40-point game",
        "40–44 points with no other notable stat. A big night that may still be ordinary in the history.",
        f"""
        SELECT * FROM player_games
        WHERE pts BETWEEN 40 AND 44
          AND reb < 15 AND ast < 15 AND stl < 5 AND blk < 5 AND fg3m < 8
          AND {DOUBLE_FIGURE_HITS} < 3
          AND {_PRESENT}
        ORDER BY game_date DESC, game_id DESC
        LIMIT 1
        """,
    ),
    (
        "Most recent ordinary line",
        "A routine box score that should clear no notable threshold.",
        f"""
        SELECT * FROM player_games
        WHERE pts BETWEEN 18 AND 24
          AND reb BETWEEN 3 AND 7
          AND ast BETWEEN 2 AND 5
          AND stl <= 2 AND blk <= 1 AND fg3m BETWEEN 1 AND 3
          AND min >= 20
          AND season_type = 'regular-season'
          AND {_PRESENT}
        ORDER BY game_date DESC, game_id DESC
        LIMIT 1
        """,
    ),
)


@dataclass(frozen=True)
class SampleCase:
    title: str
    blurb: str
    result: CheckResult | None
    missing: bool = False


def collect_cases(
    connection: sqlite3.Connection,
    *,
    max_prior: int = DEFAULT_MAX_PRIOR_GAMES,
    max_parts: int = DEFAULT_MAX_PARTS,
) -> list[SampleCase]:
    collected: list[SampleCase] = []
    for title, blurb, sql in CASES:
        row = connection.execute(sql).fetchone()
        if row is None:
            collected.append(SampleCase(title=title, blurb=blurb, result=None, missing=True))
            continue
        try:
            checked = line_from_row(row)
        except ValueError:
            collected.append(SampleCase(title=title, blurb=blurb, result=None, missing=True))
            continue
        result = check_line(
            connection,
            checked,
            max_prior=max_prior,
            max_parts=max_parts,
        )
        collected.append(SampleCase(title=title, blurb=blurb, result=result))
    return collected


def render_sample(
    connection: sqlite3.Connection,
    *,
    max_prior: int = DEFAULT_MAX_PRIOR_GAMES,
    max_parts: int = DEFAULT_MAX_PARTS,
    cases: list[SampleCase] | None = None,
) -> str:
    history = history_summary(connection)
    loaded_at = meta_value(connection, "loaded_at", "unknown")
    source = meta_value(connection, "source_url", history.attribution)
    season_types = meta_value(connection, "season_types", "")
    if cases is None:
        cases = collect_cases(connection, max_prior=max_prior, max_parts=max_parts)
    rates = base_rate_table(connection)
    flagged = [case for case in cases if case.result is not None and case.result.flag]
    skipped = [case for case in cases if case.result is not None and not case.result.flag]
    lines: list[str] = [
        "# Sample rarity check",
        "",
        "This note is generated from the local database. Names, dates, and counts",
        "come from those rows. The checker does not post anywhere.",
        "",
        f"- History: {history.span}.",
        f"- Loaded at: {loaded_at}.",
        f"- Source: {source}.",
        f"- {history.attribution}",
        f"- Season types loaded: {season_types or 'see the database'}.",
        f"- Cutoff: combinations with more than {max_prior} earlier games are ordinary.",
        f"- A combination can use at most {max_parts} notable facts.",
        "- Earlier means a game date strictly before that player-game. Same-day games do not count.",
        "- Zero earlier games means zero in this database. The files start with 1996-97,",
        "  so that is not a claim about the NBA before then.",
        "",
        "## How often the floors show up",
        "",
        "These counts cover the whole loaded history, not the games before one night.",
        "They are context for the thresholds. The claims below use the earlier-game counts.",
        "",
        "| Floor | Player-games | Players |",
        "| --- | ---: | ---: |",
    ]
    for label, games, players in rates:
        lines.append(f"| {_cell(label)} | {games:,} | {players:,} |")
    lines.extend(
        [
            "",
            "## What it would flag",
            "",
        ]
    )
    if not flagged:
        lines.append("None of the sample lines were rare enough to flag.")
        lines.append("")
    else:
        for case in flagged:
            lines.extend(_case_section(case, max_prior))
    lines.extend(["## What it would skip", ""])
    if not skipped and not any(case.missing for case in cases):
        lines.append("Every sample line was flagged.")
        lines.append("")
    for case in cases:
        if case.missing or (case.result is not None and not case.result.flag):
            lines.extend(_case_section(case, max_prior))
    lines.extend(
        [
            "## Regenerate",
            "",
            "```bash",
            "python -m statigami sample",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def write_sample(
    connection: sqlite3.Connection,
    path: Path,
    *,
    max_prior: int = DEFAULT_MAX_PRIOR_GAMES,
    max_parts: int = DEFAULT_MAX_PARTS,
    cases: list[SampleCase] | None = None,
) -> str:
    text = render_sample(
        connection,
        max_prior=max_prior,
        max_parts=max_parts,
        cases=cases,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return text


def _case_section(case: SampleCase, max_prior: int) -> list[str]:
    lines = [f"### {case.title}", "", case.blurb, ""]
    if case.missing or case.result is None:
        lines.append("No matching player-game in the loaded database.")
        lines.append("")
        return lines
    result = case.result
    line = result.line
    where = ", ".join(
        bit for bit in (line.team_abbreviation, line.matchup, line.season_type) if bit
    )
    where_text = f" ({where})" if where else ""
    decision = "Would flag" if result.flag else "Would skip"
    lines.append(f"**{line.player_name}** on {line.game_date}{where_text}.")
    lines.append("")
    lines.append(f"Line: {line_summary(line.mapping())}.")
    lines.append("")
    if result.facts:
        lines.append("Notable: " + "; ".join(fact.label for fact in result.facts) + ".")
    else:
        lines.append("Notable: none.")
    lines.append("")
    lines.append(f"**{decision}.**")
    lines.append("")
    chosen = result.selection.chosen
    if chosen is not None and result.sentence:
        recent = "none"
        if chosen.last_player_name and chosen.last_date:
            recent = f"{chosen.last_player_name} on {chosen.last_date}"
            if chosen.last_line:
                recent += f"; {chosen.last_line}"
            if chosen.last_detail:
                recent += f" [{chosen.last_detail}]"
        lines.append(f"Claim: {chosen.phrase}.")
        lines.append("")
        lines.append(f"Earlier games: {chosen.prior_games:,}. Earlier players: {chosen.prior_players:,}.")
        lines.append("")
        lines.append(f"Most recent earlier game: {recent}.")
        lines.append("")
        lines.append(f"Template sentence: {result.sentence}")
        lines.append("")
    else:
        lines.append(result.selection.skipped_reason or "Ordinary line.")
        lines.append("")
    table = _combo_table(result, max_prior)
    if table:
        lines.extend(table)
    return lines


def _combo_table(result: CheckResult, max_prior: int) -> list[str]:
    """List combinations at or under the cutoff, and summarize the rest."""
    del max_prior  # The selection already applied the cutoff.
    if not result.scored:
        return []
    ordinary_keys = {combo.facts for combo in result.selection.ordinary}
    under = [combo for combo in result.scored if combo.facts not in ordinary_keys]
    under.sort(key=lambda combo: (combo.prior_games, combo.parts, combo.phrase))
    ordinary = result.selection.ordinary
    if not under and not ordinary:
        return []
    lines = [
        "| Combination | Earlier games | Earlier players | Most recent | Status |",
        "| --- | ---: | ---: | --- | --- |",
    ]
    status_for = _status_map(result)
    for combo in under:
        recent = "—"
        if combo.last_player_name and combo.last_date:
            recent = f"{combo.last_date}, {combo.last_player_name}"
        lines.append(
            "| "
            + " | ".join(
                [
                    _cell(combo.phrase),
                    f"{combo.prior_games:,}",
                    f"{combo.prior_players:,}",
                    _cell(recent),
                    status_for.get(combo.facts, ""),
                ]
            )
            + " |"
        )
    if ordinary:
        rarest = min(ordinary, key=lambda combo: (combo.prior_games, combo.parts, combo.phrase))
        noun = "combination" if len(ordinary) == 1 else "combinations"
        lines.append(
            f"| {len(ordinary)} other {noun} over the cutoff | "
            f"{rarest.prior_games:,} |  | least common: {_cell(rarest.phrase)} | over cutoff |"
        )
    lines.append("")
    return lines


def _status_map(result: CheckResult) -> dict[tuple, str]:
    status: dict[tuple, str] = {}
    chosen = result.selection.chosen
    if chosen is not None:
        status[chosen.facts] = "chosen"
    for combo in result.selection.kept:
        status.setdefault(combo.facts, "under cutoff")
    for combo, reason in result.selection.dominated:
        if reason.startswith("same count"):
            status[combo.facts] = "same count as a shorter line"
        else:
            status[combo.facts] = "not enough rarer"
    return status


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def example_line_json(result: CheckResult) -> str:
    """A real line from a sample, suitable as `check --json` input."""
    import json

    line = result.line
    payload = {
        "player_id": line.player_id,
        "player_name": line.player_name,
        "team_abbreviation": line.team_abbreviation,
        "game_id": line.game_id,
        "game_date": line.game_date,
        "matchup": line.matchup,
        "season_type": line.season_type,
        "pts": line.pts,
        "reb": line.reb,
        "ast": line.ast,
        "stl": line.stl,
        "blk": line.blk,
        "fg3m": line.fg3m,
        "ftm": line.ftm,
    }
    return json.dumps(payload, indent=2) + "\n"



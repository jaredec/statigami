"""Command line for loading history and checking one player-game.

    python -m statigami load
    python -m statigami check --json examples/line.example.json
    python -m statigami sample
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

from statigami.db import open_history
from statigami.load_history import load_history, parse_season_spec
from statigami.notable import DEFAULT_MAX_PARTS, DEFAULT_MAX_PRIOR_GAMES
from statigami.rarity import (
    check_line,
    format_json,
    format_text,
    load_line_from_db,
    normalize_tip_time,
    parse_line,
)
from statigami.sample import collect_cases, example_line_json, write_sample

DEFAULT_DB = Path("data/player_games.sqlite")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="statigami",
        description=(
            "Check an NBA player line against a local SQLite or DuckDB history. "
            "The watch command follows tonight's games. Nothing is ever posted."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    load = sub.add_parser("load", help="Download free historical player-game logs into SQLite")
    _add_db(load)
    load.add_argument(
        "--cache",
        type=Path,
        help="Directory for downloaded CSV files (default: <db directory>/cache)",
    )
    load.add_argument(
        "--seasons",
        help="Ending years to load, such as 1997-2027 or 2016,2017. Default: every file in the release.",
    )
    load.add_argument(
        "--refresh",
        action="store_true",
        help="Download season files again even if they are already cached",
    )
    load.set_defaults(func=_cmd_load)

    check = sub.add_parser("check", help="Check one player-game line")
    _add_db(check)
    _add_limits(check)
    check.add_argument("--json", type=Path, help="JSON file with one player-game line")
    check.add_argument("--player-name")
    check.add_argument("--date", help="Game date, YYYY-MM-DD")
    check.add_argument("--player-id", type=int)
    check.add_argument("--game-id")
    check.add_argument("--format", choices=("text", "json"), default="text")
    check.add_argument(
        "--tip-time",
        help=(
            "Tip time HH:MM or HH:MM:SS, on the same clock as the history. "
            "Same-day games count only when their tip is earlier. "
            "Omit it and only games before the date count."
        ),
    )
    check.set_defaults(func=_cmd_check)

    sample = sub.add_parser("sample", help="Write a note of what a few real lines would flag")
    _add_db(sample)
    _add_limits(sample)
    sample.add_argument(
        "--out",
        type=Path,
        default=Path("examples/sample_run.md"),
        help="Markdown note to write (default: examples/sample_run.md)",
    )
    sample.add_argument(
        "--example-json",
        type=Path,
        default=Path("examples/line.example.json"),
        help="Write one real line from the sample here for `check --json`",
    )
    sample.set_defaults(func=_cmd_sample)

    scan = sub.add_parser("scan", help="Scan whole nights of games and list lines worth a post")
    _add_db(scan)
    scan.add_argument("--from", dest="start", help="First date, YYYY-MM-DD")
    scan.add_argument("--to", dest="end", help="Last date, YYYY-MM-DD (default: newest game in the database)")
    scan.add_argument("--days", type=int, default=14, help="Days to scan when --from is not given (default: 14)")
    scan.add_argument("--top", type=int, default=5, help="Most flags to show per night (default: 5)")
    scan.add_argument("--live", type=Path, nargs="+", help="NBA live box score JSON files to scan instead of dates")
    scan.add_argument("--json", dest="as_json", action="store_true", help="Print JSON")
    scan.set_defaults(func=_cmd_scan)

    live = sub.add_parser("watch", help="Watch tonight's games and scan each one right after it ends")
    _add_db(live)
    live.add_argument("--every", type=int, default=30, help="Seconds between looks (default: 30, least: 15)")
    live.add_argument("--next", action="store_true", help="Stop as soon as something is worth posting")
    live.add_argument("--once", action="store_true", help="Look one time and stop")
    live.add_argument("--finals-only", action="store_true", help="No heads up during the fourth quarter")
    live.add_argument("--date", help="Replay a past night, YYYY-MM-DD")
    live.add_argument("--top", type=int, default=5, help="Most flags to show per game (default: 5)")
    live.set_defaults(func=_cmd_watch)

    ideas = sub.add_parser("ideas", help="A short menu of stories for each night, for an editor to choose from")
    _add_db(ideas)
    ideas.add_argument("--from", dest="start", help="First date, YYYY-MM-DD (default: the last date)")
    ideas.add_argument("--to", dest="end", help="Last date, YYYY-MM-DD (default: tonight)")
    ideas.add_argument("--json", dest="as_json", action="store_true", help="Print JSON")
    ideas.set_defaults(func=_cmd_ideas)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (RuntimeError, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


def _add_db(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help=f"SQLite database, or a DuckDB history ending in .duckdb (default: {DEFAULT_DB})",
    )


def _add_limits(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--max-prior",
        type=int,
        default=DEFAULT_MAX_PRIOR_GAMES,
        help=f"Skip combinations with more earlier games than this (default: {DEFAULT_MAX_PRIOR_GAMES})",
    )
    parser.add_argument(
        "--max-parts",
        type=int,
        default=DEFAULT_MAX_PARTS,
        help=f"Longest combination to consider (default: {DEFAULT_MAX_PARTS})",
    )


def _cmd_load(args: argparse.Namespace) -> int:
    if args.db.suffix.lower() == ".duckdb":
        raise ValueError(
            "load writes the SQLite history. Point check --db at a DuckDB file to read one."
        )
    seasons = parse_season_spec(args.seasons) if args.seasons else None
    load_history(
        args.db,
        cache_dir=args.cache,
        seasons=seasons,
        refresh=args.refresh,
    )
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    connection = open_history(args.db)
    try:
        line = _line_from_args(args, connection)
        if args.tip_time:
            line = replace(line, tip_time=normalize_tip_time(args.tip_time))
        result = check_line(
            connection,
            line,
            max_prior=args.max_prior,
            max_parts=args.max_parts,
        )
    finally:
        connection.close()
    if args.format == "json":
        print(format_json(result))
    else:
        print(format_text(result))
    return 0


def _cmd_watch(args: argparse.Namespace) -> int:
    from statigami.watch import watch

    try:
        return watch(
            args.db, day=args.date, every=max(args.every, 15), top=args.top, early=not args.finals_only,
            once=args.once, stop_at_next=args.next,
        )
    except KeyboardInterrupt:
        print("Stopped. Start it again and it will pick up where it left off.")
        return 0


def _cmd_ideas(args: argparse.Namespace) -> int:
    from statigami.ideas import run

    print(run(args.db, start=args.start, end=args.end, as_json=args.as_json))
    return 0


def _cmd_scan(args: argparse.Namespace) -> int:
    from statigami.scan import run

    print(
        run(
            args.db, start=args.start, end=args.end, days=args.days, top=args.top,
            live=args.live, as_json=args.as_json,
        )
    )
    return 0


def _line_from_args(args: argparse.Namespace, connection):
    if args.json is not None:
        payload = json.loads(args.json.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("The JSON file must contain one object")
        return parse_line(payload)
    return load_line_from_db(
        connection,
        player_name=args.player_name,
        game_date=args.date,
        player_id=args.player_id,
        game_id=args.game_id,
    )


def _cmd_sample(args: argparse.Namespace) -> int:
    connection = open_history(args.db)
    try:
        cases = collect_cases(
            connection,
            max_prior=args.max_prior,
            max_parts=args.max_parts,
        )
        write_sample(
            connection,
            args.out,
            max_prior=args.max_prior,
            max_parts=args.max_parts,
            cases=cases,
        )
        example = next((case.result for case in cases if case.result is not None), None)
        if example is not None and args.example_json is not None:
            args.example_json.parent.mkdir(parents=True, exist_ok=True)
            args.example_json.write_text(example_line_json(example), encoding="utf-8")
    finally:
        connection.close()
    print(f"Wrote {args.out}")
    for case in cases:
        if case.result is None:
            print(f"  missing  {case.title}")
        elif case.result.flag and case.result.selection.chosen is not None:
            chosen = case.result.selection.chosen
            game_word = "game" if chosen.prior_games == 1 else "games"
            print(
                f"  FLAG     {case.title}: {chosen.phrase} "
                f"({chosen.prior_games} earlier {game_word})"
            )
        else:
            print(f"  skip     {case.title}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

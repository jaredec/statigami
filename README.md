# statigami

Statigami checks an NBA player's box score against a local history of player-games and reports the rarest short combination of stats that is still simple to say. The style to aim at is a short in-game insight: a rare line, and the last time it happened.

The database is the only authority for a claim like "first since." A later step can ask a language model to write the sentence. It does not get to decide the count, the number of players, or the date.

This repository loads a SQLite history and checks one line. It can also read a DuckDB history of the same shape and decide FLAG or SKIP for one live line. It does not watch live games, and it does not post anywhere.

## Scan real games

```bash
pip install -r requirements.txt
python -m statigami scan --db /path/to/nba_history.duckdb --days 14
```

That checks every player line from the last 14 days in the database and prints the ones worth a post, at most five a night. It takes well under a minute. Other ways to run it:

```bash
python -m statigami scan --db PATH --from 2026-12-07 --to 2026-12-20
python -m statigami scan --db PATH --live boxscore.json    # NBA live box score files
python -m statigami scan --db PATH --days 14 --json
```

`scan` looks at:

- one game: high and low numbers, shooting, turnovers, game highs, and the first game back after missed games
- the last 3, 5, or 10 games: several totals together
- the start of a season, a rookie's start, and the first games with a new team
- streaks, including straight games that hit several marks at once
- teammates in the same game, and team results

It does not cover ages, franchise firsts, quarters, shot distance, or clutch plays. Career highs are left out on purpose.

Rules it follows:

- Only games on earlier dates count. A missing stat is never read as zero.
- Rebounds, assists, steals, blocks, turnovers, and attempts count from 1983-84, threes from 1979-80, points from the start of the file. An older match is mentioned, not counted.
- A claim that a later play could undo, such as zero turnovers, waits for the final.
- Stretch claims count players, not games, so one player's hot month counts once.
- A player's similar flag waits a week, unless the new one is clearly better.
- Season, rookie, and new-team starts only count at a round number of games, and only when nobody has done it in 20 years.
- Multi-game totals need points, or rebounds and assists together, plus at most one other stat.
- If the last match was within a year, it needs eight or fewer earlier cases, and it says "only the 5th time."
- Team records (biggest win, most points, most threes, fewest points) come from adding up player lines, so they always ask for a check.

How it words a claim:

- Somebody did it before: "first since Michael Jordan on April 13, 1989."
- Nobody did: "first in NBA history," plus when steals, blocks, or turnovers were first tracked if the claim uses them.
- Old box scores are often missing a number. For each claim, `scan` goes through the old games anyway. A game that fell short on any number it did record is ruled out. So is one where the player would have needed to beat his own career best by more than 25%.
- If nothing is left, it says "older games ruled out" and needs no further search.
- If something is left, it says `CHECK, THEN POST` and names the games or players to look up.
- This only covers games that are in the database. A game missing from it entirely cannot be ruled out.
- A plus sign means the number was rounded down to a mark (56 points as 55+). No plus sign means it is exact.
- On a database that starts after 1946-47 it never says NBA history.

`POST THIS` marks the best one or two of the night. Everything else is `maybe`. Bad nights count the same as good ones.

Each flag prints Basketball-Reference links to check by hand. `scan` never fetches those pages, and it never posts. The limits are constants at the top of `statigami/scan.py`.

`check`, described below, is the older one-line checker. It is much slower on a big history.

## How a line is judged

Listing interesting stat combinations by hand does not scale. A big scoring night can show up with blocks, with threes, with a triple-double, or with some mix nobody wrote down ahead of time.

The checker builds candidates from the line and from the player-game table, then asks the database which of them are rare. It does not keep a fixed list of famous combinations.

1. One game. For each counting stat on the line (points, rebounds, assists, steals, blocks, threes, free throws, field goals made and attempted, turnovers, fouls, minutes, plus-minus, offensive and defensive rebounds), keep the exact total and the round steps at or below it, once the total is high enough to say. A low total is a candidate when zero is the achievement: 0 turnovers, 0 fouls. Also keep a triple-double, quadruple-double, or five-by-five when the line is one.
2. Shooting. At least 20 field-goal attempts and 50% (then 55, 60, and on up by 5), or at least 15 free-throw attempts and 85%. The attempt total is the number they took. 60.5% is said as 60%.
3. Spans the table can see, when the line has a player id. Last 2, 3, 5, 6, or 10 games. Straight games that clear the same marks. A calendar month. The current game is included. Earlier windows are other players' rows in this file.
4. A return. With a player id and a team, a gap of at least 5 same-team games in the same season, then a scoring line in the first game back. 47 points on the way back is said as 45.
5. Teammates, when this game is already in the file. Two teammates clearing the same marks, their combined totals, and a player who alone led the game in several categories.
6. Combinations of the single-game facts, up to three. The database counts earlier matches, distinct players, and the most recent earlier date.
7. Flag a candidate when it has never happened, when it has happened at most 25 times (`DEFAULT_MAX_PRIOR_GAMES`), or when the last earlier match is at least 10 years before this game (`STALE_YEARS`), even if the raw count is large. A plain 30-point night whose last example was last week still skips.
8. Keep the simplest phrase that is still rare. An extra stat has to cut the count to a third or less (and by at least 3), or turn a line that has happened into one that has not. When two phrasings are equally rare, the shorter or looser one wins.

This file has no final scores, win/loss, birthdates, draft info, or play-by-play. Claims that need those are not invented.

Counts use games strictly before that line's date. Same-calendar-day games are not counted unless the line has a tip time (`HH:MM` or `HH:MM:SS`, on the same clock as the other games). With a tip time, a same-day game counts only when its tip is earlier. If the history has no tip times, pass `same_day_tips` (a `game_id` to tip time) or the same-day games stay out, and the result says which of those it did. A missing tip time does not block the check.

A missing historical stat is NULL, not zero. It does not meet a threshold. A stored 0 is a recorded zero.

The history is not equally complete for every stat. The claim carries a scope the writer uses instead of "in NBA history":

- Points, field goals, and free-throw attempts are treated as recorded across the file, so those claims can say "in this database." An absence counts team games in this file between two same-team appearances in the same season.
- Rebounds, assists, and minutes are patchy in the 1950s and 1960s. A claim that uses them is scoped from 1970-71 when the file reaches back that far. Turnovers are scoped from 1977-78. Plus-minus from 1996-97. Offensive and defensive rebounds from 1973-74.
- Steals and blocks are shaky before 1983-84. Those claims count 1983-84 and later.
- Made threes start with the 1979-80 season.
- There is no play-by-play in this database.

If the file itself starts after the shaky years, the count uses the whole file. `scope.nba_history` stays false. A later manual check against the NBA Official Guide or Basketball-Reference can upgrade a claim. This checker does not scrape either.

The fixed sentence template only fills in those query results. `check --format json` returns them as `claim`, including `scope` when the line is flagged. A later writer has to keep `prior_games`, `prior_players`, `last_date`, `last_player_name`, and the scope. The top-level `decision` is `FLAG` or `SKIP`.

## Free data

Historical player-game logs come from the public [SportsDataverse `nba_stats_player_game_logs` release](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/nba_stats_player_game_logs) (CC BY 4.0). Those files are season CSVs compiled from `stats.nba.com` league game logs, one row per player per game, regular season and playoffs, named by the season's ending year (`2025` is 2024-25). No API key and no paid source.

The loader downloads the CSVs into `data/cache/` and builds `data/player_games.sqlite`. Neither is committed. `stats.nba.com` often blocks cloud and datacenter addresses, so the loader does not call it. Preseason and All-Star rows are left out. Play-in rows are kept when the files contain them.

The SQLite loader's window is whatever seasons that release currently publishes, from 1996-97 forward. A separate DuckDB file can hold the longer stitch (nbastats, Kaggle, and stats.nba.com). That file is not in this repo and is not downloaded by `load`. Say what the scope says, and keep the season span next to any "first" or "last time."

## Run it

Python 3.11 or newer. The SQLite loader uses the standard library. Reading a DuckDB history needs `duckdb` (`pip install -r requirements.txt`). From this directory, use `python` or `python3`:

```bash
python -m statigami load
python -m statigami sample
python -m statigami check --json examples/line.example.json
python -m statigami check --player-name "PLAYER" --date YYYY-MM-DD
python -m statigami check --db /path/to/nba_history.duckdb --json live.json
python -m statigami check --db /path/to/nba_history.duckdb --json live.json --tip-time 19:30
python -m unittest discover -s tests -v
```

A live line is the same JSON object as a finished line. `tip_time` is optional. From Python:

```python
from statigami.rarity import check_live_line

result = check_live_line("/path/to/nba_history.duckdb", {
    "player_name": "Player Name",
    "game_date": "YYYY-MM-DD",
    "pts": 0,
    "reb": 0,
    "ast": 0,
    "stl": 0,
    "blk": 0,
    "fg3m": 0,
    "ftm": 0,
})
result.decision  # "FLAG" or "SKIP"
```

Exit code 0 means the check ran. `result.flag` and the JSON field `flag` say whether the line was rare enough. The text output prints `FLAG` or `SKIP` with the chosen combination, earlier games, earlier players, and the last earlier player and date.

`load` rebuilds the SQLite file. Pass `--seasons 2016-2024` to load a shorter span, or `--refresh` to download the CSVs again. It does not write the DuckDB file. `sample` writes [examples/sample_run.md](examples/sample_run.md) from whatever database `--db` opens and prints a one-line decision per case. `check` prints `FLAG` or `SKIP`.

A line that is not in the database yet is a JSON object:

```json
{
  "player_name": "Player Name",
  "game_date": "YYYY-MM-DD",
  "team_abbreviation": "ABC",
  "matchup": "ABC vs. DEF",
  "season_type": "regular-season",
  "pts": 0,
  "reb": 0,
  "ast": 0,
  "stl": 0,
  "blk": 0,
  "fg3m": 0,
  "ftm": 0
}
```

`examples/line.example.json` is one real row copied out of the loaded history by `sample`, not a hand-typed box score.

## Layout

```
statigami/__main__.py      load, check, and sample commands
statigami/load_history.py  download the CSVs and fill SQLite
statigami/notable.py       thresholds, combinations, and the "simple to say" rule
statigami/coverage.py      which seasons each stat can support
statigami/rarity.py        database counts, scope, and the live FLAG/SKIP decision
statigami/scan.py          fast scan of whole nights
statigami/stretches.py     claims about several games at once
statigami/sample.py        the sample note
statigami/db.py            SQLite schema and DuckDB reader
tests/                     unit tests, no network and no bulk data
examples/sample_run.md     what the checker did on a few real lines
data/                      local cache and database, not committed
```

A later poller should fetch an in-progress box score and call `statigami.rarity.check_live_line`. It should not reimplement rarity. Live polling is not in this slice.

## Left for later

- Polling live box scores during games.
- Posting. No account, token, or credential belongs in this repo, and nothing here sends a post.
- A website or a hosted service.
- A language model writing the insight. The template sentence is only the numbers from the query. The model does not decide the claim.
- A manual check against the NBA Official Guide or Basketball-Reference, which is what can upgrade a scoped count to "in NBA history."

## What a sample run flagged

[examples/sample_run.md](examples/sample_run.md) is the note from the database built on 2026-12-21: 796,102 player-games, 1996-11-01 through 2026-12-20, regular season and playoffs. Regenerate it with `python -m statigami sample` after `load`. Counts below are earlier games in that database, not a claim about the NBA before 1996-97.

It would flag:

- Bam Adebayo, 2026-03-10 (83 points, 36 free throws). Claim: **36 free throws**, 0 earlier games. 80 points had 1 earlier game, Kobe Bryant on 2006-01-22, so the shorter line that had never happened is the one it says.
- Klay Thompson, 2018-10-29 (52 points, 14 threes). Claim: **14 threes**, 0 earlier games. 50 points alone already had 168 earlier games that night.
- Shawn Bradley, 1998-04-07 (22 points, 22 rebounds, 13 blocks). Claim: **13 blocks**, 0 earlier games.
- Luka Dončić, 2026-12-02 (45 points, 12 rebounds, 11 assists, 5 steals). Claim: **a 40-point triple-double (rebounds and assists) and 5 steals**, 2 earlier games, most recently Dončić on 2025-12-18.
- Kel'el Ware, 2026-03-05 (5 steals, 7 blocks). Claim: **5 steals and 7 blocks**, 6 earlier games, most recently Josh Smith on 2007-01-15.

It would skip:

- A quadruple-double. The loaded history has none.
- Scottie Barnes, 2026-12-07, 54 points. 50 points already had 346 earlier games.
- Josh Giddey, 2026-12-18, a 13-point, 10-rebound, 10-assist triple-double. That shape had 2,169 earlier games.
- Luka Dončić, 2026-12-18, 42 points and nothing else notable. 40 points had 2,804 earlier games.
- Brandon Ingram, 2026-12-20, 22 points, 3 rebounds, 2 assists. No threshold was cleared.

A bare 50-point night is common in this window (347 player-games of 50 or more). The cutoff of 25 earlier games is one constant in `statigami/notable.py` if that bar should move.

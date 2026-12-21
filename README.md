# statigami

Statigami checks an NBA player's box score against a local history of player-games and reports the rarest short combination of stats that is still simple to say. The style to aim at is a short in-game insight: a rare line, and the last time it happened.

The database is the only authority for a claim like "first since." A later step can ask a language model to write the sentence. It does not get to decide the count, the number of players, or the date.

This repository is the foundation. It loads history and checks one finished line. It does not watch live games, and it does not post anywhere.

## How a line is judged

Listing interesting stat combinations by hand does not scale. A big scoring night can show up with blocks, with threes, with a triple-double, or with some mix nobody wrote down ahead of time.

The checker does this instead:

1. Keep a stat only when it already clears a threshold for one game: 30/40/50 points, 15/20 rebounds, 15/20 assists, 5 or more steals, 5 or more blocks, 8 or more threes, 20 or more free throws. Steals, blocks, threes, and free throws step by one, because that is how they are said. Points, rebounds, and assists stay on round numbers, so an 81-point night is checked as 80 points.
2. Also keep a named shape when the line is one: a triple-double, a quadruple-double, or a five-by-five (at least 5 points, rebounds, assists, steals, and blocks). A quadruple-double replaces the triple-double inside it.
3. Enumerate combinations of those facts, up to three.
4. Ask the database, for each combination, how many earlier player-games reached every threshold, how many distinct players that was, and the most recent earlier date.
5. Drop combinations with more than 25 earlier games. That cutoff is `DEFAULT_MAX_PRIOR_GAMES` in `statigami/notable.py`.
6. Keep an extra stat only when it makes the line substantially rarer than the shorter claim that would actually be said: it cuts that count to a third or less (and by at least 3), or the shorter claim has happened before and the longer one has not. A phrasing that was already refused does not block a rarer line. When two phrasings are equally rare, the shorter one wins.

An ordinary line, including a plain 30-point night or a plain triple-double in the modern league, produces no claim.

Counts use games strictly before that player-game's date. Same-calendar-day games are not treated as earlier. A zero means zero rows in this database. It is not a claim about NBA games from before the loaded files, which start with the 1996-97 season.

The fixed sentence template only fills in those query results. `check --format json` returns them as `claim`. A later writer has to keep `prior_games`, `prior_players`, `last_date`, and `last_player_name`.

## Free data

Historical player-game logs come from the public [SportsDataverse `nba_stats_player_game_logs` release](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/nba_stats_player_game_logs) (CC BY 4.0). Those files are season CSVs compiled from `stats.nba.com` league game logs, one row per player per game, regular season and playoffs, named by the season's ending year (`2025` is 2024-25). No API key and no paid source.

The loader downloads the CSVs into `data/cache/` and builds `data/player_games.sqlite`. Neither is committed. `stats.nba.com` often blocks cloud and datacenter addresses, so the loader does not call it. Preseason and All-Star rows are left out. Play-in rows are kept when the files contain them.

The history window is whatever seasons the release currently publishes, from 1996-97 forward. Steals, blocks, and threes are present for that whole window. Earlier decades, including the record book before 1996-97, are absent. Say "in this database," and keep the season span next to any "first" or "last time."

## Run it

Python 3.11 or newer. The standard library is enough (`requirements.txt` installs nothing). From this directory, use `python` or `python3`:

```bash
python -m statigami load
python -m statigami sample
python -m statigami check --json examples/line.example.json
python -m statigami check --player-name "PLAYER" --date YYYY-MM-DD
python -m unittest discover -s tests -v
```

`load` rebuilds the SQLite file. Pass `--seasons 2016-2024` to load a shorter span, or `--refresh` to download the CSVs again. `sample` writes [examples/sample_run.md](examples/sample_run.md) from whatever is in the database and prints a one-line decision per case. `check` prints `FLAG` or `SKIP`. Exit code 0 means the check ran. The JSON field `flag` says whether the line was rare enough.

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
statigami/rarity.py        database counts and the claim a later writer may use
statigami/sample.py        the sample note
statigami/db.py            schema
tests/                     unit tests, no network and no bulk data
examples/sample_run.md     what the checker did on a few real lines
data/                      local cache and database, not committed
```

A later live checker should fetch an in-progress box score and call `statigami.rarity.check_line`. It should not reimplement rarity. Live polling is not in this slice. Same-day games that have already finished are invisible to a date-only comparison, so a live poller will eventually want a tip time rather than a date.

## Left for later

- Polling live box scores during games.
- Posting. No account, token, or credential belongs in this repo, and nothing here sends a post.
- A website or a hosted service.
- A language model writing the insight. The template sentence is only the numbers from the query.
- History before 1996-97.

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

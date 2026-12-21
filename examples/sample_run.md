# Sample rarity check

This note is generated from the local database. Names, dates, and counts
come from those rows. The checker does not post anywhere.

- History: 1996-97 through 2026-27 (1996-11-01 through 2026-12-20, 796,102 player-games).
- Loaded at: 2026-12-21T17:48:56Z.
- Source: https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/nba_stats_player_game_logs.
- Data: SportsDataverse (sportsdataverse.org), CC BY 4.0. Player game logs compiled from stats.nba.com.
- Season types loaded: playoffs:50356,regular-season:745746.
- Cutoff: combinations with more than 25 earlier games are ordinary.
- A combination can use at most 3 notable facts.
- Earlier means a game date strictly before that player-game. Same-day games do not count.
- Zero earlier games means zero in this database. The files start with 1996-97,
  so that is not a claim about the NBA before then.

## How often the floors show up

These counts cover the whole loaded history, not the games before one night.
They are context for the thresholds. The claims below use the earlier-game counts.

| Floor | Player-games | Players |
| --- | ---: | ---: |
| 30 points | 21,087 | 847 |
| 40 points | 2,807 | 304 |
| 50 points | 347 | 105 |
| 60 points | 42 | 25 |
| 70 points | 7 | 7 |
| 80 points | 2 | 2 |
| 15 rebounds | 11,323 | 635 |
| 20 rebounds | 1,450 | 222 |
| 25 rebounds | 101 | 51 |
| 15 assists | 1,472 | 175 |
| 20 assists | 80 | 36 |
| 5 steals | 4,367 | 835 |
| 8 steals | 89 | 66 |
| 5 blocks | 4,659 | 425 |
| 8 blocks | 275 | 81 |
| 8 threes | 871 | 280 |
| 10 threes | 119 | 60 |
| 12 threes | 15 | 8 |
| 20 free throws | 77 | 36 |
| 25 free throws | 3 | 3 |
| 30 free throws | 1 | 1 |
| a triple-double (10+ in any 3 of points, rebounds, assists, steals, blocks) | 2,202 | 289 |
| a quadruple-double (10+ in any 4 of those) | 0 | 0 |
| a five-by-five (5+ in all five) | 11 | 8 |

## What it would flag

### Highest point total

Replay of the highest-scoring player-game in the loaded history.

**Bam Adebayo** on 2026-03-10 (MIA, MIA vs. WAS, regular-season).

Line: 83 pts, 9 reb, 3 ast, 2 stl, 2 blk, 7 threes, 36 FT.

Notable: 80 points; 36 free throws.

**Would flag.**

Claim: 36 free throws.

Earlier games: 0. Earlier players: 0.

Most recent earlier game: none.

Template sentence: No earlier game in this database has 36 free throws.

| Combination | Earlier games | Earlier players | Most recent | Status |
| --- | ---: | ---: | --- | --- |
| 36 free throws | 0 | 0 | — | chosen |
| 80 points and 36 free throws | 0 | 0 | — | same count as a shorter line |
| 80 points | 1 | 1 | 2006-01-22, Kobe Bryant | under cutoff |

### Most threes

Replay of the player-game with the most made threes.

**Klay Thompson** on 2018-10-29 (GSW, GSW @ CHI, regular-season).

Line: 52 pts, 4 reb, 0 ast, 2 stl, 0 blk, 14 threes, 2 FT.

Notable: 50 points; 14 threes.

**Would flag.**

Claim: 14 threes.

Earlier games: 0. Earlier players: 0.

Most recent earlier game: none.

Template sentence: No earlier game in this database has 14 threes.

| Combination | Earlier games | Earlier players | Most recent | Status |
| --- | ---: | ---: | --- | --- |
| 14 threes | 0 | 0 | — | chosen |
| 50 points and 14 threes | 0 | 0 | — | same count as a shorter line |
| 1 other combination over the cutoff | 168 |  | least common: 50 points | over cutoff |

### Most blocks

Replay of the player-game with the most blocks.

**Shawn Bradley** on 1998-04-07 (DAL, DAL vs. POR, regular-season).

Line: 22 pts, 22 reb, 0 ast, 1 stl, 13 blk, 0 threes, 10 FT.

Notable: 20 rebounds; 13 blocks; a triple-double (points, rebounds, and blocks).

**Would flag.**

Claim: 13 blocks.

Earlier games: 0. Earlier players: 0.

Most recent earlier game: none.

Template sentence: No earlier game in this database has 13 blocks.

| Combination | Earlier games | Earlier players | Most recent | Status |
| --- | ---: | ---: | --- | --- |
| 13 blocks | 0 | 0 | — | chosen |
| 13 blocks and a triple-double (points, rebounds, and blocks) | 0 | 0 | — | same count as a shorter line |
| 20 rebounds and 13 blocks | 0 | 0 | — | same count as a shorter line |
| 20 rebounds and a triple-double (points, rebounds, and blocks) | 0 | 0 | — | under cutoff |
| 20 rebounds, 13 blocks, and a triple-double (points, rebounds, and blocks) | 0 | 0 | — | same count as a shorter line |
| a triple-double (points, rebounds, and blocks) | 2 | 1 | 1997-02-06, Shawn Bradley | under cutoff |
| 1 other combination over the cutoff | 105 |  | least common: 20 rebounds | over cutoff |

### Most recent 40-point triple-double

40 points with a points, rebounds, and assists triple-double.

**Luka Dončić** on 2026-12-02 (LAL, LAL @ NOP, regular-season).

Line: 45 pts, 12 reb, 11 ast, 5 stl, 1 blk, 7 threes, 12 FT.

Notable: 40 points; 5 steals; a triple-double (points, rebounds, and assists).

**Would flag.**

Claim: a 40-point triple-double (rebounds and assists) and 5 steals.

Earlier games: 2. Earlier players: 2.

Most recent earlier game: Luka Dončić on 2025-12-18; 45 pts, 11 reb, 14 ast, 5 stl, 0 blk, 4 threes, 13 FT [LAL @ UTA].

Template sentence: 2 earlier games by 2 players in this database have a 40-point triple-double (rebounds and assists) and 5 steals, most recently Luka Dončić on 2025-12-18 (LAL @ UTA).

| Combination | Earlier games | Earlier players | Most recent | Status |
| --- | ---: | ---: | --- | --- |
| a 40-point triple-double (rebounds and assists) and 5 steals | 2 | 2 | 2025-12-18, Luka Dončić | chosen |
| 6 other combinations over the cutoff | 64 |  | least common: 5 steals and a triple-double (points, rebounds, and assists) | over cutoff |

### Most recent 5-steal, 5-block game

A defensive combination, if the history contains one.

**Kel'el Ware** on 2026-03-05 (MIA, MIA vs. BKN, regular-season).

Line: 16 pts, 11 reb, 1 ast, 5 stl, 7 blk, 1 threes, 1 FT.

Notable: 5 steals; 7 blocks.

**Would flag.**

Claim: 5 steals and 7 blocks.

Earlier games: 6. Earlier players: 6.

Most recent earlier game: Josh Smith on 2007-01-15; 18 pts, 4 reb, 3 ast, 5 stl, 7 blk, 0 threes, 4 FT [ATL vs. BOS].

Template sentence: 6 earlier games by 6 players in this database have 5 steals and 7 blocks, most recently Josh Smith on 2007-01-15 (ATL vs. BOS).

| Combination | Earlier games | Earlier players | Most recent | Status |
| --- | ---: | ---: | --- | --- |
| 5 steals and 7 blocks | 6 | 6 | 2007-01-15, Josh Smith | chosen |
| 2 other combinations over the cutoff | 699 |  | least common: 7 blocks | over cutoff |

## What it would skip

### Most recent quadruple-double

10 or more in at least four of points, rebounds, assists, steals, and blocks.

No matching player-game in the loaded database.

### Most recent 50-point game

A modern scoring night, checked the way a live run would check it.

**Scottie Barnes** on 2026-12-07 (TOR, TOR vs. CHA, regular-season).

Line: 54 pts, 7 reb, 7 ast, 1 stl, 0 blk, 1 threes, 7 FT.

Notable: 50 points.

**Would skip.**

No combination is rare enough to flag. The rarest was "50 points" with 346 earlier games (cutoff is 25).

| Combination | Earlier games | Earlier players | Most recent | Status |
| --- | ---: | ---: | --- | --- |
| 1 other combination over the cutoff | 346 |  | least common: 50 points | over cutoff |

### Most recent plain triple-double

10–19 points, 10–14 rebounds, 10–14 assists, and nothing else notable. Expected to be ordinary.

**Josh Giddey** on 2026-12-18 (CHI, CHI @ SAS, regular-season).

Line: 13 pts, 10 reb, 10 ast, 2 stl, 0 blk, 1 threes, 0 FT.

Notable: a triple-double (points, rebounds, and assists).

**Would skip.**

No combination is rare enough to flag. The rarest was "a triple-double (points, rebounds, and assists)" with 2169 earlier games (cutoff is 25).

| Combination | Earlier games | Earlier players | Most recent | Status |
| --- | ---: | ---: | --- | --- |
| 1 other combination over the cutoff | 2,169 |  | least common: a triple-double (points, rebounds, and assists) | over cutoff |

### Most recent bare 40-point game

40–44 points with no other notable stat. A big night that may still be ordinary in the history.

**Luka Dončić** on 2026-12-18 (LAL, LAL @ MIN, regular-season).

Line: 42 pts, 8 reb, 11 ast, 1 stl, 0 blk, 6 threes, 8 FT.

Notable: 40 points.

**Would skip.**

No combination is rare enough to flag. The rarest was "40 points" with 2804 earlier games (cutoff is 25).

| Combination | Earlier games | Earlier players | Most recent | Status |
| --- | ---: | ---: | --- | --- |
| 1 other combination over the cutoff | 2,804 |  | least common: 40 points | over cutoff |

### Most recent ordinary line

A routine box score that should clear no notable threshold.

**Brandon Ingram** on 2026-12-20 (LAC, LAC vs. IND, regular-season).

Line: 22 pts, 3 reb, 2 ast, 2 stl, 1 blk, 3 threes, 3 FT.

Notable: none.

**Would skip.**

No stat on this line clears a notable threshold.

## Regenerate

```bash
python -m statigami sample
```

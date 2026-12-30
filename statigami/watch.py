"""Watch tonight's games and scan each one once, right after it ends.

    python -m statigami watch --db PATH
    python -m statigami watch --db PATH --next        stop at the first stat worth posting
    python -m statigami watch --db PATH --date 2026-12-21    replay a past night

History is loaded once and kept in memory. Finished games are written to a small
state file, so stopping and starting again never repeats one. Nights the
database does not have yet are filled in from ESPN, in memory only. Nothing is
posted and the database is never changed.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from statigami.counts import read_births
from statigami.ideas import QUIET_DAYS, WORTH, Desk, Idea, days_apart, game_ideas, idea_lines, menu, warm_up
from statigami.scan import STATS, TEXT, History, read_games, season_of, tidy

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
EASTERN = ZoneInfo("America/New_York")
TEAMS = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}
KINDS = {2: "regular-season", 3: "playoffs", 5: "play-in"}  # Preseason and all-star games are left out.
SINGLE = {
    "minutes": "min", "points": "pts", "rebounds": "reb", "assists": "ast", "turnovers": "tov", "steals": "stl",
    "blocks": "blk", "offensiveRebounds": "oreb", "plusMinus": "plus_minus",
}
SHOTS = {"fieldGoals": ("fgm", "fga"), "threePointFieldGoals": ("fg3m", None), "freeThrows": ("ftm", "fta")}
MOST_MISSING_DAYS = 45
KEEP_DAYS = 10
# A final box score that does not add up to the score yet is tried again this many times.
TRIES = 10

Fetch = Callable[[str], dict[str, Any]]


def fetch_json(url: str) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": "statigami"})
    with urllib.request.urlopen(request, timeout=20) as reply:
        return json.load(reply)


def tonight(now: datetime | None = None) -> str:
    """The night being played. Until 6 AM Eastern it is still last night."""
    now = (now or datetime.now(timezone.utc)).astimezone(EASTERN)
    return str((now - timedelta(hours=6)).date())


def games_on(day: str, fetch: Fetch) -> list[dict[str, Any]]:
    out = []
    for event in fetch(f"{ESPN}/scoreboard?dates={day.replace('-', '')}").get("events", []):
        contest = event["competitions"][0]
        kind = KINDS.get(int(event["season"]["type"]))
        if kind is None:
            continue
        notes = " ".join(str(note.get("headline", "")) for note in contest.get("notes") or [])
        if "cup" in notes.lower() and re.search(r"championship|\bfinal\b", notes, re.I):
            kind = "cup-final"  # The one Cup game that does not count in season stats.
        sides = {side["homeAway"]: side for side in contest["competitors"]}
        status = event["status"]
        out.append({
            "id": str(event["id"]), "kind": kind, "start": event["date"], "state": status["type"]["state"],
            "final": status["type"]["state"] == "post" and bool(status["type"].get("completed")),
            "over": status["type"]["state"] == "post", "period": int(status.get("period") or 0),
            "clock": str(status["type"].get("shortDetail", "")),
            "score": ", ".join(f"{code(sides[s])} {sides[s].get('score', 0)}" for s in ("away", "home")),
        })
    return out


def code(side: dict[str, Any]) -> str:
    short = str(side["team"].get("abbreviation", ""))
    return TEAMS.get(short, short)


def number(text: Any) -> float:
    try:
        return float(str(text).replace("+", ""))
    except ValueError:
        return float("nan")


def box_lines(box: dict[str, Any], game: dict[str, Any], day: str) -> tuple[pd.DataFrame, bool]:
    """One row per player who played, and whether the points add up to the score."""
    sides = {code(side): side for side in box["header"]["competitions"][0]["competitors"]}
    rows, adds_up = [], len(sides) == 2
    for team in box.get("boxscore", {}).get("players", []):
        mine = code(team)
        other = next((name for name in sides if name != mine), "")
        mark = "vs." if sides.get(mine, {}).get("homeAway") == "home" else "@"
        table = team["statistics"][0]
        points = 0.0
        for person in table["athletes"]:
            if person.get("didNotPlay") or not person.get("stats"):
                continue
            row: dict[str, Any] = {
                "player_id": -int(person["athlete"]["id"]), "player_name": person["athlete"]["displayName"],
                "team_abbreviation": mine, "game_id": f"espn-{game['id']}", "game_date": day, "season": season_of(day),
                "season_type": game["kind"], "matchup": f"{mine} {mark} {other}",
            }
            for key, value in zip(table["keys"], person["stats"]):
                if key in SINGLE:
                    row[SINGLE[key]] = number(value)
                elif key.split("Made-")[0] in SHOTS:
                    made, _, tried = str(value).partition("-")
                    names = SHOTS[key.split("Made-")[0]]
                    row[names[0]] = number(made)
                    if names[1]:
                        row[names[1]] = number(tried)
            points += row.get("pts", 0.0)
            rows.append(row)
        adds_up &= points == number(sides.get(mine, {}).get("score"))
    frame = pd.DataFrame(rows, columns=[*TEXT, *STATS])
    return frame, adds_up and len(rows) >= 10


def plain_name(name: Any) -> str:
    """Accents, dots and Jr. are written differently from source to source."""
    text = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"[^a-z ]", "", text.replace("-", " "))
    return " ".join(word for word in text.split() if word not in {"jr", "sr", "ii", "iii", "iv", "v"})


class Roster:
    """Match ESPN names to the player ids already in the history."""

    def __init__(self, frame: pd.DataFrame) -> None:
        season = pd.to_numeric(frame["season"], errors="coerce")
        recent = frame[season >= season.max() - 2].sort_values("game_date")
        last = recent.drop_duplicates("player_id", keep="last")
        self.people = [
            (plain_name(name), int(player), str(name), str(team))
            for player, name, team in zip(last["player_id"], last["player_name"], last["team_abbreviation"])
        ]
        self.unknown: set[str] = set()

    def find(self, name: str, team: str) -> tuple[int, str] | None:
        plain = plain_name(name)
        found = [item for item in self.people if item[0] == plain]
        if not found and " " in plain:  # Nic or Nicolas, on the same team.
            first, tail = plain.split(" ", 1)
            found = [
                item for item in self.people
                if item[3] == team and item[0].partition(" ")[2] == tail and item[0][:2] == first[:2]
            ]
            if len(found) != 1:
                return None
        found.sort(key=lambda item: item[3] == team)  # On a tie the later one wins.
        return (found[-1][1], found[-1][2]) if found else None

    def fill(self, frame: pd.DataFrame) -> pd.DataFrame:
        frame = frame.copy()
        for index, name, team in zip(frame.index, frame["player_name"], frame["team_abbreviation"]):
            match = self.find(name, team)
            if match is None:
                self.unknown.add(name)
            else:
                frame.loc[index, ["player_id", "player_name"]] = match
        return frame


def add_missing(frame: pd.DataFrame, before: str, fetch: Fetch, roster: Roster, say: Callable[[str], None]) -> pd.DataFrame:
    """Add nights the database does not have yet, up to the night being watched."""
    dates = frame["game_date"].astype(str).str.slice(0, 10)
    newest = date.fromisoformat(dates.max())
    end = date.fromisoformat(before) - timedelta(days=1)
    if (end - newest).days > MOST_MISSING_DAYS:
        raise ValueError(f"The database stops at {newest}. Update it first, it is too far behind to fill in.")
    # The newest night on file may have been saved before every game ended.
    day = min(newest, end)
    have = set(zip(pd.to_numeric(frame["player_id"], errors="coerce"), dates))
    parts = [frame]
    added = 0
    while day >= newest and day <= end:
        for game in games_on(str(day), fetch):
            if not game["final"]:
                continue
            lines, complete = box_lines(fetch(f"{ESPN}/summary?event={game['id']}"), game, str(day))
            lines = roster.fill(lines)
            fresh = [(int(player), str(day)) not in have for player in lines["player_id"]]
            # A few stray names on a game already on file are spelling, not new games.
            if complete and np.mean(fresh) > 0.5:
                parts.append(lines[fresh])
                added += 1
        day += timedelta(days=1)
    if added:
        say(f"The database stops at {newest}. Added {added} newer games from ESPN for tonight's scan.")
    return pd.concat(parts, ignore_index=True) if added else frame


def freeze(key: Any) -> Any:
    """Turn saved lists back into the keys the menu uses."""
    who, angle, rest = key
    return who, angle, frozenset(rest) if angle == "company" else tuple(rest)


def thaw(key: tuple) -> list[Any]:
    who, angle, rest = key
    return [who, angle, sorted(rest) if angle == "company" else list(rest)]


class Watcher:
    def __init__(
        self, frame: pd.DataFrame, day: str, state: Path, *, births: dict[int, date] | None = None, early: bool = True,
        fetch: Fetch = fetch_json, say: Callable[[str], None] = print,
    ) -> None:
        self.day, self.path, self.early, self.fetch, self.say = day, state, early, fetch, say
        self.births = births or {}
        self.state: dict[str, Any] = {"done": {}, "early": {}, "stories": []}
        if state.exists():
            saved = json.loads(state.read_text(encoding="utf-8"))
            self.state.update({part: saved[part] for part in self.state if part in saved})
        self.roster = Roster(frame)
        frame = add_missing(frame, day, fetch, self.roster, say)
        self.frame = frame[frame["game_date"].astype(str).str.slice(0, 10) < day]
        self.build()
        self.told = warm_up(self.history, self.desk, day)
        for key, told in self.state["stories"]:
            if told >= self.told.get(freeze(key), ""):
                self.told[freeze(key)] = told
        self.tries: dict[str, int] = {}
        self.games: list[dict[str, Any]] = []
        # Games finished before a restart still belong in tonight's numbers.
        for game in games_on(day, fetch) if self.state["done"] else []:
            if game["id"] in self.state["done"] and game["final"]:
                self.add(self.box(game)[0])

    def build(self) -> None:
        self.history = History(self.frame, stretches=False)
        self.desk = Desk(self.history)
        self.desk.births = self.births
        self.stale = False

    def add(self, lines: pd.DataFrame) -> None:
        self.frame = pd.concat([self.frame, lines], ignore_index=True)
        self.stale = True

    def save(self) -> None:
        oldest = str(date.fromisoformat(self.day) - timedelta(days=KEEP_DAYS))
        for part in ("done", "early"):
            self.state[part] = {key: day for key, day in self.state[part].items() if day >= oldest}
        self.state["stories"] = [[thaw(key), told] for key, told in self.told.items()]
        spare = self.path.with_suffix(".tmp")
        spare.write_text(json.dumps(self.state, indent=1), encoding="utf-8")
        spare.replace(self.path)

    def box(self, game: dict[str, Any]) -> tuple[pd.DataFrame, bool]:
        lines, adds_up = box_lines(self.fetch(f"{ESPN}/summary?event={game['id']}"), game, self.day)
        return self.roster.fill(lines), adds_up

    def poll(self) -> list[Idea]:
        """Look once. Returns the stories from every game that just ended."""
        self.games = games_on(self.day, self.fetch)
        ended: list[dict[str, Any]] = []
        found: list[Idea] = []
        for game in self.games:
            if game["id"] in self.state["done"]:
                continue
            if game["final"]:
                if self.ready(game):
                    ended.append(game)
            elif self.early and game["state"] == "in" and game["period"] >= 4:
                found += self.heads_up(game)
        return found + (self.finish(ended) if ended else [])

    def ready(self, game: dict[str, Any]) -> bool:
        """Add a finished game, once its box score matches the score."""
        lines, adds_up = self.box(game)
        tries = self.tries[game["id"]] = self.tries.get(game["id"], 0) + 1
        if adds_up:
            self.add(lines)
            return True
        if tries >= TRIES:
            self.say(f"SKIPPED {game['score']}: the box score still does not add up. Check this one by hand.")
            self.state["done"][game["id"]] = self.day
            self.save()
        return False

    def finish(self, games: list[dict[str, Any]]) -> list[Idea]:
        """Work out tonight's stories with these games counted. Each game is only ever done once."""
        self.build()
        ideas = menu(self.history, self.desk, self.day, self.told, {f"espn-{game['id']}" for game in games})
        teams = {code: game["id"] for game in games for code in re.findall(r"[A-Z]{2,3}", game["score"])}
        for game in games:
            self.show(f"FINAL {game['score']}", game, [idea for idea in ideas if teams.get(idea.team) == game["id"]])
            self.state["done"][game["id"]] = self.day
        shared = [idea for idea in ideas if idea.team not in teams]
        if shared:
            self.show("ACROSS TONIGHT'S GAMES", None, shared)
        self.save()
        return ideas

    def heads_up(self, game: dict[str, Any]) -> list[Idea]:
        """A line that is already rare, while the game is still going. Said once."""
        lines = tidy(self.box(game)[0])
        if lines.empty:
            return []
        if self.stale:
            self.build()
        stars = self.desk.watched(self.day, lines)
        new = []
        for idea in game_ideas(self.desk, self.history, lines, stars, final=False):
            key = f"{game['id']}|{idea.who}"
            told = self.told.get((idea.who, "tonight", idea.stats))
            if idea.score < WORTH or key in self.state["early"] or (told and days_apart(self.day, told) < QUIET_DAYS):
                continue
            self.state["early"][key] = self.day
            new.append(idea)
        if new:
            self.show(f"HEADS UP {game['score']} ({game['clock']}), numbers can still change", game, new)
            self.save()
        return new

    def show(self, title: str, game: dict[str, Any] | None, ideas: list[Idea]) -> None:
        out = [title if ideas else f"{title}: nothing strong enough"]
        out += [line for place, idea in enumerate(ideas, 1) for line in idea_lines(idea, place)]
        if ideas and game:
            out.append(f"      tonight's box score: https://www.espn.com/nba/boxscore/_/gameId/{game['id']}")
        self.say("\n".join(out))

    def finished(self) -> bool:
        return all(game["over"] and (game["id"] in self.state["done"] or not game["final"]) for game in self.games)

    def wait(self, every: int) -> float:
        """Seconds until the next look. Before the first tip there is nothing to see."""
        if any(game["state"] == "in" or (game["final"] and game["id"] not in self.state["done"]) for game in self.games):
            return every
        starts = [
            datetime.fromisoformat(game["start"].replace("Z", "+00:00")) for game in self.games if game["state"] == "pre"
        ]
        if not starts:
            return every
        return min(max((min(starts) - datetime.now(timezone.utc)).total_seconds(), every), 900)


def watch(
    db: Path, *, day: str | None = None, every: int = 30, early: bool = True, once: bool = False,
    stop_at_next: bool = False, state: Path | None = None, fetch: Fetch = fetch_json,
) -> int:
    def say(text: str) -> None:
        print(text, flush=True)

    replay = day is not None and day < tonight()
    day = day or tonight()
    # A replay always starts clean, and never touches what the real run remembers.
    state = state or db.with_name("watch_replay.json" if replay else "watch_state.json")
    if replay:
        state.unlink(missing_ok=True)
    say(f"Loading history for the night of {day}...")
    births = read_births(db)
    if not births:
        say("No birthdates found, so there are no age or birthday stats tonight.")
    watcher = Watcher(read_games(db), day, state, births=births, early=early and not replay, fetch=fetch, say=say)
    say(f"Ready. History has {len(watcher.history.games):,} player-games through {watcher.history.dates[-1]}.")
    trouble = 0
    while True:
        try:
            picks = watcher.poll()
            trouble = 0
        except (urllib.error.URLError, TimeoutError, ConnectionError, KeyError, IndexError, json.JSONDecodeError) as error:
            trouble += 1
            if trouble == 1 or once or replay:
                say(f"Could not read the live scores ({error}). Trying again.")
            if once or (replay and trouble > 3):
                return 1
            time.sleep(min(every * trouble, 300))
            continue
        if stop_at_next and picks:
            return 0
        if watcher.finished():
            say("Every game is done." if watcher.games else f"No games on {day}.")
            if watcher.roster.unknown:
                say(f"Not in the database by name: {', '.join(sorted(watcher.roster.unknown))}")
            return 0
        if once:
            return 0
        time.sleep(watcher.wait(every))

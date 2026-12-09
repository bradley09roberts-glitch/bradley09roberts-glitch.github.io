"""PulseScore's Betfair Sportsbook feed: Betfair Sportsbook UK player-prop prices (D-050).

A port of the working import in the hosted JavaScript Props Lab (lib/pulse-service.mjs,
pulse-events.mjs, pulse-markets.mjs, pulse-raw.mjs and public/betfair-markets.js, revision b8716eb).

Provenance and terms: PulseScore (https://pulsescore.net/betfair-sb-api) is a third-party service
that, by its own documentation, aggregates publicly available bookmaker odds; how it obtains
Betfair's prices is not established. It is used at the user's explicit choice (9 Dec 2026). Its
terms allow use in one's own models and storage but forbid redistributing the raw data: raw pages
and quote rows stay under data/ (git-ignored), and nothing here prints a price.

Design rules
* One HTTPS GET per page of a league feed (FEEDS), with X-Secret (env PULSESCORE_API_KEY, else the
  placeholder "proxy-injected": the session's network proxy puts the real key in that header),
  Accept: application/json, Accept-Encoding: gzip and User-Agent: PropsLab/1.0. The key is never
  printed, logged, stored or put in an error. Only the two league addresses (and their page and
  limit parameters) are ever requested.
* Redirects are never followed: a 3xx is an error, so the key cannot be forwarded to another host.
  401/403: the key was rejected. 429: the provider's limit; its Retry-After (at least 60 s, at most
  31 days) is recorded and no request is made before it ends. Any other non-2xx: an HTTP error.
  30 s timeout; a page larger than MAX_PAGE_BYTES (24 MB, decoded) is refused. At least 1 s
  between requests.
* Paging as the JavaScript loadLeague: page/limit/hasNextPage, the same `total` on every page, no
  event id twice, at most MAX_PAGES pages, and as many events as `total` says. Each page is one
  request against the plan.
* The request ledger (table pulse_requests): every request attempted is counted before it is made,
  so failures count too, per UTC calendar month; at the cap (env NPL_PULSE_CAP, default 500, the
  free tier) no request is made. The same key used elsewhere (the hosted app, a probe) is not seen
  here: as the JavaScript's usage baseline, env NPL_PULSE_USED_ELSEWHERE='YYYY-MM:N' adds the N
  requests already used that UTC month to the count before any reservation. Without it the cap
  holds for this project's requests only, so the provider may stop answering first.
* Every page is stored raw and immutable (source 'pulsescore', dataset 'pulsescore_betfair_sb')
  before it is parsed; the stored address is the feed's, without the key. A failed page stores no
  quote, so it cannot replace the last complete pull.
* Normalisation is the JavaScript's, rule for rule: the fixture must be a pre-match NBA or NFL
  event (live, virtual and simulated listings are declined) that has not started by the fetch
  time; player names are validated (no team, defence or "any other" runners) and the market
  heading's name must agree with the runner's and with the provider's player metadata (a heading
  shortened to an initial, e.g. N Alexander-Walker, binds only to the matching player); a canonical
  player category that contradicts the heading drops the market; full-game keys need FULL_TIME
  (FIRST_QUARTER makes a _q1 key); a main line must equal market.line; alternates keep their own
  line; an integer milestone N+ is the half-line N - 0.5 with the milestone kept; inactive markets
  and selections and invalid decimal prices are skipped; the same contract quoted at two prices at
  the same time is dropped.
* Quote rows (the quotes table, odds_api.QUOTE_COLS): source 'pulsescore_betfair_sb'
  (odds_api.PULSE_SOURCE), bookmaker betfair_sb_uk, region uk (availability verified_uk: The Odds
  API lists betfair_sb_uk in its uk region), the project's market keys (odds_api.SPORTS: NBA pts,
  reb, ast, fg3m, pra, pr, pa, ra; NFL pass_yds, pass_att, pass_cmp, rush_yds, rush_att, receptions,
  rec_yds), observed_at the fetch time, quote_time the provider's update time. Main lines only:
  the quotes table has no alternate or milestone column, and an alternate or milestone price at
  the main line would read as a second price for the same line and side; they are parsed (and
  kept in the raw pages) but not stored. Games and players are linked as The Odds API's quotes are
  (odds_api.link_quotes_nba / link_quotes).
* The pull log for Betfair is pulse_pulls + pulse_pull_quotes, not odds_pulls: odds_pulls admits
  only The Odds API's datasets (a CHECK constraint) and keys a board on one last_update per
  bookmaker-market, which this feed does not give. Every complete import is one pulse_pulls row,
  linked to every quote row it held (also rows first stored by an earlier pull), so the board of
  any pull is exact (pull_board, latest_lines). A reused row that this pull links where it was
  stored unlinked (or linked differently) gets the new link in quote_links, never a lesser one. Readers of The Odds API's boards take
  odds_api.own_quotes, so Betfair rows never enter the US consensus, the line factor or other
  rules' closing boards.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import time
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit

import pandas as pd
import requests

from .. import books, db, rawstore
from ..util import blocked_host, iso, log, parse_iso, utcnow
from . import odds_api

FEEDS = {
    "nfl": "https://api.pulsescore.net/api/betfair-sb/american-football/leagues/NFL/events",
    "nba": "https://api.pulsescore.net/api/betfair-sb/basketball/leagues/NBA/events",
}
RAW_SOURCE = "pulsescore"
DATASET = "pulsescore_betfair_sb"
QUOTE_SOURCE = odds_api.PULSE_SOURCE
BOOKMAKER = "betfair_sb_uk"
REGION = "uk"
KEY_ENV = "PULSESCORE_API_KEY"
KEY_PLACEHOLDER = "proxy-injected"
CAP_ENV = "NPL_PULSE_CAP"
DEFAULT_CAP = 500
ELSEWHERE_ENV = "NPL_PULSE_USED_ELSEWHERE"
USER_AGENT = "PropsLab/1.0"
TIMEOUT_S = 30
MAX_PAGE_BYTES = 24 * 1024 * 1024
MAX_PAGES = 24
FLOOR_S = 1.0  # at least this long between two requests
RETRY_MIN_S, RETRY_MAX_S = 60.0, 31 * 86400.0
SCOPE_NOTE = ("this project's requests, plus env NPL_PULSE_USED_ELSEWHERE: other use of the same "
              "key is not seen here")


class PulseError(RuntimeError):
    """A failed or refused import. `code` as in the JavaScript (invalid_endpoint, cap_reached,
    provider_limit, provider_redirect, key_rejected, provider_http, provider_timeout,
    provider_unavailable, response_too_large, provider_format); `stage` connect, response, read or
    validate. The message never holds the key or a price."""

    def __init__(self, code: str, message: str, status: int | None = None,
                 stage: str | None = None, upstream_status: int | None = None):
        super().__init__(message)
        self.code, self.status, self.stage = code, status, stage
        self.upstream_status = upstream_status


def _bad_feed() -> PulseError:
    return PulseError("provider_format", "PulseScore returned an incomplete or unreadable league "
                      "feed; nothing from this pull was stored as quotes.", 502, "validate")


def api_key() -> str:
    """The PulseScore key: env PULSESCORE_API_KEY, else the placeholder the session's network
    proxy replaces with the real key. Never print or store the result."""
    return (os.environ.get(KEY_ENV) or "").strip() or KEY_PLACEHOLDER


def cap() -> int:
    """This project's monthly request cap: env NPL_PULSE_CAP, default 500 (the free tier)."""
    v = os.environ.get(CAP_ENV, "").strip()
    if not v:
        return DEFAULT_CAP
    try:
        n = int(v)
    except ValueError:
        raise ValueError(f"{CAP_ENV} must be a whole number of requests, not {v!r}") from None
    if n < 0:
        raise ValueError(f"{CAP_ENV} must not be negative")
    return n


def used_elsewhere(month: str) -> int:
    """Requests made with the same key outside this project in `month` (the hosted app, a probe):
    env NPL_PULSE_USED_ELSEWHERE='YYYY-MM:N', the JavaScript's usage baseline. They count against
    the cap in that UTC month only; 0 when unset."""
    v = os.environ.get(ELSEWHERE_ENV, "").strip()
    if not v:
        return 0
    m = re.fullmatch(r"([0-9]{4}-[0-9]{2}):([0-9]{1,6})", v)
    if not m:
        raise ValueError(f"{ELSEWHERE_ENV} must be YYYY-MM:N (requests already used that UTC month "
                         f"with the same key), not {v!r}")
    return int(m.group(2)) if m.group(1) == month else 0


def _stamp(t: datetime) -> str:
    """UTC ISO time with milliseconds (the ledger's times; the 1 s floor needs sub-seconds)."""
    return t.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _month(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m")


# ----------------------------------------------------------------------------- the ledger
def usage(con: sqlite3.Connection, now: datetime | None = None) -> dict:
    """Requests attempted this UTC month against the cap, and any pause still in force."""
    now = now or utcnow()
    m = _month(now)
    here = con.execute("SELECT COUNT(*) FROM pulse_requests WHERE month = ?", (m,)).fetchone()[0]
    elsewhere = used_elsewhere(m)
    used = int(here) + elsewhere
    last = con.execute("SELECT attempted_at, outcome FROM pulse_requests ORDER BY id DESC "
                       "LIMIT 1").fetchone()
    until = con.execute("SELECT MAX(blocked_until) FROM pulse_requests").fetchone()[0]
    c = cap()
    return {"month": m, "used": used, "used_elsewhere": elsewhere, "cap": c,
            "available": max(0, c - used),
            "blocked_until": until if until and parse_iso(until) > now + timedelta(
                seconds=FLOOR_S) else None,
            "last_request_at": last[0] if last else None,
            "last_outcome": last[1] if last else None, "scope": SCOPE_NOTE}


def _reserve(con: sqlite3.Connection, sport: str, url: str, clock: Callable[[], datetime],
             sleep: Callable[[float], None]) -> int:
    """Count one request before it is made, or refuse it: a pause still in force (more than the
    1 s floor away), or the month's cap reached. Returns the ledger row id."""
    until = con.execute("SELECT MAX(blocked_until) FROM pulse_requests").fetchone()[0]
    if until:
        delay = (parse_iso(until) - clock()).total_seconds()
        if delay > FLOOR_S:
            raise PulseError("provider_limit", f"PulseScore asked for a pause until {until}; no "
                             "request was made.", 429, "reserve")
        if delay > 0:
            sleep(delay)
    c = cap()
    with db.tx(con):
        now = clock()
        m = _month(now)
        elsewhere = used_elsewhere(m)
        used = con.execute("SELECT COUNT(*) FROM pulse_requests WHERE month = ?",
                           (m,)).fetchone()[0] + elsewhere
        if used >= c:
            raise PulseError("cap_reached", f"The monthly PulseScore cap for this project is "
                             f"reached ({used} of {c} requests in {m}, {elsewhere} of them used "
                             f"elsewhere; env {CAP_ENV}, {ELSEWHERE_ENV}). No request was made.",
                             429, "reserve")
        cur = con.execute("INSERT INTO pulse_requests(month, sport, url, attempted_at) VALUES "
                          "(?, ?, ?, ?)", (m, sport, url, _stamp(now)))
        return int(cur.lastrowid)


def _finish(con: sqlite3.Connection, rid: int, status: int | None, outcome: str,
            until: datetime) -> None:
    con.execute("UPDATE pulse_requests SET status = ?, outcome = ?, blocked_until = ? WHERE id = ?",
                (status, outcome, _stamp(until), rid))


# ----------------------------------------------------------------------------- requests
def _check_endpoint(url: str) -> None:
    """Only the two league feeds, with nothing but page and limit parameters."""
    p = urlsplit(url)
    base = f"{p.scheme}://{p.netloc}{p.path}"
    ok = (base in FEEDS.values() and not p.username and not p.password and not p.fragment
          and all(k in ("page", "limit") for k, _ in parse_qsl(p.query, keep_blank_values=True))
          and not blocked_host(url))
    if not ok:
        raise PulseError("invalid_endpoint", "Unknown PulseScore league endpoint; no request was "
                         "made.", 400, "reserve")


def _retry_after(value: str | None, now: datetime) -> float:
    """Seconds to wait after a 429: Retry-After in seconds or as an HTTP date, at least 60 s and
    at most 31 days."""
    d = None
    v = (value or "").strip()
    if re.fullmatch(r"[0-9]+", v):
        d = float(v)
    elif v:
        try:
            t = parsedate_to_datetime(v)
            t = t.replace(tzinfo=UTC) if t.tzinfo is None else t
            d = (t - now).total_seconds()
        except (TypeError, ValueError, IndexError, OverflowError):
            d = None
    return min(RETRY_MAX_S, max(RETRY_MIN_S, d if d is not None and math.isfinite(d) else 0.0))


def _read(r, started: float) -> bytes:
    chunks, n = [], 0
    for chunk in r.iter_content(65536):
        n += len(chunk)
        if n > MAX_PAGE_BYTES:
            raise PulseError("response_too_large", "The PulseScore league response exceeds the "
                             f"import limit ({MAX_PAGE_BYTES:,} bytes); nothing was stored as "
                             "quotes.", 502, "read")
        if time.monotonic() - started > TIMEOUT_S:
            raise PulseError("provider_timeout", "PulseScore timed out while returning its league "
                             "feed.", 504, "read")
        chunks.append(chunk)
    return b"".join(chunks)


def _attempt(session, url: str, key: str, state: dict, clock) -> tuple[bytes, str | None]:
    started = time.monotonic()
    r = session.get(url, headers={"X-Secret": key, "Accept": "application/json",
                                  "Accept-Encoding": "gzip", "User-Agent": USER_AGENT},
                    timeout=TIMEOUT_S, allow_redirects=False, stream=True)
    try:
        status = state["status"] = int(r.status_code)
        state["stage"] = "response"
        if 300 <= status < 400:
            raise PulseError("provider_redirect", f"PulseScore redirected its league endpoint "
                             f"(HTTP {status}); the redirect was not followed and the import "
                             "stopped.", 502, "response")
        if status == 429:
            state["wait"] = _retry_after(r.headers.get("Retry-After"), clock())
            raise PulseError("provider_limit", "PulseScore has limited requests (HTTP 429); no "
                             "request is made until its Retry-After has passed.", 429, "response")
        if status in (401, 403):
            raise PulseError("key_rejected", f"PulseScore denied access to Betfair Sportsbook "
                             f"(HTTP {status}): the key was rejected.", 502, "response")
        if not 200 <= status < 300:
            raise PulseError("provider_http", f"PulseScore returned HTTP {status} for its league "
                             "feed.", 502, "response")
        state["stage"] = "read"
        body = _read(r, started)
        return body, r.headers.get("Content-Type")
    finally:
        close = getattr(r, "close", None)
        if close is not None:
            try:
                close()
            except Exception:  # noqa: BLE001 - closing a finished response must not mask the result
                pass


def _upstream(con: sqlite3.Connection, session, sport: str, url: str, key: str,
              clock: Callable[[], datetime], sleep: Callable[[float], None]
              ) -> tuple[bytes, str | None]:
    """One counted request: refused (and not counted) for an unknown address, a pause in force
    or a reached cap; otherwise counted first, then made, and its outcome and the next allowed
    time written to the ledger whatever happens. Errors carry no key and no response text."""
    _check_endpoint(url)
    rid = _reserve(con, sport, url, clock, sleep)
    state: dict = {"stage": "connect", "status": None, "wait": FLOOR_S}
    err: PulseError | None = None
    out = None
    try:
        out = _attempt(session, url, key, state, clock)
    except PulseError as e:
        err = e
    except requests.Timeout:
        err = PulseError("provider_timeout", "PulseScore timed out while returning its league "
                         "feed.", 504, state["stage"])
    except Exception:  # noqa: BLE001 - never pass on an exception text that could hold the request
        err = PulseError("provider_unavailable", "Could not connect to PulseScore." if
                         state["stage"] == "connect" else "The PulseScore response ended before "
                         "the league feed could be read.", 502, state["stage"])
    finally:
        _finish(con, rid, state["status"],
                err.code if err else "ok" if out is not None else "interrupted",
                clock() + timedelta(seconds=state["wait"]))
    if err is not None:
        err.upstream_status = state["status"]
        raise err
    return out


# ----------------------------------------------------------------------------- normalisation
_COMPETITIONS = {"nba": ("basketball", {"nba", "national basketball association"}),
                 "nfl": ("americanfootball", {"nfl", "national football league"})}
_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
                        r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})")
_EVENT_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
_A = re.ASCII | re.IGNORECASE  # JavaScript /i: ASCII case folding, ASCII \b
_JS_WS = r"[\t\n\v\f\r    -     　﻿]"
_JS_DOT = r"[^\n\r  ]"  # JavaScript's "." (no s flag)


def _num(v) -> bool:
    """A JavaScript finite number (bools are not numbers there)."""
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)


def _same(a, b) -> bool:
    """JavaScript strict equality for the values compared here (numbers, strings, null)."""
    if _num(a) and _num(b):
        return a == b
    return type(a) is type(b) and a == b


def _js_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def _cat(ch: str) -> str:
    return unicodedata.category(ch)


def _js_num_str(x) -> str:
    x = float(x)
    return str(int(x)) if x.is_integer() else repr(x)


def pulse_timestamp(value) -> str | None:
    """An ISO time with a zone, on a real calendar day, as UTC with milliseconds; else None.
    As Date.parse, an offset of 24 hours or 60 minutes or more is refused. A time whose UTC day
    falls outside years 1-9999 (year 0000, or 9999-12-31 west of UTC) is None too: the
    JavaScript keeps one, but Python's datetime cannot hold it and no fixture is dated there."""
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        return None
    if value[-1] != "Z" and (int(value[-5:-3]) > 23 or int(value[-2:]) > 59):
        return None
    try:
        return _stamp(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except (ValueError, OverflowError):  # e.g. 30 February, or out of datetime's range
        return None


def _team_name(value) -> str | None:
    if (not isinstance(value, str) or _js_len(value) > 100
            or any(_cat(c)[0] == "C" or c in "<>" for c in value)):
        return None
    return value.strip() or None


def normalize_event(raw, sport: str) -> dict | None:
    """A real, pre-match fixture of the sport's league (the explicit home and away kept): {id,
    home_team, away_team, commence_time}; None for anything else (pulse-events.mjs)."""
    comp = _COMPETITIONS.get(sport)
    if comp is None or not isinstance(raw, dict) or raw.get("live") is not False:
        return None
    if raw.get("isVirtual") is not None and raw.get("isVirtual") is not False:
        return None
    fmt = raw.get("format")
    if isinstance(fmt, dict) and fmt.get("kind") in ("esports", "simulated"):
        return None
    s, league = raw.get("sport"), raw.get("league")
    if not isinstance(s, str) or re.sub(r"[ _-]", "", s.lower()) != comp[0]:
        return None
    if not isinstance(league, str) or league.strip().lower() not in comp[1]:
        return None
    eid = raw.get("eventId")
    if not isinstance(eid, str) or not _EVENT_ID.fullmatch(eid):
        return None
    home, away = _team_name(raw.get("home")), _team_name(raw.get("away"))
    if not home or not away or home.lower() == away.lower():
        return None
    start = pulse_timestamp(raw.get("startTime"))
    if not start:
        return None
    return {"id": eid, "home_team": home, "away_team": away, "commence_time": start}


def _catalog(totals, binaries, alternates, methods=()) -> dict[str, str]:
    """public/betfair-markets.js: market key -> shape."""
    out = {f"player_{n}": "total" for n in totals}
    out |= {f"player_{n}": "binary" for n in binaries}
    out |= {f"player_{n}": "method" for n in methods}
    out |= {f"player_{n}_alternate": "total" for n in alternates}
    return out


_SHAPES = {
    "nba": _catalog(
        ["points", "points_q1", "rebounds", "rebounds_q1", "assists", "assists_q1", "threes",
         "blocks", "steals", "blocks_steals", "turnovers", "points_rebounds_assists",
         "points_rebounds", "points_assists", "rebounds_assists", "field_goals", "frees_made",
         "frees_attempts"],
        ["first_basket", "first_team_basket", "double_double", "triple_double"],
        ["points", "rebounds", "assists", "blocks", "steals", "turnovers", "threes",
         "points_assists", "points_rebounds", "rebounds_assists", "points_rebounds_assists"],
        ["method_of_first_basket"]),
    "nfl": _catalog(
        ["assists", "defensive_interceptions", "field_goals", "kicking_points", "pass_attempts",
         "pass_completions", "pass_interceptions", "pass_longest_completion", "pass_rush_yds",
         "pass_rush_reception_tds", "pass_rush_reception_yds", "pass_tds", "pass_yds",
         "pass_yds_q1", "pats", "receptions", "reception_longest", "reception_tds",
         "reception_yds", "rush_attempts", "rush_longest", "rush_reception_tds",
         "rush_reception_yds", "rush_tds", "rush_yds", "sacks", "solo_tackles",
         "tackles_assists", "tds_over", "tds"],
        ["1st_td", "anytime_td", "last_td"],
        ["assists", "field_goals", "kicking_points", "pass_attempts", "pass_completions",
         "pass_interceptions", "pass_longest_completion", "pass_rush_yds",
         "pass_rush_reception_tds", "pass_rush_reception_yds", "pass_tds", "pass_yds", "pats",
         "receptions", "reception_longest", "reception_tds", "reception_yds", "rush_attempts",
         "rush_longest", "rush_reception_tds", "rush_reception_yds", "rush_tds", "rush_yds",
         "sacks", "solo_tackles", "tackles_assists"]),
}


def _shape(sport: str, key: str) -> str | None:
    return _SHAPES.get(sport, {}).get(key)


# The complete bookmaker label is matched, so a team, drive or period prop cannot inherit a
# full-game player projection through a shared stat word.
_STATS = {
    "nba": {"Points": "points", "Rebounds": "rebounds", "Assists": "assists",
            "Threes": "threes", "Made Threes": "threes", "Steals": "steals", "Blocks": "blocks",
            "Pts + Ast": "points_assists", "Pts + Reb": "points_rebounds",
            "Reb + Ast": "rebounds_assists", "Pts + Reb + Ast": "points_rebounds_assists",
            "Turnovers": "turnovers"},
    "nfl": {"Passing Yds": "pass_yds", "Receiving Yds": "reception_yds",
            "Rushing Yds": "rush_yds", "Pass Attempts": "pass_attempts",
            "Pass Completions": "pass_completions", "Rush Attempts": "rush_attempts",
            "Passing TDs": "pass_tds", "Total Receptions": "receptions",
            "Receptions": "receptions", "Passing + Rushing Yds": "pass_rush_yds",
            "Rushing + Receiving Yds": "rush_reception_yds",
            "Longest Reception": "reception_longest", "Longest Rush": "rush_longest"},
}
_BINARY = {
    "nba": {"First Basket": "first_basket", "First Team Basket Scorer": "first_team_basket",
            "To Record A Double Double": "double_double",
            "To Record A Triple Double": "triple_double"},
    "nfl": {"1st Touchdown Scorer": "1st_td", "Last Touchdown Scorer": "last_td",
            "Anytime Touchdown Scorer": "anytime_td"},
}
MAX_MARKETS, MAX_SELECTIONS, MAX_OUTCOMES = 2500, 250, 8000
_BAD_NAME = re.compile(
    r"\b(?:and|or|either|both|any|team|no (?:player|touchdown|basket|scorer)|defen[sc]e|dst|"
    r"special teams|neither|field|draw|tie|other|none|over|under|yes|no|home|away|touchdown|"
    r"scorer|player)\b", _A)
_NAMED_TOTAL = re.compile(r"(.+?) - (?:(1st Qtr) )?(?:(Alt) )?(.+)")
_TOTAL_RUNNER = re.compile(r"(?:(.+) )?(Over|Under)(?: (-?[0-9]+(?:\.[0-9]+)?))?", _A)
_MILESTONE_RUNNER = re.compile(r"(.+) ([0-9]+)\+ (Yards|Receptions|Passing Touchdowns)", _A)
_METHOD = re.compile(r"(.+) - (Layup|Free Throw|Three Point Field Goal|Dunk|Other)", _A)
_NBA_GROUP = re.compile(r"(?:(1st Quarter) - )?(?:To (?:Score|Record) )?([0-9]+)\+ "
                        r"(Points|Rebounds|Assists|Reb \+ Ast|Made Threes|Blocks|Steals)")
_NFL_COUNT = re.compile(r"To Score ([0-9]+)\+ Touchdowns")
_NFL_LONGEST = re.compile(r"Player To Record a ([0-9]+)\+ yard reception", _A)


def _text(value) -> str:
    if (not isinstance(value, str) or _js_len(value) > 200
            or any(_cat(c) in ("Cc", "Cf") for c in value)):
        return ""
    return re.sub(r"\s+", " ", value.strip())


def _letters_only(name: str, extra: str) -> bool:
    return (bool(name) and _cat(name[0])[0] == "L"
            and all(_cat(c)[0] in "LM" or c in extra for c in name[1:]))


def player_name(value, event: dict) -> str | None:
    """A runner or heading that names one player (pulse-markets.mjs playerName)."""
    name = _text(value)
    if not name or not _letters_only(name, " .'’-") or _BAD_NAME.search(name):
        return None
    if any(_text(t).lower() == name.lower() for t in (event.get("home"), event.get("away"))):
        return None
    return name


def _decimal(v):
    return v if _num(v) and 1 < v <= 1_000_000 else None


def _milestone(name: str, threshold: int, price) -> dict | None:
    """An integer total of N+ wins on N: the half-line N - 0.5, the milestone kept."""
    if not 0 < threshold <= 10000:
        return None
    return {"name": "Over", "description": name, "point": threshold - 0.5,
            "milestone": threshold, "price": price}


def _norm(s: str) -> str:
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if _cat(c)[0] != "M").lower()
    return "".join(c for c in s if _cat(c)[0] == "L")


def matching_name(heading: str, person: str) -> bool:
    """The heading names this person, also when the feed shortens only the heading's first name
    to an initial (N Alexander-Walker)."""
    if _norm(heading) == _norm(person):
        return True
    if not heading or _cat(heading[0])[0] != "L":
        return False
    rest = heading[1:]
    rest = rest[1:] if rest.startswith(".") else rest
    if not rest.startswith(" ") or len(rest) < 2 or "\n" in rest:
        return False
    return (person.lower().startswith(heading[0].lower())
            and _norm(rest[1:]) == _norm(" ".join(person.split(" ")[1:])))


def _period_stat(sport: str, stat: str, period, raw_quarter: bool,
                 alternate: bool = False) -> str | None:
    if period not in ("FULL_TIME", "FIRST_QUARTER"):
        return None
    stem = f"player_{stat}"
    if period == "FIRST_QUARTER" or raw_quarter:
        key = f"{stem}_q1"
    elif alternate and _shape(sport, f"{stem}_alternate"):
        key = f"{stem}_alternate"
    else:
        key = stem
    return key if _shape(sport, key) else None


def _named_total(market: dict, sport: str, heading: str, event: dict):
    m = _NAMED_TOTAL.fullmatch(heading)
    if not m:
        return None
    header, quarter, alt, label = m.groups()
    stat = _STATS[sport].get(label)
    if not stat or not player_name(header, event):
        return None
    key = _period_stat(sport, stat, market.get("period"), bool(quarter), bool(alt))
    if not key:
        return None
    # an explicitly contradictory canonical player category cannot identify a bet
    canonical = market.get("canonicalMarket")
    want = "PLAYER_" + ("THREES_MADE" if stat == "threes" else stat.upper())
    if canonical != "OTHER" and canonical != want:
        return None
    info = market.get("moreInfo")
    meta = info.get("player") if isinstance(info, dict) else None
    if meta is not None and (not player_name(meta, event) or not matching_name(header, meta)):
        return None

    def read(s: dict, price):
        runner = _text(s.get("rawName"))
        total = _TOTAL_RUNNER.fullmatch(runner)
        mile = _MILESTONE_RUNNER.fullmatch(runner)
        named = next((v for v in (total and total.group(1), mile and mile.group(1), meta, header)
                      if v is not None), None)  # JavaScript's ?? chain
        player = player_name(named, event)
        if (not player or not matching_name(header, player)
                or (meta and _norm(meta) != _norm(player))):
            return None
        line = s.get("line")
        if mile and alt:
            unit = ("yards" if stat.endswith("_yds") else "receptions" if stat == "receptions"
                    else "passing touchdowns" if stat == "pass_tds" else None)
            n = int(mile.group(2))
            if (mile.group(3).lower() != unit or (line is not None and not _same(line, n))
                    or s.get("canonicalOutcome") != "OTHER"):
                return None
            return _milestone(player, n, price)
        if not total:
            return None
        side = "Over" if total.group(2).lower() == "over" else "Under"
        co = s.get("canonicalOutcome")
        if co != "OTHER" and co != side.upper():
            return None
        explicit = None if total.group(3) is None else float(total.group(3))
        # on NBA alternate ladders market.line is the first runner's line: an alternate runner
        # never defaults to it
        point = (line if line is not None else explicit if explicit is not None
                 else (market.get("line") if not alt else None))
        mline = market.get("line")
        if (not _num(point) or abs(point) > 10000 or (explicit is not None and explicit != point)
                or (not alt and mline is not None and not _same(mline, point))):
            return None
        return {"name": side, "description": player, "point": point, "price": price}

    return key, read


def _group_market(m: dict, sport: str, heading: str, event: dict):
    if m.get("period") not in ("FULL_TIME", "FIRST_QUARTER") or m.get("canonicalMarket") != "OTHER":
        return None
    full = m.get("period") == "FULL_TIME"
    if full and heading in _BINARY[sport]:
        def read_binary(s: dict, price):
            who = player_name(s.get("rawName"), event)
            ok = who and s.get("canonicalOutcome") == "OTHER"
            return {"name": "Yes", "description": who, "price": price} if ok else None

        return f"player_{_BINARY[sport][heading]}", read_binary
    if full and sport == "nba" and heading == "Method of First Basket":
        def read_method(s: dict, price):
            parts = _METHOD.fullmatch(_text(s.get("rawName")))
            who = parts and player_name(parts.group(1), event)
            ok = who and s.get("canonicalOutcome") == "OTHER"
            return {"name": parts.group(2), "description": who, "price": price} if ok else None

        return "player_method_of_first_basket", read_method
    quarter = False
    if sport == "nba":
        g = _NBA_GROUP.fullmatch(heading)
        if not g:
            return None
        quarter, threshold, stat = bool(g.group(1)), int(g.group(2)), _STATS["nba"][g.group(3)]
    else:
        count, longest = _NFL_COUNT.fullmatch(heading), _NFL_LONGEST.fullmatch(heading)
        if not count and not longest and heading != "Player to record an interception":
            return None
        threshold = int(count.group(1)) if count else int(longest.group(1)) if longest else 1
        stat = ("tds_over" if count else "reception_longest" if longest
                else "defensive_interceptions")
    key = _period_stat(sport, stat, m.get("period"), quarter, True)
    if not key or (m.get("line") is not None and not _same(m.get("line"), threshold)):
        return None

    def read_group(s: dict, price):
        who = player_name(s.get("rawName"), event)
        if (not who or s.get("canonicalOutcome") != "OTHER"
                or (s.get("line") is not None and not _same(s.get("line"), threshold))):
            return None
        return _milestone(who, threshold, price)

    return key, read_group


def _record_offer(offers: dict, key: str, outcome: dict, at: str | None) -> None:
    """Equivalent thresholds can have distinct regular and milestone listings at different
    prices: both contracts are kept. Competing same-time prices for the identical contract are
    ambiguous and are dropped; a later time replaces an earlier one."""
    oid = (key, outcome["description"], outcome["name"], outcome.get("point"),
           outcome.get("milestone"))
    old = offers.get(oid)
    if old is None and len(offers) >= MAX_OUTCOMES:
        return
    if old is None or (at or "") > (old["time"] or ""):
        offers[oid] = {"key": key, "outcome": outcome, "time": at}
    elif at == old["time"] and (old["outcome"] is None or old["outcome"]["price"] != outcome["price"]):
        old["outcome"] = None


def normalize_markets(event, sport: str) -> list[dict]:
    """The event's offers as groups {key, last_update, outcomes} (pulse-markets.mjs
    normalizePulseMarkets), the catalogue's markets first, then pulse_player_special groups."""
    if not normalize_event(event, sport) or not isinstance(event.get("markets"), list):
        return []
    consumed: set[int] = set()
    offers: dict = {}
    event_time = pulse_timestamp(event.get("updatedAt"))
    for market in event["markets"][:MAX_MARKETS]:
        if (not isinstance(market, dict) or market.get("isActive") is not True
                or not isinstance(market.get("selections"), list)):
            continue
        heading = _text(market.get("rawName"))
        spec = _named_total(market, sport, heading, event) or _group_market(
            market, sport, heading, event)
        if not spec:
            continue
        key, read = spec
        consumed.add(id(market))
        market_time = pulse_timestamp(market.get("updatedAt")) or event_time
        for s in market["selections"][:MAX_SELECTIONS]:
            if not isinstance(s, dict) or s.get("isActive") is not True:
                continue
            price = _decimal(s.get("odds"))
            if price is None:
                continue
            outcome = read(s, price)
            if outcome:
                _record_offer(offers, key, outcome,
                              pulse_timestamp(s.get("updatedAt")) or market_time)
    groups: dict = {}
    for o in offers.values():
        if o["outcome"] is None:
            continue
        g = groups.setdefault((o["key"], o["time"]), {"key": o["key"], "last_update": o["time"],
                                                     "outcomes": []})
        g["outcomes"].append(o["outcome"])
    return list(groups.values()) + normalize_raw_markets(event, sport, consumed)


# pulse-raw.mjs: individual propositions outside the catalogue, with the sportsbook's wording
RAW_LIMIT = 4500
_D = _JS_DOT
_NFL_LIST = re.compile(
    r"(?:Most (?:Passing|Receiving|Rushing) Yards|Player To Record (?:a [0-9]+\+ yard reception|"
    r"a sack|an interception)|Defensive Player Any Time Touchdown Scorer|Player Alternate Sacks|"
    r"Anytime (?:1st|2nd) Half TD Scorer)", _A)
_NBA_LIST = re.compile(r"Player To Score [0-9]+\+ Points In Each Quarter", _A)
_NFL_STAT = re.compile(
    r"(?:(?:1st|2nd|3rd|4th) (?:Qtr|Quarter|Half) (?:Alt )?(?:Passing(?: \+ Rushing)?|"
    r"Rushing(?: \+ Receiving)?|Receiving) (?:Yds|Yards)|Interceptions?|Longest Pass)", _A)
_NBA_STAT = re.compile(
    r"(?:1st|2nd|3rd|4th) (?:Qtr|Quarter|Half) (?:Alt )?(?:Points|Rebounds|Assists|Made Threes|"
    r"Blocks|Steals|Pts \+ (?:Reb|Ast)(?: \+ Ast)?|Reb \+ Ast)", _A)
_RAW_BAD = re.compile(r"\b(?:and|or|either|both|any|other|no|none|team|defense|defence|dst|"
                      r"special|touchdown|tie|draw|field|over|under)\b", _A)
_SCOPED = re.compile(r"\b(?:Qtr|Quarter|Half|Drive)\b", _A)
_TEAM_TD = re.compile(rf"1st ({_D}+) TD Scorer", _A)
_DRIVE_CATCH = re.compile(rf"({_D}+) Drive [0-9]+{_JS_WS}*- Player to Catch a Pass", _A)
_DRIVE_TD = re.compile(rf"({_D}+) (?:1st|2nd|3rd|4th) Drive - To Score a TD", _A)
_DRIVE_YDS = re.compile(rf"({_D}+?) Drive [0-9]+ (?:Receiving|Passing|Rushing) Yds ({_D}+)", _A)
_RAW_NAMED = re.compile(rf"({_D}+?) - ({_D}+)")
_LIST_SUFFIX = re.compile(r" [0-9]+(?:\.[0-9]+)?\+(?: Sacks)?\Z", _A)
_YARDS_SUFFIX = re.compile(r"[0-9]+(?:\.[0-9]+)?\+ (?:Yards|Passing Yards|Receiving Yards|"
                           r"Rushing Yards)", _A)
_RAW_TOTAL = re.compile(r"(Over|Under)(?: (-?[0-9]+(?:\.[0-9]+)?))?", _A)


def _bounded(value, n: int) -> bool:
    return (isinstance(value, str) and _js_len(value) <= n and bool(value.strip())
            and not any(_cat(c)[0] == "C" or c in "<>" for c in value))


def _person(name: str) -> bool:
    parts = name.split(" ")
    return 2 <= len(parts) <= 6 and all(
        p and _cat(p[0])[0] in "LM" and all(_cat(c)[0] in "LM" or c in ".'’-" for c in p[1:])
        for p in parts)


def _team_label(name: str, event: dict) -> bool:
    nick = name.split(" ")[-1].lower()
    return any(isinstance(t, str) and t.lower().endswith(" " + nick)
               for t in (event.get("home"), event.get("away")))


def _raw_player(name: str, event: dict) -> str | None:
    if not _person(name) or _RAW_BAD.search(name):
        return None
    return None if _team_label(name, event) else name


def _raw_type(label: str, sport: str, event: dict) -> dict | None:
    if (_NBA_LIST if sport == "nba" else _NFL_LIST).fullmatch(label):
        return {"list": True}
    if sport == "nfl":
        team = next((m.group(1) for m in (_TEAM_TD.fullmatch(label), _DRIVE_CATCH.fullmatch(label),
                                          _DRIVE_TD.fullmatch(label)) if m), None)
        if team and _team_label(team, event):
            return {"list": True}
        drive = _DRIVE_YDS.fullmatch(label)
        if drive and _team_label(drive.group(2), event) and _raw_player(drive.group(1), event):
            return {"player": drive.group(1)}
    named = _RAW_NAMED.fullmatch(label)
    if (named and (_NBA_STAT if sport == "nba" else _NFL_STAT).fullmatch(named.group(2))
            and _raw_player(named.group(1), event)):
        return {"player": named.group(1)}
    return None


def _raw_runner(s, market: dict, kind: dict, event: dict) -> dict | None:
    if (not isinstance(s, dict) or s.get("isActive") is not True
            or not _bounded(s.get("rawName"), 160) or not _num(s.get("odds")) or s["odds"] <= 1):
        return None
    runner = s["rawName"].strip()
    base = {"name": runner, "price": s["odds"], "market_label": market["rawName"]}
    if kind.get("list"):
        # Betfair sometimes lists individual thresholds beside the unqualified player names
        name = _LIST_SUFFIX.sub("", runner, count=1)
        return {**base, "description": name} if _raw_player(name, event) else None
    player = kind["player"]
    if not runner.lower().startswith(player.lower() + " "):
        return None
    suffix = runner[len(player) + 1:]
    if _YARDS_SUFFIX.fullmatch(suffix):
        return {**base, "description": player}
    total = _RAW_TOTAL.fullmatch(suffix)
    if not total:
        return None
    native = s.get("line") if s.get("line") is not None else market.get("line")
    embedded = None if total.group(2) is None else float(total.group(2))
    line = native if native is not None else embedded
    if not _num(line) or abs(line) > 10000 or (embedded is not None and line != embedded):
        return None
    name = runner + " " + _js_num_str(line) if embedded is None else runner
    return {**base, "name": name, "description": player, "point": line}


def normalize_raw_markets(event, sport: str, consumed: set[int] | None = None) -> list[dict]:
    """Individual player propositions outside the catalogue, under key pulse_player_special with
    the bookmaker's own labels (pulse-raw.mjs). Never stored as quotes."""
    consumed = consumed or set()
    if sport not in ("nfl", "nba") or not isinstance(event, dict) or not isinstance(
            event.get("markets"), list):
        return []
    groups: dict = {}
    seen: set = set()
    observed = pulse_timestamp(event.get("updatedAt"))
    for market in event["markets"][:3000]:
        if (not isinstance(market, dict) or market.get("isActive") is not True
                or id(market) in consumed or not _bounded(market.get("rawName"), 180)
                or not isinstance(market.get("selections"), list)):
            continue
        # a partial-period tag needs a scope in the displayed heading
        period = market.get("period")
        if period and period != "FULL_TIME" and not _SCOPED.search(market["rawName"]):
            continue
        kind = _raw_type(market["rawName"], sport, event)
        if not kind:
            continue
        last = pulse_timestamp(market.get("updatedAt")) or observed
        for s in market["selections"][:500]:
            out = _raw_runner(s, market, kind, event)
            if not out:
                continue
            oid = (out["market_label"], out["name"])
            if oid in seen:
                continue
            seen.add(oid)
            groups.setdefault(last, {"key": "pulse_player_special", "last_update": last,
                                     "outcomes": []})["outcomes"].append(out)
            if len(seen) >= RAW_LIMIT:
                return list(groups.values())
    return list(groups.values())


# ----------------------------------------------------------------------------- the league feed
def _safe_int(v) -> bool:
    return (_num(v) and float(v).is_integer() and abs(v) <= 2 ** 53 - 1)


def _falsy(v) -> bool:
    """JavaScript falsiness of a JSON value."""
    return v is None or v is False or v == "" or (_num(v) and v == 0)


def _seen_key(v):
    if isinstance(v, bool):
        return ("bool", v)
    if _num(v):
        return ("num", float(v))
    if isinstance(v, str):
        return ("str", v)
    return ("obj", id(v))


def _no_constant(name: str):
    """JSON.parse knows no NaN, Infinity or -Infinity: a page holding one is unreadable."""
    raise ValueError(f"not JSON: {name}")


def parse_page(body: bytes):
    """A page read as the JavaScript reads it: TextDecoder (UTF-8, a leading byte-order mark
    dropped, an invalid byte replaced by U+FFFD rather than refusing the page), then JSON.parse
    (no NaN or Infinity). Raises ValueError for anything JSON.parse refuses."""
    return json.loads(body.decode("utf-8-sig", errors="replace"), parse_constant=_no_constant)


def snapshot(raw: dict, sport: str, fetched: datetime) -> dict | None:
    """One fixture of a league page: None unless a pre-match event of the sport that has not
    started by the fetch time; its markets must be a list."""
    event = normalize_event(raw, sport)
    if not event or parse_iso(event["commence_time"]) <= fetched:
        return None
    if not isinstance(raw.get("markets"), list):
        raise _bad_feed()
    return {**event, "groups": normalize_markets(raw, sport)}


def load_league(con: sqlite3.Connection, sport: str, *, session=None,
                clock: Callable[[], datetime] | None = None,
                sleep: Callable[[float], None] | None = None) -> dict:
    """Every page of a league feed, each one request (counted) and stored raw before it is read;
    the paging rules of the JavaScript loadLeague. Returns the pre-game fixtures with their
    normalised offers and the raw_files id of their page."""
    if sport not in FEEDS:
        raise PulseError("invalid_sport", "Choose nba or nfl.", 400, "reserve")
    clock, sleep = clock or utcnow, sleep or time.sleep
    key = api_key()
    own = session is None
    session = session or requests.Session()
    fetched = clock()
    fetched_at = iso(fetched)
    seen: set = set()
    events: list[dict] = []
    raw_ids: list[int] = []
    page, limit, expected = 1, None, None
    try:
        while True:
            url = FEEDS[sport] if page == 1 else (
                f"{FEEDS[sport]}?{urlencode({'page': page, 'limit': limit})}")
            body, ctype = _upstream(con, session, sport, url, key, clock, sleep)
            stored = rawstore.store(con, source=RAW_SOURCE, dataset=DATASET,
                                    part=f"{sport}:{fetched_at}:p{page}", url=url, content=body,
                                    filename=f"betfair_sb_{sport}_p{page}.json",
                                    content_type=ctype, retrieved_at=iso(clock()))
            raw_ids.append(stored.id)
            try:
                data = parse_page(body)
            except ValueError:
                raise _bad_feed() from None
            if (not isinstance(data, dict) or not isinstance(data.get("events"), list)
                    or not _safe_int(data.get("total")) or data["total"] < 0
                    or (expected is not None and data["total"] != expected)
                    or ("page" in data and not (_safe_int(data["page"]) and data["page"] == page))):
                raise _bad_feed()
            expected = data["total"]
            for raw in data["events"]:
                eid = raw.get("eventId") if isinstance(raw, dict) else None
                k = _seen_key(eid)
                if not isinstance(raw, dict) or _falsy(eid) or k in seen:
                    raise _bad_feed()
                seen.add(k)
                item = snapshot(raw, sport, fetched)
                if item:
                    events.append({**item, "raw_id": stored.id})
            if data.get("hasNextPage") is not True:
                break
            if (not data["events"] or not _safe_int(data.get("limit")) or data["limit"] < 1
                    or page >= MAX_PAGES):
                raise _bad_feed()
            limit, page = int(data["limit"]), page + 1
    finally:
        if own:
            session.close()
    if len(seen) != expected:
        raise _bad_feed()
    return {"sport": sport, "fetched_at": fetched_at, "requests": page, "listed": len(seen),
            "events": events, "raw_ids": raw_ids}


# ----------------------------------------------------------------------------- quote rows
def quote_rows(item: dict, sport: str, observed_at: str) -> list[dict]:
    """A fixture's offers in the project's markets as quote rows (odds_api.parse_event_odds'
    shape, plus `milestone`); `alternate` marks alternate and milestone lines."""
    mmap = odds_api.SPORTS[sport][1]
    out = []
    for g in item["groups"]:
        if g["key"] not in mmap:
            continue
        ours, alt = mmap[g["key"]]
        for o in g["outcomes"]:
            sel = {"Over": "over", "Under": "under"}.get(o["name"])
            if sel is None:
                continue
            out.append({"source": QUOTE_SOURCE, "bookmaker": BOOKMAKER, "bookmaker_region": REGION,
                        "availability": odds_api.availability(BOOKMAKER, REGION),
                        "provider_event_id": item["id"], "home_team": item["home_team"],
                        "away_team": item["away_team"], "commence_time": item["commence_time"],
                        "player_name_raw": o["description"], "market": ours, "alternate": alt,
                        "milestone": o.get("milestone"), "line": float(o["point"]),
                        "selection": sel, "decimal_price": float(o["price"]),
                        "quote_time": g["last_update"], "observed_at": observed_at})
    return out


def _link(rows: list[dict], con: sqlite3.Connection, sport: str, lake_dir=None
          ) -> tuple[pd.DataFrame, str | None]:
    """Games and players linked exactly as The Odds API's quotes are; without a schedule or lake
    the rows are kept unlinked (they can never be flagged) and the reason is returned."""
    try:
        q = (odds_api.link_quotes_nba(rows, con) if sport == "nba"
             else odds_api.link_quotes(rows, lake_dir))
        return q, None
    except Exception as e:  # noqa: BLE001 - no stored schedule or lake: stored unlinked
        log.warning("npl pulse: linking unavailable (%s); quotes stored unlinked", type(e).__name__)
        return pd.DataFrame(rows).assign(game_id=None, player_id=None,
                                         link_method="UNLINKED (linking unavailable)"), (
            f"{type(e).__name__}: no schedule or roster to link against")


_KEY_SQL = ("SELECT id FROM quotes WHERE source = ? AND bookmaker = ? AND provider_event_id = ? "
            "AND player_name_raw = ? AND market = ? AND line IS ? AND selection = ? AND "
            "quote_time IS ? AND decimal_price = ? ORDER BY id DESC LIMIT 1")
_KEY_COLS = ["source", "bookmaker", "provider_event_id", "player_name_raw", "market", "line",
             "selection", "quote_time", "decimal_price"]


def _py(v):
    if v is None or (isinstance(v, float) and v != v):
        return None
    return v.item() if hasattr(v, "item") else v


# a pull's quote rows with their effective links: the newest quote_links row, else the row's own
_PULL_LINKS_SQL = (
    "SELECT q.id, q.provider_event_id, q.player_name_raw, "
    "CASE WHEN l.id IS NULL THEN q.game_id ELSE l.game_id END, "
    "CASE WHEN l.id IS NULL THEN q.player_id ELSE l.player_id END "
    "FROM pulse_pull_quotes pq JOIN quotes q ON q.id = pq.quote_id "
    "LEFT JOIN (SELECT quote_id, MAX(id) AS lid FROM quote_links GROUP BY quote_id) m "
    "ON m.quote_id = q.id LEFT JOIN quote_links l ON l.id = m.lid WHERE pq.pull_id = ?")


def _ids(game_id, player_id) -> tuple[str | None, str | None]:
    return tuple(None if v is None or pd.isna(v) else str(_py(v)) for v in (game_id, player_id))


def _relink(con: sqlite3.Connection, pid: int, fresh: dict, linked_at: str) -> int:
    """A quote row first stored by an earlier pull keeps the ids it was stored with (INSERT OR
    IGNORE; game and player are not part of the row's key). Where this pull links one of its
    rows differently, the new link is appended to quote_links (as odds_api.relink_raw does), so
    it supersedes the old one on every board; never when it links less (an unlinked pull, or a
    name that no longer links, does not undo a working link)."""
    n = 0
    for qid, _, _, gid, pl in con.execute(_PULL_LINKS_SQL, (pid,)).fetchall():
        new = fresh.get(qid)
        if new is None:
            continue
        old, ids = _ids(gid, pl), new[:2]
        if ids != old and sum(v is not None for v in ids) >= sum(v is not None for v in old):
            con.execute("INSERT INTO quote_links(quote_id, game_id, player_id, link_method, "
                        "linked_at) VALUES (?, ?, ?, ?, ?)", (qid, *ids, new[2], linked_at))
            n += 1
    return n


def import_league(con: sqlite3.Connection, sport: str = "nba", *, session=None,
                  clock: Callable[[], datetime] | None = None,
                  sleep: Callable[[float], None] | None = None, kind: str = "pull",
                  lake_dir=None) -> dict:
    """One complete Betfair Sportsbook pull of a league: fetched (load_league), parsed, linked and
    stored as quotes, logged in pulse_pulls with every quote row it held, all in one transaction.
    A row an earlier pull stored with other (or no) links gets this pull's link in quote_links
    (_relink). Returns counts only (never a price); the link counts are those of the rows as
    stored, which the boards read."""
    clock = clock or utcnow
    league = load_league(con, sport, session=session, clock=clock, sleep=sleep)
    rows = [{**r, "raw_id": ev["raw_id"]} for ev in league["events"]
            for r in quote_rows(ev, sport, league["fetched_at"])]
    main = [r for r in rows if not r["alternate"]]
    q, link_error = _link(main, con, sport, lake_dir) if main else (pd.DataFrame(), None)
    stored, ids, fresh = 0, [], {}
    with db.tx(con):
        pid = int(con.execute(
            "INSERT INTO pulse_pulls(sport, kind, fetched_at, requests, events_listed, events, "
            "raw_ids) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sport, kind, league["fetched_at"], league["requests"], league["listed"],
             len(league["events"]), json.dumps(league["raw_ids"]))).lastrowid)
        for rid, part in (q.groupby("raw_id", sort=False) if len(q) else []):
            stored += odds_api._insert_quotes(con, part, int(rid))
            for r, g, pl, how in zip(part[_KEY_COLS].itertuples(index=False), part.game_id,
                                     part.player_id, part.link_method, strict=True):
                got = con.execute(_KEY_SQL, [_py(v) for v in r]).fetchone()
                if got:
                    ids.append(int(got[0]))
                    fresh[int(got[0])] = (*_ids(g, pl), str(how))
        con.executemany("INSERT OR IGNORE INTO pulse_pull_quotes(pull_id, quote_id) VALUES (?, ?)",
                        [(pid, i) for i in dict.fromkeys(ids)])
        relinked = _relink(con, pid, fresh, iso(clock())) if link_error is None else 0
        # the summary is the board as stored: the pull's rows with their effective links
        held = pd.DataFrame(con.execute(_PULL_LINKS_SQL, (pid,)).fetchall(),
                            columns=["id", "provider_event_id", "player_name_raw", "game_id",
                                     "player_id"])
    linked = int(held.player_id.notna().sum())
    return {"sport": sport, "kind": kind, "pull_id": pid, "fetched_at": league["fetched_at"],
            "requests": league["requests"], "events_listed": league["listed"],
            "events": len(league["events"]),
            "markets": len({(r["provider_event_id"], r["player_name_raw"], r["market"])
                            for r in main}),
            "quotes": len(q), "stored": stored, "in_pull": len(held), "relinked": relinked,
            "linked_players": linked,
            "linked_share": round(linked / len(held), 3) if len(held) else None,
            "games_priced": int(held.provider_event_id.nunique()),
            "games_linked": int(held.loc[held.game_id.notna(), "provider_event_id"].nunique()),
            "alternates_not_stored": len(rows) - len(main),
            "unlinked_names": sorted({str(n) for n in held.loc[held.player_id.isna(),
                                                               "player_name_raw"]})[:20],
            "linking_error": link_error, "usage": usage(con, clock())}


# ----------------------------------------------------------------------------- boards
BOARD_COLS = ["pull_id", "sport", "pulled_at", "quote_id", "game_id", "player_id", "market",
              "line", "selection", "decimal_price", "bookmaker", "provider_event_id",
              "player_name_raw", "quote_time"]


def pull_board(con: sqlite3.Connection, sport: str | None = None) -> pd.DataFrame:
    """Every pull's Betfair Sportsbook quote rows: one row per pull and quote, with the pull's
    time (pulled_at) and the quote's latest game and player links (quotes_frame)."""
    sql = ("SELECT p.id AS pull_id, p.sport, p.fetched_at AS pulled_at, pq.quote_id FROM "
           "pulse_pull_quotes pq JOIN pulse_pulls p ON p.id = pq.pull_id")
    m = pd.read_sql_query(sql + (" WHERE p.sport = ?" if sport else "") + " ORDER BY p.id", con,
                          params=(sport,) if sport else ())
    if m.empty:
        return pd.DataFrame(columns=BOARD_COLS)
    q = odds_api.quotes_frame(con)
    q = q[q.source == QUOTE_SOURCE]
    b = m.merge(q.drop(columns=["observed_at"]), left_on="quote_id", right_on="id")
    return b[BOARD_COLS].reset_index(drop=True)


LINE_KEYS = ("game_id", "player_id", "market")


def main_lines(b: pd.DataFrame) -> pd.DataFrame:
    """Per (game, player, market) of one pull's rows: the line Betfair quotes both sides of (the
    most balanced if several), its prices and the margin-free over chance. A line with two prices
    for one side is left out (books.pairs)."""
    cols = [*LINE_KEYS, "line", "over", "under", "fair_over"]
    b = b[b.game_id.notna() & b.player_id.notna()]
    if b.empty:
        return pd.DataFrame(columns=cols)
    b = b.assign(game_id=b.game_id.astype(str), player_id=b.player_id.astype(str))
    w = books.pairs(b, keys=LINE_KEYS)
    if w.empty:
        return pd.DataFrame(columns=cols)
    w = w.assign(bal=(w.fair - 0.5).abs()).sort_values([*LINE_KEYS, "bal", "margin", "line"])
    w = w.drop_duplicates(list(LINE_KEYS)).rename(columns={"fair": "fair_over"})
    return w[cols].reset_index(drop=True)


def latest_lines(con: sqlite3.Connection, sport: str = "nba", now: datetime | None = None
                 ) -> dict:
    """Betfair's two-way main lines from the latest pull before `now`: {(game_id, player_id,
    market): {line, over, under, fair_over, pulled_at, pull_id}}; empty without a pull."""
    now = now or utcnow()
    p = con.execute("SELECT id, fetched_at FROM pulse_pulls WHERE sport = ? AND fetched_at < ? "
                    "ORDER BY fetched_at DESC, id DESC LIMIT 1", (sport, iso(now))).fetchone()
    if p is None:
        return {}
    b = pull_board(con, sport)
    lines = main_lines(b[b.pull_id == p[0]])
    return {(r.game_id, r.player_id, r.market): {
        "line": float(r.line), "over": float(r.over), "under": float(r.under),
        "fair_over": round(float(r.fair_over), 4), "pulled_at": p[1], "pull_id": int(p[0])}
        for r in lines.itertuples(index=False)}


# ----------------------------------------------------------------------------- closing pull
def plan_close(con: sqlite3.Connection, sport: str, within_minutes: float,
               now: datetime | None = None) -> list[dict]:
    """Games with a Betfair-rule flag (picks.BF_RULE) tipping off within the next
    `within_minutes` (tip-off as recorded with the flags, the cut-off track.clv uses)."""
    from ..picks import BF_RULE

    now_ts = pd.Timestamp(now or utcnow())
    t = pd.read_sql_query("SELECT game_id, tip_utc FROM tracked_props WHERE sport = ? AND "
                          "rule = ? ORDER BY id", con, params=(sport, BF_RULE))
    out = []
    for gid, x in t.groupby("game_id", sort=False):
        tip = pd.Timestamp(x.tip_utc.iloc[-1])
        tip = tip.tz_localize("UTC") if tip.tzinfo is None else tip.tz_convert("UTC")
        if now_ts < tip <= now_ts + pd.Timedelta(minutes=within_minutes):
            out.append({"game_id": str(gid), "tip_utc": iso(tip.to_pydatetime()),
                        "minutes_to_tip": round((tip - now_ts).total_seconds() / 60, 1),
                        "flags": len(x)})
    return sorted(out, key=lambda p: p["tip_utc"])


def close(con: sqlite3.Connection, sport: str, within_minutes: float, *, dry_run: bool = False,
          session=None, clock: Callable[[], datetime] | None = None,
          sleep: Callable[[float], None] | None = None, lake_dir=None) -> dict:
    """The Betfair close: one league pull (usually one request), made only when a game with a
    Betfair-rule flag tips off within `within_minutes`. Nothing planned or a dry run: no call."""
    clock = clock or utcnow
    plan = plan_close(con, sport, within_minutes, clock())
    out = {"sport": sport, "close_within": within_minutes, "dry_run": dry_run, "planned": plan,
           "result": None}
    if plan and not dry_run:
        out["result"] = import_league(con, sport, session=session, clock=clock, sleep=sleep,
                                      kind="close", lake_dir=lake_dir)
    out["usage"] = usage(con, clock())
    return out


# ----------------------------------------------------------------------------- what the CLI prints
def _usage_line(u: dict) -> str:
    pause = f" PulseScore asked for a pause until {u['blocked_until']}." if u.get(
        "blocked_until") else ""
    elsewhere = (f", {u['used_elsewhere']} of them used elsewhere" if u.get("used_elsewhere")
                 else "")
    return (f"Requests this month ({u['month']}): {u['used']} of {u['cap']}{elsewhere} (env "
            f"{CAP_ENV}; {u['scope']}).{pause}")


def plan_lines(sport: str, u: dict) -> list[str]:
    """`npl pulse --dry-run`: the address, the request count and the ledger; no call."""
    return [f"Betfair Sportsbook UK via PulseScore, {sport.upper()}: GET {FEEDS[sport]}",
            "One request per page (pages are known only from the first answer; most leagues fit "
            f"one page; at most {MAX_PAGES}). Every attempt counts, failures too.",
            _usage_line(u), "Dry run: no call made."]


def _pull_lines(d: dict) -> list[str]:
    share = "n/a" if d["linked_share"] is None else f"{d['linked_share']:.0%}"
    out = [f"Betfair Sportsbook UK via PulseScore, {d['sport'].upper()} ({d['kind']}, "
           f"{d['fetched_at']}): {d['requests']} request{'' if d['requests'] == 1 else 's'}, "
           f"{d['events_listed']} events listed, {d['events']} pre-game read.",
           f"{d['markets']} player markets (main lines), {d['quotes']} quotes, {d['stored']} new "
           f"rows stored; {share} linked to a player; {d['games_linked']} of "
           f"{d['games_priced']} games linked.",
           f"{d['alternates_not_stored']} alternate or milestone prices parsed, not stored (main "
           "lines only)."]
    if d.get("linking_error"):
        out.append(f"WARNING linking unavailable ({d['linking_error']}): quotes stored unlinked.")
    if d.get("unlinked_names"):
        out.append(f"Unlinked names: {', '.join(d['unlinked_names'])}.")
    return out


def summary_lines(d: dict) -> list[str]:
    """`npl pulse` (an import, or a close with its plan): counts and the ledger, never a price
    or the key."""
    if "planned" not in d:
        return _pull_lines(d) + [_usage_line(d["usage"])]
    out = [f"Betfair close, {d['sport'].upper()}: games with nba-bfsb-anchored-ev2@D050 flags "
           f"tipping off within {d['close_within']:g} min."]
    if not d["planned"]:
        out.append("Nothing planned: no such game in that window; no call made.")
    for p in d["planned"]:
        out.append(f"  game {p['game_id']}, tip {p['tip_utc']} (in {p['minutes_to_tip']:g} min): "
                   f"{p['flags']} flag{'' if p['flags'] == 1 else 's'}")
    if d["planned"] and d["dry_run"]:
        out.append("Dry run: no call made (a real run makes one league pull, usually one "
                   "request).")
    if d.get("result"):
        out += _pull_lines(d["result"])
    return out + [_usage_line(d["usage"])]


__all__ = ["FEEDS", "PulseError", "api_key", "cap", "used_elsewhere", "usage", "normalize_event",
           "normalize_markets", "normalize_raw_markets", "pulse_timestamp", "player_name",
           "matching_name", "load_league", "import_league", "quote_rows", "pull_board",
           "main_lines", "latest_lines", "plan_close", "close", "plan_lines", "summary_lines",
           "QUOTE_SOURCE", "BOOKMAKER"]

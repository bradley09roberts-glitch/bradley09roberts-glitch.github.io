"""SQLite application store: raw-file registry, job runs, identities, editions, quotes,
game lines, the odds pull log, settlements, and PulseScore's request ledger and pull log (D-050).

SQLite in WAL mode is the transactional store. Published editions, forecasts, raw-file
records, quotes, game lines, the pull log and settlement revisions are append-only: triggers
refuse UPDATE and DELETE, so a correction is always a new row that supersedes an older one.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .config import DB_PATH

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS raw_files (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    dataset TEXT NOT NULL,
    part TEXT NOT NULL,                 -- partition, e.g. season '2024' or 'all'
    url TEXT NOT NULL,                  -- secrets redacted
    retrieved_at TEXT NOT NULL,         -- UTC ISO-8601
    sha256 TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    path TEXT NOT NULL,                 -- relative to DATA_HOME
    content_type TEXT,
    upstream_last_modified TEXT,
    schema_fingerprint TEXT,
    n_rows INTEGER,
    is_synthetic INTEGER NOT NULL DEFAULT 0,   -- trial/scrambled data: integration tests only
    UNIQUE (source, dataset, part, sha256)
);

CREATE TABLE IF NOT EXISTS raw_observations (
    id INTEGER PRIMARY KEY,
    raw_file_id INTEGER NOT NULL REFERENCES raw_files(id),
    observed_at TEXT NOT NULL,
    changed INTEGER NOT NULL            -- 1 if this retrieval produced new content
);

CREATE TABLE IF NOT EXISTS fetch_failures (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL, dataset TEXT NOT NULL, part TEXT NOT NULL,
    url TEXT NOT NULL, attempted_at TEXT NOT NULL, status INTEGER, error TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job_runs (
    id INTEGER PRIMARY KEY,
    job TEXT NOT NULL,
    args TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('running','ok','partial','failed')),
    detail TEXT
);

CREATE TABLE IF NOT EXISTS player_id_map (
    id INTEGER PRIMARY KEY,
    player_id TEXT NOT NULL,            -- canonical id (= GSIS id where one exists)
    source TEXT NOT NULL,               -- e.g. 'gsis','pfr','espn','odds_api_name'
    source_id TEXT NOT NULL,
    method TEXT NOT NULL,               -- how the link was made (never surname-only)
    evidence TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (source, source_id)
);

CREATE TABLE IF NOT EXISTS editions (
    edition_id TEXT PRIMARY KEY,
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    season_type TEXT NOT NULL,
    kind TEXT NOT NULL,                 -- 'early' | 'late'
    cutoff_at TEXT NOT NULL,
    published_at TEXT NOT NULL,
    model_id TEXT NOT NULL,
    code_version TEXT NOT NULL,
    inputs_hash TEXT NOT NULL,
    n_forecasts INTEGER NOT NULL,
    file_path TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    retrospective INTEGER NOT NULL DEFAULT 0  -- 1 = research backfill, never a published record
);

CREATE TABLE IF NOT EXISTS edition_games (
    edition_id TEXT NOT NULL REFERENCES editions(edition_id),
    game_id TEXT NOT NULL,
    kickoff_at TEXT NOT NULL,
    published_before_kickoff INTEGER NOT NULL,
    PRIMARY KEY (edition_id, game_id)
);

CREATE TABLE IF NOT EXISTS quotes (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    bookmaker TEXT NOT NULL,
    bookmaker_region TEXT NOT NULL,
    availability TEXT NOT NULL CHECK (availability IN
        ('verified_uk','research_reference','synthetic_test')),
    provider_event_id TEXT NOT NULL,
    game_id TEXT,
    player_name_raw TEXT NOT NULL,
    player_id TEXT,                     -- NULL until an audited mapping exists
    market TEXT NOT NULL,
    line REAL,
    selection TEXT NOT NULL,            -- 'over' | 'under' | 'yes'
    decimal_price REAL NOT NULL CHECK (decimal_price > 1.0),
    quote_time TEXT,                    -- bookmaker/market last_update from the provider
    observed_at TEXT NOT NULL,          -- when we retrieved it
    raw_file_id INTEGER REFERENCES raw_files(id),
    UNIQUE (source, bookmaker, provider_event_id, player_name_raw, market, line, selection,
            quote_time, decimal_price)
);

CREATE TABLE IF NOT EXISTS settlements (
    id INTEGER PRIMARY KEY,
    game_id TEXT NOT NULL,
    player_id TEXT NOT NULL,
    market TEXT NOT NULL,
    revision INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('final','inactive','dnp','missing','not_final')),
    value REAL,
    observed_at TEXT NOT NULL,
    raw_file_id INTEGER REFERENCES raw_files(id),
    UNIQUE (game_id, player_id, market, revision)
);

-- a later, corrected game/player link for a stored quote (the quote row never changes;
-- the newest link per quote supersedes the row's own ids)
CREATE TABLE IF NOT EXISTS quote_links (
    id INTEGER PRIMARY KEY,
    quote_id INTEGER NOT NULL REFERENCES quotes(id),
    game_id TEXT,
    player_id TEXT,
    link_method TEXT NOT NULL,
    linked_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_bets (
    id INTEGER PRIMARY KEY,
    strategy_id TEXT NOT NULL,
    edition_id TEXT NOT NULL REFERENCES editions(edition_id),
    quote_id INTEGER NOT NULL REFERENCES quotes(id),
    game_id TEXT NOT NULL, player_id TEXT NOT NULL, market TEXT NOT NULL,
    line REAL NOT NULL, selection TEXT NOT NULL,
    model_prob REAL NOT NULL, decimal_price REAL NOT NULL,
    stake REAL NOT NULL, decided_at TEXT NOT NULL,
    UNIQUE (strategy_id, edition_id, game_id, player_id, market, line, selection)
);

-- paper-tracking record (track.py, D-044): one row per rule and prop, as first flagged
CREATE TABLE IF NOT EXISTS tracked_props (
    id INTEGER PRIMARY KEY,
    rule TEXT NOT NULL, sport TEXT NOT NULL, edition_id TEXT NOT NULL, flagged_at TEXT NOT NULL,
    game_id TEXT NOT NULL, player_id TEXT NOT NULL, player TEXT, team TEXT, opponent TEXT,
    market TEXT NOT NULL, line REAL NOT NULL, side TEXT NOT NULL CHECK (side IN ('over','under')),
    price REAL NOT NULL CHECK (price > 1.0), book TEXT, p_rule REAL, market_p REAL, ev REAL,
    tip_utc TEXT NOT NULL, line_seen TEXT,
    UNIQUE (rule, game_id, player_id, market)
);

-- game lines (moneyline, spread, total) from The Odds API's featured-markets call: one row per
-- event, bookmaker, market and outcome, as returned (odds_api.snapshot_game_lines)
CREATE TABLE IF NOT EXISTS game_lines (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    sport TEXT NOT NULL,                -- 'nba' | 'nfl'
    event_id TEXT NOT NULL,             -- the provider's event id
    game_id TEXT,                       -- our game id; NULL when no game matched
    commence_time TEXT NOT NULL,
    home_team TEXT NOT NULL,            -- the provider's full team names
    away_team TEXT NOT NULL,
    bookmaker TEXT NOT NULL,
    bookmaker_region TEXT NOT NULL,     -- the region requested
    availability TEXT NOT NULL CHECK (availability IN
        ('verified_uk','research_reference','synthetic_test')),
    market TEXT NOT NULL CHECK (market IN ('moneyline','spread','total')),
    outcome TEXT NOT NULL,              -- the provider's outcome name (team, 'Over', 'Under')
    side TEXT CHECK (side IN ('home','away','draw','over','under')),
    point REAL,                         -- spread or total; NULL for the moneyline
    price REAL NOT NULL CHECK (price > 1.0),
    quote_time TEXT,                    -- market last_update from the provider
    observed_at TEXT NOT NULL,          -- when we retrieved it
    raw_id INTEGER REFERENCES raw_files(id)
);
-- the same response stored twice adds nothing (NULL points and times compare equal here)
CREATE UNIQUE INDEX IF NOT EXISTS game_lines_once ON game_lines(
    source, sport, event_id, bookmaker, market, outcome, IFNULL(point, -1e9), price,
    IFNULL(quote_time, ''));
CREATE INDEX IF NOT EXISTS game_lines_game ON game_lines(sport, game_id);

-- the pull log (D-046 follow-up): what each stored odds response held, so a board can be
-- rebuilt as that pull saw it even where nothing changed (quotes and game_lines keep a row once,
-- so such a pull adds none there). One row per event, bookmaker and market in the response, with
-- the provider's last_update for that bookmaker-market (the quote_time of its stored rows), and
-- one row per event and requested market with bookmaker NULL (the pull asked for that market: a
-- book missing from it had withdrawn the market). odds_api.record_pull / backfill_pulls.
CREATE TABLE IF NOT EXISTS odds_pulls (
    id INTEGER PRIMARY KEY,
    raw_id INTEGER NOT NULL REFERENCES raw_files(id),
    dataset TEXT NOT NULL CHECK (dataset IN ('event_odds','featured_odds')),
    sport TEXT NOT NULL,
    event_id TEXT NOT NULL,             -- the provider's event id
    game_id TEXT,                       -- our game id where linked
    commence_time TEXT,                 -- the provider's start time in this response
    bookmaker TEXT,                     -- NULL: the request row for `market`
    market TEXT NOT NULL,               -- our market key (quotes.market / game_lines.market)
    provider_market TEXT NOT NULL,
    last_update TEXT,                   -- the provider's last_update for the bookmaker-market
    observed_at TEXT NOT NULL           -- when we retrieved it (the quotes' observed_at)
);
CREATE UNIQUE INDEX IF NOT EXISTS odds_pulls_once ON odds_pulls(
    raw_id, event_id, IFNULL(bookmaker, ''), provider_market);
CREATE INDEX IF NOT EXISTS odds_pulls_event ON odds_pulls(event_id, market);

-- PulseScore's Betfair Sportsbook feed (sources/pulsescore.py, D-050). The request ledger: one
-- row per request attempted (written before the call, so a failed or interrupted request counts
-- too), per UTC calendar month, against this project's cap (env NPL_PULSE_CAP). Never the key.
CREATE TABLE IF NOT EXISTS pulse_requests (
    id INTEGER PRIMARY KEY,
    month TEXT NOT NULL,                -- UTC calendar month, YYYY-MM
    sport TEXT NOT NULL,
    url TEXT NOT NULL,                  -- the league feed with its page parameters (no key)
    attempted_at TEXT NOT NULL,
    status INTEGER,                     -- HTTP status; NULL when no response arrived
    outcome TEXT,                       -- 'ok' or an error code; NULL while the call is open
    blocked_until TEXT                  -- no request before this time (1 s floor, Retry-After)
);
CREATE INDEX IF NOT EXISTS pulse_requests_month ON pulse_requests(month);
CREATE TRIGGER IF NOT EXISTS pulse_requests_no_delete BEFORE DELETE ON pulse_requests
BEGIN SELECT RAISE(ABORT, 'pulse_requests is a ledger: rows are never deleted'); END;
-- one row per complete league import (every page read and valid), and the quote rows that
-- import held: the Betfair board of a pull is rebuilt from these, also for rows stored once by an
-- earlier pull in which nothing changed (quotes keep a row once)
CREATE TABLE IF NOT EXISTS pulse_pulls (
    id INTEGER PRIMARY KEY,
    sport TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('pull', 'close')),
    fetched_at TEXT NOT NULL,           -- the pull's time: every quote row's observed_at
    requests INTEGER NOT NULL,          -- pages requested
    events_listed INTEGER NOT NULL,     -- events in the feed
    events INTEGER NOT NULL,            -- of them pre-game and read
    raw_ids TEXT NOT NULL               -- JSON list of the raw_files ids of its pages
);
CREATE TABLE IF NOT EXISTS pulse_pull_quotes (
    pull_id INTEGER NOT NULL REFERENCES pulse_pulls(id),
    quote_id INTEGER NOT NULL REFERENCES quotes(id),
    PRIMARY KEY (pull_id, quote_id)
);
"""

APPEND_ONLY = ("raw_files", "raw_observations", "editions", "edition_games", "quotes",
               "quote_links", "settlements", "paper_bets", "player_id_map", "tracked_props",
               "game_lines", "odds_pulls", "pulse_pulls", "pulse_pull_quotes")


def _migrate(con: sqlite3.Connection) -> None:
    """Columns added to existing tables after they were created (CREATE TABLE IF NOT EXISTS
    leaves an existing table as it is). Additive only."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(tracked_props)")}
    if "line_known" not in cols:  # D-050: recorded with each flag (NULL for older rows)
        con.execute("ALTER TABLE tracked_props ADD COLUMN line_known INTEGER")


def _triggers() -> str:
    out = []
    for t in APPEND_ONLY:
        out.append(
            f"CREATE TRIGGER IF NOT EXISTS {t}_no_update BEFORE UPDATE ON {t} "
            f"BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END;"
        )
        out.append(
            f"CREATE TRIGGER IF NOT EXISTS {t}_no_delete BEFORE DELETE ON {t} "
            f"BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END;"
        )
    return "\n".join(out)


def connect(path: Path | None = None) -> sqlite3.Connection:
    p = Path(path or DB_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    _migrate(con)
    con.executescript(_triggers())
    con.execute(
        "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
    )
    return con


@contextmanager
def tx(con: sqlite3.Connection):
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    else:
        con.execute("COMMIT")

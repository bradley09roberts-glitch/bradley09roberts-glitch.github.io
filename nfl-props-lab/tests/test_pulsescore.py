"""PulseScore's Betfair Sportsbook import (D-050), ported from the hosted JavaScript Props Lab's
tests (pulse-events, pulse-markets, pulse-raw, pulse-service), plus the Betfair paper rule and its
single-book closing-line value. Offline: every request goes to a stub session, and the real
requests functions refuse. Every price and line below is made up; player names may be real."""

import argparse
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import numpy as np
import pandas as pd
import pytest
import requests
from requests.structures import CaseInsensitiveDict

from npl import cli, db, picks, rawstore, track
from npl.sources import odds_api as oa
from npl.sources import pulsescore as ps

KEY = "unit-fixture-credential"
T0 = datetime(2026, 11, 3, 8, 0, tzinfo=UTC)
TIP = datetime(2026, 11, 4, 0, 0, tzinfo=UTC)
GID = "401909922"


def iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


SCHEDULE = pd.DataFrame({"game_id": [401909922.0], "home_display_name": ["Detroit Pistons"],
                         "home_abbreviation": ["DET"], "away_display_name": ["Philadelphia 76ers"],
                         "away_abbreviation": ["PHI"], "date": [iso(TIP)]})
PLAYERS = pd.DataFrame({"season": 2027, "team": ["DET", "PHI"], "player_id": ["4432166", "4431678"],
                        "name": ["Cade Cunningham", "Tyrese Maxey"]})


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    def refuse(*a, **k):
        raise AssertionError("a test tried to reach the network")

    monkeypatch.setattr(requests, "get", refuse)
    monkeypatch.setattr(requests.Session, "get", refuse)
    monkeypatch.setenv("PULSESCORE_API_KEY", KEY)
    monkeypatch.delenv("NPL_PULSE_CAP", raising=False)
    monkeypatch.delenv("NPL_PULSE_USED_ELSEWHERE", raising=False)
    monkeypatch.setattr(rawstore, "DATA_HOME", tmp_path)


@pytest.fixture
def con(tmp_path, monkeypatch):
    from npl.nba import canon, live

    monkeypatch.setattr(live, "_latest", lambda con, dataset: (SCHEDULE, {"dataset": dataset}))
    monkeypatch.setattr(canon, "load", lambda: {"player_games": PLAYERS})
    return db.connect(tmp_path / "t.sqlite3")


class Clock:
    def __init__(self, t: datetime = T0):
        self.t = t

    def __call__(self) -> datetime:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += timedelta(seconds=s)


class FakeResponse:
    def __init__(self, status=200, payload=None, body=None, headers=None):
        self.status_code = status
        self.body = body if body is not None else json.dumps(payload).encode()
        self.headers = CaseInsensitiveDict({"Content-Type": "application/json", **(headers or {})})

    def iter_content(self, n):
        for i in range(0, len(self.body), n):
            yield self.body[i:i + n]

    def close(self):
        pass


class FakeSession:
    """Stands in for requests.Session: checks every request as the JavaScript test's fetcher does
    and answers with respond(url, n)."""

    def __init__(self, respond, clock=None):
        self.respond, self.clock, self.calls = respond, clock, []

    def get(self, url, headers=None, timeout=None, allow_redirects=True, stream=False):
        u = urlsplit(url)
        assert f"{u.scheme}://{u.netloc}{u.path}" in ps.FEEDS.values()
        assert headers["X-Secret"] == KEY and allow_redirects is False
        assert headers["User-Agent"] == "PropsLab/1.0" and headers["Accept-Encoding"] == "gzip"
        assert headers["Accept"] == "application/json" and timeout == 30
        assert KEY not in url
        self.calls.append({"url": url, "at": self.clock() if self.clock else None})
        return self.respond(url, len(self.calls))

    def close(self):
        pass


def game(eid, start=TIP, markets=(), **kw):
    return {"eventId": eid, "sport": "basketball", "league": "NBA", "home": "Detroit Pistons",
            "away": "Philadelphia 76ers", "startTime": iso(start), "live": False,
            "updatedAt": iso(T0 - timedelta(minutes=2)), "markets": list(markets), **kw}


def feed(events, **extra):
    return {"total": len(events), "events": list(events), **extra}


def ou(player, label, canonical, line, over, under, **kw):
    """A two-sided main-line player market as the feed lists it."""
    return {"rawName": f"{player} - {label}", "canonicalMarket": canonical, "period": "FULL_TIME",
            "line": line, "isActive": True, "marketId": "m", "moreInfo": {"player": player},
            "selections": [
                {"rawName": f"{player} Over", "canonicalOutcome": "OVER", "odds": over,
                 "line": line, "isActive": True, "selectionId": "o"},
                {"rawName": f"{player} Under", "canonicalOutcome": "UNDER", "odds": under,
                 "line": line, "isActive": True, "selectionId": "u"}], **kw}


def slate(cade=(25.5, 1.83, 1.97), maxey=(3.5, 2.08, 1.74)):
    markets = [ou("Cade Cunningham", "Points", "PLAYER_POINTS", *cade)]
    if maxey:
        markets.append(ou("Tyrese Maxey", "Rebounds", "PLAYER_REBOUNDS", *maxey))
    markets += [
        ou("Nobody Known", "Assists", "PLAYER_ASSISTS", 4.5, 1.9, 1.9),
        {"rawName": "Cade Cunningham - Alt Points", "canonicalMarket": "OTHER",
         "period": "FULL_TIME", "line": 20.5, "isActive": True, "selections": [
             {"rawName": "Cade Cunningham Over 20.5", "canonicalOutcome": "OTHER", "odds": 1.31,
              "line": 20.5, "isActive": True}]},
        {"rawName": "To Score 30+ Points", "canonicalMarket": "OTHER", "period": "FULL_TIME",
         "line": 30, "isActive": True, "selections": [
             {"rawName": "Cade Cunningham", "canonicalOutcome": "OTHER", "odds": 3.7, "line": 30,
              "isActive": True}]}]
    return feed([game("36341634", markets=markets),
                 game("36341635", start=T0 - timedelta(minutes=5), markets=markets),  # started
                 game("36341636", markets=markets, live=True)])  # in play


def pull(con, clock, payload, at=None, **kw):
    if at is not None:
        clock.t = at
    s = FakeSession(lambda url, n: FakeResponse(payload=payload), clock)
    return ps.import_league(con, "nba", session=s, clock=clock, sleep=clock.sleep, **kw)


def dump(con) -> str:
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    return json.dumps({t: [list(r) for r in con.execute(f"SELECT * FROM {t}")] for t in tables},
                      default=str)


# ----------------------------------------------------------------------- pulse-events.test.mjs
NBA = {"sport": "basketball", "league": "NBA", "eventId": "36341631", "live": False,
       "home": "Atlanta Hawks", "away": "Detroit Pistons", "startTime": "2026-11-22T20:40:00.000Z"}


def test_normalizes_documented_event_metadata_and_keeps_home_and_away():
    assert ps.normalize_event({**NBA, "markets": [{"selections": []}]}, "nba") == {
        "id": "36341631", "home_team": "Atlanta Hawks", "away_team": "Detroit Pistons",
        "commence_time": NBA["startTime"]}
    assert ps.normalize_event({**NBA, "startTime": "2026-11-22T15:40:00-05:00"},
                              "nba")["commence_time"] == NBA["startTime"]
    nfl = {"sport": "american_football", "league": "NFL", "eventId": "35605987", "live": False,
           "home": "San Francisco 49ers", "away": "Minnesota Vikings",
           "startTime": "2026-11-23T01:20:00.000Z"}
    assert ps.normalize_event(nfl, "nfl") == {
        "id": "35605987", "home_team": "San Francisco 49ers", "away_team": "Minnesota Vikings",
        "commence_time": nfl["startTime"]}


def test_declines_other_leagues_live_listings_and_simulated_competitions():
    for extra in ({"league": "WNBA"}, {"league": "NBA G League"}, {"league": "NBA 2K26"},
                  {"league": None}, {"sport": "soccer"}, {"live": True}, {"live": None},
                  {"live": "false"}, {"isVirtual": True}, {"format": {"kind": "esports"}},
                  {"format": {"kind": "simulated"}}):
        assert ps.normalize_event({**NBA, **extra}, "nba") is None, extra
    no_live = {k: v for k, v in NBA.items() if k != "live"}
    assert ps.normalize_event(no_live, "nba") is None
    assert ps.normalize_event(NBA, "nfl") is None and ps.normalize_event(NBA, "soccer") is None


def test_excludes_malformed_identifiers_team_names_and_timestamps():
    for extra in ({"eventId": ""}, {"eventId": "../abc"}, {"eventId": "x" * 81},
                  {"home": "\nBoston"}, {"home": "<html>"}, {"away": {}}, {"home": " "},
                  {"home": NBA["away"]}, {"startTime": None}, {"startTime": "2026-11-22"},
                  {"startTime": "2026-11-23T13:00:00"}, {"startTime": "2026-13-22T20:30:00Z"},
                  {"startTime": "2026-02-30T01:20:00+02:00"}):
        assert ps.normalize_event({**NBA, **extra}, "nba") is None, extra


def test_timestamps_date_parse_refuses_or_datetime_cannot_hold_are_none_not_errors():
    assert ps.pulse_timestamp("2026-11-22T20:40:00+05:59") == "2026-11-22T14:41:00.000Z"
    for bad in ("2026-11-22T20:40:00+05:60", "2026-11-22T20:40:00+24:00",
                "9999-12-31T23:59:59-01:00", "0001-01-01T00:00:00+01:00", "0000-01-01T00:00:00Z"):
        assert ps.pulse_timestamp(bad) is None, bad
        assert ps.normalize_event({**NBA, "startTime": bad}, "nba") is None
    m = mkt("Josh Giddey - Assists", [sel("Josh Giddey Over", 1.9, line=7.5, canonicalOutcome="OVER",
                                         updatedAt="9999-12-31T23:59:59-01:00")],
            line=7.5, canonicalMarket="PLAYER_ASSISTS", updatedAt="0001-01-01T00:00:00+01:00")
    assert ps.normalize_markets(event("nba", [m]), "nba")[0]["last_update"] == OBSERVED


# ----------------------------------------------------------------------- pulse-markets.test.mjs
OBSERVED = "2026-11-22T21:20:00.000Z"


def sel(raw, odds, **kw):
    return {"rawName": raw, "odds": odds, "isActive": True, "canonicalOutcome": "OTHER", **kw}


def mkt(raw, selections, **kw):
    return {"rawName": raw, "selections": selections, "isActive": True,
            "canonicalMarket": "OTHER", "period": "FULL_TIME", **kw}


def event(sport, markets, **kw):
    nba = sport == "nba"
    return {"sport": "basketball" if nba else "american_football", "league": sport.upper(),
            "home": "Chicago Bulls" if nba else "New York Giants",
            "away": "Denver Nuggets" if nba else "Jacksonville Jaguars", "eventId": "36341634",
            "live": False, "startTime": "2026-11-23T01:00:00.000Z", "updatedAt": OBSERVED,
            "markets": markets, **kw}


def offers(groups, key):
    return [o for g in groups if g["key"] == key for o in g["outcomes"]]


def test_two_sided_assists_and_the_differently_priced_inclusive_milestone():
    m = mkt("Josh Giddey - Assists",
            [sel("Josh Giddey Over", 1.6667, line=7.5, canonicalOutcome="OVER"),
             sel("Josh Giddey Under", 2.1, line=7.5, canonicalOutcome="UNDER")],
            canonicalMarket="PLAYER_ASSISTS", line=7.5, moreInfo={"player": "Josh Giddey"})
    ladder = mkt("To Record 8+ Assists", [sel("Josh Giddey", 1.7273, line=8)], line=8)
    groups = ps.normalize_markets(event("nba", [m, ladder]), "nba")
    assert offers(groups, "player_assists") == [
        {"name": "Over", "description": "Josh Giddey", "point": 7.5, "price": 1.6667},
        {"name": "Under", "description": "Josh Giddey", "point": 7.5, "price": 2.1}]
    assert offers(groups, "player_assists_alternate") == [
        {"name": "Over", "description": "Josh Giddey", "point": 7.5, "milestone": 8,
         "price": 1.7273}]
    assert all(g["last_update"] == OBSERVED for g in groups)


def test_alternate_runners_keep_their_own_lines_and_initial_headings_bind_to_one_player():
    m = mkt("Nikola Jokic - Alt Points",
            [sel("Nikola Jokic Over 17.5", 1.1, line=17.5),
             sel("Nikola Jokic Over 18.5", 1.1429, line=18.5),
             sel("Nikola Jokic Under 25.5", 1.7, line=22.5), sel("Nikola Jokic Under", 1.5),
             sel("Josh Giddey Under 17.5", 1.6, line=17.5)], line=17.5)
    q = mkt("N Alexander-Walker - 1st Qtr Points",
            [sel("Nickeil Alexander-Walker Over", 1.75, line=5.5, canonicalOutcome="OVER")],
            line=5.5, canonicalMarket="PLAYER_POINTS",
            moreInfo={"player": "Nickeil Alexander-Walker"}, period="FIRST_QUARTER")
    groups = ps.normalize_markets(event("nba", [m, q]), "nba")
    assert [o["point"] for o in offers(groups, "player_points_alternate")] == [17.5, 18.5]
    assert offers(groups, "player_points_q1") == [
        {"name": "Over", "description": "Nickeil Alexander-Walker", "point": 5.5,
         "price": 1.75}]
    assert offers(groups, "player_points") == []
    # a heading initial that does not match the metadata name drops the market
    wrong = mkt("K Alexander-Walker - Points",
                [sel("Nickeil Alexander-Walker Over", 1.8, line=9.5, canonicalOutcome="OVER")],
                line=9.5, canonicalMarket="PLAYER_POINTS",
                moreInfo={"player": "Nickeil Alexander-Walker"})
    assert offers(ps.normalize_markets(event("nba", [wrong]), "nba"), "player_points") == []


def test_nfl_named_periods_and_integer_only_football_milestones():
    standard = mkt("Trevor Lawrence - Passing Yds",
                   [sel("Trevor Lawrence Over", 1.8333, line=240.5, canonicalOutcome="OVER")],
                   line=240.5)

    def named(period):
        return mkt(f"Trevor Lawrence - {period} Passing Yds",
                   [sel("Trevor Lawrence Over", 1.8333, line=54.5, canonicalOutcome="OVER")],
                   line=54.5)

    alt = mkt("Trevor Lawrence - Alt Passing Yds",
              [sel("Trevor Lawrence 175+ Yards", 1.125), sel("Trevor Lawrence 200+ Yards", 1.2857),
               sel("Trevor Lawrence 200+ Receptions", 1.8)])
    groups = ps.normalize_markets(event("nfl", [standard, named("1st Qtr"), named("3rd Qtr"),
                                                alt]), "nfl")
    assert [o["point"] for o in offers(groups, "player_pass_yds")] == [240.5]
    assert [o["point"] for o in offers(groups, "player_pass_yds_q1")] == [54.5]
    assert [[o["milestone"], o["point"]] for o in offers(groups, "player_pass_yds_alternate")] == [
        [175, 174.5], [200, 199.5]]
    assert [o["market_label"] for o in offers(groups, "pulse_player_special")] == [
        "Trevor Lawrence - 3rd Qtr Passing Yds"]


def test_scorer_method_defensive_longest_play_and_team_propositions_stay_distinct():
    td = mkt("Anytime Touchdown Scorer", [sel("Bhayshul Tuten", 1.9091),
                                         sel("Jacksonville Defense", 1.8),
                                         sel("No Touchdown", 10), sel("Either Player", 5)])
    group = mkt("To Score 3+ Touchdowns", [sel("Bhayshul Tuten", 26, line=3)], line=3)
    longest = mkt("Player To Record a 20+ yard reception", [sel("Brenton Strange", 2.5, line=20)],
                  line=20)
    nfl = ps.normalize_markets(event("nfl", [td, group, longest, mkt(
        "Either Player - Anytime Touchdown scorer", [sel("One or Two", 2)])]), "nfl")
    assert offers(nfl, "player_anytime_td") == [
        {"name": "Yes", "description": "Bhayshul Tuten", "price": 1.9091}]
    assert offers(nfl, "player_tds_over")[0]["milestone"] == 3
    assert offers(nfl, "player_reception_longest_alternate")[0]["milestone"] == 20
    assert offers(nfl, "player_reception_yds_alternate") == []
    nba = ps.normalize_markets(event("nba", [
        mkt("First Team Basket Scorer", [sel("Josh Giddey", 3)]),
        mkt("To Record A Double Double", [sel("Josh Giddey", 2, line=1)]),
        mkt("Method of First Basket", [sel("Josh Giddey - Dunk", 26)]),
        mkt("Total Points", [sel("Over", 2, line=210.5, canonicalOutcome="OVER")])]), "nba")
    assert offers(nba, "player_first_team_basket") == [
        {"name": "Yes", "description": "Josh Giddey", "price": 3}]
    assert offers(nba, "player_double_double") == [
        {"name": "Yes", "description": "Josh Giddey", "price": 2}]
    assert offers(nba, "player_method_of_first_basket") == [
        {"name": "Dunk", "description": "Josh Giddey", "price": 26}]
    assert offers(nba, "player_first_basket") == [] and offers(nba, "player_points") == []


def test_drops_malformed_suspended_conflicting_wrong_sport_and_live_quotes():
    def line(price, **kw):
        return sel("Josh Giddey Over", price, **{"line": 7.5, "canonicalOutcome": "OVER", **kw})

    def m(runner):
        return mkt("Josh Giddey - Assists", [runner], line=7.5, canonicalMarket="PLAYER_ASSISTS")

    feed_ = event("nba", [m(line(1.9)), m(line(2)),
                          mkt("Josh Giddey - Assists", [line(5)], isActive=False),
                          m(line(2, isActive=False)), m(line("2.1")), m(line(5, line=8.5)),
                          m(line(8, canonicalOutcome="UNDER")), m(line(True)), m(line(1.0)),
                          mkt("Josh Giddey - 2nd Half Assists", [line(10)]),
                          mkt("Josh Giddey - Assists", [line(20)], period="SECOND_QUARTER")])
    assert [g for g in ps.normalize_markets(feed_, "nba")
            if g["key"] != "pulse_player_special"] == []
    undated = event("nba", [m(line(1.9))], updatedAt=None)
    assert ps.normalize_markets(undated, "nba")[0]["last_update"] is None
    assert ps.normalize_markets({**undated, "updatedAt": "2026-02-30T01:00:00Z"},
                                "nba")[0]["last_update"] is None
    assert ps.normalize_markets({**undated, "live": True}, "nba") == []
    assert ps.normalize_markets(undated, "nfl") == []
    newer = mkt("Josh Giddey - Assists", [line(2)], updatedAt="2026-11-22T21:21:00.000Z")
    groups = ps.normalize_markets(event("nba", [newer, m(line(1.9))]), "nba")
    assert offers(groups, "player_assists")[0]["price"] == 2


def test_contradictory_canonical_category_and_team_named_runners_are_dropped():
    wrong = mkt("Josh Giddey - Assists", [sel("Josh Giddey Over", 1.9, line=7.5)], line=7.5,
                canonicalMarket="PLAYER_REBOUNDS")
    team = mkt("Chicago Bulls - Points", [sel("Chicago Bulls Over", 1.9, line=110.5)],
               line=110.5)
    meta = mkt("Josh Giddey - Assists", [sel("Josh Giddey Over", 1.9, line=7.5)], line=7.5,
               moreInfo={"player": "Coby White"})
    groups = ps.normalize_markets(event("nba", [wrong, team, meta]), "nba")
    assert [g for g in groups if g["key"] != "pulse_player_special"] == []


# ----------------------------------------------------------------------- pulse-raw.test.mjs
CHECKED = "2026-11-22T17:02:06.000Z"
NFL_EV = {"home": "New York Giants", "away": "Jacksonville Jaguars", "updatedAt": CHECKED}
NBA_EV = {"home": "Chicago Bulls", "away": "Denver Nuggets", "updatedAt": CHECKED}


def raw_rows(ev, sport, markets, consumed=None):
    out = ps.normalize_raw_markets({**ev, "markets": markets}, sport, consumed or set())
    assert all(g["key"] == "pulse_player_special" for g in out)
    return [o for g in out for o in g["outcomes"]]


def test_each_quarter_milestones_keep_the_player_and_the_full_heading():
    label = "Player To Score 3+ Points In Each Quarter"
    out = ps.normalize_raw_markets(
        {**NBA_EV, "markets": [mkt(label, [sel("Nikola Jokic", 2.3, line=3)], line=3)]}, "nba",
        set())
    assert len(out) == 1 and out[0]["key"] == "pulse_player_special"
    assert out[0]["last_update"] == CHECKED
    (offer,) = out[0]["outcomes"]
    assert offer == {"name": "Nikola Jokic", "price": 2.3, "market_label": label,
                     "description": "Nikola Jokic"}


def test_native_quarter_drive_scorer_and_defensive_markets_are_preserved():
    quarter = "J.J McCarthy - 1st Qtr Rushing Yds"
    drive = "J.J McCarthy Drive 1 Passing Yds NY Giants"
    ambiguous = "Trevor Lawrence - Interception"
    longest = "Trevor Lawrence - Longest Pass"
    markets = [
        mkt(quarter, [sel("J.J McCarthy Over", 1.9091, canonicalOutcome="OVER", line=0.5)],
            line=0.5),
        mkt(drive, [sel("J.J McCarthy 5+ Passing Yards", 1.3)]),
        mkt(ambiguous, [sel("Trevor Lawrence Under 0.5", 1.95, canonicalOutcome="UNDER",
                            line=0.5)]),
        mkt(longest, [sel("Trevor Lawrence Over", 2.01, canonicalOutcome="OVER", line=33.5)]),
        mkt("Anytime 2nd Half TD Scorer", [sel("Bhayshul Tuten", 3.3)], period="SECOND_HALF"),
        mkt("Most Receiving Yards", [sel("Parker Washington", 3)]),
        mkt("Defensive Player Any Time Touchdown Scorer", [sel("Travis Hunter", 31)])]
    got = raw_rows(NFL_EV, "nfl", markets)
    assert len(got) == len(markets)
    by = {o["market_label"]: o for o in got}
    assert by[quarter]["description"] == "J.J McCarthy"
    assert by[quarter]["name"] == "J.J McCarthy Over 0.5" and by[quarter]["point"] == 0.5
    assert by[ambiguous]["name"] == "Trevor Lawrence Under 0.5" and by[ambiguous]["point"] == 0.5
    assert by[longest]["name"] == "Trevor Lawrence Over 33.5"
    assert by[drive]["name"] == "J.J McCarthy 5+ Passing Yards"
    assert by[drive]["description"] == "J.J McCarthy"
    assert by["Most Receiving Yards"]["description"] == "Parker Washington"
    assert by["Anytime 2nd Half TD Scorer"]["description"] == "Bhayshul Tuten"
    assert by["Defensive Player Any Time Touchdown Scorer"]["description"] == "Travis Hunter"


def test_consumed_closed_team_compound_and_promotional_offers_give_no_raw_prices():
    scorer = mkt("Anytime 2nd Half TD Scorer", [sel("Bhayshul Tuten", 3.3)], period="SECOND_HALF")
    invalid = [sel("Parker Washington", 2, isActive=False),
               sel("Malik Nabers", 2, isActive=None), sel("New York Giants", 3),
               sel("NY Giants", 3), sel("Jacksonville Jaguars D/ST", 8),
               sel("New York Giants Defense", 3.5), sel("Any Other Player", 10),
               sel("No Touchdown", 6), sel("Isaiah Likely or Brenton Strange", 8),
               sel("Trevor Lawrence", 1), sel("Jacksonville DST", 8), sel("Any Other", 8),
               sel("TOUCHDOWN", 8)]
    markets = [
        scorer, mkt("Anytime 2nd Half TD Scorer", invalid, period="SECOND_HALF"),
        mkt("Most Rushing Yards", [sel("Cam Skattebo", 3)], isActive=False),
        mkt("Most Passing Yards", [sel("Trevor Lawrence", 2)], isActive=None),
        mkt("Either Player - First Touchdown Scorer",
            [sel("Isaiah Likely or Brenton Strange", 7.5)]),
        mkt("#OddsOnThat - Passing",
            [sel("Trevor Lawrence to record 25+ Passing Yards in Each Quarter", 3)]),
        mkt("Team to Score First", [sel("Jacksonville Jaguars", 2)])]
    assert raw_rows(NFL_EV, "nfl", markets, {id(scorer)}) == []


def test_raw_extras_bound_the_prices_of_one_fixture():
    def runner(i):
        letters = [i // 676, (i // 26) % 26, i % 26]
        return sel("Test " + "".join(chr(97 + n) for n in letters), 2)

    markets = [mkt("Most Passing Yards", [runner(400 * i + j) for j in range(400)])
               for i in range(12)]
    got = raw_rows(NFL_EV, "nfl", markets)
    assert len(got) == 4500 and len({o["name"] for o in got}) == len(got)


# ----------------------------------------------------------------------- the service
def test_paging_checks_every_event_counts_each_page_and_keeps_a_one_second_floor(con):
    clock = Clock()

    def respond(url, n):
        qs = parse_qs(urlsplit(url).query)
        assert qs == ({} if n == 1 else {"page": ["2"], "limit": ["1"]})
        return FakeResponse(payload={"total": 2, "page": n, "limit": 1, "hasNextPage": n == 1,
                                     "events": [game(str(n))]})

    s = FakeSession(respond, clock)
    out = ps.load_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    assert out["requests"] == 2 and [e["id"] for e in out["events"]] == ["1", "2"]
    assert (s.calls[1]["at"] - s.calls[0]["at"]).total_seconds() >= 1
    assert ps.usage(con, clock())["used"] == 2
    raws = con.execute("SELECT source, dataset, url FROM raw_files ORDER BY id").fetchall()
    assert [tuple(r) for r in raws] == [
        ("pulsescore", "pulsescore_betfair_sb", ps.FEEDS["nba"]),
        ("pulsescore", "pulsescore_betfair_sb", ps.FEEDS["nba"] + "?page=2&limit=1")]


@pytest.mark.parametrize("pages", [
    # total changes between pages
    [{"total": 2, "page": 1, "limit": 1, "hasNextPage": True, "events": [game("1")]},
     {"total": 3, "page": 2, "limit": 1, "hasNextPage": False, "events": [game("2")]}],
    # the same event twice
    [{"total": 2, "page": 1, "limit": 1, "hasNextPage": True, "events": [game("1")]},
     {"total": 2, "page": 2, "limit": 1, "hasNextPage": False, "events": [game("1")]}],
    # fewer events than the total
    [feed([game("1")], total=2)],
    # a page that says it is another page
    [feed([game("1")], page=2)],
    # more pages promised with an empty page
    [{"total": 0, "page": 1, "limit": 1, "hasNextPage": True, "events": []}],
    # a missing or negative total, events not a list
    [{"events": [game("1")]}], [{"total": -1, "events": []}], [{"total": 0, "events": {}}],
    # a started event is skipped, but a fixture without a market list is unreadable
    [feed([{k: v for k, v in game("1").items() if k != "markets"}])],
])
def test_feeds_that_do_not_add_up_are_refused_and_store_no_quote(con, pages):
    clock = Clock()
    s = FakeSession(lambda url, n: FakeResponse(payload=pages[n - 1]), clock)
    with pytest.raises(ps.PulseError) as e:
        ps.import_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    assert e.value.code == "provider_format"
    assert con.execute("SELECT COUNT(*) FROM quotes").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM pulse_pulls").fetchone()[0] == 0
    assert ps.usage(con, clock())["used"] == len(s.calls)  # every request counted


def test_paging_stops_after_24_pages(con):
    clock = Clock()
    s = FakeSession(lambda url, n: FakeResponse(payload={
        "total": 100, "page": n, "limit": 1, "hasNextPage": True, "events": [game(f"e{n}")]}),
        clock)
    with pytest.raises(ps.PulseError, match="incomplete or unreadable"):
        ps.load_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    assert len(s.calls) == 24 and ps.usage(con, clock())["used"] == 24


def test_unreadable_json_is_stored_raw_and_refused(con):
    clock = Clock()
    s = FakeSession(lambda url, n: FakeResponse(body=b"<html>not json"), clock)
    with pytest.raises(ps.PulseError) as e:
        ps.load_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    assert e.value.code == "provider_format"
    assert con.execute("SELECT COUNT(*) FROM raw_files").fetchone()[0] == 1


def test_pages_are_read_as_text_decoder_and_json_parse_read_them(con):
    clock = Clock()
    nan = json.dumps(slate()).replace('"line": 4.5', '"line": NaN', 1).encode()
    s = FakeSession(lambda url, n: FakeResponse(body=nan), clock)
    with pytest.raises(ps.PulseError) as e:  # JSON.parse has no NaN: the whole page is refused
        ps.import_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    assert e.value.code == "provider_format"
    assert con.execute("SELECT COUNT(*) FROM quotes").fetchone()[0] == 0
    # a byte-order mark and one invalid UTF-8 byte in an unrelated market: the page is read
    payload = slate()
    payload["events"][0]["markets"].append(mkt("MARKER Special", [sel("Someone Else", 2)]))
    body = b"\xef\xbb\xbf" + json.dumps(payload).encode().replace(b"MARKER", b"Caf\xe9")
    clock.sleep(5)
    s = FakeSession(lambda url, n: FakeResponse(body=body), clock)
    out = ps.import_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    assert out["stored"] == 6 and out["linked_players"] == 4


@pytest.mark.parametrize("status,code", [(301, "provider_redirect"), (302, "provider_redirect"),
                                         (307, "provider_redirect"), (401, "key_rejected"),
                                         (403, "key_rejected"), (503, "provider_http"),
                                         (404, "provider_http")])
def test_redirects_stop_before_forwarding_the_key_and_errors_carry_no_secret(con, status, code):
    clock = Clock()
    s = FakeSession(lambda url, n: FakeResponse(status, body=b"sensitive: " + KEY.encode(),
                                                headers={"Location": "https://other.test/" + KEY}),
                    clock)
    with pytest.raises(ps.PulseError) as e:
        ps.import_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    err = e.value
    assert err.code == code and err.upstream_status == status and len(s.calls) == 1
    for text in (str(err), repr(err), json.dumps(vars(err), default=str)):
        assert KEY not in text
    assert err.__cause__ is None or KEY not in str(err.__cause__)
    row = con.execute("SELECT status, outcome FROM pulse_requests").fetchone()
    assert tuple(row) == (status, code)
    assert KEY not in dump(con)
    assert con.execute("SELECT COUNT(*) FROM raw_files").fetchone()[0] == 0  # nothing read


def test_connection_failures_and_timeouts_are_counted_and_never_echo_the_request(con):
    clock = Clock()

    def boom(url, n):
        if n == 1:
            raise requests.ConnectionError(f"proxy said X-Secret: {KEY}")
        raise requests.Timeout(f"timed out with {KEY}")

    s = FakeSession(boom, clock)
    with pytest.raises(ps.PulseError) as e:
        ps.load_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    assert e.value.code == "provider_unavailable" and KEY not in str(e.value)
    assert e.value.__cause__ is None and e.value.__context__ is None  # the original is dropped
    clock.sleep(2)
    with pytest.raises(ps.PulseError) as e:
        ps.load_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    assert e.value.code == "provider_timeout" and KEY not in str(e.value)
    rows = con.execute("SELECT status, outcome FROM pulse_requests ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [(None, "provider_unavailable"), (None, "provider_timeout")]
    assert ps.usage(con, clock())["used"] == 2 and KEY not in dump(con)


def test_retry_after_holds_later_requests_for_both_sports_without_counting_them(con):
    clock = Clock()
    s = FakeSession(lambda url, n: FakeResponse(429, body=b"", headers={"Retry-After": "120"})
                    if n == 1 else FakeResponse(payload=feed([])), clock)
    with pytest.raises(ps.PulseError) as e:
        ps.load_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    assert e.value.code == "provider_limit"
    for sport in ("nfl", "nba"):
        with pytest.raises(ps.PulseError) as e:
            ps.load_league(con, sport, session=s, clock=clock, sleep=clock.sleep)
        assert e.value.code == "provider_limit"
    assert len(s.calls) == 1 and ps.usage(con, clock())["used"] == 1
    assert ps.usage(con, clock())["blocked_until"] is not None
    clock.sleep(121)
    assert ps.load_league(con, "nfl", session=s, clock=clock, sleep=clock.sleep)["requests"] == 1
    assert ps.usage(con, clock())["used"] == 2


def test_retry_after_is_read_as_seconds_or_a_date_within_bounds():
    now = datetime(2026, 11, 22, 19, 0, tzinfo=UTC)
    assert ps._retry_after("120", now) == 120
    assert ps._retry_after("5", now) == 60  # at least a minute
    assert ps._retry_after(None, now) == 60 and ps._retry_after("soon", now) == 60
    assert ps._retry_after("Sun, 22 Nov 2026 19:10:00 GMT", now) == 600
    assert ps._retry_after("99999999", now) == 31 * 86400  # at most 31 days


def test_the_monthly_cap_refuses_before_calling_and_resets_with_the_utc_month(con, monkeypatch):
    monkeypatch.setenv("NPL_PULSE_CAP", "2")
    clock = Clock(datetime(2026, 11, 30, 23, 0, tzinfo=UTC))
    s = FakeSession(lambda url, n: FakeResponse(payload=feed([])), clock)
    for _ in range(2):
        ps.load_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
        clock.sleep(5)
    with pytest.raises(ps.PulseError) as e:
        ps.load_league(con, "nfl", session=s, clock=clock, sleep=clock.sleep)
    assert e.value.code == "cap_reached" and len(s.calls) == 2
    u = ps.usage(con, clock())
    assert (u["used"], u["cap"], u["available"], u["month"]) == (2, 2, 0, "2026-11")
    assert "this project" in u["scope"]
    clock.t = datetime(2026, 12, 1, 0, 0, 1, tzinfo=UTC)
    assert ps.usage(con, clock())["available"] == 2
    ps.load_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    assert len(s.calls) == 3
    monkeypatch.setenv("NPL_PULSE_CAP", "lots")
    with pytest.raises(ValueError, match="NPL_PULSE_CAP"):
        ps.cap()
    with pytest.raises(sqlite3.DatabaseError, match="never deleted"):
        con.execute("DELETE FROM pulse_requests")


def test_requests_used_elsewhere_count_against_the_cap_in_their_month(con, monkeypatch, capsys):
    monkeypatch.setenv("NPL_PULSE_CAP", "3")
    monkeypatch.setenv("NPL_PULSE_USED_ELSEWHERE", "2026-11:2")
    clock = Clock()
    s = FakeSession(lambda url, n: FakeResponse(payload=feed([])), clock)
    u = ps.usage(con, clock())
    assert (u["used"], u["used_elsewhere"], u["available"]) == (2, 2, 1)
    assert "3 (" not in ps._usage_line(u) and "2 of them used elsewhere" in ps._usage_line(u)
    ps.load_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    clock.sleep(5)
    with pytest.raises(ps.PulseError) as e:
        ps.load_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    assert e.value.code == "cap_reached" and len(s.calls) == 1
    assert "2 of them used elsewhere" in str(e.value)
    clock.t = datetime(2026, 12, 1, 0, 0, 1, tzinfo=UTC)  # another month: not counted
    assert ps.usage(con, clock())["used"] == 0
    monkeypatch.setenv("NPL_PULSE_USED_ELSEWHERE", "480")
    with pytest.raises(ValueError, match="NPL_PULSE_USED_ELSEWHERE"):
        ps.usage(con, clock())
    monkeypatch.setattr(db, "connect", lambda *a, **k: con)
    args = cli.build_parser().parse_args(["pulse", "--sport", "nba"])
    assert args.func(args) == 3 and "BLOCKED" in capsys.readouterr().out


def test_only_the_two_league_feeds_are_ever_requested(con):
    clock = Clock()
    for url in ("https://attacker.test/api/betfair-sb/basketball/leagues/NBA/events",
                "https://user:pw@api.pulsescore.net/api/betfair-sb/basketball/leagues/NBA/events",
                ps.FEEDS["nba"] + "?apiKey=x", "http://api.pulsescore.net/api/betfair-sb/"
                "basketball/leagues/NBA/events", ps.FEEDS["nba"] + "/../../other"):
        s = FakeSession(lambda u, n: FakeResponse(payload=feed([])), clock)
        with pytest.raises(ps.PulseError) as e:
            ps._upstream(con, s, "nba", url, KEY, clock, clock.sleep)
        assert e.value.code == "invalid_endpoint" and s.calls == []
    assert ps.usage(con, clock())["used"] == 0
    with pytest.raises(ps.PulseError):
        ps.load_league(con, "nhl", session=FakeSession(lambda u, n: None), clock=clock)


def test_a_page_over_the_size_limit_is_refused(con, monkeypatch):
    monkeypatch.setattr(ps, "MAX_PAGE_BYTES", 10)
    clock = Clock()
    s = FakeSession(lambda url, n: FakeResponse(payload=feed([])), clock)
    with pytest.raises(ps.PulseError) as e:
        ps.load_league(con, "nba", session=s, clock=clock, sleep=clock.sleep)
    assert e.value.code == "response_too_large" and ps.usage(con, clock())["used"] == 1


def test_the_key_comes_from_the_environment_or_the_proxy_placeholder(monkeypatch):
    assert ps.api_key() == KEY
    monkeypatch.setenv("PULSESCORE_API_KEY", "  ")
    assert ps.api_key() == "proxy-injected"
    monkeypatch.delenv("PULSESCORE_API_KEY")
    assert ps.api_key() == "proxy-injected"


# ----------------------------------------------------------------------- storing and linking
def test_an_import_stores_main_lines_links_them_and_logs_the_pull(con):
    clock = Clock()
    out = pull(con, clock, slate())
    assert (out["requests"], out["events_listed"], out["events"]) == (1, 3, 1)  # started, live out
    assert (out["quotes"], out["stored"], out["in_pull"]) == (6, 6, 6)
    assert out["markets"] == 3 and out["alternates_not_stored"] == 2
    assert out["linked_players"] == 4 and out["games_linked"] == 1 and out["linking_error"] is None
    assert out["unlinked_names"] == ["Nobody Known"] and out["usage"]["used"] == 1
    q = oa.quotes_frame(con)
    assert set(q.source) == {"pulsescore_betfair_sb"} and set(q.bookmaker) == {"betfair_sb_uk"}
    assert set(q.availability) == {"verified_uk"} and set(q.bookmaker_region) == {"uk"}
    assert set(q.market) == {"pts", "reb", "ast"} and set(q.observed_at) == {iso(T0)}
    cade = q[q.player_name_raw == "Cade Cunningham"]
    assert set(cade.line) == {25.5} and set(cade.player_id) == {"4432166"}  # no alternate rows
    assert set(cade.game_id) == {GID}
    assert oa.own_quotes(q).empty  # never on The Odds API's boards
    # nothing changed an hour later: no new rows, but the pull holds all six
    again = pull(con, clock, slate(), at=T0 + timedelta(hours=1))
    assert (again["stored"], again["in_pull"]) == (0, 6)
    b = ps.pull_board(con, "nba")
    assert b.groupby("pull_id").size().tolist() == [6, 6]
    assert KEY not in dump(con)
    for path in rawstore.DATA_HOME.rglob("*.json"):
        assert KEY not in path.read_text()


def test_quotes_are_stored_unlinked_when_no_schedule_is_stored(tmp_path, monkeypatch):
    from npl.nba import live

    def missing(con, dataset):
        raise TypeError("no stored schedule")

    monkeypatch.setattr(live, "_latest", missing)
    c = db.connect(tmp_path / "u.sqlite3")
    out = pull(c, Clock(), slate())
    assert out["stored"] == 6 and out["linked_players"] == 0 and out["linking_error"]


def test_a_later_pull_links_rows_an_unlinked_pull_stored_and_never_unlinks_them(con, monkeypatch):
    from npl.nba import live

    def missing(con, dataset):
        raise TypeError("no stored schedule")

    working, clock = live._latest, Clock()
    monkeypatch.setattr(live, "_latest", missing)
    first = pull(con, clock, slate())
    assert (first["stored"], first["linked_players"], first["games_linked"]) == (6, 0, 0)
    assert ps.latest_lines(con, "nba", T0 + timedelta(minutes=5)) == {}
    # the schedule is back and nothing changed at Betfair: the same six rows, now linked
    monkeypatch.setattr(live, "_latest", working)
    again = pull(con, clock, slate(), at=T0 + timedelta(minutes=10))
    assert (again["stored"], again["in_pull"], again["relinked"]) == (0, 6, 6)
    assert (again["linked_players"], again["games_linked"]) == (4, 1)
    assert again["unlinked_names"] == ["Nobody Known"]
    assert "67% linked to a player; 1 of 1 games linked" in "\n".join(ps.summary_lines(again))
    want = {(GID, "4432166", "pts"), (GID, "4431678", "reb")}
    assert set(ps.latest_lines(con, "nba", T0 + timedelta(minutes=15))) == want
    b = ps.pull_board(con, "nba")
    assert b.groupby("pull_id").player_id.count().tolist() == [4, 4]
    # linking fails again: the summary says so, and the stored links stand
    monkeypatch.setattr(live, "_latest", missing)
    third = pull(con, clock, slate(), at=T0 + timedelta(minutes=20))
    assert third["linking_error"] and third["relinked"] == 0 and third["linked_players"] == 4
    assert set(ps.latest_lines(con, "nba", T0 + timedelta(minutes=25))) == want


def test_latest_lines_come_from_the_latest_pull_before_now_only(con):
    clock = Clock()
    pull(con, clock, slate())
    # two hours later Cade's price moved and Maxey's rebounds were withdrawn
    pull(con, clock, slate(cade=(25.5, 1.71, 2.12), maxey=None), at=T0 + timedelta(hours=2))
    now = T0 + timedelta(hours=3)
    lines = ps.latest_lines(con, "nba", now)
    assert set(lines) == {(GID, "4432166", "pts")}
    c = lines[(GID, "4432166", "pts")]
    assert (c["line"], c["over"], c["under"]) == (25.5, 1.71, 2.12)
    assert c["fair_over"] == pytest.approx((1 / 1.71) / (1 / 1.71 + 1 / 2.12), abs=1e-4)
    assert c["pulled_at"] == iso(T0 + timedelta(hours=2))
    earlier = ps.latest_lines(con, "nba", T0 + timedelta(hours=1))
    assert earlier[(GID, "4431678", "reb")]["line"] == 3.5
    assert ps.latest_lines(con, "nba", T0) == {} and ps.latest_lines(con, "nfl", now) == {}


def test_betfair_rows_stay_off_the_us_consensus_the_line_factor_and_the_odds_api_close(
        con, monkeypatch):
    from npl.nba import appdata, live

    clock = Clock()
    pull(con, clock, slate(cade=(24.5, 1.83, 1.97)))  # Betfair at the US line too
    us = [{"source": "the_odds_api", "bookmaker": b, "bookmaker_region": "us",
           "availability": "research_reference", "provider_event_id": "ev1",
           "player_name_raw": "Cade Cunningham", "market": "pts", "line": 24.5, "selection": s,
           "decimal_price": p, "quote_time": iso(T0), "observed_at": iso(T0),
           "home_team": "Detroit Pistons", "away_team": "Philadelphia 76ers",
           "commence_time": iso(TIP)}
          for b in ("fanduel", "draftkings") for s, p in (("over", 1.9), ("under", 1.92))]
    oa.link_and_store(con, us, None, sport="nba")
    monkeypatch.setattr(db, "connect", lambda *a, **k: con)
    m = appdata.market_lines({GID: iso(TIP)})
    assert m[("4432166", "pts")]["books"] == 2 and m[("4432166", "pts")]["line"] == 24.5
    assert ("4431678", "reb") not in m  # priced at Betfair only
    x = pd.DataFrame({"game_id": [GID, GID], "player_id": ["4432166", "4431678"]})
    has, _ = live.posted_lines(con, x)
    assert has.tolist() == [True, False]  # a Betfair line never sets line_known
    # the Betfair rule's flags are closed by `npl pulse`, not by an Odds API closing snapshot
    row = {"game_id": GID, "player_id": "4431678", "player": "Tyrese Maxey", "market": "reb",
           "line": 3.5, "side": "over", "price": 2.08, "book": "betfair_sb_uk",
           "tip_utc": iso(TIP), "line_seen": iso(T0)}
    track.record(con, [row], rule=picks.BF_RULE, sport="nba", edition_id="e",
                 flagged_at=iso(T0))
    soon = TIP - timedelta(minutes=20)
    assert oa.plan_close(con, "nba", 30, now=soon) == []
    assert [p["game_id"] for p in oa.plan_close(con, "nba", 30, now=soon,
                                                rules=[picks.BF_RULE])] == [GID]
    assert picks.BF_RULE in oa.CLOSED_ELSEWHERE and track.BF_RULE == picks.BF_RULE


# ----------------------------------------------------------------------- the paper rule
def _card(market="reb", **kw):
    pm = np.exp(-((np.arange(60) - 20.0) ** 2) / 50.0)
    from npl.dist import Dist

    return {"name": "A", "player_id": "1", "team": "X", "opponent": "Y", "game_id": "g",
            "market": market, "p_play": 0.99, "injury": None, "line_known": False,
            "tip_utc": (pd.Timestamp.now(tz="UTC") + pd.Timedelta(hours=2)).isoformat(),
            "tip_london": "", "dist": Dist.from_pmf(0, pm / pm.sum()).to_json(), **kw}


def _line(line=20.5, over=2.3, under=1.6, fair=0.5):
    return {"line": line, "over": over, "under": under, "fair_over": fair,
            "pulled_at": "2026-11-03T18:00:00Z", "pull_id": 1}


def test_the_betfair_rule_flags_at_betfairs_price_without_needing_a_us_line():
    from npl.dist import Dist
    from npl.nba import calib

    now = pd.Timestamp.now(tz="UTC")
    card = _card()
    rows = picks.betfair_rows([card], "nba-0.3", {("g", "1", "reb"): _line()}, now)
    assert len(rows) == 1
    r = rows[0]
    raw = Dist.from_json(card["dist"]).line(20.5)["over"]
    pa = calib.anchored("reb", 0.5, raw, "nba-0.3")
    assert (r["side"], r["book"], r["price"], r["line"]) == ("over", "betfair_sb_uk", 2.3, 20.5)
    assert r["p_anchor"] == round(pa, 4) and r["ev"] == round(pa * 2.3 - 1, 4)
    assert r["market_p"] == 0.5 and r["books"] == 1 and r["line_seen"] == "2026-11-03T18:00:00Z"
    assert r["line_known"] is False  # recorded, not required
    under = picks.betfair_rows([card], "nba-0.3",
                               {("g", "1", "reb"): _line(over=1.6, under=2.3)}, now)
    assert under[0]["side"] == "under" and under[0]["price"] == 2.3
    assert under[0]["market_p"] == 0.5


@pytest.mark.parametrize("card,line", [
    (_card(p_play=0.8), _line()),
    (_card(injury={"status": "Questionable"}), _line()),
    (_card(tip_utc="2020-01-01T00:00:00+00:00"), _line()),  # already tipped
    (_card(), _line(line=20.0)),  # whole-number line
    (_card(), _line(over=1.95, under=1.87, fair=0.49)),  # EV under 2% both sides
    (_card(market="pr"), _line()),  # combos are outside the frozen markets
    (_card(game_id="other"), _line()),  # no Betfair line for this game
])
def test_the_betfair_rule_keeps_the_frozen_eligibility(card, line):
    assert picks.betfair_rows([card], "nba-0.3", {("g", "1", card["market"]): line},
                              pd.Timestamp.now(tz="UTC")) == []


def test_without_a_betfair_pull_the_rule_reads_no_cards(con, monkeypatch):
    from npl.nba import appdata

    monkeypatch.setattr(appdata, "props", lambda: 1 / 0)
    assert "no Betfair Sportsbook pull" in picks.nba_betfair(con)["error"]
    assert "no database" in picks.nba_betfair(None)["error"]
    assert picks.betfair_table({"error": "x"}).endswith(": x")


def test_nba_betfair_uses_the_latest_pull_and_the_editions_cards(con, monkeypatch):
    from npl.nba import appdata

    clock = Clock()
    pull(con, clock, slate(maxey=(20.5, 2.3, 2.3)))
    card = _card(player_id="4431678", game_id=GID, name="Tyrese Maxey",
                 tip_utc=(pd.Timestamp(T0) + pd.Timedelta(hours=6)).isoformat())
    monkeypatch.setattr(appdata, "props", lambda: {"edition_id": "e1", "model_version": "nba-0.3",
                                                   "cards": [card]})
    res = picks.nba_betfair(con, now=T0 + timedelta(minutes=5))
    assert [r["player_id"] for r in res["betfair"]] == ["4431678"]
    assert res["pulled_at"] == iso(T0) and res["props_priced"] == 2
    text = picks.betfair_table(res)
    assert text.startswith("Paper tracking, Betfair Sportsbook UK") and "unvalidated" in text


def test_the_betfair_rule_flags_nothing_from_a_stale_pull(con, monkeypatch):
    from npl.nba import appdata

    pull(con, Clock(), slate(maxey=(20.5, 2.3, 2.3)))
    monkeypatch.setattr(appdata, "props", lambda: 1 / 0)  # the cards are never read
    res = picks.nba_betfair(con, now=T0 + timedelta(minutes=61))
    assert res["betfair"] == [] and "61 min old" in res["error"]
    assert "60-minute limit" in picks.betfair_table(res)


def test_npl_picks_records_the_betfair_rule_beside_the_betmgm_rule(monkeypatch, tmp_path, capsys):
    from npl import config

    res = {"edition_id": "e1", "model_version": picks.TRACK_MODEL, "tracking": [{"player": "A"}]}
    bf = {"edition_id": "e1", "model_version": picks.TRACK_MODEL, "betfair": [{"player": "B"}],
          "pulled_at": "t", "props_priced": 1}
    monkeypatch.setattr(picks, "nba", lambda: res)
    monkeypatch.setattr(picks, "nba_betfair", lambda con: bf)
    monkeypatch.setattr(picks, "betfair_table", lambda r: "BF TABLE")
    monkeypatch.setattr(db, "connect", lambda *a, **k: None)
    monkeypatch.setattr(config, "DATA_HOME", tmp_path)
    calls = []
    monkeypatch.setattr(track, "record",
                        lambda con, rows, *, rule, **k: calls.append((rule, rows)) or len(rows))
    assert cli.cmd_picks(argparse.Namespace(sport="nba", game=None)) == 0
    assert calls == [(picks.TRACK_RULE, [{"player": "A"}]), (picks.BF_RULE, [{"player": "B"}])]
    out = capsys.readouterr().out
    assert out.index("Paper tracking: market-anchored EV >= 2%") < out.index("BF TABLE")
    calls.clear()
    bf["model_version"] = "nba-0.1"  # the anchored stack was fitted on nba-0.3 only
    res["model_version"] = "nba-0.1"
    cli.cmd_picks(argparse.Namespace(sport="nba", game=None))
    assert calls == []


# ----------------------------------------------------------------------- the record
def _flag(**kw):
    return {"game_id": GID, "player_id": "4431678", "player": "Tyrese Maxey", "team": "PHI",
            "opponent": "DET", "market": "reb", "line": 3.5, "side": "over", "price": 2.08,
            "book": "betfair_sb_uk", "p_rule": 0.51, "market_p": 0.46, "ev": 0.06,
            "tip_utc": iso(TIP), "line_seen": iso(T0), **kw}


def _bf(pulls):
    """pull_board rows: pulls = [(pull_id, time, line, over, under)] for Maxey's rebounds."""
    out = []
    for pid, at, line, o, u in pulls:
        for s, p in (("over", o), ("under", u)):
            out.append({"pull_id": pid, "sport": "nba", "pulled_at": iso(at), "quote_id": 0,
                        "game_id": GID, "player_id": "4431678", "market": "reb", "line": line,
                        "selection": s, "decimal_price": p, "bookmaker": "betfair_sb_uk"})
    return pd.DataFrame(out)


def fair(o, u):
    return (1 / o) / (1 / o + 1 / u)


def test_record_keeps_line_known_with_each_flag(con):
    track.record(con, [_flag(line_known=False)], rule=picks.BF_RULE, sport="nba",
                 edition_id="e", flagged_at=iso(T0))
    track.record(con, [_flag(player_id="9", line_known=True)], rule=picks.BF_RULE, sport="nba",
                 edition_id="e", flagged_at=iso(T0))
    t = track.load(con)
    assert t.line_known.tolist() == [0, 1]


def test_betfair_clv_uses_betfairs_own_last_pull_before_tip_with_one_book():
    t = pd.DataFrame([{**_flag(), "rule": picks.BF_RULE}])
    bf = _bf([(1, T0, 3.5, 2.08, 1.74),
              (2, TIP - timedelta(minutes=10), 3.5, 1.86, 1.94),
              (3, TIP + timedelta(minutes=20), 3.5, 3.1, 1.3)])  # in play: ignored
    c = track.clv(t, pd.DataFrame(), None, bf).iloc[0]
    p = fair(1.86, 1.94)
    assert c.fair_close == pytest.approx(p, abs=1e-4)
    assert c.clv == pytest.approx(2.08 * p - 1, abs=1e-3)
    assert (c.close_books, c.close_lead_min) == (1, 10.0)
    moved = _bf([(1, T0, 3.5, 2.08, 1.74), (2, TIP - timedelta(minutes=10), 4.5, 1.9, 1.9)])
    m = track.clv(t, pd.DataFrame(), None, moved).iloc[0]
    assert pd.isna(m.clv) and m.close_books == 0  # the line moved: unscored
    only_flag = _bf([(1, T0, 3.5, 2.08, 1.74)])
    assert pd.isna(track.clv(t, pd.DataFrame(), None, only_flag).iloc[0].clv)  # nothing later
    assert pd.isna(track.clv(t, pd.DataFrame(), None, None).iloc[0].clv)


def test_other_rules_keep_the_two_book_close_and_never_see_betfair_rows():
    t = pd.DataFrame([{**_flag(book="betmgm", price=2.0), "rule": picks.TRACK_RULE}])

    def q(rows):
        return pd.DataFrame([{"source": src, "game_id": GID, "player_id": "4431678",
                              "market": "reb", "line": 3.5, "bookmaker": book, "selection": s,
                              "decimal_price": p, "observed_at": iso(TIP - timedelta(minutes=5)),
                              "provider_event_id": "ev", "quote_time": None}
                             for src, book, o, u in rows for s, p in (("over", o), ("under", u))])

    one_us = q([("the_odds_api", "fanduel", 1.9, 1.9),
                ("pulsescore_betfair_sb", "betfair_sb_uk", 1.8, 2.0)])
    c = track.clv(t, one_us, None, _bf([(2, TIP - timedelta(minutes=5), 3.5, 1.8, 2.0)])).iloc[0]
    assert pd.isna(c.clv) and c.close_books == 1  # Betfair does not make the second book
    two_us = q([("the_odds_api", "fanduel", 1.9, 1.9), ("the_odds_api", "draftkings", 1.85, 1.95),
                ("pulsescore_betfair_sb", "betfair_sb_uk", 1.5, 2.6)])
    c = track.clv(t, two_us).iloc[0]
    assert c.close_books == 2
    assert c.fair_close == pytest.approx((fair(1.9, 1.9) + fair(1.85, 1.95)) / 2, abs=1e-4)


def test_npl_track_scores_a_betfair_flag_from_stored_pulls(con):
    clock = Clock()
    pull(con, clock, slate())
    track.record(con, [_flag()], rule=picks.BF_RULE, sport="nba", edition_id="e",
                 flagged_at=iso(T0))
    pull(con, clock, slate(maxey=(3.5, 1.86, 1.94)), at=TIP - timedelta(minutes=12), kind="close")
    pg = pd.DataFrame({"game_id": [GID], "player_id": ["4431678"], "participation": ["played"],
                       "pts": [20.0], "reb": [5.0], "ast": [3.0]})
    rep = track.report(con, pg=pg)
    row = rep["rows"][0]
    assert row["status"] == "win" and row["close_books"] == 1 and row["close_lead_min"] == 12.0
    assert row["clv"] == pytest.approx(2.08 * fair(1.86, 1.94) - 1, abs=1e-3)
    text = track.table(rep)
    assert "Betfair Sportsbook UK via PulseScore" in text.splitlines()[0]
    assert "one book" in text


# ----------------------------------------------------------------------- the close and the CLI
def test_the_betfair_close_pulls_only_when_a_flagged_game_tips_soon(con):
    clock = Clock(TIP - timedelta(hours=3))
    s = FakeSession(lambda url, n: FakeResponse(payload=slate()), clock)
    d = ps.close(con, "nba", 30, session=s, clock=clock, sleep=clock.sleep)
    assert d["planned"] == [] and d["result"] is None and s.calls == []
    track.record(con, [_flag()], rule=picks.BF_RULE, sport="nba", edition_id="e",
                 flagged_at=iso(T0))
    track.record(con, [_flag(player_id="x")], rule=picks.TRACK_RULE, sport="nba",
                 edition_id="e", flagged_at=iso(T0))
    assert ps.close(con, "nba", 30, session=s, clock=clock)["planned"] == []  # 3 hours away
    clock.t = TIP - timedelta(minutes=20)
    dry = ps.close(con, "nba", 30, dry_run=True, session=s, clock=clock)
    assert [p["game_id"] for p in dry["planned"]] == [GID] and s.calls == []
    assert dry["planned"][0]["flags"] == 1  # the BetMGM flag is not the Betfair rule's
    d = ps.close(con, "nba", 30, session=s, clock=clock, sleep=clock.sleep)
    assert len(s.calls) == 1 and d["result"]["kind"] == "close" and d["usage"]["used"] == 1
    text = "\n".join(ps.summary_lines(d))
    assert "1 request" in text and "1 of 500" in text


def test_npl_pulse_dry_run_makes_no_call_and_prints_no_key(con, monkeypatch, capsys):
    monkeypatch.setattr(db, "connect", lambda *a, **k: con)
    args = cli.build_parser().parse_args(["pulse", "--sport", "nba", "--dry-run"])
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert ps.FEEDS["nba"] in out and "Dry run: no call made." in out and KEY not in out
    assert "0 of 500" in out and ps.usage(con)["used"] == 0
    a = cli.build_parser().parse_args(["pulse", "--sport", "nfl", "--close-within", "20"])
    assert (a.sport, a.close_within, a.dry_run) == ("nfl", 20.0, False)


def test_npl_pulse_prints_counts_never_prices_or_the_key(con, monkeypatch, capsys):
    monkeypatch.setattr(db, "connect", lambda *a, **k: con)
    payload = slate()
    monkeypatch.setattr(ps.requests, "Session",
                        lambda: FakeSession(lambda url, n: FakeResponse(payload=payload)))
    monkeypatch.setattr(ps, "utcnow", lambda: T0)
    args = cli.build_parser().parse_args(["pulse", "--sport", "nba"])
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert "1 request" in out and "6 new rows stored" in out and "67% linked" in out
    assert "1 of 500" in out and KEY not in out
    for price in ("1.83", "1.97", "2.08", "1.74", "1.31", "3.7"):
        assert price not in out
    # a refused import prints its code and the ledger, still without the key
    monkeypatch.setattr(ps.requests, "Session", lambda: FakeSession(
        lambda url, n: FakeResponse(403, body=KEY.encode())))
    monkeypatch.setattr(ps, "utcnow", lambda: T0 + timedelta(minutes=5))
    assert args.func(args) == 3
    out = capsys.readouterr().out
    assert "FAILED (key_rejected)" in out and "2 of 500" in out and KEY not in out
    job = con.execute("SELECT detail FROM job_runs ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert KEY not in job

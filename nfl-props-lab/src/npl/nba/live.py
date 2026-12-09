"""Live NBA slates and immutable editions.

An edition is built from games that tipped off before the publish time, the day's
SportsDataverse schedule and SportsDataverse's daily injury snapshot (about 18:40 UTC; the
edition records which snapshot and when it was published, and says that later injury news is
not included). ESPN's game feeds are no longer read at publish time (D-046; they were, D-033).
Files go to records/editions/nba/<ET date>/ with a SHA-256 sidecar, are created exclusively
(never overwritten) and are registered in the append-only `editions` table. For each game the
last edition published before tip-off is the one that counts (D-008 applied to the NBA).
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime

import numpy as np
import pandas as pd

from .. import db
from ..config import DATA_HOME, EDITIONS_DIR, NEW_YORK, PROJECT_ROOT, REPORTS_DIR
from ..dist import Dist
from ..util import iso, sha256_bytes, sha256_json, utcnow
from . import backtest as B
from . import canon, source
from . import model as M

NBA_EDITIONS = EDITIONS_DIR / "nba"
AVAIL_PATH = REPORTS_DIR / "nba" / "model" / "availability.json"
MODELS = ("N1", "A", "C")
HEADLINE = "N1"
# Injury-report adjustments: assumptions, not validated (no snapshot history before Sep
# 2026); judged prospectively.
INJ_OUT_P = 0.01
INJ_GTD_MULT = 0.65
# D-037: live editions use nba-0.1 (no lineup-aware minutes). On its first live night (30 Oct)
# nba-0.2 pushed 108 players up by 2 minutes on average and they played what nba-0.1 expected:
# the live estimate of teammate minutes missing tonight runs higher than the observed absences
# the adjustment was fitted on. Back on once live absences are validated against stored reports.
# D-044: nba-0.3 = nba-0.1 plus three audited fixes (minutes table centred at the fractional
# expectation, rate factors for players with a posted line, points variance proportional to the
# mean), with calibration.json refitted for it. Still no lineup-aware minutes.
LIVE_PARAMS = "nba-0.3"
# the edition note on the two-stat combos (added 4 Nov 2026; the five original markets unchanged)
COMBO_NOTE = ("Pts + Reb, Pts + Ast and Reb + Ast are built like PRA, from the same points, "
              "rebounds and assists forecasts. We hold no past bookmaker lines for them, so they "
              "have never been tested against prices.")


# --------------------------------------------------------------------------- availability
def save_availability(x: pd.DataFrame) -> dict:
    clf = B.fit_availability(x)
    d = {"model_version": M.MODEL_VERSION, "features": list(M.AVAIL_FEATURES),
         "coef": clf.coef_[0].tolist(), "intercept": float(clf.intercept_[0]),
         "fit_seasons": [min(B.FIT_SEASONS), max(B.FIT_SEASONS)]}
    AVAIL_PATH.parent.mkdir(parents=True, exist_ok=True)
    AVAIL_PATH.write_text(json.dumps(d, indent=1) + "\n")
    return d


def p_play_base(x: pd.DataFrame) -> np.ndarray:
    d = json.loads(AVAIL_PATH.read_text())
    z = M.avail_matrix(x) @ np.asarray(d["coef"]) + d["intercept"]
    return 1 / (1 + np.exp(-z))


# --------------------------------------------------------------------------- inputs
def _latest(con: sqlite3.Connection, dataset: str) -> tuple[pd.DataFrame, dict]:
    r = con.execute("SELECT id, path, sha256, retrieved_at, upstream_last_modified FROM raw_files"
                    " WHERE source=? AND dataset=? AND part=? AND is_synthetic=0 ORDER BY "
                    "retrieved_at DESC, id DESC LIMIT 1",
                    (source.SOURCE, dataset, str(source.CURRENT_SEASON))).fetchone()
    return pd.read_parquet(DATA_HOME / r["path"]), {
        "dataset": dataset, "sha256": r["sha256"], "retrieved_at": r["retrieved_at"],
        "upstream_last_modified": r["upstream_last_modified"]}


def et_date(ts: pd.Timestamp) -> str:
    return ts.tz_convert(NEW_YORK).strftime("%Y-%m-%d")


def slate_games(sched: pd.DataFrame, date_et: str) -> pd.DataFrame:
    s = sched.copy()
    s["tip_utc"] = pd.to_datetime(s.date, utc=True)
    s = s[[et_date(t) == date_et for t in s.tip_utc]]
    return pd.DataFrame({"game_id": s.game_id.astype("int64").astype(str),
                         "home": s.home_abbreviation,
                         "away": s.away_abbreviation, "tip_utc": s.tip_utc,
                         "season": source.CURRENT_SEASON,
                         "season_type": s.season_type.map(canon.SEASON_TYPES).fillna("REG"),
                         "date": pd.Timestamp(date_et),
                         "time_valid": s.time_valid}).sort_values("tip_utc")


def injuries_now(inj: pd.DataFrame, sched: pd.DataFrame, as_of: datetime) -> pd.DataFrame:
    """Latest injury-snapshot row per athlete taken on or before `as_of` (ET date)."""
    day = as_of.astimezone(NEW_YORK).date()
    i = inj[pd.to_datetime(inj.as_of_date).dt.date <= day]
    if i.empty:
        return i.assign(player_id=pd.Series(dtype=str))
    i = i[i.as_of_date == i.as_of_date.max()]
    names = dict(zip(sched.home_display_name, sched.home_abbreviation, strict=False))
    names.update(dict(zip(sched.away_display_name, sched.away_abbreviation, strict=False)))
    return pd.DataFrame({"player_id": i.athlete_id.astype("int64").astype(str),
                         "team": i.team_display_name.map(names),
                         "status": i.status, "fantasy": i.detail_fantasy_status,
                         "detail": i.detail_type.fillna(""), "as_of_date": i.as_of_date.astype(str),
                         "news_at": i.injury_date.astype(str)}).drop_duplicates("player_id")


def injury_snapshot(inj: pd.DataFrame, injn: pd.DataFrame, meta: dict) -> dict:
    """Which daily SportsDataverse injury snapshot an edition used (its date) and when it was
    published: the file's Last-Modified time, which belongs to the newest day in the file only,
    so for an older day the time is unknown and left as None rather than guessed."""
    day = str(injn.as_of_date.max()) if len(injn) else None
    newest = str(inj.as_of_date.astype(str).max()) if len(inj) else None
    at = None
    if day is not None and day == newest and meta.get("upstream_last_modified"):
        try:
            at = iso(parsedate_to_datetime(meta["upstream_last_modified"]))
        except (TypeError, ValueError):
            at = None
    return {**meta, "source": "sportsdataverse", "as_of_date": day, "snapshot_at": at}


def injury_note(snap: dict) -> str:
    """The edition note on injury reports (D-046: the daily snapshot is the only source)."""
    if not snap.get("as_of_date"):
        return ("Injury reports: no SportsDataverse injury snapshot was available, so nobody "
                "is marked out or doubtful.")
    d = date.fromisoformat(snap["as_of_date"][:10])
    when = ""
    if snap.get("snapshot_at"):
        t = pd.Timestamp(snap["snapshot_at"])
        when = f" (published {t:%H:%M} UTC on {t.day} {t:%b})"
    return (f"Injury reports: SportsDataverse's daily snapshot of {d.day} {d:%b %Y}{when}. "
            "Injury news after that snapshot is not included.")


# --------------------------------------------------------------------------- build
def build(date_et: str, con: sqlite3.Connection | None = None, now: datetime | None = None
          ) -> dict:
    con = con or db.connect()
    now = now or utcnow()
    p = M.load_params(LIVE_PARAMS)
    L = canon.load()
    pg, tg, games = L["player_games"], L["team_games"], L["games"]
    pg = pg[pg.tip_utc < now]
    sched, sched_meta = _latest(con, "nba_schedule")
    inj, inj_meta = _latest(con, "nba_injuries")
    sg = slate_games(sched, date_et)
    sg = sg[~sg.game_id.isin(games.game_id)]  # only games not yet in the box scores
    if sg.empty:
        return {"error": f"no unplayed games on {date_et}"}
    allg = pd.concat([games[games.tip_utc < now], sg[games.columns.intersection(sg.columns)]],
                     ignore_index=True)
    cand_all = M.candidates(pg, allg)
    cand = cand_all[cand_all.game_id.isin(sg.game_id) & ~cand_all.first_listing.fillna(False)]
    ps = M.player_states(pg, p)
    x = M.assemble(cand, ps, M.team_states(tg[tg.tip_utc < now], p))
    x = M.availability_features(x, pg, allg)
    x = x[x.n_played.notna()].reset_index(drop=True)  # no NBA minutes yet: no forecast
    injn = injuries_now(inj, sched, now)
    x = x.merge(injn.drop(columns="team"), on="player_id", how="left")
    # the daily snapshot is the only injury source (D-046: no ESPN game feeds)
    x["injury_source"] = np.where(x.fantasy.notna(), "sportsdataverse", None)
    snap = injury_snapshot(inj, injn, inj_meta)
    base = p_play_base(x)
    st = x.fantasy.fillna("")
    x["p_play"] = np.where(st.isin(["OUT", "OFS"]), INJ_OUT_P,
                           np.where(st.eq("GTD"), base * INJ_GTD_MULT, base))
    # lineup-aware minutes (nba-0.2): teammates listed out tonight v those missing in the games
    # behind each player's recent minutes (observed absences in the last 400 days of candidates)
    recent = cand_all[(cand_all.tip_utc < now) &
                      (cand_all.tip_utc >= pd.Timestamp(now) - pd.Timedelta(days=400))]
    hist = _asof_states(recent, ps)
    # tonight a candidate is missing with chance 1 - P(plays): certain for players listed Out,
    # the injury-report figure for game-time decisions, and otherwise the availability model's,
    # calibrated by team games played this season (it over-predicts absences early on; n07)
    n_team = pg[pg.season == source.CURRENT_SEASON].groupby("team").game_id.nunique()
    cal = M.lineup_cal_factor(p.lineup_cal, x.team.map(n_team).fillna(0).to_numpy())
    absent_w = np.where(st.isin(["OUT", "OFS"]), 1.0,
                        np.where(st.eq("GTD"), 1 - x.p_play, (1 - x.p_play) * cal))
    x = M.apply_lineup(x, absent_w, hist, p, pg)
    lg = M.league_rates(L["player_games"], L["team_games"], B.FIT_SEASONS)
    x["has_line"], lines_seen = posted_lines(con, x)
    pms = {"N1": M.n1_pmfs(x, p, lg), "A": M.baseline_pmfs(x, p, "A"),
           "C": M.baseline_pmfs(x, p, "C")}
    return {"x": x, "games": sg, "pms": pms, "params": p,
            "inputs": {"schedule": sched_meta, "injuries": snap,
                       "box_last_tip": iso(pg.tip_utc.max()),
                       "lines": {"players_with_a_line": int(x.has_line.sum()),
                                 "quotes_seen_at": lines_seen},
                       "injury_snapshot": snap["as_of_date"],
                       "injury_snapshot_at": snap["snapshot_at"]}}


def posted_lines(con: sqlite3.Connection, x: pd.DataFrame) -> tuple[pd.Series, str | None]:
    """Which candidates have a bookmaker line in any of the five original markets in the stored
    quotes (nba-0.3 lifts those players' rates: the model runs low for players the books price;
    fitted on 2024-25). Before the first odds pull of the day nobody has one, so publish again
    after pulling lines. The flag is per player, so a combo's `line_known` says the same thing
    as his other markets': the line factors were applied to the parts it is built from."""
    from ..sources import odds_api

    none = pd.Series(False, index=x.index)
    try:
        # US lines only: the line factor was fitted on them (Betfair Sportsbook rows, D-050, never
        # set line_known)
        q = odds_api.own_quotes(odds_api.quotes_frame(con))
    except Exception:  # noqa: BLE001 - no quotes table yet
        return none, None
    # the five original markets only: the factors were fitted on them, and a combo line pulled
    # later (opt-in, `npl quotes --combos`) must not move any market's numbers
    q = q[q.game_id.isin(set(x.game_id.astype(str))) & q.player_id.notna()
          & q.market.isin(M.ORIGINAL_MARKETS)]
    if q.empty:
        return none, None
    have = set(zip(q.game_id.astype(str), q.player_id.astype(str), strict=True))
    has = [(str(g), str(i)) in have for g, i in zip(x.game_id, x.player_id, strict=True)]
    return pd.Series(has, index=x.index), str(q.observed_at.max())


def _asof_states(cand: pd.DataFrame, ps: pd.DataFrame) -> pd.DataFrame:
    """Candidate rows of past games with each player's expected minutes before that game."""
    return M._asof(cand, ps[["player_id", "tip_utc", "min_mu"]], "player_id")


def _trim(pm: np.ndarray) -> Dist:
    c = np.cumsum(pm)
    hi = int(np.searchsorted(c, 1 - 1e-7)) + 1
    return Dist.from_pmf(0, pm[:hi] / pm[:hi].sum())


def _code_version() -> dict:
    def g(*a):
        return subprocess.run(["git", *a], cwd=PROJECT_ROOT, capture_output=True, text=True,
                              check=False).stdout.strip()
    return {"git_commit": g("rev-parse", "HEAD"), "model_version": LIVE_PARAMS or M.MODEL_VERSION,
            "dirty": bool(g("status", "--porcelain", "--", "src"))}


def publish(date_et: str, kind: str = "early", con: sqlite3.Connection | None = None) -> dict:
    con = con or db.connect()
    code = _code_version()  # captured before computing: the edition records this code
    if code["dirty"]:
        raise RuntimeError("uncommitted source changes: commit before publishing")
    now = utcnow()
    b = build(date_et, con, now)
    if "error" in b:
        return b
    x, sg, pms = b["x"], b["games"], b["pms"]
    forecasts = forecast_rows(x, pms)
    eid = f"NBA-{date_et}-{kind}-{now.strftime('%Y%m%dT%H%MZ')}"
    doc = {"edition_id": eid, "sport": "NBA", "date_et": date_et, "kind": kind,
           "published_at": iso(now), "headline_model": HEADLINE, "models": list(MODELS),
           "code": code, "inputs": b["inputs"], "inputs_hash": sha256_json(b["inputs"]),
           "params_sha256": sha256_bytes((M.frozen_path() if LIVE_PARAMS is None else
                                          M.frozen_path().with_name(f"n1_params_{LIVE_PARAMS}.json")
                                          ).read_bytes()),
           "notes": ["Distributions are conditional on the player taking part; P(plays) is "
                     "separate. Injury adjustments (Out 1%, game-time decision x0.65) are "
                     "assumptions, not validated. Minutes do not react to teammates ruled out "
                     "(lineup-aware minutes are off in live editions, D-037). No bookmaker "
                     "prices were used.", injury_note(b["inputs"]["injuries"]), COMBO_NOTE],
           "games": [{"game_id": g.game_id, "home": g.home, "away": g.away,
                      "tip_utc": iso(g.tip_utc), "time_valid": bool(g.time_valid),
                      "published_before_tip": now < g.tip_utc} for g in sg.itertuples()],
           "forecasts": forecasts}
    blob = json.dumps(doc, separators=(",", ":"), default=str).encode()
    digest = sha256_bytes(blob)
    d = NBA_EDITIONS / date_et
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{eid}.json"
    with open(path, "xb") as f:
        f.write(blob)
    path.with_suffix(".json.sha256").write_text(f"{digest}  {path.name}\n")
    with db.tx(con):
        con.execute(
            "INSERT INTO editions(edition_id, season, week, season_type, kind, cutoff_at,"
            " published_at, model_id, code_version, inputs_hash, n_forecasts, file_path,"
            " file_sha256, retrospective) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
            (eid, source.CURRENT_SEASON, int(date_et.replace("-", "")), "REG", f"nba-{kind}",
             iso(now), iso(now), HEADLINE, code["git_commit"], doc["inputs_hash"],
             len(forecasts), str(path.relative_to(PROJECT_ROOT)), digest))
        for g in doc["games"]:
            con.execute("INSERT INTO edition_games(edition_id, game_id, kickoff_at, "
                        "published_before_kickoff) VALUES (?,?,?,?)",
                        (eid, g["game_id"], g["tip_utc"], int(g["published_before_tip"])))
    return {"edition_id": eid, "path": str(path), "sha256": digest, "players": len(x),
            "games": len(sg), "forecasts": len(forecasts),
            "first_tip": iso(sg.tip_utc.min()), "inputs": b["inputs"]}


def forecast_rows(x: pd.DataFrame, pms: dict) -> list[dict]:
    """The edition's forecast rows: every player of `x`, model of `pms` and market (M.MARKETS:
    the five original markets, then the combos pr, pa and ra)."""
    forecasts = []
    for i, r in enumerate(x.itertuples()):
        for model, pm in pms.items():
            for mk in M.MARKETS:
                d = _trim(pm[mk][i])
                forecasts.append({
                    "game_id": r.game_id, "player_id": r.player_id, "name": r.name,
                    "team": r.team, "opponent": r.opp, "position": r.pos, "model": model,
                    "market": mk, "p_play": round(float(r.p_play), 4),
                    "injury": None if pd.isna(r.fantasy) else {
                        "status": r.status, "fantasy": r.fantasy, "detail": r.detail,
                        "as_of": r.as_of_date, "source": r.injury_source},
                    "minutes_expected": round(float(r.min_mu), 1),
                    "line_known": bool(r.has_line),  # nba-0.3 line factors applied (D-044)
                    "minutes_lineup_shift": round(float(r.min_mu - r.min_mu_base), 1),
                    "mean": round(d.mean(), 2), "median": d.median(),
                    "q10": d.quantile(0.1), "q90": d.quantile(0.9), "dist": d.to_json()})
    return forecasts


def edition_files() -> list:
    """Editions in publication order (the file name ends with its UTC publish time; the kind
    label in the middle must not decide the order)."""
    return sorted(NBA_EDITIONS.glob("*/*.json"), key=lambda p: (p.parent.name,
                                                                p.stem.rsplit("-", 1)[-1]))


def latest_edition_path(date_et: str | None = None):
    files = edition_files()
    if date_et:
        files = [f for f in files if f.parent.name == date_et]
    return files[-1] if files else None


def next_date_et(now: datetime | None = None) -> str:
    now = now or utcnow()
    return (now - timedelta(hours=8)).astimezone(NEW_YORK).strftime("%Y-%m-%d")

# Decisions log

Each entry: what was decided, why, and what would change it. Dates are UK dates.

## D-001 (25 Oct 2026) Separate project inside this repository, on the working branch
NFL Props Lab lives in `nfl-props-lab/` on branch `claude/amazing-carson-86b80f`. The
FightBase UFC site (`index.html` on `main`) is not touched, and no Touchline/football files
are added. Raw data, odds and the SQLite store are git-ignored (`data/`); published
editions, coverage reports and ledgers are committed. If the owner prefers a private
repository (as was done for the football project), the folder moves as-is.

## D-002 (25 Oct 2026) Public data: nflverse first; Pro Football Reference data not used for modelling
nflverse release files are downloaded directly (URL patterns of nflreadpy 0.1.5) into an
immutable raw store with SHA-256 and retrieval times. Sports Reference's terms (section 5,
updated May 2023) prohibit using its content to support machine-learning prediction, so
nflverse's `snap_counts` and `pfr_advstats` (sourced from Pro Football Reference) are
ingested for the coverage audit only and are not model inputs, features or labels.
Changes if: written permission, or a licensed snap-count source.

## D-003 (25 Oct 2026) Participation labels from on-field data; never as features
Whether a player took part in a past game comes from nflverse participation (NGS
2016-2022, FTN 2023-2025, CC-BY-SA 4.0, released after each season). Because those files
appear only after the season, they label outcomes and never feed a pre-game feature.
2026 has no participation file yet, so 2026 active players without a recorded stat are
`active_unverified`, not zero and not DNP.

## D-004 (25 Oct 2026) Chronological splits fixed before evaluation
Chosen from coverage before any result was inspected:
- history/training: 2012-2021 (features from 2012; parameters fitted on 2016+ because
  on-field participation labels start in 2016)
- validation (selection, calibration, strategy thresholds): 2022-2023
- untouched test: 2024-2025 (run once with frozen choices)
- prospective: 2026 week 7 onwards (genuine pre-kickoff editions)
2026 weeks 1-6 are a supplementary retrospective period. One debugging pass used three
validation weeks (2023 W5, W9, W14) before the first edition; it found and fixed a
backup-QB participation bug. That use of validation data is disclosed here.

## D-005 (25 Oct 2026) Weekly batch rule
A slate (season, week) is forecast with history strictly before that week. Same-week
earlier games (e.g. Thursday) are not used for the Sunday games of that week.
Parameters are re-estimated for every slate (weekly retraining).

## D-006 (25 Oct 2026) Primary metric and conditioning
Primary comparison metric, fixed before evaluation: mean CRPS of the integer outcome per
market, on the common subset of player-games scored by every compared model, among
players who took part (props on non-participants are void under the usual rules).
Secondary: log score, MAE of the median, bias, 50/80/90% interval coverage, PIT
calibration, and Brier/log loss at fixed milestone thresholds (not offered lines).

## D-007 (25 Oct 2026) Model family and variants
J0 = joint game simulation, participation from history only (cutoff-faithful in
backtests). J1 = J0 plus the week's official injury-report status and the depth-chart
QB1. Historical injury reports and pre-2025 depth charts carry no publication time, so in
backtests J1 assumes they were public at the early cutoff (Friday 4pm ET final report for
Sunday games under NFL policy). J1 is therefore a separately named availability-informed
variant; live editions use J1 with observed retrieval times. A and C are baselines.
No model uses odds, spreads, totals, third-party projections or picks as inputs.

## D-008 (25 Oct 2026) Which edition counts for the prospective record
Every edition is kept. For each game and model, the prospective record scores the last
edition published before that game's kickoff; earlier editions are scored separately.
Fixed now, before any 2026 week 7 result exists.

## D-009 (25 Oct 2026) Late (inactives) edition unavailable
Game-day inactive lists are published about 90 minutes before kickoff. There is no
permitted automated source for them here (NFL.com terms section 1.3 prohibit systematic
retrieval), so the late edition is marked unavailable rather than guessed.

## D-010 (25 Oct 2026) Odds: no key, no ROI
No odds API key is configured. Without real recorded prices there is no ROI, yield or
value claim anywhere. The Odds API documents NFL player props for US bookmakers; it does
not document them for UK bookmakers, and BetMGM UK is not in its UK list. US prices would
be research references only, never "UK-accessible".

## D-011 (25 Oct 2026) v0.2 rejected, v0.3 adopted
Experience-band priors for everyone (v0.2) cut bias but worsened CRPS for established
players. v0.3 keeps them only for players with fewer than 6 games and estimates the
depth-chart QB1 start probabilities from 2016-2021. Evidence: reports/EXPERIMENTS.md.

## D-012 (25 Oct 2026) Stacked primary model X; live headline X1
Per-market linear pools of J0 and the ML challenger M, weights frozen on validation
(experiment 5). X (J0-based) is the cutoff-faithful primary model for research claims; X1
applies the same weights to J1 and is the headline in live editions because it uses the
official report observed before publication (so a player listed Out is never shown with
a history-only participation probability). The joint simulation J remains the source of
game-level scenarios and cross-player coherence; X/X1 are per-market marginals.

## D-013 (25 Oct 2026) Test run executed once
exp06-TEST-frozen-v0.3 ran the frozen configuration (commit ab6a347) on 2024-2025 once.
No change was made because of its results. Further model changes must be validated on
2022-2023 and judged prospectively; the 2024-2025 seasons are no longer untouched.

## D-014 (25 Oct 2026) Ledgers in git only for headline runs
Full ledgers are committed for the selected validation run (exp05) and the test run
(exp06); other experiments commit summaries and manifests with the ledger SHA-256.

## D-015 (25 Oct 2026) v0.4 adopted: measured injury-report participation rates
Experiment 7 (validation): replacing the guessed caps (Out 2%, Doubtful 25%, Questionable
80%) with rates measured on 2016-2021 (Out 0.2%, Doubtful 1.5%, Questionable x0.78)
improves P(plays) for listed players (log loss 0.401 -> 0.385, Brier 0.132 -> 0.130) and
leaves conditional distributions within +/-0.2% CRPS. Only J1/X1 change. Not re-run on the
test seasons (D-013); judged prospectively from the next edition.

## D-016 (25 Oct 2026) v0.4.1 adopted: unavailable quarterbacks cannot enter a game
The 07:43 edition showed an Out quarterback with P(plays) 16% because the early-exit
replacement and the QB cameo ignored the non-starter's availability. Experiment 8
(validation): P(plays) log loss for listed players 0.385 -> 0.371, overall Brier 0.0765 ->
0.0759; conditional CRPS changes are within Monte Carlo noise (the J0-based X, which the fix
barely touches, moved by a similar amount). Earlier editions stay on file unchanged.

## D-017 (25 Oct 2026) Defence profiles are descriptive; position splits stay out of the model
Requested: per-team defence profiles (pass, run, each position, overall). Built as context
with opponent adjustment and per-measure shrinkage fitted on 2012-2021. The stability check
on 2022-2025 shows how little of most early-season splits persists (overall and pass about
25-30% after six games; TE and RB receiving splits 2-16%, out-of-sample skill near zero).
The planned experiment adding position-specific defence factors to the joint simulation
(exp09) was therefore not run: the shrunk factors are within a few per cent of 1 for TEs
and RBs and small for WRs, so the expected gain is below the Monte Carlo noise of a
validation backtest. It can be revisited with a multi-season prior for defences.

## D-018 (26 Oct 2026) Odds key configured; UK region has no NFL player props
The user supplied a free The Odds API key (stored only in the git-ignored `.env`). For the
Monday game (DAL at PHI) the `uk` region listed 20 bookmakers but only game markets
(match odds, spreads, totals): no player props. The `us` region listed core player props at
six books (450 quotes stored at 14:01 UTC, about 6.6% average margin). US quotes are
`research_reference`: they are used to compare the model with a market, never to claim
UK-realisable profit. Raw odds stay in `data/` (git-ignored; the provider's terms forbid
redistribution). The first live run exposed a linking bug (the fixture recurs every season,
so quotes matched every DAL-PHI game and lost their links); fixed and tested, and the
corrected links were appended to the new append-only `quote_links` table rather than
changing stored quotes. Credits used so far: 9 of 500 this month.

## D-019 (28 Oct 2026) NBA added at the user's request; data sources and splits
The original brief excluded the NBA; on 28 Oct the user asked for it explicitly, so the
exclusion is lifted for the NBA only (UFC, association football and college football stay
out). Data: SportsDataverse release assets (player and team box scores, schedules with
tip-off times, daily injury snapshots from 8 Sep 2026), CC BY 4.0 with attribution. Their
content originates from ESPN, whose terms forbid automated collection from ESPN itself; we
never access ESPN, only the openly licensed releases, the same footing as the nflverse data.
The NBA's own injury report is not used: NBA.com terms (sect. 9(iv)) bar use of NBA
statistics in connection with gambling. Splits: fit 2018-2023 (2016-2017 warm-up),
validation 2024-2025, test 2026 (one frozen run), prospective from 2027 (2026-27). Markets:
points, rebounds, assists, 3-pointers made, PRA. Injury reports have no history before
Sep 2026, so their effect can only be judged prospectively.

## D-020 (28 Oct 2026) NBA model v0.1 frozen (N1, empirical minutes)
Validation (2024-2025, 56,071 player-games, week-block 95% intervals): N1 beats the
exponentially weighted average (A, its dispersions tuned the same way) on every market:
points -2.7%, rebounds -2.2%, assists -1.7%, threes -1.1%, PRA -3.8% CRPS. Over/under
probabilities at book-like lines are calibrated within about 2 points. Parameters frozen in
`reports/nba/model/n1_params.json` before the single test run.

## D-021 (28 Oct 2026) NBA test run done; 2026 is no longer untouched
The frozen nba-0.1 was run once on 2025-26 (n03): it beat the recent average on all five
markets with intervals excluding zero (points -2.9%, PRA -4.1%). Further NBA changes are
validated on 2024-2025 and judged prospectively on 2026-27.

## D-022 (28 Oct 2026) Prop-research presentation; lines shown are never invented
The user asked for an app that looks like a commercial prop tool. The app adopts the
generic features (hit rates over recent games against a line, game-log charts, matchup
ranks, projections) under its own name and design; no branding, text, code or accuracy
claims are copied. The line on a card is, in order: the user's own, a stored US market
line (labelled research reference), or the model's fair 50/50 line. Hit rates are
descriptive (how often a player beat a line in the past), not forecasts: the L10 average
was the weakest NBA forecast tested (reports/nba/EXPERIMENTS.md).

## D-023 (28 Oct 2026) NBA defensive matchups: definitions and reliability
Requested: defence by shot type and court area, by opposing position, fouls and free throws,
with filters, a half-court map and player matchups. Each field-goal attempt is placed in one
area by its recorded type (2 or 3) and its coordinates (restricted area within 4 ft;
non-restricted paint; mid-range; left/right corner; left/right wing; top of the arc within
9 ft of centre), so areas never overlap; summaries (2PT, 3PT, paint, corners, above the
break) add areas. Free throws are separate. Positions are the single G/F/C listing per game;
PG/SG/SF/PF are shown as unavailable. Filters are applied to per-game rows for all teams
alike, so ranks compare like with like (1st = allows the least). Split-half reliability on
2023-2026 regular seasons is shown with every split: points allowed per 100 possessions
0.39 after 10 games and 0.84 after a full season; rim attempts allowed 0.89 for a season;
corner-3 percentage allowed is pure noise (0). These splits are context; none feeds the
NBA projections.

## D-024 (29 Oct 2026) Blowout (expected-margin) minutes term not adopted
Suggested by the user: big spreads mean blowouts, and blowouts cut starters' minutes. Tested
on 2024-2025 validation against frozen nba-0.1 (n04), with the margin estimated from team
form because historical spreads are not stored. Two versions (a fitted minutes shift; minutes
error distributions by margin class) both made CRPS slightly worse (points +0.09% to +0.15%,
PRA +0.11% to +0.17%, intervals excluding zero). Starters on big favourites do lose about 0.7
minutes more than in close games, but score about 2.5% more per minute, so their totals were
already forecast without bias. N1 stays nba-0.1, and live builds do not collect spreads. The
spread remains useful context on the slate, not a model input.


## D-025 (29 Oct 2026) Provisional NBA box scores from ESPN game feeds
SportsDataverse publishes box scores about 12 hours after games, so teams on the second night
of a back-to-back were forecast without their previous game, and early lines could not be
used. `npl nba update` now also fetches the ESPN game feed (the same feed SportsDataverse
is built from) for finished games of the last 3 days that SportsDataverse lacks, stores it
unchanged, and builds those games from it, labelled box_source = espn_provisional. As soon as
SportsDataverse has a game, its version is used instead. Check on four 27 Oct games present
in both: same players, starters, positions and statistics (981 values, no real differences).
Settlement may use provisional rows (they matched exactly); a later settlement run picks up the
SportsDataverse version once published.
Superseded by D-046 (3 Nov 2026): nothing is fetched from ESPN; box scores come from
SportsDataverse only.

## D-026 (29 Oct 2026) Visual redesign: liquid glass, player photos, drawn sport marks
Requested by the user. Frosted glass panels over slowly drifting colour fields tinted per
sport, a sliding sport switch and dock, entrance and gauge animations (all off under reduced
motion). Player photos: ESPN headshots for NBA players and the nflverse headshot address for
NFL players, cut to 112 px WebP thumbnails, cached under data/headshots/ (not in git) and
embedded in the snapshot because the hosted page cannot load other sites' images; players
without a photo show initials. Team colours come from the same data sources. The NFL and NBA
logos are trademarks and are not used; each sport is shown with drawn ball artwork instead.
The line editor no longer uses the browser prompt, which hosted pages block.

## D-027 (29 Oct 2026) Team and league logos; NBA defence v position for every stat
The user asked again for NFL and NBA logos and team logos. They are used to identify the sport
and each team (sport switch, page headers, avatars, game tiles, defence tables), next to the
app's own name, with no motion; small WebP copies from the same sources as the data (ESPN,
via the nflverse teams table and SportsDataverse box scores) are cached under data/logos/ and
embedded in the private snapshot. Supersedes the "logos not used" part of D-026.
Defence v position now covers points, rebounds (offensive, defensive), assists, PRA, 3PM, 3PA,
3P%, 2PM, 2PA, 2P%, FTA, steals, blocks and turnovers allowed to opposing guards, forwards and
centres, per game, per 100 possessions or per 36 minutes at the position, ranked 1-30
(30 = gives up the most), with split-half reliability for each position and stat
(full season: guards 0.4-0.7, forwards 0.0-0.6, centres 0.0-0.6; after 10 games mostly
below 0.25). PG/SG/SF/PF stay unavailable in this source.

## D-028 (30 Oct 2026) Picks only where the model is 6-15 points from the market
Over the first two NBA nights (28-29 Oct, 728 props with US lines), the market's margin-free
probabilities were more accurate than N1's overall, and where N1 disagreed by 15 points or more
(141 props) its side won 50% against 71% claimed; at 10-15 points (113 props) it won 63% against
62% claimed. Picks (src/npl/picks.py, `npl picks`) are therefore limited to gaps of 6 to 15
points, in both sports, and each carries an estimate that trusts the gap by a third (market +
gap / 3) with the lowest price worth taking. NBA cards flag 15+ point gaps as not a pick. This is
a selection rule, not a model change, and is reviewed as nights accumulate; two nights are a
small sample.

## D-029 (30 Oct 2026) Returning-teammate weighting of NFL usage shares not adopted
After MarShawn Lloyd's 3 carries against a forecast of 7.1 (Josh Jacobs back from reserve), we
tested giving less weight to a player's past games in which a bigger-role teammate now on the
roster did not play (exp10). On 2018-2021 and on the 2022-2023 validation seasons it made the
prediction of who gets each team's carries and targets worse at every weight tried, beyond noise.
Likely reasons: fill-in roles partly persist, and dropping those games thins the player's
history so his share is pulled further towards the generic position prior. The option stays in
features.py switched off (ctx_absent_weight = 1.0) so the experiment can be re-run; live
editions are unchanged.


## D-030 (30 Oct 2026) NBA picks need a 10-15 point gap; 6-10 point gaps are leans
Across the first two NBA nights (props with a US line, last collection before tip, margin
removed), the model's side won 63% of 10-15 point gaps (70 of 112; the model said 62%, the
market 50%), 51% of 6-10 point gaps (94 of 183; the market said 50%) and 51% of 15+ gaps (72 of
142). NBA picks are therefore limited to 10-15 points; 6-10 point props that pass the other rules
are listed as leans (`npl picks` shows both) and NBA cards say so. NFL picks keep 6-15: only two
NFL games have stored lines (W7 DAL@PHI: model's side 20 of 34, model log loss 0.644 v market
0.692; W8 CAR@GB: 15 of 46, 0.744 v 0.670), too few to choose a band. The band was chosen after
looking at these same two nights and the pattern (good in the middle, nothing either side) could
be luck, so every band keeps being recorded nightly and the rule is reviewed after about ten
nights.

## D-031 (30 Oct 2026) Model v0.4.2: trim a backup's designed-run share from games a returning starter missed
Follow-up to D-029. Instead of down-weighting a player's past games in which a bigger-role
teammate now back on the roster (not listed Out or Doubtful) did not play, those games keep
their full weight and the player's share of designed runs in them is multiplied by 0.7 (chosen
on 2018-2021 from 0.9-0.5). On the 2022-2023 validation seasons this improved the prediction of
who gets each team's designed runs (+0.002 log-likelihood per run, interval excluding zero) and,
in the full backtest with the same seed, X1 rushing attempts CRPS by 0.19% and rushing yards by
0.29% (intervals excluding zero), with every tested over/under threshold for both markets
better. The exact-count log score for rushing attempts was slightly worse (X1 -0.0016 per
player-game); props settle on over/under thresholds, so the change is adopted. The gain is
small. The same trim made target shares worse at every level, so targets are not adjusted.
Live NFL editions from the next publication use v0.4.2; published editions are unchanged.
Example: MarShawn Lloyd's raw share of Green Bay's designed runs before W8 would have been 0.28
instead of 0.38 (he had 3 carries; the W8 forecast was 7.1).

## D-032 (30 Oct 2026) NBA picks skip teams missing a starter the model has barely seen them without
N1 has no adjustment for an absent teammate; the existing rule only caught a teammate newly ruled
out after playing the last game. On 30 Oct Anthony Edwards (Out, missed 1 of Minnesota's 5 games)
left nine Minnesota unders in the pick list, all because the market had moved for his absence and
the model had not. Picks now skip a team when a starter-level player (26+ minutes or 15+ points a
game this season) is listed Out or Doubtful and has missed no more than 2 of the team's games
this season (`picks.stars_out`). Once he has missed more, his teammates' recent games already
show the team without him. A redistribution of his minutes and shots in the model itself is the
proper fix and is not built yet.

## D-033 (30 Oct 2026) NBA editions read injury reports from ESPN's game feeds at publish time
SportsDataverse's injury file is a daily snapshot; on 30 Oct the one available at 14:30 UTC was
dated the 29th (Haliburton still Out, Schroder and Jaylen Brown not yet listed). Editions now
fetch each game's ESPN feed when they are published, store it unchanged (raw store, dataset
nba_pregame_summary) and use its injury report for both teams: listed players take ESPN's
status, unlisted players are taken as available. A game whose feed cannot be read keeps the
snapshot. Each forecast's injury records its source and time; the edition records the feed
hashes (inputs.injuries_live). The Out / game-time-decision adjustments are unchanged.
Superseded by D-046 (3 Nov 2026): editions use the SportsDataverse daily injury snapshot only.

## D-034 (30 Oct 2026) NBA absent-teammate hand-out not adopted; with/without splits shown instead
Handing an absent regular's minutes (and usage) to his teammates was tested on 2021-2023 and
2024-2025 (n05, n05b). Full hand-outs and usage boosts made forecasts worse; handing out half
the minutes helped points, assists and threes by about 0.5% in those games but not rebounds, and
not consistently across both periods. The reason: N1's recent-form minutes already sit between a
player's full-roster and short-handed roles (over-predicted by 1.8 minutes when everyone plays,
about right when a regular is out), so a one-sided adjustment overshoots. Live forecasts are
unchanged (`model.absence_adjust` stays, unused). The pick rule of D-032 remains the protection
against fresh absences, and NBA cards now show the player's with/without splits for each
teammate ruled out tonight (15+ expected minutes; this season and last, same team, latest 20
games each way) so the effect can be judged by eye. A lineup-aware minutes model is queued.

## D-035 (30 Oct 2026) Zone matchups (where a player scores v how the opponent defends there) not used
Asked whether a rim scorer against a defence weak at the rim (and so on) should lean the pick
over or under. Tested on 2024-2025 (n06): beyond N1's overall opponent factor, the zone
matchup moved points by about 0.2 a game and in the wrong direction (players with the best zone
matchups scored slightly below N1, the worst slightly above), consistent with field-goal
percentage allowed by zone being mostly luck. It is not added to the model or the pick rules;
the shot-zone and defence-by-position pages stay as research views.

## D-036 (30 Oct 2026) NBA model nba-0.2: lineup-aware minutes
A player's recent-form minutes mix games in which teammates were missing with full-strength
games, so N1 over-predicted minutes by about 1.4 when everyone played and was roughly right when
a regular was out (n05). nba-0.2 compares the teammate minutes missing tonight with those
missing in the games behind his recent minutes (same team, players listed this season; all and
same position group) and moves his expected minutes by a pooled fit on 2018-2023 (bench players
absorb most of the change; starters little). On 2024-2025 (n07) every market improved: points
CRPS -1.7% when absences are known before tip, -0.5% in a pessimistic version where a first
missed game is a surprise; it adds nothing if absences are only guessed from recent
appearances, so live editions use ESPN's injury report (D-033): players listed Out count as
missing, game-time decisions by their chance of sitting, everyone else by the availability
model, scaled down in a team's first ten games, where that model over-predicts absences (factor
measured on 2018-2023). Shots per minute are unchanged; the starter-out pick rule (D-032) stays.
nba-0.1 parameters are kept (reports/nba/model/n1_params_nba-0.1.json) for earlier editions.

## D-037 (31 Oct 2026) Lineup-aware minutes switched off in live NBA editions after one night
First live night of nba-0.2 (30 Oct, final edition v the nba-0.1 early edition, 229 players who
played): CRPS worse by 1.4-2.4% on points, rebounds, assists and PRA; minutes error 4.88 v 4.74.
The 108 players shifted up (+2.1 minutes on average) played what nba-0.1 expected (actual minus
nba-0.1 +0.07); the 23 shifted down moved the right way. So the live estimate of teammate
minutes missing (injury report plus the availability model, scaled early in the season) runs
above the observed absences the adjustment was fitted on, which is the failure n07 warned about
(no gain when absences are only guessed). Live editions go back to nba-0.1 parameters
(live.LIVE_PARAMS); nba-0.2 and its code stay for backtests. To switch it back on: build a
history of the ESPN pre-game injury reports now stored at every publish (D-033), fit and test the
adjustment on reported absences rather than observed ones, then check it prospectively.

## D-038 (1 Nov 2026) Simple baseline S built; its line-gap rule is tracked, not used for picks
Stopped by D-049 (5 Nov 2026): the line-gap rule makes no new flags; the Simple baseline still
shows on cards.
Asked for a simple baseline (season average x opponent factor x rest factor x minutes trend)
and to bet when it beats the book's line by 1-2 points, tracking 50-100 bets. Built as
npl.nba.simple (rest factors fitted on 2018-2023) and shown on NBA cards as "Simple". It is
nearly as accurate as N1 on 2024-2025 (points mean absolute error 4.61 v 4.59) and better than A.
But against the 957 eligible props with US lines so far, its gap rule won about half its bets at
every gap from 0.5 to 2 points and lost 10-38 units, because the bookmakers' lines already
contain everything S knows: a season average, the matchup and rest are public. The tracked pick
rules won 84 of 144 on the same props. `npl picks --sport nba` now also lists the S gap bets
(1+ point) as a tracking list so the user's 50-100 bet test runs on its own record; it is
reviewed with the pick rules after about ten nights.

## D-039 (1 Nov 2026) A player's record against top defences is shown as context, not used to pick
Asked whether players' history against the best defences (did they beat or miss what was
projected) should inform picks. n09, independently re-checked by three separate reviews (ranks
recomputed cell by cell, persistence rebuilt with different definitions, the picks' histories
rebuilt from raw tables): a player's top-defence effect barely repeats from one season to the
next (correlations about 0.00-0.03 in the regular season), so after shrinking for noise it is
worth 0.1-0.3 points at most; N1's opponent factor already removes about 80% of the average
defence effect. The useful part of a player's history is his role: minutes and team by season,
which the pick review now checks (old seasons can mislead, e.g. Poeltl's minutes and rebounds
have fallen from 9.6 a game in 2024-25). Queued: star scorers v top points defences (a
hypothesis found after the fact) and N1 running about 1 point high on points so far this season.

## D-040 (2 Nov 2026) Historical bookmaker lines bought for one month (The Odds API 100K plan)
The user bought one month of the 100K plan to test the models against real past lines. Fetched
with npl.sources.odds_hist (hard credit floor, resumable): every 2024-25 NBA regular-season game
(1,230 games, 905k quotes, 61,450 credits), every fourth game date of 2025-26 (302 games, 324k
quotes, 15,000 credits) and the 2023 NFL season (284 of 285 games, 251k quotes, about 19,700
credits), each 3 hours (NBA) or 2 hours (NFL) before tip/kick-off, US books, core markets.
Raw responses and quotes stay under data/ (git-ignored; the provider's terms forbid
redistribution); only aggregates are committed. The key is in .env only.

## D-041 (2 Nov 2026) Verdict: the NBA model does not beat the bookmakers; picks are research only
Against 71,922 real 2024-25 props (n10, re-checked by four independent reviews: bug and fairness
audit, from-scratch recomputation, a holdout search over 1,182 rules, and the lineup model), the
market's margin-free probabilities are clearly more accurate than N1 (log loss 0.6856 v 0.7052),
the best blend gives N1 a weight of 0.08 and gains essentially nothing, and every gap band loses
at the best US price (pick band 10-15: 51.2%, -2.2%); at BetMGM alone the bands lose 2-5%. The
2025-26 sample says the same. No rule chosen on the first half of 2024-25 held up on the second.
So the NBA pick lists have no demonstrated edge: `npl picks` and the app now label them research
only. The live record (D-028, D-030) was too short to show this. The NFL is the same (exp13, 2023,
10,315 props): market log loss 0.690 v X1 0.721, NFL pick rule 50.2% and -3.8%, overs -12%. Next steps, if any, are
model-side (N1 is biased low on props and overconfident) and must be tested on these stored
lines before any pick is presented as a bet again.

## D-042 (2 Nov 2026) Correction to D-036: the lineup-aware minutes gain was inflated by a leak
n07 counted every candidate who did not play as known-absent before tip. That includes healthy
coach's-decision DNPs, which depend on the game itself (deep-bench minutes lost to them average
about 27 per team in close games and 7 in blowouts), so the validation gains (points CRPS -1.7%)
partly came from the final margin. Refitted on absences knowable before tip and scored on real
lines (n10 review), nba-0.2 closes about 27% of N1's gap to the market and still loses to it. This
also helps explain its live failure (D-037). nba-0.2 stays off; any future version is fitted on
pre-tip absences only (stored ESPN reports, D-033).

## D-043 (2 Nov 2026) Calibrated probabilities live; old pick rules retired; one frozen rule tracked on paper
n11 tested fixes for N1's two weaknesses on the stored real lines (fit 2024-25, one test on the
2025-26 sample). A per-market logistic recalibration removes the lean to unders and the
overconfidence (test calibration slope 0.97, mean over chance 0.490 v 0.485 actual) and cuts log
loss from 0.706 to 0.688, level with the market (0.687) but not better. Its slopes show the
model's own view adds almost nothing to the line for points and PRA, a little for rebounds,
assists and threes. A market-anchored blend (about 95% market) ties the market; its EV >= 2%
rule was positive at face value in both seasons but not significantly. The NFL model carried no
usable information beyond the market. So:
- NBA cards show the calibrated model chance at the bookmakers' line (npl.nba.calib, parameters
  in reports/nba/model/calibration.json; valid near real lines only, not for any typed line).
- The 6-15 / 10-15 pick rules and the NFL rule are retired. `npl picks --sport nba` now lists the
  frozen market-anchored rule (EV >= 2% at BetMGM, else best US price, flagged) and the simple
  baseline as paper tracking only; the NFL command reports that picks are retired.
- The anchored rule is judged on its paper record after about 3,000 tracked props (a 2% edge
  needs that many to show); until then nothing is presented as a bet.

## D-044 (3 Nov 2026) Audit fixes: paper record, regulated prices, corrected consensus, BetMGM-only tracking
A two-stage audit (online research, code audits, then every proposed fix tested on the stored
real lines under the fit-2024-25 / test-2025-26 protocol and checked by an independent verifier
who tried to knock it down; reports/AUDIT_2026-11.md) found the arithmetic sound but the
market definitions and the tracked rule loose. Changes:
- **Paper record** (`npl track`, src/npl/track.py, table tracked_props, append-only): each prop a
  rule flags is recorded once, at its first flag, with line, price and book; settled from box
  scores (did not play = void; a push is graded as one; a missing stat stays open) and scored by
  profit with slate-block intervals and by closing-line value against the margin-free consensus
  at the last stored snapshot before tip-off.
- **Takeable prices** (src/npl/books.py): best prices come from regulated US books' main lines
  only. Offshore books (Bovada, BetOnline and others) still inform the fair price, but their
  quotes, ladder rungs and arbitrage-implying pairs had inflated earlier research returns; the
  D-043 rule's fallback was priced only offshore on 27.5% of its 2025-26 bets.
- **Consensus**: one vote per book at its most balanced line (the old mode over quote rows let
  BetRivers and Bovada ladders and 4,590 duplicate rows outvote other books, biasing the line
  low on 1.8-2.9% of props); a book quoting two prices for one line is dropped from that prop;
  fair = mean over every two-way price at the consensus line (limiting it to main-line voters
  was slightly worse in all three seasons, so it was not adopted); BetMGM is priced only at its
  own main line; an arbitrage flag. Market log loss moves by 0.0004 or less.
- **N1 nba-0.3 live** (live.LIVE_PARAMS): nba-0.1 plus three fixes that passed the protocol
  and an independent check: the minutes table centred at the fractional expectation instead of
  the rounded one (numerical hygiene), rate factors for players with a posted line (pts 1.030,
  reb 1.021, ast 1.030, threes 1.051, fitted on 2024-25: the model ran low for exactly the
  players the books price) and points with variance proportional to the mean (phi 2.26). On the
  2025-26 sample raw log loss 0.7058 -> 0.7027 (-0.0031 [-0.0046, -0.0017]), mean P(over) minus
  actual -0.026 -> -0.003, points CRPS -0.8% for all players. Through the calibration it is
  worth almost nothing (0.68815 -> 0.68803) and nothing beyond the market. calibration.json now
  holds coefficients per model version (refitted for nba-0.3 on 2024-25) and calib refuses a
  mismatch; each card uses its edition's version. The line factors need the odds snapshot, so
  an edition published before the day's odds pull has none: publish again after pulling lines.
  Rejected: league-drift multiplier, minutes-rate link, dispersion refits, opponent-weight
  refit (no gain now), injury-report absences (better raw forecasts but no gain after
  calibration and none against the market; season-start flaw).
- **Tracked rule** changed before its first recorded run: `nba-anchored-ev2-mgm@D044` = the
  anchored stack for nba-0.3 (recorded only from nba-0.3 editions), EV >= 2% at BetMGM's
  price, no fallback. On the fit season the fallback leg lost at regulated prices (-8.5% on
  283 bets; -9.3% on 67 in 2025-26). Backtested exactly as coded
  (reports/nba/experiments/n12_audit): with nba-0.3, 686 bets +8.6% [+0.9, +15.8] in 2024-25
  (in-sample for the stack) and 220 bets +11.5% [-1.4, +23.6] on the 2025-26 sample (examined
  before); with nba-0.1, 713 bets +7.9% and 225 bets +13.1%; claimed EV about +3.3% in each.
  Rebounds carry most of it; points and PRA lost in 2024-25 on few bets. This is not an edge:
  89-95% of these bets had BetMGM as the strict best
  regulated price (off-market soft-book prices of the kind that get limited), the market split
  was not pre-registered, and they are US prices a UK customer cannot take. Leave-one-out fair
  prices were tested and not adopted (no support on the fit season).
- **Judging**: D-043's 3,000-prop checkpoint is withdrawn. A 2% edge needs about 14,000
  independent bets (more with same-night correlation) to show in profit with 80% power;
  closing-line value shows a real 1-2% within a few hundred. The rule is judged on CLV first,
  after at least 100 tracked bets, and nothing is staked unless CLV is positive with an interval
  above zero.
- Smaller fixes: voids and pushes are no longer counted as turnover (money.py); the calibration
  logit clip matches its fit; opponent factors use the live parameter set; the odds puller
  defaults to the us region (UK requests return no props and cost credits).

## D-045 (3 Nov 2026) Data-source conflicts found by the audit
Two conflicts with D-019's source rules came to light while comparing the app with another
props app:
- **NBA official injury reports.** The stage-2 audit (D-044) and a news check on 3 Nov
  downloaded the NBA's injury-report PDFs (about 780 files) to test absences known before the
  odds snapshot. D-019 excludes that source (NBA.com terms sect. 9(iv): no use of NBA
  statistics in connection with gambling). The instruction came from the assistant running
  the audit and broke the project's own rule. All copies and derived tables were deleted on
  3 Nov; the app never used them; the absence model they fed (L25) was not adopted. Not to be
  used again.
- **ESPN game feeds.** D-019 says the project never accesses ESPN (Disney Terms of Use sect.
  2.B.x forbid access "using a robot, spider, script, or other automated means"), yet D-025
  (provisional box scores) and D-033 (publish-time injury reports) fetch ESPN's public game
  feeds, about 220 so far. The docs and the app's Data and method page said otherwise and are
  corrected. Keeping or dropping these fetches is the user's decision; dropping them means
  editions use the SportsDataverse daily injury snapshot (about 18:40 UTC) and box scores
  arrive the next morning.
The ESPN decision was made in D-046 (3 Nov 2026): the fetches were dropped.

## D-046 (3 Nov 2026) ESPN dropped; game lines, closing snapshots and context stats added
Follows D-045. Part of a build that gives the app the research context other props apps show,
from data the project may use.
- **No ESPN access**, neither its game feeds nor its images. Box scores come from SportsDataverse
  only, so a game arrives the next morning. Injury news comes only from SportsDataverse's daily
  snapshot (about 18:40 UTC); each edition records which snapshot it used and when it was
  published, and says that later news is not included.
- **Photos and logos are cache-only**, for the NBA and the NFL: the thumbnails saved before
  3 Nov 2026 are shown and nothing is downloaded (NBA photos and all logos came from ESPN, NFL
  photos from NFL.com, whose terms sect. 1.3 forbid systematic retrieval). Without one the app
  shows initials or the team's abbreviation.
- **Host guard** (util.BLOCKED_HOSTS): the HTTP helper refuses ESPN's hosts (every country
  site, espncdn.com, espnfc.com, espncricinfo.com, espndeportes.com), NBA.com, nba.net,
  wnba.com and NFL.com before any request. Redirects are followed by hand and each hop is checked
  before it is requested; a response whose address or redirect history is on a blocked host is
  refused too. (The rule was widened in the follow-up below.)
- **Game lines** (moneyline, spread, total) for a whole slate from The Odds API's featured
  markets: one call, 3 credits a slate for the us region, stored in the append-only game_lines
  table. The props pull no longer makes the /markets pre-call (event odds cost only the markets
  returned, and an event without props costs nothing). No paid call may leave fewer credits than
  the floor (NPL_ODDS_FLOOR, default 400); skipped calls are listed.
- **Closing snapshots** (`npl close`): shortly before tip-off, event odds for the tracked
  markets only, of games that have not started by the provider's start time (from the free
  events call; a start more than 10 minutes from the recorded tip-off is warned about), so
  closing-line value has a late snapshot. `--rule` limits it to some rules' props. (A re-check
  before each call was added in the follow-up below.)
- **Complete boards.** The stores keep a row once (quotes are unique on the provider's
  per-book market update time and the price; game_lines likewise, without our observation time),
  so a later pull stores nothing for a book whose market did not change. Readers rebuild the
  board per bookmaker: for each game, market and bookmaker, that book's rows from its own latest
  observation at or before the reference time, ignored when more than 12 hours older. This
  applies to the card consensus, the stored lines on cards, the game lines and closing-line
  value; the duplicate and conflicting-price rules of D-044 apply to the rebuilt board.
  (Replaced by the pull log in the follow-up below; this rule is now the fallback.)
- **Context definitions** (npl.nba.extras; context only, never a forecast input). Usage =
  (FGA + 0.44 FTA + TOV) x (team minutes / 5) / (minutes x team (FGA + 0.44 FTA + TOV)), the
  team's TOV being the team box score's total, team turnovers included. Fourth-quarter share =
  fourth-quarter points / all his points, overtime counted in that total and shown separately. A
  close game has a final margin (after any overtime) of 5 points or fewer. Ranks: 1 = allows
  least, or the highest DREB%. A game without a stored line stays blank: lines are never
  back-filled. Position groups are G, F and C. Displayed figures are rounded half up.
- **Lean rule** on NBA cards: the calibrated model chance minus the market's margin-free chance
  at the bookmakers' line. Under 3 percentage points either way is "no lean". No model view
  where the calibration slope is below 0.2 (points and PRA under nba-0.3; the props payload
  carries each market's slope for the edition's model). No lean in thin markets: fewer than 3
  books, or no price from a regulated book.
- Fewer than 5 games (or player-games) are marked "tiny sample".
- The offline snapshot embeds US prices, so it is written under data/ (git-ignored) and is
  refused above the host's 16,000,000-byte limit.

Follow-up (3 Nov 2026, after a re-verification of this build):
- **Pull log and board rule.** The 12-hour rebuild could not tell an unchanged book from one that
  had withdrawn its market, and a pull in which nothing changed left no trace (a closing pull
  with no changes gave no closing-line value). The append-only table odds_pulls records every
  stored event-odds and featured-markets response: per event, each bookmaker-market with the
  provider's last_update, each market asked for, our game id and the pull's observed_at
  (`npl backfill-pulls` logged the 67 responses already stored: 1,754 rows). Boards are rebuilt
  from it (npl.books.pull_board): for each event and market, the latest pull at or before the
  reference time that asked for that market, and each bookmaker-market in it with the stored
  rows whose quote_time equals its last_update. A book missing from that pull drops out, an
  unchanged book stays, and the board is dated by the pull's observed_at (closing-line value's
  close time and lead, the card's seen time, the game lines' seen time and number of pulls).
  Events and markets that no logged pull asked for fall back to the 12-hour rebuild. Used for
  the card consensus, the stored lines on cards, the game lines and closing-line value; on the
  data stored so far every board came out as before.
- **npl close** checks each game's start time again (a free events call for that event)
  immediately before its paid call, and skips a game that has started or starts within 2
  minutes; the plan applies the same rule.
- **Host rule** (util.blocked_host, on the lower-cased host): refused when any dot-separated label
  starts with "espn" (every ESPN domain whatever its country or suffix, such as espn.com.mx,
  espn.cl, espnfc.us and espnscrum.com, with their subdomains, and espn.akamaized.net), or when
  the host is nba.com, nba.net, wnba.com or nfl.com or a subdomain of one.
- **Logos are cache-only**: fetch_logos requests nothing (it could still fetch from a host that
  was not blocked).
- **Slate injury counts:** each /api/nba/slate game carries "injured", out (Out or out for the
  season) and questionable (any other status) for both teams, from all of the edition's players,
  so the offline copy shows the same counts. The copy also records its card threshold
  (snapshot_min_p_play) and its player pages (snapshot_player_pages), and the grid note states
  the cap used (up to 10; 5 in the offline copy).

## D-047 (3 Nov 2026) Factor tabs and a parlay helper taken from another props app; no picks
The user runs a private "Claude v Rotobot v ChatGPT" parlay contest and asked us to audit
Rotobot, a US subscription props app, and copy it, after its "Strong signal" Jalen Green
(PHX) under 22.5 PRA at -118 lost: he played 36 minutes for 11 points, 8 rebounds and 8 assists
(27). Public research (about a dozen public pages read once and not kept; its terms forbid
scraping, and nothing here fetches its data): it sells "AI picks", but we found no published
pick record, win rate, profit, closing-line value or calibration, and no named data supplier or
licence; its own terms say no tool can predict outcomes reliably. Our checks of the Green
card: its with/without split for Mark Williams had the wrong sign in our box scores (+7.3 PRA
without him in the 2025-26 regular season, confounded by minutes); its 93% "sharp money" was
on the game total, not the prop; the under needed 54.1% at -118 against a margin-free market of
51.6%.
- **Backtest (R2, 3 Nov 2026).** Its four factor tabs, written as rules before any outcome was
  seen and not tuned, on the stored real lines (snapshots about 3 h before tip; fit 2024-25,
  71,922 props on 164 dates; test the 2025-26 sample, 18,751 props on 42 dates). Test season,
  favoured side's hit rate v the market's margin-free chance of it, flat ROI at the best
  regulated price: form, 3 of last 4 on one side of the line (T4) 52.7% v 51.6%, -2.4% [-4.4,
  -0.4]: it beat the fair chance in 2025-26 but not in 2024-25 (51.3% v 51.7%, -5.0%) and lost
  money in both; 4 of last 5 53.9% v 52.1%, -1.2% (2025-26 only: re-check on 2026-27 data);
  matchup, opponent top or bottom 10 for what it gives up to his position group (MU) 50.4% v
  50.1%, -3.6%, a real
  effect the line already carries (57-73% of it); underdog by 7+ (GS) 51.0% v 50.7%, -4.1%, no
  effect; fourth-quarter share below the league's (Q4) 51.5% v 50.7%, -3.2%, no effect; a
  25-minute regular missed the last game (RA) 48.0% v 49.3%, -6.8%, the line moves about 87% as
  much as output; minutes drop (RM) 50.0% v 50.7%, -5.9%, no effect. None of the 8 rules made
  money at the best regulated price in either season (16 of 16 returns below zero, 12 with the
  whole interval below zero; each return counts only the props with a regulated price, 94-99%
  of them: T4's 44,018 of 44,754 in 2024-25), and none measurably improved on the market's own
  forecast in the test season (the rule added to the market's margin-free chance: log loss per
  prop between 0.00003 lower and 0.00019 higher, Holm p 1.0 for each). Three or more of the four
  agreeing (CB), the nearest testable reading of a "strong signal", did neither: it won 51.2% v
  51.4% on 1,592 test props (ROI -4.1% [-7.9, -0.2] on the 1,537 with a regulated price); all
  seven rules in one model did no better than the market alone (test log loss +0.00015
  [-0.00020, +0.00049]). Note the narrower claim: a rule's side can beat the fair chance and
  still lose money (form in 2025-26, matchup in 2024-25), so the app never says a rule did not
  beat the margin-free price. Rotobot's own label on the Green
  card sat on three neutral tabs and one unfavourable, so it is not factor agreement, and its
  basis is not shown. Our frozen factors on that card: form under (15, 15, 28, 6), matchup over
  (GS gave up the 6th-most PRA to guards), role too early (4 games), so no agreement.
- **Taken (features and ideas only).** Four factor tabs on every NBA card in the props payload
  (`factors`: matchup, form, game_script, role, each with lean over / under / neutral /
  unknown, a one-line headline in our own words from our numbers, its key figures, the
  backtest's reliability label and `tested`, one line for each season (fit 2024-25, test the
  2025-26 sample) with that rule's figures; `overall` counts the leans and says how such factors
  did when tested; npl.nba.factors). The matchup's figures give its place both ways: rank_most
  counted from the most allowed (the rule's own order, tied teams sharing the better place) and
  rank from the fewest. Each lean is the frozen rule applied exactly as tested,
  to games that started before the earlier of publication and his game's start: on the 2 Nov
  slate the live code reproduced the backtest code's leans on 450 of 450 matchup rows, 372 of 372
  lined form props, 30 of 30 team absentee sets and 332 of 332 minutes checks. "unknown" marks a
  rule that cannot be applied (no line, opponent under 5 games, no game lines stored, under 5
  games). The game-script spread is our stored pre-game game line (median of regulated books),
  not the near-close play-by-play spread the backtest used; fourth-quarter share is shown as a
  figure only. A parlay helper: each card's market_line carries fair_under beside fair_over, and
  npl.parlay.fair_combo multiplies the legs' margin-free chances as if independent, gives the
  fair decimal odds and the EV at an offered price, and flags legs from the same game ("same
  game, chances not independent"), of the same player and from thin markets (under 3 books);
  /api/nba/parlay does the same for the live server.
- **Not taken.** Picks and "strong signal" labels: nothing passed the test above, so nothing is
  called a pick, strong or a signal (D-041, D-043). Sharp-money splits: we found no named source,
  the Green figure was for the game total, and we hold no split data to test. Line moves since the
  open: no opening prices are stored (closing snapshots began in November 2026). Play types and
  tracking stats (rebound chances, potential assists): no data we may use (the NBA's own
  tracking data, whose terms bar gambling use, D-019). Bet links and one-tap betting: the app is
  research only and quotes US books a UK customer cannot use. None of its text, names, logo,
  colours, illustrations or layout; the app keeps its own design and does not present itself
  as, or imply any connection with, that app.
- **Front end.** The four tabs carry our own names, in this order: Opponent (matchup), Recent
  form (form), Minutes & usage (role) and Game outlook (game_script); the payload keys are
  unchanged. They sit on the card sheet and the NBA player page: each shows its lean, headline
  and reliability label, the context figures that belong under it, and a fold-out with the rule
  in words and its result in each season (`tested`). The parlay check: "Add to parlay check" on
  a card with a US line, then over or under at that line (each side's margin-free chance shown);
  a counter opens a sheet with the legs, the combined chance and fair odds, and the expected
  value at odds typed in (decimal, US or fractional), with the same-game, same-player and
  thin-market flags. Up to 12 legs, one per player and market. The leg list is stored in this
  browser only (localStorage, per viewer; nothing is sent to the server): a saved leg whose
  game, edition, card or US line no longer matches the board is listed but left out of the
  sums. The page's arithmetic is the JavaScript twin of npl.parlay; tests/test_parlay_js.py runs
  it with node against npl.parlay on 430 cases.
- **Offline copy.** Factor tabs are kept only on cards with a bookmaker line (the universe the
  rules were tested on; flag snapshot_factors_lined_only); on the other kept cards they would
  add about 0.7 MB. What every card repeats is kept once, in factor_tests, and a short script
  (REHYDRATE) puts it back on each card before the app starts: the `tested` lines (1.7 KB a card
  as the page encodes them; snapshot_tested_shared) and, since the final fixes, each factor's
  reliability label (factor_tests.reliability, by lean) and the overall line's closing sentence
  (factor_tests.overall; snapshot_labels_shared); the matchup and role figures are cut to those
  the tabs show. A lined card's tabs now take about 0.73 KB (1.2 KB before), and a card with a
  line about 1.05 KB more than one without. The page with the README's defaults (NFL 0.9, NBA
  0.7): about 14.76 MB of the 16 MB limit, measured on 3 Nov with this build on
  the 2 Nov slate (1,410 NBA cards, 352 with a line); at the old NBA default of 0.6, about 15.28 MB
  (about 15.44 MB before the labels were kept once; the 15.35 MB first written here did not
  match its build, which measured 15,385,610 bytes). The NBA default went up to 0.7 because the
  same slate with about 900 lined cards, simulated from those per-card sizes, would come to
  about 15.86 MB at 0.6, over the 15.5 MB we keep under (about 15.34 MB at 0.7).
- **Review fixes (3 Nov).** Tab names: the first build showed the tabs under the other app's
  names (matchup, form, game script, role); they now carry ours (above). Leak: the cards' logs
  were cut at the edition's publication, and the 2 Nov final was published at 01:13 UTC, after
  9 of its 15 games had started, so once their box scores arrived a player's own game that night
  entered his card log (191 players) and could enter the form count (it changed no lean that
  night: none of those games had a stored line). Every box-score input now stops at the earlier
  of publication and his game's start, strictly before (npl.nba.factors.cutoffs): the card log
  and the form count, the matchup and role rules' season, the team's previous game behind
  "teammates out", and the opponent ranks on cards and game pages (as of the slate's earliest
  cut-off); a test publishes an edition after a start with the box score stored. The form label
  "the price already allows for recent form" did not match the figures beside it (52.7% v a fair
  51.6% in 2025-26) and now reads "Beat the fair chance in one season, not the other; lost money
  at the best regulated price in both. No edge."; the summary line says the same. The server
  gzips responses of 1 KB or more (level 6: the NBA props body of 2 Nov, 14.2 MB, goes as
  0.94 MB); the ledger download, already gzip, is sent as it is.
- **Final fixes (3 Nov).** Wording: "no figure beat the bookmakers' margin-free price" was not
  what the tests showed (form's side beat the fair chance in 2025-26); the module, the summary,
  the cards' overall line and this entry now say what they did show: none of the rules made
  money at the best regulated price in either season, and none measurably improved on the
  market's own forecast in the test season; neither did three or more agreeing. Each season's
  tested line now says its return counts only the props with a regulated price ("return -5.0% on
  the 44,018 with a regulated price (95% interval ...)", roi_props from the run's summary).
  Our own words where the backend still used the other app's tab words or the old rank notes:
  "these checks need 5 games", "the opponent's figures and absent teammates", places "counted
  from the most allowed" in the matchup and defence notes (no "Rank 1 = ..." sentence), "once it
  has played 5 games". The matchup evidence carries rank_most. Parlay: an infinite price (or
  NaN, or text) is refused in the same words as any bad price, so /api/nba/parlay?price=inf
  answers 422 (it was a server error). Pre-game lines: the cards' US line, and the form count
  against it, read only quotes observed before the game's start and pulls taken before it (by
  the provider's start time and ours); before, a pull taken in play could set a card's line.
- What would change this: a factor rule making money at the best regulated price and improving
  on the market's own forecast on clean 2026-27 data (the next untouched holdout), first by
  closing-line value, before anything is labelled more than context.

## D-048 (5 Nov 2026) NBA combo markets P+R, P+A and R+A added; untested against prices; opt-in pull
The user asked for three two-stat combo markets beside points, rebounds, assists, threes and PRA:
points + rebounds (`pr`, "Pts + Reb", P+R), points + assists (`pa`, "Pts + Ast", P+A) and
rebounds + assists (`ra`, "Reb + Ast", R+A). **We hold no past bookmaker lines for any of them,
so nothing about them has been tested against prices.** Every place a combo chance or lean is
shown says so; nothing is called a pick or a signal.
- **How they are built.** Exactly like PRA, from the same per-minute points, rebounds and
  assists forecasts: the parts' count distributions are convolved at each minutes value and mixed
  over the minutes distribution (P+R reuses PRA's first convolution, points with rebounds). The
  parts are independent once minutes are known (n13 below measures what that leaves out).
  Opponent factor and rank for a combo use one stat (npl.nba.model.OPP_STAT: points for P+R and
  P+A, rebounds for R+A). Baselines A and C borrow PRA's untuned dispersion (COMBO_DISP_A = 8.0).
  The simple baseline S gained rest factors for the three combos; its five stored entries in
  reports/nba/model/simple_rest.json are unchanged byte for byte. The model version string stays
  **nba-0.3**: the five original markets' numbers are bit-identical to the pre-combo code
  (tests/test_nba_combos.py::test_original_markets_are_bit_identical_to_the_pre_combo_code,
  against tests/fixtures/nba_pmf_reference.npz made from the committed code; also checked on the
  real 4 Nov frame, 533 players, and on all 32,526 n13 backtest rows). A known approximation the
  combos inherit from PRA, not new: summed markets are mixed on every other minute at mins + 0.5,
  so a combo's mean can sit up to about 4% above the sum of its parts' means for players with
  about 2 expected minutes (median gap 0.002 or less on the 5 Nov frame). Putting the summed
  markets on the full grid would move PRA too, so it would need a new version string.
- **Proxy calibration (n13): not adopted.** Proxy line = the sum of the parts' main lines (the n10
  consensus calibration_v4 was fitted on), tested first on PRA against its real lines with a
  criterion fixed before the run: (1) slope within 0.10 of the real-line fit, (2) cost on real
  2025-26 PRA lines at most 0.001 nats per prop, (3) the upper end of its 95% interval below
  0.002. Real PRA line minus proxy: mean +0.43 (2024-25, 14,141 player-games), equal within 0.5
  in 49%, within 1.0 in 97%. Fitted on proxy v real PRA lines (2024-25): b 0.038 v 0.002, a +0.073
  v -0.015. On 3,563 real 2025-26 PRA lines the proxy fit cost +0.0009 [-0.0006, +0.0024] nats:
  (1) and (2) pass, (3) fails. The proxy sits about 0.4 low, so its level would put the over
  about 2 points too high at a real line; the real-line fit itself only ties a coin flip on PRA
  (-0.00004 [-0.0003, +0.0002]). So calibration.json has **no calibration_combo_proxy block**,
  every combo card has p_cal_market null and p_cal_basis null, and the app shows "No tested model
  view for this market (no past lines)" at a US line. Combo fits on proxy lines were run for
  description only: their slopes swing with the arbitrary rounding of the whole-number proxy (P+R
  b 0.094 v -0.008, R+A 0.397 v 0.174), and raw combo chances scored worse than a coin flip at
  those lines (log loss 0.70-0.72 v 0.693). Dispersion (2025-26 test): variance ratio P+R 1.10
  [1.01, 1.24], P+A 1.08 [0.98, 1.22], R+A 1.06 [0.98, 1.20], slightly too narrow; rebounds
  correlate with points and assists beyond shared minutes (about 4-5% of P+R's and R+A's
  variance), points and assists do not. No model change was made. npl.nba.calib refuses to apply
  any other market's coefficients to a combo (calibrated() and anchored() raise KeyError);
  combo_calibrated() reads only a combo's own proxy block and never falls back.
- **Odds: opt-in only.** The provider keys (checked on its betting-markets page, 4 Nov 2026, no
  API call) player_points_rebounds, player_points_assists, player_rebounds_assists and their
  _alternate versions map to pr, pa, ra. The default NBA pull still asks for exactly the five
  markets. `npl quotes --sport nba --combos` adds the three combos, up to 1 credit per combo market
  per game per region (about 3 more credits per game for US); `npl quotes --sport nba --dry-run
  [--combos]` prints the markets and the estimate with no call of any kind. `npl close` still
  prices tracked markets only. No combo prices have been pulled.
- **Frozen rules unchanged.** nba-anchored-ev2-mgm@D044 and nba-simple-gap1@D038 are restricted
  explicitly to npl.picks.TRACKED_MARKETS (pts, reb, ast, fg3m, pra); combos are skipped before
  any calibration is called, so both rules keep exactly their frozen population. live.posted_lines
  counts only the five markets, so a combo line can never set has_line or move the five markets'
  numbers; a card's line_known keeps its per-player meaning (a line in any of the five).
- **App.** Combo cards carry untested: true and p_cal_basis; the props payload adds market_short,
  market_info (label, short, parts, opp_stat, tested, calibration) and combo_note; factor tabs on
  combo cards are marked tested: null with the untested label, and none of the five markets' test
  figures is shown for them. A combo tab appears only when the board has cards for it. Offline copy:
  combo cards only for players the books price (snapshot_combos_lined_only), slimmed to what their
  parts do not already hold and rebuilt exactly in the page (snapshot_combos_slim; node checked
  1,831 of 1,831 cards rebuild to the server's).
- **Sizes.** Snapshot with current data and default thresholds: 14,515,245 bytes on 4 Nov with the
  stored edition (no combo cards yet); the same build from a scratch rebuild of the 4 Nov final
  with combos: 14,827,037 bytes (+311,792; 516 combo cards for 172 priced players). Editions grow
  about 68% (4 Nov final 3.77 MB to 6.35 MB with combos in N1, A and C).
- **Open.** Edition size in git (records/editions/nba is already 34 MB): publishing combos for N1
  only would cut the growth to about 27%. Snapshot headroom: D-047's 15-game, 900-lined-card
  estimate (about 15.34 MB) would be about 15.7 MB with combos, over the 15.5 MB we aim for but
  under the 16 MB limit. What would change the combos' status: real combo lines pulled with
  `--combos` over enough nights to fit and test a calibration on them, first by closing-line
  value, before any combo chance is shown as more than the raw model.

## D-049 (5 Nov 2026) Simple-baseline rule stopped; the BetMGM rule continues
The user asked to stop the simple rule (nba-simple-gap1@D038) and keep the BetMGM rule
(nba-anchored-ev2-mgm@D044). Its paper record at the stop, over two slates (2 and 4 Nov ET):
336 flagged, 165-169 with 2 void, -21.15 units at the recorded US prices (ROI -6.3%, no
interval yet), 165 wins against 169.0 the closing prices expected, and closing-line value
-4.59% on the 224 bets with a closing snapshot (6.2% of them positive, close a median 15
minutes before tip). That matches D-038's backtest: the gap rule wins about half its bets.
- **What changed.** `npl picks --sport nba` no longer builds or records the simple list
  (picks.nba() returns no simple_gap; cmd_picks records TRACK_RULE only). picks.simple_gap and
  SIMPLE_RULE stay so the rule remains reproducible. `npl track` keeps the rule's settled
  history and labels it "stopped 5 Nov 2026, D-049: no new flags" (track.STOPPED).
- **Unchanged.** The BetMGM rule and its freeze. The Simple baseline S is still computed and
  shown on cards ("Simple"), as a reference, not a rule.
- **Credits.** `npl close` prices games with tracked props only, so closing snapshots now cover
  only games with a BetMGM flag (on 4 Nov the simple rule had props in all 14 games).
- **BetMGM rule at the same point:** 9-0 over two slates, +8.11 units, 9 wins against 4.8 the
  closing prices expected, closing-line value -6.41% on 5 bets (1 positive). Too few bets to
  judge; D-038's bar of 50-100 tracked bets still applies.

## D-050 (9 Dec 2026) Betfair Sportsbook prices from PulseScore; a second paper rule anchored on Betfair
The user chose, on 9 Dec 2026, to import Betfair Sportsbook UK player-prop prices through
PulseScore's Betfair Sportsbook feed (https://pulsescore.net/betfair-sb-api), porting the import
that already works in the hosted JavaScript Props Lab (revision b8716eb). Built as
src/npl/sources/pulsescore.py and `npl pulse --sport nba|nfl [--dry-run] [--close-within MIN]`.
- **Provenance and terms.** PulseScore is a third-party service: by its own documentation it
  aggregates publicly available bookmaker odds (a scraper), and how it obtains Betfair's prices,
  or whether Betfair licenses them, is not established. Used at the user's explicit choice. Its
  terms allow use in one's own models and storage but forbid redistributing the raw data, so raw
  pages and quote rows stay in git-ignored data/ and nothing committed or printed by `npl pulse`
  holds a price. The key is read from PULSESCORE_API_KEY (else the session proxy injects it);
  it is never printed, logged or stored, and a redirect is never followed, so it cannot be
  forwarded to another host.
- **Requests.** The free tier is 500 requests a month; each page of a league feed is one request
  (a slate is usually one page). A ledger in the SQLite store (pulse_requests) counts every
  attempted request, failures included, per UTC month, and no request is made at the cap (env
  NPL_PULSE_CAP, default 500) or during a pause PulseScore asked for (Retry-After). The same key
  used elsewhere (the hosted app, the 9 Dec probe) is not seen here: as the hosted app's usage
  baseline, env NPL_PULSE_USED_ELSEWHERE='YYYY-MM:N' adds those N requests to that UTC month's
  count before any reservation. Without it the cap holds for this project's requests only.
- **Normalisation** is the JavaScript's rule for rule (pre-match fixtures only, player-name and
  heading checks, canonical-category agreement, FULL_TIME for full-game markets, main lines equal
  to the market's line, milestones N+ as N - 0.5, inactive offers and invalid prices skipped,
  conflicting same-time prices dropped), with its tests ported. Quote rows go into the quotes
  table under source pulsescore_betfair_sb, bookmaker betfair_sb_uk, region uk, linked to games
  and players as The Odds API's are. Main lines only: the quotes table has no alternate or
  milestone column. Each complete pull, with every quote row it held, is logged in pulse_pulls
  and pulse_pull_quotes (odds_pulls admits only The Odds API's datasets). A row an earlier pull
  stored unlinked (or linked differently) that a later pull links gets the new link in
  quote_links, never a lesser one; the pull's printed link counts are those of its rows as stored.
- **Kept apart from the US boards.** Betfair rows never enter the US consensus, the line factor
  (line_known), the factor tabs or other rules' closing boards (odds_api.own_quotes), and `npl
  close` leaves the Betfair rule's games out unless asked (odds_api.CLOSED_ELSEWHERE), so nothing
  about the BetMGM rule or the cards changes.
- **New paper rule nba-bfsb-anchored-ev2@D050**, alongside nba-anchored-ev2-mgm@D044 (unchanged):
  Betfair Sportsbook UK only; markets pts, reb, ast, fg3m, pra; plays >= 85%, no injury flag,
  half-point line, tip-off in the future; the anchor is Betfair's own margin-free over chance at
  its main line in the latest Betfair pull before now (both sides quoted), and nothing is flagged
  when that pull is more than 60 minutes old (a stale price would credit the rule with
  closing-line value it never had); p_anchor =
  calib.anchored(market, Betfair fair over, model over at that line, edition's model); the
  better side is flagged when p_anchor x Betfair's price - 1 >= 2%. A posted US line is not
  required (the line factor needs US lines) but line_known is recorded with each flag (new
  column tracked_props.line_known). Recorded by `npl picks --sport nba` only for nba-0.3
  editions, like the BetMGM rule. Frozen at creation and judged on closing-line value first: its
  close is Betfair's own margin-free price at the same line in the last Betfair pull of the game
  before tip-off (one book allowed for this rule only; the two-book rule for the others is
  unchanged), taken with `npl pulse --sport nba --close-within MIN`; a moved line is unscored.
- **Unvalidated.** The anchored stack was fitted on the US margin-free consensus (D-043, D-044);
  a single Betfair price as its anchor has never been tested against results, and no edge has
  been shown. Tracking only.

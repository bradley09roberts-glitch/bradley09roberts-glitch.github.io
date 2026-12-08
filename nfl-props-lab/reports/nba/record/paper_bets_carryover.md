# Paper bet record carried over (data lost on 2 Dec 2026)

The per-bet paper record (`npl track`) lived only in `data/`, which is git-ignored because it
holds US bookmaker prices that The Odds API terms forbid redistributing. On 2 Dec 2026 the
cloud container was replaced and `data/` was lost: every stored quote, closing snapshot and
tracked flag. These are the last totals `npl track` printed (Fri 13 Nov 2026, after settling
the Thu 12 Nov ET slate). Aggregates only; no prices.

| Rule | Tracked | Record | Profit (1 unit a bet) | ROI [95% interval] | Wins v market expected | Closing-line value [95% interval] |
|---|---|---|---|---|---|---|
| `nba-anchored-ev2-mgm@D044` (BetMGM, EV >= 2%) | 49 | 31-17, 1 void | +10.24 units | +21.3% [-7.3%, +56.9%] | 31 v 24.7 | -0.43% [-2.75%, +1.85%] on 41 bets, close a median 15 min before tip |
| `nba-simple-gap1@D038` (stopped 5 Nov, D-049) | 336 | 165-169, 2 void | -21.15 units | -6.3% | 165 v 169.0 | -4.59% on 224 bets |

* Flags from 8 Dec 2026 onwards start a fresh `npl track` record. The rule's running total is
  this carryover plus the new record; the intervals above cannot be recomputed or merged
  because the per-bet rows are gone.
* No slates ran between 13 Nov and 7 Dec 2026.
* Paper only, at US prices a UK customer cannot take. The ROI interval includes zero and
  closing-line value is about zero: no demonstrated edge.

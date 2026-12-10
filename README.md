# Champions League knockout-stage odds

Estimate each club's probability of finishing in the top 24 of the 36-team league phase,
updated after every matchday. Course project: data science + ML + SQL database.

## Status (10 Dec 2026)
- [x] Raw match files for 12 seasons (2014-15 to 2025-26) from openfootball (`data/raw/`)
- [x] Parser for all three score formats (regular, extra time, penalties): `src/parse_openfootball.py`
- [x] Club-name resolution, 126 spellings -> 100 clubs: `src/team_resolution.py`, `data/team_aliases_manual.csv`
- [x] PostgreSQL schema with constraints, indexes, views: `sql/schema.sql`
- [x] Loader and checks: `src/load_db.py`, `src/verify_load.py` (16 checks, all pass)
- [x] Fixed: 2019-20 games played in August 2020 were dated August 2019; knockout dates now always fall in the season's second year
- [x] 2026-27 from football-data.org: `src/fetch_football_data.py` (download) and `src/load_football_data.py` (load).
      108 finished matches through matchday 6 go into `matches`; the 36 unplayed ones go into the new `fixtures` table.
      29 clubs matched exactly, PAE AEK = AEK Athen (manual row), 6 new clubs.
- [ ] ClubElo ratings: `src/fetch_clubelo.py` is written, but api.clubelo.com was down on 9 Dec 2026
      (the website worked, the API timed out). Decision: build our own Elo from the match results and
      use a Maher / Dixon-Coles attack-defense goals model. The script resumes if the API comes back.
- [x] Our own Elo ratings: `src/elo.py` writes `elo_history` (rating before/after every match) and the
      `team_elo_current` view. Settings tuned on 2014-15 to 2023-24 only: K=50, home 60, 90% carried over the
      summer, new clubs start at 1400. Error 0.139 vs 0.190 with no ratings (tuning seasons); 0.177 vs 0.206
      on the 2024-25 and 2025-26 league phases. Limitation: clubs with no CL history start at a default.
- [~] EDA: first summary tables in `src/eda_summary.py`; notebook not finished
- [ ] Future work (dropped for the deadline): attack/defense goals model (Maher / Dixon-Coles) and gradient
      boosting, compared with the Elo goals model in the same backtest
- [x] Monte Carlo simulator: `src/simulate.py` plays the remaining league-phase games 10,000 times with the Elo
      goals model (Poisson: goals ~ Elo gap + home, fitted on earlier seasons only) and ranks every table by
      UEFA's full tiebreak order (Art. 18). Saves P(top 8) and P(top 24) in the `odds` table.
      Replay test PASS: with no games left it reproduces the real top 8 and top 24 of 2024-25 and 2025-26.
      Backtest 2025-26 after matchday 6: Brier 0.151 for the top 24 (current table and 2/3 guess: 0.222).
- [x] Backtest: `src/evaluate.py` reruns the simulator after matchdays 1-7 of 2024-25 and 2025-26 (504 predictions)
      and scores it against what happened. Top 24: Brier 0.104 (current table 0.179, 2/3 guess 0.222), log loss
      0.325 (guess 0.637), 85.1% called right (table 82.1%). Top 8: Brier 0.137 (table 0.214, guess 0.173).
      Beats both baselines for the top 24 after every matchday. Charts in `reports/`: calibration.png and
      brier_by_matchday.png. Finding: top-24 odds are well calibrated, but top-8 odds of ~95% came true only
      64% of the time (big clubs that underperformed: Man City and Real Madrid 2024-25, PSG 2025-26).
- [x] Update script: `src/update.py` runs download -> load -> Elo -> checks -> simulate in one command, stops at
      the first failure, and prints the biggest changes in top-24 chances since the previous matchday.
      Tested twice in a row without a rebuild: no duplicates. (Fix: the loader now clears this season's Elo rows
      before replacing its matches, because elo_history points at them.)
- [x] Fun extension, not backtested: `src/knockout.py` plays the knockout bracket (UEFA Art. 19 paths) in each of
      the 10,000 simulated tables and gives each club's chance of reaching the Round of 16, QF, SF, final and
      winning. Simplifications: fixed ratings, level ties decided by an Elo-weighted coin flip. As of matchday 6 of
      2025-26 its top three were Arsenal 36%, PSG 21%, Bayern 14%; the real final was PSG v Arsenal.

## Run it
    pip install pandas psycopg2-binary sqlalchemy statsmodels matplotlib
    createdb ucl                      # PostgreSQL 14+; set PGHOST/PGPORT/PGUSER if not the defaults
    python3 src/load_db.py            # parse, resolve names, create tables, load
    python3 src/load_football_data.py # current season (run after load_db.py)
    python3 src/elo.py                # our own Elo ratings (python3 src/elo.py tune to re-pick settings)
    python3 src/verify_load.py        # every line should say PASS (16 checks)
    python3 src/simulate.py           # this season's odds (python3 src/simulate.py 2024-25 8 = replay test)
    python3 src/evaluate.py           # backtest on 2024-25 and 2025-26, charts in reports/
    python3 src/knockout.py           # fun extension: chances of reaching each knockout round
    python3 src/update.py             # after each matchday: all of the above for this season, one command
    python3 src/eda_summary.py        # summary tables used in the interim report

## Facts the checks confirmed
- 8th place finished on 16 points in both league-phase seasons.
- 24th and 25th were tied on points in both (11 pts in 2024-25, 9 pts in 2025-26), so goal difference
  decides who goes through. The model has to predict goals, not just results.
- The standings view breaks ties by points, goal difference, goals scored, which already reproduces the real
  9th-24th field. The simulator uses UEFA's full list: then away goals, wins, away wins, and the opponents'
  combined points, goal difference and goals, then a random draw.
- Baselines for the report: guessing every club qualifies is right 66.7% of the time (Brier 0.222, log loss 0.637).
  Keeping the current table after matchday 6 was right for 34 of 36 clubs in 2024-25 but only 28 of 36 in 2025-26.

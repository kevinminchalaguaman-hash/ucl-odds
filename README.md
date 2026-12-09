# Champions League knockout-stage odds

Estimate each club's probability of finishing in the top 24 of the 36-team league phase,
updated after every matchday. Course project: data science + ML + SQL database.

## Status (7 Dec 2026)
- [x] Raw match files for 12 seasons (2014-15 to 2025-26) from openfootball (`data/raw/`)
- [x] Parser for all three score formats (regular, extra time, penalties): `src/parse_openfootball.py`
- [x] Club-name resolution, 126 spellings -> 100 clubs: `src/team_resolution.py`, `data/team_aliases_manual.csv`
- [x] PostgreSQL schema with constraints, indexes, views: `sql/schema.sql`
- [x] Loader and checks: `src/load_db.py`, `src/verify_load.py` (all pass)
- [ ] 2026-27 results (not in openfootball yet; needs another source)
- [ ] Club strength ratings (ClubElo) loaded into the database
- [ ] EDA notebook
- [ ] Features with SQL window functions, Elo baseline, goals model
- [ ] Monte Carlo season simulator, checked against the 2024-25 and 2025-26 final tables
- [ ] Backtest at every matchday, calibration plot
- [ ] Update script, run after each matchday

## Run it
    pip install pandas psycopg2-binary sqlalchemy statsmodels
    createdb ucl                      # PostgreSQL 14+; set PGHOST/PGPORT/PGUSER if not the defaults
    python3 src/load_db.py            # parse, resolve names, create tables, load
    python3 src/verify_load.py        # every line should say PASS

## Facts the checks confirmed
- 8th place finished on 16 points in both league-phase seasons.
- 24th and 25th were tied on points in both (11 pts in 2024-25, 9 pts in 2025-26), so goal difference
  decides who goes through. The model has to predict goals, not just results.
- Tiebreak used for now: points, goal difference, goals scored. It reproduces the real 9th-24th playoff
  field in both seasons. UEFA's longer list (away goals, wins, ...) still needs adding.

# Predicting Champions League Knockout-Stage Qualification Odds

Kevin Minchala Guaman (kfm92) - CS 210 final project, individual.

Since 2024-25 the Champions League starts with one table of 36 clubs. The top 8 go straight to the Round of 16,
9th to 24th play a knockout playoff, and 25th to 36th are out. This project gives every club its chance of
finishing in the top 24 (and the top 8) after each matchday. It stores 13 seasons of results in PostgreSQL,
builds its own Elo ratings, fits a Poisson goals model, and plays the rest of the season 10,000 times
using UEFA's full tiebreak rules.

## Main results
- Backtest on 2024-25 and 2025-26 (odds after matchdays 1-7, 504 predictions): top-24 Brier score 0.104,
  against 0.179 for the current table and 0.222 for giving every club 24/36. It beats both after every matchday.
- Replay test: with no games left, the simulator gives the real top 8 and top 24 of both seasons.
- 2026-27 after matchday 6: odds for all 36 clubs, the biggest changes since matchday 5, and a knockout
  extension with title chances (PSG 38.7%, Real Madrid 22.7%).

## Requirements
- Python 3.10 or newer (tested on 3.13)
- PostgreSQL 14 or newer (tested on 16 and 19). Not needed for the notebook on Codebench.
- Python packages: `pip install -r requirements.txt`

## Run everything in one notebook (Codebench)
Open `run_on_codebench.ipynb` from the project's main folder and choose **Kernel > Restart Kernel and Run All Cells**.
It installs the packages, rebuilds the database from `data/`, runs every script below in order, runs the 9 SQL
queries, and shows the results and charts. It takes about two minutes.
- Without PostgreSQL (like on Codebench), it installs `pgserver` (PostgreSQL packaged for pip) and starts a private
  database. No password, API key or admin rights are needed. Its files go in `~/.ucl_odds_pg`, outside the project.
  pgserver needs Linux or Mac with Python 3.9 to 3.12.
- With PostgreSQL set up as below, it uses that server.
- If no database can be started, it says why, skips the database steps, and shows the saved results in `reports/`.

## Database setup (no passwords are stored in any file)
1. Create an empty database called `ucl`, in pgAdmin (Databases > Create > Database) or with `createdb -U postgres ucl`.
2. Tell the scripts how to connect, with your own password. These settings last until the terminal is closed.

   Windows PowerShell:

       $env:PGHOST="localhost"; $env:PGPORT="5432"; $env:PGUSER="postgres"; $env:PGPASSWORD="your-password"

   Mac / Linux:

       export PGHOST=localhost PGPORT=5432 PGUSER=postgres PGPASSWORD=your-password

   Without these settings the scripts use localhost, port 5432, user `postgres` and database `ucl`.

## How to run
All data is included in `data/raw/`, so no API key is needed. From the project folder:

    python src/load_db.py              # 12 seasons: read the files, match club names, create the tables, load
    python src/load_football_data.py   # add 2026-27 (108 results + 36 games still to play)
    python src/elo.py                  # build our own Elo ratings
    python src/verify_load.py          # 16 data checks: every line should say PASS
    python src/simulate.py 2024-25 8   # replay test: ends with 2 PASS lines
    python src/simulate.py             # this season's odds after its last completed matchday
    python src/evaluate.py             # backtest; scores and charts go to reports/
    python src/knockout.py             # knockout extension: chance of reaching each round
    python src/eda_summary.py          # summary statistics for the exploratory analysis

Or all of it in one command: `python src/update.py --no-download --rebuild`

The 9 example SQL queries (joins, CTEs, window functions, FILTER, LATERAL) are in `sql/queries.sql`.
Run them in pgAdmin's Query Tool or with `psql -d ucl -f sql/queries.sql`.

### Getting newer results (optional)
After a new matchday, get a free API key from football-data.org, set it with `$env:FOOTBALL_DATA_KEY="..."`,
and run `python src/update.py`. It downloads, loads, rebuilds Elo, runs the checks, simulates, and shows how
the odds moved since the previous matchday. It stops at the first step that fails.

## Files
| File | What it does |
| --- | --- |
| `run_on_codebench.ipynb` | Runs the whole project in order and shows the results |
| `sql/schema.sql` | Database design: 7 tables with keys and rules, 3 views, indexes |
| `sql/queries.sql` | 9 example queries |
| `sql/schema_diagram.dot` | Source of `reports/schema_diagram.png` (Graphviz) |
| `src/parse_openfootball.py` | Reads the openfootball text files (90-minute scores kept apart from extra time) |
| `src/team_resolution.py` | Matches 126 club-name spellings to 100 clubs |
| `src/load_db.py` | Rebuilds the tables and loads 12 seasons in one transaction |
| `src/fetch_football_data.py` | Downloads this season from the football-data.org API (needs a key) |
| `src/load_football_data.py` | Loads this season: results into `matches`, games still to play into `fixtures` |
| `src/fetch_clubelo.py` | Downloads ClubElo ratings. Not used: the API could not be reached in December 2026 |
| `src/elo.py` | Our own Elo ratings into `elo_history`; `python src/elo.py tune` repeats the settings search |
| `src/verify_load.py` | 16 checks on the loaded data |
| `src/simulate.py` | Poisson goals model and the 10,000-season simulation; odds saved in the `odds` table |
| `src/evaluate.py` | Backtest on 2024-25 and 2025-26 against two baselines; CSVs and charts in `reports/` |
| `src/knockout.py` | Plays the knockout bracket in each simulated season (not backtested) |
| `src/update.py` | Runs everything in order after a matchday |
| `src/eda_summary.py` | Summary statistics for the exploratory analysis |
| `data/raw/` | openfootball files 2014-15 to 2025-26, football-data.org download for 2026-27 |
| `data/team_aliases_manual.csv` | 13 club-name merges decided by hand |
| `reports/` | Backtest results, charts, the schema diagram, this season's odds and knockout odds |

## Database
`matches` holds every result (1,730 rows) and `fixtures` the games not played yet. Both point to `seasons`
and `teams`. `team_aliases` keeps every spelling from every source (162) linked to one club. `elo_history` keeps
each club's rating before and after every match (3,460 rows). `odds` keeps the simulator's output for every
season, matchday and model, so odds from different matchdays can be compared. Views: `team_matches` (one row
per club per match), `standings_by_matchday` (the table after every matchday, built with window functions)
and `team_elo_current` (each club's latest rating). Rules in the schema block impossible data, such as a club
playing itself, negative goals, a match entered twice, or penalties without extra time.

## Data sources
- openfootball, Champions League results 2014-15 to 2025-26, github.com/openfootball/champions-league
  (public domain, CC0)
- football-data.org API v4, 2026-27 Champions League results and fixtures (free plan, downloaded 9 Dec 2026)
- UEFA Champions League regulations 2026/27, Articles 18 (tiebreakers) and 19 (knockout bracket)
- ClubElo (clubelo.com) was the planned ratings source, but its API timed out from every network tried.

## Use of AI
Claude (Anthropic) helped write the code, explain it, and draft the reports. See the "Use of AI" section of
the final report.

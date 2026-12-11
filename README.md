# Predicting Champions League Knockout-Stage Qualification Odds

Kevin Minchala Guaman (kfm92) - final project

Since 2024-25 the Champions League starts with one table of 36 clubs. The top 8 go straight to the Round of 16, 9th to 24th play a knockout playoff, and 25th to 36th are out. This project gives every club its chance of finishing in the top 24 (and the top 8) after each matchday. It stores 13 seasons of results in PostgreSQL, builds its own Elo ratings, fits a Poisson goals model, and plays the rest of the season 10,000 times using UEFA's full tiebreak rules. There is also a further test that predicts the rest of the competition using the same analytics that were used to predict the top 24.

## Main results

- Backtest on 2024-25 and 2025-26 (odds after matchdays 1-7, 504 predictions): top-24 Brier score 0.104, against 0.179 for the current table and 0.222 for giving every club 24/36. It beats both after every matchday.
- Replay test: with no games left, the simulator gives the real top 8 and top 24 of both seasons.
- 2026-27 after matchday 6: odds for all 36 clubs, the biggest changes since matchday 5, and a knockout extension with title chances (PSG 38.7%, Real Madrid 22.7%).

## Requirements

- Tested on python 3.13
- PostgreSQL 19 but not needed for the notebook on Codebench
- Python packages: `pip install -r requirements.txt`

## HOW TO RUN ON CODEBENCH

To make it as easy as possible to see the results, I opted to using an .ipynb file that runs the python files directly inside codebench. This means using a private database inside the notebook, however throughout the completion of my project I used PostgreSQL to make all necessary connections with the project requirements. To start, open `run_on_codebench.ipynb` from the project's main folder and choose Kernel > Restart Kernel and Run All Cells. It installs the packages, rebuilds the database from `data/`, runs every script below in order, runs the 9 SQL queries, and shows the results and charts.

- Installs `pgserver` (Which is PostgreSQL packaged for pip) and starts a private database. Avoids having to get an API or setting any password like how I had to do. Its files go in `~/.ucl_odds_pg`, outside the project.
- With PostgreSQL set up as below, it uses that server.
- Reports show the results that where shown on my end.

## Database setup, Not on Codebench (Not needed but how I did it and how it can be recreated)

1. Create an empty database called `ucl`, in pgAdmin. Go to Databases > Create > Database.
2. Tell the scripts how to connect, your own password is needed. These settings last until the terminal is closed. Program I used: vscode > in terminal: `$env:PGHOST="localhost"; $env:PGPORT="5432"; $env:PGUSER="postgres"; $env:PGPASSWORD="(personal password)"`

## How to run

All data is included in `data/raw/`, so no API key is needed. All of it can be done in one command: `python src/update.py --no-download --rebuild`

The 9 example SQL queries (joins, CTEs, window functions, FILTER, LATERAL) are in `sql/queries.sql`. Run them with `psql -d ucl -f sql/queries.sql`.

### Getting newer results (Not needed, but to complete what I said I would do in my proposal)

After a new matchday, get a free API key from football-data.org, set it with `$env:FOOTBALL_DATA_KEY="..."`, and run `python src/update.py`. It downloads, loads, rebuilds Elo, runs the checks, simulates, and shows how the odds moved since the previous matchday.

## Files

File -> What it does

- `run_on_codebench.ipynb` -> Runs the project and displays the results
- `sql/schema.sql` -> Creates the database with 7 tables, 3 views, and indexes
- `sql/queries.sql` -> Contains 9 example SQL queries
- `sql/schema_diagram.dot` -> Creates the database diagram saved in `reports/schema_diagram.png`
- `src/parse_openfootball.py` -> Reads the openfootball files and separates regular-time scores from extra-time scores
- `src/team_resolution.py` -> Matches 126 different club names to 100 teams
- `src/load_db.py` -> Creates the database and loads data from 12 seasons
- `src/fetch_football_data.py` -> Downloads the current season's data from football-data.org (requires an API key)
- `src/load_football_data.py` -> Loads current-season results into `matches` and upcoming games into `fixtures`
- `src/fetch_clubelo.py` -> Downloads ClubElo ratings (currently unavailable)
- `src/elo.py` -> Calculates our own Elo ratings and saves them in `elo_history`
- `src/verify_load.py` -> Runs 16 checks to make sure the data loaded correctly
- `src/simulate.py` -> Predicts goals and runs 10,000 season simulations, saving the odds in the `odds` table
- `src/evaluate.py` -> Tests the model against two other methods using the 2024-25 and 2025-26 seasons
- `src/knockout.py` -> Simulates the knockout rounds for each season
- `src/update.py` -> Runs the full update process after each matchday
- `src/eda_summary.py` -> Creates summary statistics for the exploratory data analysis
- `data/raw/` -> Contains football data files for the 2014-15 through 2025-26 seasons, plus the 2026-27 download
- `data/team_aliases_manual.csv` -> Lists 13 club-name matches that were corrected manually
- `reports/` -> Contains the results, charts, database diagram, and season predictions

## Database

`matches` holds every result (1,730 rows) and `fixtures` the games not played yet. Both point to `seasons` and `teams`. `team_aliases` keeps every spelling from every source (162) linked to one club. `elo_history` keeps each club's rating before and after every match (3,460 rows). `odds` keeps the simulator's output for every season, matchday and model, so odds from different matchdays can be compared. Views: `team_matches` (one row per club per match), `standings_by_matchday` (the table after every matchday, built with window functions) and `team_elo_current` (each club's latest rating). Rules in the schema block impossible data, such as a club playing itself, negative goals, a match entered twice, or penalties without extra time.

## Data sources

- openfootball, Champions League results 2014-15 to 2025-26, github.com/openfootball/champions-league (public domain, CC0)
- football-data.org API v4, 2026-27 Champions League results and fixtures (free plan, downloaded 9 Dec 2026)
- UEFA Champions League regulations 2026/27, Articles 18 (tiebreakers) and 19 (knockout bracket)
- ClubElo (clubelo.com) was the planned ratings source, but its API timed out from every network tried.

## Use of AI

I used AI to help guide me when I got stuck on certain steps, Especially useful when I needed to transfer what I did on vscode onto a notebook in codebench (using pgserver instead of PostgreSQL to make it easier). Also used to help guide me with any errors that occured while coding the python and sql files. No code directly created from AI was used in this project, anything outside of cGPT's capabilities was not used (ex. mass producing python or sql code).
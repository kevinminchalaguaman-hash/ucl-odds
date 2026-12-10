# Builds our own Elo rating for every club from the results in the database and saves each club's
# rating before and after every match in elo_history. A match only uses the ratings from before it,
# so a result can't leak into its own prediction.
# Run after load_db.py and load_football_data.py. "python src/elo.py tune" repeats the settings search.

import os
import sys
import warnings

import pandas as pd
import psycopg2
from psycopg2.extras import execute_values

warnings.filterwarnings("ignore", message="pandas only supports SQLAlchemy")

DSN = dict(host=os.getenv("PGHOST", "localhost"), port=int(os.getenv("PGPORT", "5432")),
           user=os.getenv("PGUSER", "postgres"), dbname=os.getenv("PGDATABASE", "ucl"))

# The settings, chosen with "python src/elo.py tune" on the 2014-15 to 2023-24 seasons only.
#   K          how far one result moves a rating
#   HOME       home advantage, in rating points
#   CARRY      share of a club's distance from 1500 kept over the summer (the rest drifts back to 1500)
#   NEW_START  starting rating for a club with no Champions League history
SETTINGS = dict(K=50, HOME=60, CARRY=0.9, NEW_START=1400)

# Seasons used for tuning. The first two only warm the ratings up and aren't scored.
TUNE_SEASONS = range(2014, 2024)
WARMUP = 2


# Every match in date order.
def load_matches(conn):
    return pd.read_sql("""
        SELECT m.match_id, m.match_date, s.start_year, s.label, m.stage,
               m.home_team_id, m.away_team_id, m.home_goals_90, m.away_goals_90
        FROM matches m JOIN seasons s USING (season_id)
        ORDER BY m.match_date, m.match_id""", conn)


# Finals, and the one-leg quarterfinals and semifinals in Lisbon in August 2020, had no real home team.
def is_neutral(r):
    return r.stage == "final" or (r.label == "2019-20" and r.stage in ("quarterfinal", "semifinal"))


# Bigger wins move ratings more: 1x for a one-goal game, 1.5x for two goals, more beyond that.
def margin(goal_diff):
    n = abs(goal_diff)
    return 1.0 if n <= 1 else 1.5 if n == 2 else (11 + n) / 8


# Goes through the matches in date order. Returns one row per club per match with its rating before
# and after, plus the home side's expected score.
def run_elo(matches, K, HOME, CARRY, NEW_START):
    rating, season = {}, None
    first_season = matches.start_year.min()
    rows = []
    for r in matches.itertuples():
        # Clubs in the first season form the starting pool at 1500; clubs that debut later start at NEW_START.
        start = 1500 if r.start_year == first_season else NEW_START
        # New season: every known rating drifts part of the way back to 1500.
        if r.start_year != season:
            season = r.start_year
            rating = {t: 1500 + CARRY * (v - 1500) for t, v in rating.items()}
        h = rating.get(r.home_team_id, start)
        a = rating.get(r.away_team_id, start)
        home_edge = 0 if is_neutral(r) else HOME
        expected = 1 / (1 + 10 ** (-(h + home_edge - a) / 400))
        gd = r.home_goals_90 - r.away_goals_90
        actual = 1.0 if gd > 0 else 0.5 if gd == 0 else 0.0
        change = K * margin(gd) * (actual - expected)
        rating[r.home_team_id], rating[r.away_team_id] = h + change, a - change
        rows.append((r.match_id, r.home_team_id, r.match_date, h, h + change, expected, actual, r.start_year, r.stage))
        rows.append((r.match_id, r.away_team_id, r.match_date, a, a - change, None, None, r.start_year, r.stage))
    return pd.DataFrame(rows, columns=["match_id", "team_id", "match_date", "elo_before", "elo_after",
                                       "expected", "actual", "start_year", "stage"])


# Tries every combination of settings (384) and scores each by the squared gap between expected and actual
# result (lower is better), on group-stage games of the tuning seasons after the warm-up.
def tune(matches):
    train = matches[matches.start_year.isin(TUNE_SEASONS)]
    scored = set(list(TUNE_SEASONS)[WARMUP:])
    results = []
    for K in [20, 30, 40, 50, 60, 80]:
        for HOME in [40, 60, 80, 100]:
            for CARRY in [0.7, 0.8, 0.9, 1.0]:
                for NEW_START in [1350, 1400, 1450, 1500]:
                    h = run_elo(train, K, HOME, CARRY, NEW_START).dropna(subset=["expected"])
                    h = h[h.start_year.isin(scored) & (h.stage == "group")]
                    err = ((h.expected - h.actual) ** 2).mean()
                    results.append((err, K, HOME, CARRY, NEW_START))
    results.sort()
    print("Error of the 5 best settings (lower is better)")
    for row in results[:5]:
        print(f"  {row[0]:.4f}  K={row[1]} HOME={row[2]} CARRY={row[3]} NEW_START={row[4]}")
    print(f"  worst setting: {results[-1][0]:.4f}")

    # Comparison with no ratings at all: always guess the home side's average result.
    h = run_elo(train, **SETTINGS).dropna(subset=["expected"])
    h = h[h.start_year.isin(scored) & (h.stage == "group")]
    print(f"  no ratings (always guess {h.actual.mean():.3f}): {((h.actual.mean() - h.actual) ** 2).mean():.4f}")

    # One check on the test seasons, which were not used for tuning.
    full = run_elo(matches, **SETTINGS).dropna(subset=["expected"])
    test = full[(full.start_year >= 2024) & (full.start_year <= 2025) & (full.stage == "league_phase")]
    print(f"Test seasons 2024-25 and 2025-26 ({len(test)} league-phase games): "
          f"Elo {((test.expected - test.actual) ** 2).mean():.4f}, no ratings {((h.actual.mean() - test.actual) ** 2).mean():.4f}")


def main():
    conn = psycopg2.connect(**DSN)
    matches = load_matches(conn)
    if len(sys.argv) > 1 and sys.argv[1] == "tune":
        tune(matches)
        return

    hist = run_elo(matches, **SETTINGS)
    cur = conn.cursor()
    cur.execute("DELETE FROM elo_history")
    execute_values(cur, "INSERT INTO elo_history (match_id, team_id, match_date, elo_before, elo_after) VALUES %s",
                   [(int(r.match_id), int(r.team_id), r.match_date, float(r.elo_before), float(r.elo_after))
                    for r in hist.itertuples()])
    conn.commit()

    # Show the current top 10 from the team_elo_current view.
    top = pd.read_sql("""SELECT t.name AS club, t.country, round(c.elo)::int AS elo, c.as_of AS last_game
                         FROM team_elo_current c JOIN teams t USING (team_id)
                         ORDER BY c.elo DESC LIMIT 10""", conn)
    print(f"Elo ratings saved for {len(matches)} matches")
    print(f"Settings: K={SETTINGS['K']} HOME={SETTINGS['HOME']} CARRY={SETTINGS['CARRY']} NEW_START={SETTINGS['NEW_START']}")
    print("Top 10 now:")
    print(top.to_string(index=False))
    conn.close()


if __name__ == "__main__":
    main()

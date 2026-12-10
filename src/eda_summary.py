# Summary statistics from the database, used for the exploratory analysis in the report.

import math
import os
import warnings

import pandas as pd
import psycopg2

warnings.filterwarnings("ignore", message="pandas only supports SQLAlchemy")
DSN = dict(host=os.getenv("PGHOST", "localhost"), port=int(os.getenv("PGPORT", "5432")),
           user=os.getenv("PGUSER", "postgres"), dbname=os.getenv("PGDATABASE", "ucl"))
conn = psycopg2.connect(**DSN)
pd.set_option("display.width", 160)


# Runs a query and returns the result as a DataFrame.
def q(sql):
    return pd.read_sql(sql, conn)


# Dates covered.
d = q("SELECT min(match_date) AS first, max(match_date) AS last FROM matches")
print(f"Games from {d['first'][0]} to {d['last'][0]}")

# Results per season, group and league-phase games only (the games the model learns from).
print("\nGroup and league-phase games per season")
res = q("""
SELECT s.label AS season,
       count(*) AS games,
       round(avg(home_goals_90 + away_goals_90), 2) AS goals_per_game,
       round(100.0 * avg((home_goals_90 > away_goals_90)::int), 1) AS "home_win_%",
       round(100.0 * avg((home_goals_90 = away_goals_90)::int), 1) AS "draw_%",
       round(100.0 * avg((home_goals_90 < away_goals_90)::int), 1) AS "away_win_%",
       round(avg(home_goals_90 - away_goals_90), 2) AS home_goal_edge
FROM matches m JOIN seasons s USING (season_id)
WHERE stage IN ('group', 'league_phase')
GROUP BY s.label ORDER BY s.label""")
print(res.to_string(index=False))
tot = q("""SELECT count(*) n, avg(home_goals_90) h, avg(away_goals_90) a,
                  avg((home_goals_90 > away_goals_90)::int) hw, avg((home_goals_90 = away_goals_90)::int) d
           FROM matches WHERE stage IN ('group','league_phase')""").iloc[0]
print(f"All seasons: {int(tot.n)} games, home side {tot.h:.2f} goals, away side {tot.a:.2f}, "
      f"home wins {100 * tot.hw:.1f}%, draws {100 * tot.d:.1f}%")

# Goals per club per game next to a Poisson with the same average (the goals model assumes Poisson).
print("\nGoals per club per game (%): real vs a Poisson with the same average")
g = q("""SELECT home_goals_90 AS goals, 'home' side FROM matches WHERE stage IN ('group','league_phase')
         UNION ALL
         SELECT away_goals_90, 'away' FROM matches WHERE stage IN ('group','league_phase')""")
table = {}
for side in ["home", "away"]:
    x = g[g.side == side].goals
    lam = x.mean()
    real, pois = [], []
    for k in range(0, 7):
        real.append(round(100 * ((x == k).mean() if k < 6 else (x >= 6).mean()), 1))
        pois.append(round(100 * (math.exp(-lam) * lam ** k / math.factorial(k) if k < 6 else
                                 1 - sum(math.exp(-lam) * lam ** j / math.factorial(j) for j in range(6))), 1))
    table[f"{side}_real"], table[f"{side}_poisson"] = real, pois
    print(f"  {side}: average {lam:.3f}, variance {x.var():.3f}")
print(pd.DataFrame(table, index=pd.Index(["0", "1", "2", "3", "4", "5", "6+"], name="goals")).to_string())

# Final league-phase tables: points at the places that matter, and the clubs around the 24th-place line.
print("\nFinal league-phase tables: points at key places")
fin = q("""SELECT s.label AS season, st.rank_approx,
                  ROW_NUMBER() OVER (PARTITION BY s.label ORDER BY st.rank_approx, st.team_id) AS place,
                  st.points, st.goal_diff, st.goals_for
           FROM standings_by_matchday st JOIN seasons s USING (season_id)
           WHERE matchday = 8 ORDER BY 1, 3""")
key = fin[fin.place.isin([1, 8, 9, 16, 17, 24, 25, 36])]
print(key.pivot(index="season", columns="place", values="points").to_string())
print("Clubs tied on points, goal difference and goals scored:",
      int((fin.groupby("season").rank_approx.value_counts() > 1).sum()))
print("\nPlaces 22 to 27")
print(fin[fin.place.between(22, 27)][["season", "place", "points", "goal_diff", "goals_for"]].to_string(index=False))

# How many seasons each club has played. Clubs with little history are the hardest to rate.
app = q("""SELECT team_id, count(DISTINCT season_id) seasons FROM team_matches GROUP BY team_id""")
counts = app.seasons.value_counts().sort_index()
print(f"\nClubs by number of seasons played ({len(app)} clubs)")
print("  " + ", ".join(f"{k}: {v}" for k, v in counts.items()))
print(f"  {(app.seasons <= 2).sum()} clubs played 1 or 2 seasons, {(app.seasons >= 10).sum()} played 10 or more")

# Current-table baseline: how often a club's top-24 / top-8 status after a matchday is the same at the end.
print("\nCurrent-table baseline: % of clubs whose status after each matchday matches the final table")
base = q("""
WITH s AS (SELECT season_id, team_id, matchday, rank_approx FROM standings_by_matchday),
     fin AS (SELECT season_id, team_id, rank_approx AS final_rank FROM s WHERE matchday = 8)
SELECT se.label AS season, s.matchday,
       round(100.0 * avg(((s.rank_approx <= 24) = (fin.final_rank <= 24))::int), 1) AS top24,
       round(100.0 * avg(((s.rank_approx <= 8)  = (fin.final_rank <= 8))::int), 1)  AS top8
FROM s JOIN fin USING (season_id, team_id) JOIN seasons se USING (season_id)
WHERE s.matchday < 8
GROUP BY 1, 2 ORDER BY 2, 1""")
print(base.pivot(index="matchday", columns="season", values=["top24", "top8"]).to_string())

# Guess baseline: every club gets the same 24/36 chance.
p = 24 / 36
print(f"\nGuess baseline (every club 24/36): accuracy {100 * p:.1f}%, Brier {p * (1 - p) ** 2 + (1 - p) * p ** 2:.3f}, "
      f"log loss {-(p * math.log(p) + (1 - p) * math.log(1 - p)):.3f}")

# Special cases in the data.
print("\n2019-20 knockouts (one game each at a neutral venue, August 2020)")
print(q("""SELECT stage, count(*) AS games, min(match_date) AS first, max(match_date) AS last
           FROM matches m JOIN seasons s USING (season_id)
           WHERE s.label='2019-20' AND stage IN ('quarterfinal','semifinal','final') GROUP BY 1""").to_string(index=False))
x = q("""SELECT sum(extra_time::int) aet, sum(penalties::int) pens, sum(ft_inferred::int) inferred,
                sum((kickoff IS NULL)::int) no_kickoff FROM matches""").iloc[0]
print(f"\nExtra time: {x.aet} games, penalties: {x.pens}, 90-minute score worked out from a 0-0: {x.inferred}, "
      f"no kickoff time: {x.no_kickoff}")
conn.close()

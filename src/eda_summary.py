# First EDA pass for the interim report: summary tables printed from the database.
# Run:  python src/eda_summary.py

import math
import os
import warnings

import pandas as pd
import psycopg2

warnings.filterwarnings("ignore", message="pandas only supports SQLAlchemy")
DSN = dict(host=os.getenv("PGHOST", "localhost"), port=int(os.getenv("PGPORT", "5432")),
           user=os.getenv("PGUSER", "postgres"), dbname=os.getenv("PGDATABASE", "ucl"))
conn = psycopg2.connect(**DSN)


def q(sql):
    return pd.read_sql(sql, conn)


pd.set_option("display.width", 160)

print("== date range ==")
print(q("SELECT min(match_date), max(match_date) FROM matches"))

print("\n== results per season (group / league-phase games only) ==")
res = q("""
SELECT s.label,
       count(*) AS games,
       round(avg(home_goals_90 + away_goals_90), 2) AS goals_per_game,
       round(100.0 * avg((home_goals_90 > away_goals_90)::int), 1) AS home_win_pct,
       round(100.0 * avg((home_goals_90 = away_goals_90)::int), 1) AS draw_pct,
       round(100.0 * avg((home_goals_90 < away_goals_90)::int), 1) AS away_win_pct,
       round(avg(home_goals_90 - away_goals_90), 2) AS home_goal_edge
FROM matches m JOIN seasons s USING (season_id)
WHERE stage IN ('group', 'league_phase')
GROUP BY s.label ORDER BY s.label""")
print(res.to_string(index=False))
tot = q("""SELECT count(*) n, avg(home_goals_90) h, avg(away_goals_90) a,
                  avg((home_goals_90 > away_goals_90)::int) hw, avg((home_goals_90 = away_goals_90)::int) d
           FROM matches WHERE stage IN ('group','league_phase')""")
print(tot.round(3).to_string(index=False))

print("\n== goals per team per game vs a Poisson with the same mean (group / league phase) ==")
g = q("""SELECT home_goals_90 AS goals, 'home' side FROM matches WHERE stage IN ('group','league_phase')
         UNION ALL
         SELECT away_goals_90, 'away' FROM matches WHERE stage IN ('group','league_phase')""")
rows = []
for side in ["home", "away"]:
    x = g[g.side == side].goals
    lam, var = x.mean(), x.var()
    for k in range(0, 7):
        obs = (x == k).mean() if k < 6 else (x >= 6).mean()
        pois = math.exp(-lam) * lam ** k / math.factorial(k) if k < 6 else \
            1 - sum(math.exp(-lam) * lam ** j / math.factorial(j) for j in range(6))
        rows.append((side, k if k < 6 else "6+", round(100 * obs, 1), round(100 * pois, 1)))
    print(f"{side}: mean {lam:.3f}, variance {var:.3f}")
print(pd.DataFrame(rows, columns=["side", "goals", "observed_pct", "poisson_pct"]).to_string(index=False))

print("\n== final league-phase table: points by place ==")
fin = q("""SELECT s.label, st.rank_approx,
                  ROW_NUMBER() OVER (PARTITION BY s.label ORDER BY st.rank_approx, st.team_id) AS place,
                  st.points, st.goal_diff, st.goals_for
           FROM standings_by_matchday st JOIN seasons s USING (season_id)
           WHERE matchday = 8 ORDER BY 1, 3""")
print("exact ties on points, GD and goals scored at matchday 8:",
      int((fin.groupby("label").rank_approx.value_counts() > 1).sum()))
print(fin.pivot(index="place", columns="label", values="points").T.to_string())
print(fin[fin.place.between(22, 27)].to_string(index=False))

print("\n== how often clubs appear ==")
app = q("""SELECT team_id, count(DISTINCT season_id) seasons FROM team_matches GROUP BY team_id""")
print(app.seasons.value_counts().sort_index().to_string())
print("clubs in 1-2 seasons:", (app.seasons <= 2).sum(), "| in 10+ seasons:", (app.seasons >= 10).sum())

print("\n== baseline: is a club's top-24 status after matchday k the same as at the end? ==")
base = q("""
WITH s AS (SELECT season_id, team_id, matchday, rank_approx FROM standings_by_matchday),
     fin AS (SELECT season_id, team_id, rank_approx AS final_rank FROM s WHERE matchday = 8)
SELECT se.label, s.matchday,
       round(100.0 * avg(((s.rank_approx <= 24) = (fin.final_rank <= 24))::int), 1) AS top24_same_pct,
       round(100.0 * avg(((s.rank_approx <= 8)  = (fin.final_rank <= 8))::int), 1)  AS top8_same_pct
FROM s JOIN fin USING (season_id, team_id) JOIN seasons se USING (season_id)
WHERE s.matchday < 8
GROUP BY 1, 2 ORDER BY 2, 1""")
print(base.pivot(index="matchday", columns="label", values=["top24_same_pct", "top8_same_pct"]).to_string())

print("\n== baseline scores for a constant 2/3 guess (24 of 36 qualify) ==")
p = 24 / 36
print(f"accuracy (everyone qualifies) {100*p:.1f}% | Brier {p*(1-p)**2 + (1-p)*p**2:.4f} | "
      f"log loss {-(p*math.log(p) + (1-p)*math.log(1-p)):.4f}")

print("\n== 2019-20 knockouts (one-leg, neutral venue in Aug 2020) ==")
print(q("""SELECT stage, count(*), min(match_date), max(match_date) FROM matches m JOIN seasons s USING (season_id)
           WHERE s.label='2019-20' AND stage IN ('quarterfinal','semifinal','final') GROUP BY 1""").to_string(index=False))

print("\n== extra time / penalties / inferred scores ==")
print(q("""SELECT sum(extra_time::int) aet, sum(penalties::int) pens, sum(ft_inferred::int) inferred,
                  sum((kickoff IS NULL)::int) no_kickoff FROM matches""").to_string(index=False))
conn.close()

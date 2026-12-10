# Checks the loaded data. Each check prints PASS or FAIL, and the script ends with an error if any fail.
# For the season still being played, games not played yet count too, so it is held to the same rules.

import os
import sys
import warnings

import pandas as pd
import psycopg2

warnings.filterwarnings("ignore", message="pandas only supports SQLAlchemy")

DSN = dict(host=os.getenv("PGHOST", "localhost"), port=int(os.getenv("PGPORT", "5432")),
           user=os.getenv("PGUSER", "postgres"), dbname=os.getenv("PGDATABASE", "ucl"))

conn = psycopg2.connect(**DSN)
failed = passed = 0

# Every league-phase game, played or still to play, with one row per club per game.
LP_GAMES = """
    SELECT season_id, home_team_id AS team_id, away_team_id AS opponent_id, TRUE AS is_home, match_date
    FROM matches WHERE stage = 'league_phase'
    UNION ALL
    SELECT season_id, away_team_id, home_team_id, FALSE, match_date FROM matches WHERE stage = 'league_phase'
    UNION ALL
    SELECT season_id, home_team_id, away_team_id, TRUE, match_date FROM fixtures WHERE stage = 'league_phase'
    UNION ALL
    SELECT season_id, away_team_id, home_team_id, FALSE, match_date FROM fixtures WHERE stage = 'league_phase'
"""


# Runs a query and returns the result as a DataFrame.
def q(sql):
    return pd.read_sql(sql, conn)


# Prints PASS or FAIL for one check. The extra detail is only shown when a check fails.
def check(name, ok, detail=""):
    global failed, passed
    failed += not ok
    passed += bool(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"  ({detail})"))


# 1. Games per season and stage.
counts = q("""SELECT s.label, m.stage, count(*) n FROM matches m JOIN seasons s USING (season_id)
              GROUP BY 1, 2 ORDER BY 1, 2""")
short = {"group": "group", "league_phase": "league", "knockout_playoff": "playoff", "round_of_16": "R16",
         "quarterfinal": "QF", "semifinal": "SF", "final": "final"}
table = counts.pivot(index="label", columns="stage", values="n").reindex(columns=list(short)).fillna(0).astype(int)
table = table.rename(columns=short).rename_axis(index="season", columns=None)
print("Games played per season and stage")
print(table.to_string())
fx = q("""SELECT s.label, f.stage, count(*) n FROM fixtures f JOIN seasons s USING (season_id)
          GROUP BY 1, 2 ORDER BY 1, 2""")
for r in fx.itertuples():
    print(f"Still to play: {r.label} {short[r.stage]}, {r.n} games")
print()

lp = q(f"SELECT s.label, count(*) / 2 AS n FROM ({LP_GAMES}) g JOIN seasons s USING (season_id) GROUP BY 1")
lp = lp.set_index("label").n
check("League phase: 144 games in each season", (lp == 144).all(), str(lp.to_dict()))
gs = counts[counts.stage == "group"]
check("Group stage: 96 games in each season", (gs.n == 96).all(), gs.to_string())

# 2. Every club has 8 league-phase games (4 at home), counting games still to play, and 6 group games.
per_team = q(f"""SELECT season_id, team_id, count(*) games, sum(is_home::int) home
                 FROM ({LP_GAMES}) g GROUP BY 1, 2""")
check("League phase: every club has 8 games, 4 at home",
      ((per_team.games == 8) & (per_team.home == 4)).all(), "some clubs have a different number")
per_team_g = q("SELECT season_id, team_id, count(*) games FROM team_matches WHERE stage='group' GROUP BY 1,2")
check("Group stage: every club has 6 games", (per_team_g.games == 6).all(), "some clubs have a different number")

# 3. Nobody plays twice on one day or meets the same opponent twice in a league phase.
dup_day = q("""SELECT team_id, match_date, count(*) FROM team_matches GROUP BY 1, 2 HAVING count(*) > 1""")
check("No club plays twice on one day", dup_day.empty, f"{len(dup_day)} clashes")
rep = q(f"""SELECT season_id, team_id, opponent_id, count(*) FROM ({LP_GAMES}) g
            GROUP BY 1, 2, 3 HAVING count(*) > 1""")
check("No club meets the same opponent twice in a league phase", rep.empty, f"{len(rep)} repeats")

# 4. Dates fit their season, and knockout games are in the season's second year.
bad_dates = q("""SELECT s.label, m.stage, m.match_date FROM matches m JOIN seasons s USING (season_id)
                 WHERE m.match_date NOT BETWEEN make_date(s.start_year, 8, 1) AND make_date(s.start_year + 1, 8, 31)
                    OR (m.stage NOT IN ('group', 'league_phase') AND extract(year FROM m.match_date) = s.start_year)""")
check("Every date fits its season", bad_dates.empty, f"{len(bad_dates)} bad dates")

# 5. A game is either played or still to play, never both.
both = q("""SELECT f.fixture_id FROM fixtures f JOIN matches m
            ON m.season_id = f.season_id AND m.stage = f.stage
           AND m.home_team_id = f.home_team_id AND m.away_team_id = f.away_team_id""")
check("No game is both played and still to play", both.empty, f"{len(both)} overlaps")

# 6. Goal totals look normal.
g = q("SELECT max(home_goals_90 + away_goals_90) mx FROM matches")
check("No game has more than 12 goals", g.mx[0] <= 12, f"highest total {g.mx[0]}")

# 7. The cutoffs the project is about: points of 8th, 9th, 24th and 25th place after matchday 8.
cut = q("""
WITH final AS (
    SELECT s.label, st.team_id, st.points, st.goal_diff, st.goals_for, st.rank_approx
    FROM standings_by_matchday st JOIN seasons s USING (season_id)
    WHERE st.matchday = 8)
SELECT label AS season,
       max(points) FILTER (WHERE rank_approx = 8)  AS "8th",
       max(points) FILTER (WHERE rank_approx = 9)  AS "9th",
       max(points) FILTER (WHERE rank_approx = 24) AS "24th",
       max(points) FILTER (WHERE rank_approx = 25) AS "25th",
       count(*) AS clubs
FROM final GROUP BY label ORDER BY label""")
print("\nPoints after matchday 8")
print(cut.to_string(index=False))
print()
c = cut.set_index("season")
check("2024-25: 8th place has 16 points", c.loc["2024-25", "8th"] == 16)
check("2025-26: 8th place has 16 points", c.loc["2025-26", "8th"] == 16)
check("2024-25: 24th and 25th tied on 11 points", c.loc["2024-25", "24th"] == 11 and c.loc["2024-25", "25th"] == 11)
check("2025-26: 24th and 25th tied on 9 points", c.loc["2025-26", "24th"] == 9 and c.loc["2025-26", "25th"] == 9)
check("36 clubs in each final table", (c.clubs == 36).all())

# 8. The 16 clubs in each knockout playoff finished 9th to 24th.
for label in ["2024-25", "2025-26"]:
    ko = q(f"""SELECT DISTINCT t.team_id FROM matches m JOIN seasons s USING (season_id)
               JOIN LATERAL (VALUES (m.home_team_id), (m.away_team_id)) t(team_id) ON TRUE
               WHERE s.label = '{label}' AND m.stage = 'knockout_playoff'""")
    st = q(f"""SELECT team_id, rank_approx FROM standings_by_matchday st JOIN seasons s USING (season_id)
               WHERE s.label = '{label}' AND matchday = 8""")
    merged = ko.merge(st, on="team_id")
    check(f"{label}: the 16 playoff clubs finished 9th to 24th",
          len(ko) == 16 and merged.rank_approx.between(9, 24).all(),
          f"{len(ko)} clubs, places {merged.rank_approx.min()} to {merged.rank_approx.max()}")

print(f"\n{passed} of {passed + failed} checks passed")
conn.close()
sys.exit(1 if failed else 0)

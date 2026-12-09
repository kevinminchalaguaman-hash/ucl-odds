# Sanity checks on the loaded database. Every check prints PASS or FAIL; the exit code is 1 if any fail.
# Seasons still being played count their scheduled fixtures too, so 2026-27 passes the same rules.

import os
import sys
import warnings

import pandas as pd
import psycopg2

warnings.filterwarnings("ignore", message="pandas only supports SQLAlchemy")

DSN = dict(host=os.getenv("PGHOST", "localhost"), port=int(os.getenv("PGPORT", "5432")),
           user=os.getenv("PGUSER", "postgres"), dbname=os.getenv("PGDATABASE", "ucl"))

conn = psycopg2.connect(**DSN)
failed = 0

# Every league-phase game, played or still scheduled, with one row per club per game.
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


def q(sql):
    return pd.read_sql(sql, conn)


def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


# 1. match counts per season and stage (played matches; scheduled fixtures listed underneath)
counts = q("""SELECT s.label, m.stage, count(*) n FROM matches m JOIN seasons s USING (season_id)
              GROUP BY 1, 2 ORDER BY 1, 2""")
print(counts.pivot(index="label", columns="stage", values="n").fillna(0).astype(int).to_string())
fx = q("""SELECT s.label, f.stage, count(*) n FROM fixtures f JOIN seasons s USING (season_id)
          GROUP BY 1, 2 ORDER BY 1, 2""")
for r in fx.itertuples():
    print(f"scheduled, not played yet: {r.label} {r.stage} {r.n}")
print()

lp = q(f"SELECT s.label, count(*) / 2 AS n FROM ({LP_GAMES}) g JOIN seasons s USING (season_id) GROUP BY 1")
lp = lp.set_index("label").n
check("league phase has 144 games (played + scheduled) in each of its seasons", (lp == 144).all(),
      str(lp.to_dict()))
gs = counts[counts.stage == "group"]
check("group stage has 96 matches in each old season", (gs.n == 96).all(), f"{gs.label.nunique()} seasons")

# 2. every club has 8 league-phase games (4 home, 4 away), counting scheduled ones, and 6 group games
per_team = q(f"""SELECT season_id, team_id, count(*) games, sum(is_home::int) home
                 FROM ({LP_GAMES}) g GROUP BY 1, 2""")
check("every league-phase club has 8 games, 4 at home",
      ((per_team.games == 8) & (per_team.home == 4)).all(), f"{len(per_team)} club-seasons")
per_team_g = q("SELECT season_id, team_id, count(*) games FROM team_matches WHERE stage='group' GROUP BY 1,2")
check("every group-stage club has 6 games", (per_team_g.games == 6).all(), f"{len(per_team_g)} club-seasons")

# 3. nobody plays twice on the same day, and nobody meets the same opponent twice in a league phase
dup_day = q("""SELECT team_id, match_date, count(*) FROM team_matches GROUP BY 1, 2 HAVING count(*) > 1""")
check("no club plays two matches on one day", dup_day.empty, f"{len(dup_day)} clashes")
rep = q(f"""SELECT season_id, team_id, opponent_id, count(*) FROM ({LP_GAMES}) g
            GROUP BY 1, 2, 3 HAVING count(*) > 1""")
check("no repeated opponent in a league phase", rep.empty, f"{len(rep)} repeats")

# 3b. dates fall inside their season, and knockout games are played in the second calendar year
bad_dates = q("""SELECT s.label, m.stage, m.match_date FROM matches m JOIN seasons s USING (season_id)
                 WHERE m.match_date NOT BETWEEN make_date(s.start_year, 8, 1) AND make_date(s.start_year + 1, 8, 31)
                    OR (m.stage NOT IN ('group', 'league_phase') AND extract(year FROM m.match_date) = s.start_year)""")
check("every match date fits its season (knockouts in the second year)", bad_dates.empty, f"{len(bad_dates)} bad dates")

# 3c. a match is either played or scheduled, never both
both = q("""SELECT f.fixture_id FROM fixtures f JOIN matches m
            ON m.season_id = f.season_id AND m.stage = f.stage
           AND m.home_team_id = f.home_team_id AND m.away_team_id = f.away_team_id""")
check("no match is both played and scheduled", both.empty, f"{len(both)} overlaps")

# 4. goal sanity
g = q("SELECT max(home_goals_90 + away_goals_90) mx, avg(home_goals_90) h, avg(away_goals_90) a FROM matches")
check("goals look sane (max total <= 12)", g.mx[0] <= 12,
      f"max total {g.mx[0]}, avg home {g.h[0]:.2f}, avg away {g.a[0]:.2f}")

# 5. the cutoffs this whole project depends on: points of 8th, 24th and 25th place after matchday 8
cut = q("""
WITH final AS (
    SELECT s.label, st.team_id, st.points, st.goal_diff, st.goals_for, st.rank_approx
    FROM standings_by_matchday st JOIN seasons s USING (season_id)
    WHERE st.matchday = 8)
SELECT label,
       max(points) FILTER (WHERE rank_approx = 8)  AS pts_8th,
       max(points) FILTER (WHERE rank_approx = 9)  AS pts_9th,
       max(points) FILTER (WHERE rank_approx = 24) AS pts_24th,
       max(points) FILTER (WHERE rank_approx = 25) AS pts_25th,
       count(*) AS clubs
FROM final GROUP BY label ORDER BY label""")
print("\n", cut.to_string(index=False), "\n", sep="")
c = cut.set_index("label")
check("2024-25: 8th place has 16 pts", c.loc["2024-25", "pts_8th"] == 16)
check("2025-26: 8th place has 16 pts", c.loc["2025-26", "pts_8th"] == 16)
check("2024-25: 24th and 25th tied on 11 pts",
      c.loc["2024-25", "pts_24th"] == 11 and c.loc["2024-25", "pts_25th"] == 11)
check("2025-26: 24th and 25th tied on 9 pts",
      c.loc["2025-26", "pts_24th"] == 9 and c.loc["2025-26", "pts_25th"] == 9)
check("36 clubs in each final table", (c.clubs == 36).all())

# 6. the knockout playoff round should be the clubs that finished 9th-24th
for label in ["2024-25", "2025-26"]:
    ko = q(f"""SELECT DISTINCT t.team_id FROM matches m JOIN seasons s USING (season_id)
               JOIN LATERAL (VALUES (m.home_team_id), (m.away_team_id)) t(team_id) ON TRUE
               WHERE s.label = '{label}' AND m.stage = 'knockout_playoff'""")
    st = q(f"""SELECT team_id, rank_approx FROM standings_by_matchday st JOIN seasons s USING (season_id)
               WHERE s.label = '{label}' AND matchday = 8""")
    merged = ko.merge(st, on="team_id")
    check(f"{label}: all {len(ko)} playoff clubs finished 9th-24th by approximate rank",
          len(ko) == 16 and merged.rank_approx.between(9, 24).all(),
          f"rank range {merged.rank_approx.min()}-{merged.rank_approx.max()}")

conn.close()
sys.exit(1 if failed else 0)

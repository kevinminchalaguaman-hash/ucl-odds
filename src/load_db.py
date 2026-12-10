# Loads the 12 openfootball seasons (2014-15 to 2025-26) into PostgreSQL.
# It reads the text files, matches each club-name spelling to one club, rebuilds the tables from sql/schema.sql,
# and inserts everything in one transaction, so a failed load leaves nothing half-done.

import os
import sys
from pathlib import Path

import pandas as pd
import psycopg2
from psycopg2.extras import execute_values

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from parse_openfootball import load_all, season_start_year  # noqa: E402
import team_resolution as tr  # noqa: E402

DSN = dict(host=os.getenv("PGHOST", "localhost"), port=int(os.getenv("PGPORT", "5432")),
           user=os.getenv("PGUSER", "postgres"), dbname=os.getenv("PGDATABASE", "ucl"))


# Turns pandas' missing values into None (NULL in the database) and numpy numbers into plain Python numbers.
def none_if_na(v):
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return None
    if hasattr(v, "item"):
        v = v.item()
    return v


def main():
    # Read the files and match spellings to clubs. Stop before touching the database if anything is wrong.
    matches, failures = load_all(ROOT / "data" / "raw")
    if failures:
        raise SystemExit(f"Could not read {len(failures)} rows, for example: {failures[:3]}")

    sp = tr.spellings(matches)
    manual = tr.load_manual(ROOT / "data" / "team_aliases_manual.csv")
    clusters = tr.build_clusters(sp, manual)
    bad = tr.violations(clusters)
    if bad:
        raise SystemExit(f"Wrong merge, these spellings play in the same season: {bad}")

    # Rebuild the empty tables.
    conn = psycopg2.connect(**DSN)
    conn.autocommit = False
    cur = conn.cursor()
    cur.execute((ROOT / "sql" / "schema.sql").read_text())

    # Seasons.
    seasons = sorted(matches.season.unique())
    execute_values(cur, "INSERT INTO seasons (label, start_year, format) VALUES %s",
                   [(s, season_start_year(s), "league_phase" if season_start_year(s) >= 2024 else "group_stage")
                    for s in seasons])
    cur.execute("SELECT label, season_id FROM seasons")
    season_id = dict(cur.fetchall())

    # Clubs: one row per club, named by its most recent spelling.
    clubs = clusters.drop_duplicates("cluster")[["cluster", "canonical", "canonical_cc"]]
    execute_values(cur, "INSERT INTO teams (name, country) VALUES %s",
                   [(r.canonical, r.canonical_cc) for r in clubs.itertuples()])
    cur.execute("SELECT name, country, team_id FROM teams")
    tid = {(n, c): i for n, c, i in cur.fetchall()}
    cluster_team = {r.cluster: tid[(r.canonical, r.canonical_cc)] for r in clubs.itertuples()}

    # Every spelling, linked to its club.
    execute_values(cur, "INSERT INTO team_aliases (alias, country, source, team_id) VALUES %s",
                   [(r.raw, r.cc, "openfootball", cluster_team[r.cluster]) for r in clusters.itertuples()])
    spelling_team = {(r.cc, r.raw): cluster_team[r.cluster] for r in clusters.itertuples()}

    # Matches.
    rows = []
    for r in matches.itertuples():
        rows.append((
            season_id[r.season], r.stage, none_if_na(r.stage_detail), none_if_na(r.matchday), r.match_date, none_if_na(r.kickoff),
            spelling_team[(r.home_cc, r.home_raw)], spelling_team[(r.away_cc, r.away_raw)],
            int(r.home_goals_90), int(r.away_goals_90), none_if_na(r.home_goals_ht), none_if_na(r.away_goals_ht),
            bool(r.ft_inferred), bool(r.extra_time), none_if_na(r.home_goals_aet), none_if_na(r.away_goals_aet),
            bool(r.penalties), none_if_na(r.home_pens), none_if_na(r.away_pens)))
    execute_values(cur, """INSERT INTO matches
        (season_id, stage, stage_detail, matchday, match_date, kickoff, home_team_id, away_team_id,
         home_goals_90, away_goals_90, home_goals_ht, away_goals_ht, ft_inferred, extra_time,
         home_goals_aet, away_goals_aet, penalties, home_pens, away_pens) VALUES %s""", rows)
    conn.commit()

    # Show how many rows each table got.
    print(f"Rows loaded ({seasons[0]} to {seasons[-1]})")
    for t in ["seasons", "teams", "team_aliases", "matches"]:
        cur.execute(f"SELECT count(*) FROM {t}")
        print(f"  {t:13s} {cur.fetchone()[0]:5d}")
    conn.close()


if __name__ == "__main__":
    main()

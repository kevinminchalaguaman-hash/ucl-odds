# Loads this season from the football-data.org download: finished games go into matches,
# games not played yet go into fixtures for the simulator.
# Each club is matched to a club we already have, or added as a new one.
# Run it after load_db.py, because load_db.py rebuilds every table from scratch.

import json
import os
import sys
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import team_resolution as tr  # noqa: E402

FD_DIR = ROOT / "data" / "raw" / "football_data"
SOURCE = "football-data.org"
SEASON = 2026

DSN = dict(host=os.getenv("PGHOST", "localhost"), port=int(os.getenv("PGPORT", "5432")),
           user=os.getenv("PGUSER", "postgres"), dbname=os.getenv("PGDATABASE", "ucl"))

# football-data.org uses ISO country codes and openfootball uses FIFA codes. These are the ones that differ.
COUNTRY = {"DEU": "GER", "NLD": "NED", "GRC": "GRE"}


# Finds the club's team_id: through the manual list, or by the exact same spelling. If neither matches, the club is new.
def resolve(cur, cc, name, manual):
    is_manual = (cc, name) in manual
    cc, name = manual.get((cc, name), (cc, name))
    cur.execute("SELECT team_id FROM team_aliases WHERE country = %s AND alias = %s LIMIT 1", (cc, name))
    row = cur.fetchone()
    if row:
        return row[0], "manual" if is_manual else "exact"
    return None, "new"


def main():
    matches = json.loads((FD_DIR / f"cl_{SEASON}_matches.json").read_text(encoding="utf-8"))["matches"]
    teams = json.loads((FD_DIR / f"cl_{SEASON}_teams.json").read_text(encoding="utf-8"))["teams"]
    manual_df = tr.load_manual(ROOT / "data" / "team_aliases_manual.csv")
    manual = {(r.cc, r.raw): (r.merge_into_cc, r.merge_into) for r in manual_df.itertuples()}

    conn = psycopg2.connect(**DSN)
    cur = conn.cursor()

    # The season row, added only if it isn't there yet.
    label = f"{SEASON}-{(SEASON + 1) % 100:02d}"
    cur.execute("""INSERT INTO seasons (label, start_year, format) VALUES (%s, %s, 'league_phase')
                   ON CONFLICT (label) DO NOTHING""", (label, SEASON))
    cur.execute("SELECT season_id FROM seasons WHERE label = %s", (label,))
    season_id = cur.fetchone()[0]

    # Match every club to a team_id (adding new clubs) and save each spelling.
    team_id, report = {}, {"exact": [], "manual": [], "new": []}
    for t in teams:
        cc = COUNTRY.get(t["area"]["code"], t["area"]["code"])
        tid, how = resolve(cur, cc, t["name"], manual)
        if tid is None:
            cur.execute("INSERT INTO teams (name, country) VALUES (%s, %s) RETURNING team_id", (t["name"], cc))
            tid = cur.fetchone()[0]
        cur.execute("""INSERT INTO team_aliases (alias, country, source, team_id) VALUES (%s, %s, %s, %s)
                       ON CONFLICT DO NOTHING""", (t["name"], cc, SOURCE, tid))
        team_id[t["id"]] = tid
        report[how].append(t["name"])

    # Remove this season's old rows first, so reloading after every matchday never makes duplicates.
    # The Elo rows go first because they point at these matches (elo.py rebuilds them anyway).
    cur.execute("""DELETE FROM elo_history WHERE match_id IN
                   (SELECT match_id FROM matches WHERE season_id = %s AND source = %s)""", (season_id, SOURCE))
    cur.execute("DELETE FROM matches WHERE season_id = %s AND source = %s", (season_id, SOURCE))
    cur.execute("DELETE FROM fixtures WHERE season_id = %s AND source = %s", (season_id, SOURCE))

    # Every game is in the league phase and finished in 90 minutes. Finished games go into matches,
    # the rest into fixtures.
    played = scheduled = 0
    for m in matches:
        home, away = team_id[m["homeTeam"]["id"]], team_id[m["awayTeam"]["id"]]
        day = m["utcDate"][:10]
        if m["status"] == "FINISHED":
            ft, ht = m["score"]["fullTime"], m["score"]["halfTime"]
            cur.execute("""INSERT INTO matches
                (season_id, stage, matchday, match_date, home_team_id, away_team_id,
                 home_goals_90, away_goals_90, home_goals_ht, away_goals_ht, source)
                VALUES (%s, 'league_phase', %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (season_id, m["matchday"], day, home, away, ft["home"], ft["away"], ht["home"], ht["away"], SOURCE))
            played += 1
        else:
            cur.execute("""INSERT INTO fixtures (season_id, stage, matchday, match_date, home_team_id, away_team_id, source)
                VALUES (%s, 'league_phase', %s, %s, %s, %s, %s)""", (season_id, m["matchday"], day, home, away, SOURCE))
            scheduled += 1
    conn.commit()

    # Show what was loaded and how each club was matched.
    print(f"Loaded {label}: {played} games played, {scheduled} still to play")
    print(f"Clubs: {len(report['exact'])} matched by name, {len(report['manual'])} by the manual list "
          f"({', '.join(report['manual'])}), {len(report['new'])} new")
    if report["new"]:
        print("New clubs: " + ", ".join(report["new"]))
    conn.close()


if __name__ == "__main__":
    main()

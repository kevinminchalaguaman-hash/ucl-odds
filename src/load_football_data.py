# Loads one season from the football-data.org download into the database: finished matches go into
# matches, and matches not played yet go into fixtures for the simulator.
# Club names are matched to the clubs we already have; clubs never seen before are added as new teams.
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
SEASON = int(sys.argv[1]) if len(sys.argv) > 1 else 2026

DSN = dict(host=os.getenv("PGHOST", "localhost"), port=int(os.getenv("PGPORT", "5432")),
           user=os.getenv("PGUSER", "postgres"), dbname=os.getenv("PGDATABASE", "ucl"))

# football-data.org uses ISO country codes, openfootball uses football (FIFA) codes.
# Only the codes that differ need translating.
COUNTRY = {"DEU": "GER", "NLD": "NED", "GRC": "GRE", "CHE": "SUI", "HRV": "CRO",
           "DNK": "DEN", "PRT": "POR", "BGR": "BUL"}

# football-data.org stage names, mapped onto the stage names our database uses.
STAGE = {"LEAGUE_STAGE": "league_phase", "PLAYOFFS": "knockout_playoff", "LAST_16": "round_of_16",
         "QUARTER_FINALS": "quarterfinal", "SEMI_FINALS": "semifinal", "FINAL": "final"}


# Reads one side of a score, whichever spelling the API uses ("home" or "homeTeam").
def side(part, which):
    if not part:
        return None
    return part.get(which, part.get(f"{which}Team"))


# Turns the API's score into our columns. regularTime only exists for matches that went to extra time;
# otherwise fullTime is the 90-minute score.
def scores(m):
    s = m["score"]
    reg = s.get("regularTime") or s["fullTime"]
    out = dict(h90=side(reg, "home"), a90=side(reg, "away"),
               hht=side(s.get("halfTime"), "home"), aht=side(s.get("halfTime"), "away"),
               et=False, haet=None, aaet=None, pens=False, hpen=None, apen=None)
    if s.get("duration") in ("EXTRA_TIME", "PENALTY_SHOOTOUT"):
        extra = s.get("extraTime") or {}
        out.update(et=True, haet=out["h90"] + (side(extra, "home") or 0),
                   aaet=out["a90"] + (side(extra, "away") or 0))
    if s.get("duration") == "PENALTY_SHOOTOUT":
        out.update(pens=True, hpen=side(s["penalties"], "home"), apen=side(s["penalties"], "away"))
    return out


# Finds the team_id for a football-data.org club, in this order:
# 1. a manual decision in team_aliases_manual.csv, 2. the exact same spelling from any source,
# 3. the same normalised name in the same country. If none match, the club is new.
def resolve(cur, cc, name, manual):
    is_manual = (cc, name) in manual
    cc, name = manual.get((cc, name), (cc, name))
    cur.execute("SELECT team_id FROM team_aliases WHERE country = %s AND alias = %s LIMIT 1", (cc, name))
    row = cur.fetchone()
    if row:
        return row[0], "manual" if is_manual else "exact"
    cur.execute("SELECT alias, team_id FROM team_aliases WHERE country = %s", (cc,))
    key = tr.normalise(name)
    hits = {tid for alias, tid in cur.fetchall() if tr.normalise(alias) == key}
    if len(hits) > 1:
        raise SystemExit(f"{cc} {name} matches more than one club; add a row to team_aliases_manual.csv")
    if hits:
        return hits.pop(), "normalised"
    return None, "new"


def main():
    matches = json.loads((FD_DIR / f"cl_{SEASON}_matches.json").read_text(encoding="utf-8"))["matches"]
    teams = json.loads((FD_DIR / f"cl_{SEASON}_teams.json").read_text(encoding="utf-8"))["teams"]
    manual_df = tr.load_manual(ROOT / "data" / "team_aliases_manual.csv")
    manual = {(r.cc, r.raw): (r.merge_into_cc, r.merge_into) for r in manual_df.itertuples()}

    conn = psycopg2.connect(**DSN)
    conn.autocommit = False
    cur = conn.cursor()

    # The season row, added only if it isn't there yet.
    label = f"{SEASON}-{(SEASON + 1) % 100:02d}"
    cur.execute("""INSERT INTO seasons (label, start_year, format) VALUES (%s, %s, 'league_phase')
                   ON CONFLICT (label) DO NOTHING""", (label, SEASON))
    cur.execute("SELECT season_id FROM seasons WHERE label = %s", (label,))
    season_id = cur.fetchone()[0]

    # Match every club to a team_id, adding new clubs, and save each spelling as an alias.
    team_id, report = {}, {"exact": [], "manual": [], "normalised": [], "new": []}
    for t in teams:
        cc = COUNTRY.get(t["area"]["code"], t["area"]["code"])
        tid, how = resolve(cur, cc, t["name"], manual)
        if tid is None:
            cur.execute("INSERT INTO teams (name, country) VALUES (%s, %s) RETURNING team_id", (t["name"], cc))
            tid = cur.fetchone()[0]
        cur.execute("""INSERT INTO team_aliases (alias, country, source, team_id) VALUES (%s, %s, %s, %s)
                       ON CONFLICT DO NOTHING""", (t["name"], cc, SOURCE, tid))
        team_id[t["id"]] = tid
        report[how].append(f"{cc} {t['name']}")

    # Reloading replaces this season's football-data.org rows, so running it after every matchday
    # never creates duplicates. Their Elo rows go first, because elo_history points at these matches
    # (elo.py rebuilds all ratings afterwards anyway).
    cur.execute("""DELETE FROM elo_history WHERE match_id IN
                   (SELECT match_id FROM matches WHERE season_id = %s AND source = %s)""", (season_id, SOURCE))
    cur.execute("DELETE FROM matches WHERE season_id = %s AND source = %s", (season_id, SOURCE))
    cur.execute("DELETE FROM fixtures WHERE season_id = %s AND source = %s", (season_id, SOURCE))

    # Finished matches go into matches; scheduled ones with both clubs known go into fixtures.
    played = scheduled = skipped = 0
    for m in matches:
        stage = STAGE.get(m["stage"])
        home, away = m["homeTeam"].get("id"), m["awayTeam"].get("id")
        if stage is None or home not in team_id or away not in team_id:
            skipped += 1
            continue
        day = m["utcDate"][:10]
        if m["status"] == "FINISHED":
            s = scores(m)
            cur.execute("""INSERT INTO matches
                (season_id, stage, matchday, match_date, home_team_id, away_team_id,
                 home_goals_90, away_goals_90, home_goals_ht, away_goals_ht,
                 extra_time, home_goals_aet, away_goals_aet, penalties, home_pens, away_pens, source)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (season_id, stage, m.get("matchday"), day, team_id[home], team_id[away],
                 s["h90"], s["a90"], s["hht"], s["aht"], s["et"], s["haet"], s["aaet"],
                 s["pens"], s["hpen"], s["apen"], SOURCE))
            played += 1
        elif m["status"] in ("SCHEDULED", "TIMED", "POSTPONED"):
            cur.execute("""INSERT INTO fixtures
                (season_id, stage, matchday, match_date, home_team_id, away_team_id, source)
                VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (season_id, stage, m.get("matchday"), day, team_id[home], team_id[away], SOURCE))
            scheduled += 1
        else:
            skipped += 1
    conn.commit()

    print(f"{label}: {played} finished matches loaded, {scheduled} fixtures loaded, {skipped} skipped")
    print(f"clubs: {len(report['exact'])} exact, {len(report['manual'])} manual, "
          f"{len(report['normalised'])} by normalised name, {len(report['new'])} new")
    for how in ["manual", "normalised", "new"]:
        for name in report[how]:
            print(f"  {how}: {name}")
    conn.close()


if __name__ == "__main__":
    main()

# Runs the whole pipeline after a matchday with one command:
#   download this season -> load it -> rebuild Elo -> run the checks -> simulate -> show how the odds moved.
# Each step is one of the project's own scripts; the update stops at the first step that fails.
#   python src/update.py                 the normal update after a matchday
#   python src/update.py --no-download   skip the download and reuse the files in data/raw/football_data
#   python src/update.py --rebuild       also rebuild the history from the openfootball files first
# Needs PGPASSWORD set, and FOOTBALL_DATA_KEY unless --no-download is used.

import os
import subprocess
import sys
from pathlib import Path

import psycopg2

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))
from simulate import DSN, MODEL, q, simulate  # noqa: E402


# Runs one script with the same Python, showing its output, and stops the update if it fails.
def step(name, *args):
    print(f"\n=== {name} {' '.join(args)}".rstrip(), flush=True)
    result = subprocess.run([sys.executable, str(SRC / name), *args])
    if result.returncode != 0:
        raise SystemExit(f"\nUpdate stopped: {name} failed. Nothing after it was run.")


# How each club's top-24 and top-8 chances changed from the previous matchday to this one.
def movers(conn, as_of):
    m = q(conn, """
        SELECT t.name AS club,
               round((100 * prev.p_top24)::numeric, 1) AS top24_before, round((100 * now.p_top24)::numeric, 1) AS top24_now,
               round((100 * (now.p_top24 - prev.p_top24))::numeric, 1) AS top24_change,
               round((100 * (now.p_top8 - prev.p_top8))::numeric, 1) AS top8_change
        FROM odds now
        JOIN odds prev ON prev.season_id = now.season_id AND prev.team_id = now.team_id
                      AND prev.model = now.model AND prev.as_of_matchday = now.as_of_matchday - 1
        JOIN teams t ON t.team_id = now.team_id
        WHERE now.season_id = (SELECT season_id FROM seasons ORDER BY start_year DESC LIMIT 1) AND now.model = %(m)s AND now.as_of_matchday = %(a)s
        ORDER BY abs(now.p_top24 - prev.p_top24) DESC LIMIT 10""", m=MODEL, a=as_of)
    print(f"\n=== Biggest changes in top-24 chances after matchday {as_of} (percentage points)")
    print(m.to_string(index=False))


def main():
    flags = set(sys.argv[1:])
    if "--no-download" not in flags:
        step("fetch_football_data.py")
    if "--rebuild" in flags:
        step("load_db.py")
    step("load_football_data.py")
    step("elo.py")
    step("verify_load.py")

    print("\n=== simulate.py")
    conn = psycopg2.connect(**DSN)
    out = simulate(conn)
    as_of = int(q(conn, """SELECT max(as_of_matchday) AS md FROM odds
                           WHERE model = %(m)s AND season_id = (SELECT season_id FROM seasons ORDER BY start_year DESC LIMIT 1)""", m=MODEL).md[0])

    # The previous matchday's odds are needed for the comparison; if they were never saved, make them now.
    # They only use games up to that matchday and ratings from that date, so nothing later leaks in.
    if as_of > 1:
        label = q(conn, "SELECT label FROM seasons ORDER BY start_year DESC LIMIT 1").label[0]
        simulate(conn, label, as_of - 1, quiet=True)
        movers(conn, as_of)
    conn.close()
    print(f"\nUpdate finished: odds after matchday {as_of} saved for {len(out)} clubs.")


if __name__ == "__main__":
    main()

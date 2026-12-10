# Downloads ClubElo ratings for the day before every group-stage and league-phase match date, plus today.
# Each day's ratings are saved untouched as data/raw/clubelo/YYYY-MM-DD.csv.
# Files already downloaded are skipped, so the script can be stopped and run again safely.
# Reads past match dates from the database, and this season's dates from data/raw/football_data/.

import json
import os
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "raw" / "clubelo"
FD_DIR = ROOT / "data" / "raw" / "football_data"
API = "http://api.clubelo.com"

DSN = dict(host=os.getenv("PGHOST", "localhost"), port=int(os.getenv("PGPORT", "5432")),
           user=os.getenv("PGUSER", "postgres"), dbname=os.getenv("PGDATABASE", "ucl"))


# Every group-stage and league-phase match date already in the database.
def db_dates():
    conn = psycopg2.connect(**DSN)
    cur = conn.cursor()
    cur.execute("SELECT DISTINCT match_date FROM matches WHERE stage IN ('group', 'league_phase')")
    dates = {row[0] for row in cur.fetchall()}
    conn.close()
    return dates


# This season's match dates, from the football-data.org download if it has been run.
def season_dates():
    dates = set()
    for f in FD_DIR.glob("cl_*_matches.json"):
        for m in json.loads(f.read_text(encoding="utf-8"))["matches"]:
            dates.add(date.fromisoformat(m["utcDate"][:10]))
    return dates


# Downloads one day's ratings. Returns True if the file was saved.
def fetch(day):
    req = urllib.request.Request(f"{API}/{day}", headers={"User-Agent": "ucl-odds student project"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"  {day}: download failed ({e})")
        return False
    first_line = raw.split(b"\n", 1)[0].decode("utf-8", "replace")
    if "Club" not in first_line or "Elo" not in first_line:
        print(f"  {day}: unexpected answer, not saved: {first_line[:80]!r}")
        return False
    (OUT_DIR / f"{day}.csv").write_bytes(raw)
    return True


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    today = date.today()

    # A match uses the rating from the day before, so the match itself can't leak into its own rating.
    # Future match dates are skipped; matches still to be played will use today's ratings.
    match_dates = db_dates() | season_dates()
    wanted = sorted({d - timedelta(days=1) for d in match_dates if d <= today} | {today})
    todo = [d for d in wanted if not (OUT_DIR / f"{d}.csv").exists()]
    print(f"{len(wanted)} dates needed, {len(wanted) - len(todo)} already downloaded, {len(todo)} to fetch")

    # One request per date, one second apart, to be polite to a free service.
    # Three failures in a row means the site can't be reached right now, so the script stops instead of
    # waiting on every remaining date.
    failed, in_a_row = 0, 0
    for i, day in enumerate(todo, start=1):
        ok = fetch(day)
        failed += not ok
        in_a_row = 0 if ok else in_a_row + 1
        if in_a_row == 3:
            print("\nStopped: 3 downloads in a row failed, so ClubElo can't be reached from this network right now.")
            print(f"Test it in your browser: {API}/{day}")
            break
        if i % 20 == 0 or i == len(todo):
            print(f"  {i}/{len(todo)} done")
        time.sleep(1)

    saved = len(list(OUT_DIR.glob("*.csv")))
    print(f"\n{saved} rating files in {OUT_DIR.relative_to(ROOT)}, {failed} failed")
    if failed:
        print("Run the script again to retry the ones that failed.")


if __name__ == "__main__":
    main()

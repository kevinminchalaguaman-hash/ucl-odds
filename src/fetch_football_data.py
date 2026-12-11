# Downloads this season's Champions League games and clubs from the football-data.org API.
# The files are saved untouched in data/raw/football_data/, and a short summary is printed to check them.
# Needs your free API key in the FOOTBALL_DATA_KEY environment variable.

import json
import os
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "raw" / "football_data"
API = "https://api.football-data.org/v4"

# The season is the year it starts: 2026 means 2026-27.
SEASON = 2026


# Sends one request with the API key and returns the raw bytes of the answer.
def get(path, key):
    req = urllib.request.Request(f"{API}{path}", headers={"X-Auth-Token": key})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def main():
    key = os.environ["FOOTBALL_DATA_KEY"]

    # Two requests: every game of the season, and every club (the club list has each club's country).
    data = {}
    for name, path in [("matches", f"/competitions/CL/matches?season={SEASON}"),
                       ("teams", f"/competitions/CL/teams?season={SEASON}")]:
        raw = get(path, key)
        out = OUT_DIR / f"cl_{SEASON}_{name}.json"
        out.write_bytes(raw)
        data[name] = json.loads(raw)

    # A short summary, to check the download before anything is loaded into the database.
    matches = data["matches"]["matches"]
    teams = data["teams"]["teams"]
    finished = [m for m in matches if m["status"] == "FINISHED"]
    per_md = Counter(m["matchday"] for m in finished)
    print(f"Saved {len(matches)} games ({len(finished)} played) and {len(teams)} clubs to {OUT_DIR.relative_to(ROOT)}/")
    print("Games played per matchday:", ", ".join(f"{md}: {n}" for md, n in sorted(per_md.items())))


if __name__ == "__main__":
    main()

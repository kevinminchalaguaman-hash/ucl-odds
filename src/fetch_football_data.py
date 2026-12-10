# Downloads this season's Champions League games and clubs from the football-data.org API.
# The files are saved untouched in data/raw/football_data/, and a short summary is printed to check them.
# Needs your free API key in the FOOTBALL_DATA_KEY environment variable.

import json
import os
import sys
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "raw" / "football_data"
API = "https://api.football-data.org/v4"

# The season is the year it starts: 2026 means 2026-27. Pass a different year to change it.
SEASON = int(sys.argv[1]) if len(sys.argv) > 1 else 2026


# Sends one request with the API key and returns the raw bytes of the answer.
def get(path, key):
    req = urllib.request.Request(f"{API}{path}", headers={"X-Auth-Token": key})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise SystemExit("403: the key is wrong, or this competition is not in your plan.")
        if e.code == 429:
            raise SystemExit("429: too many requests (the free plan allows 10 a minute). Wait a minute and try again.")
        raise


# Reads one side of a score, whichever spelling the API uses ("home" or "homeTeam").
def side(part, which):
    return part.get(which, part.get(f"{which}Team"))


# The 90-minute score: regularTime is only there when a game went to extra time; otherwise it is fullTime.
def score_90(m):
    s = m["score"]
    part = s.get("regularTime") or s["fullTime"]
    return side(part, "home"), side(part, "away")


def main():
    key = os.getenv("FOOTBALL_DATA_KEY")
    if not key:
        raise SystemExit('Set your key first, for example:  $env:FOOTBALL_DATA_KEY="your-token"')
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Two requests: every game of the season, and every club (the club list has each club's country).
    data = {}
    for name, path in [("matches", f"/competitions/CL/matches?season={SEASON}"),
                       ("teams", f"/competitions/CL/teams?season={SEASON}")]:
        raw = get(path, key)
        out = OUT_DIR / f"cl_{SEASON}_{name}.json"
        out.write_bytes(raw)
        data[name] = json.loads(raw)
        print(f"Saved {out.relative_to(ROOT)}")

    # A short summary, to check the download before anything is loaded into the database.
    matches = data["matches"]["matches"]
    teams = data["teams"]["teams"]
    finished = [m for m in matches if m["status"] == "FINISHED"]
    per_md = Counter(m["matchday"] for m in finished if m.get("matchday"))
    print(f"\n{len(matches)} games ({len(finished)} finished), {len(teams)} clubs")
    print("Finished games per matchday:", ", ".join(f"{md}: {n}" for md, n in sorted(per_md.items())))
    print("First 3 finished games:")
    for m in finished[:3]:
        h, a = score_90(m)
        print(f"  {m['utcDate'][:10]}  matchday {m['matchday']}  {m['homeTeam']['name']} {h}-{a} {m['awayTeam']['name']}")


if __name__ == "__main__":
    main()

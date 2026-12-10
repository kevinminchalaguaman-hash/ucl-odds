# Reads the openfootball Champions League text files into a pandas DataFrame.
# Scores come in three formats: regular "2-1 (1-0)", extra time "4-2 a.e.t. (2-2, 0-2)", and penalties "4-3 pen. 1-1 a.e.t. (1-1, 0-1)".
# home_goals_90 and away_goals_90 always hold the score after 90 minutes, which is what the goals model trains on.

import re
from datetime import datetime
from pathlib import Path

import pandas as pd

# Turns the three-letter month abbreviation into a number, 1-12.
MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1)}

# Patterns for the lines in a file: stage headings, dates, kickoff times, and match rows.
STAGE_RE = re.compile(r"^▪\s*(.+?)\s*$")
DATE_RE = re.compile(r"^\s+(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+([A-Z][a-z]{2})\s+(\d{1,2})(?:\s+(\d{4}))?\s*$")
TIME_RE = re.compile(r"^\s*(\d{1,2}:\d{2})\s+")
ROW_RE = re.compile(r"^(?P<home>.+?)\s+\((?P<hc>[A-Z]{3})\)\s+v\s+(?P<away>.+?)\s+\((?P<ac>[A-Z]{3})\)\s+(?P<score>\S.*)$")

# Patterns for the three score formats: penalties, extra time, and regular.
SC = r"(\d+)-(\d+)"
SCORE_PEN = re.compile(rf"^{SC}\s+pen\.\s+{SC}\s+a\.e\.t\.\s+\((?P<inner>[^)]*)\)$")
SCORE_AET = re.compile(rf"^{SC}\s+a\.e\.t\.\s+\((?P<inner>[^)]*)\)$")
SCORE_REG = re.compile(rf"^{SC}(?:\s+\({SC}\))?$")


# "2024-25" -> 2024.
def season_start_year(label: str) -> int:
    return int(label[:4])


# Reads the scores in the brackets of an extra-time row: "2-2, 0-2" is the 90-minute and half-time score.
# A single score like "0-0" is unclear (it could be either), so it is flagged.
def parse_inner(inner: str):
    parts = [p.strip() for p in inner.split(",") if p.strip()]
    pairs = [tuple(int(x) for x in p.split("-")) for p in parts]
    if len(pairs) == 2:
        return pairs[0], pairs[1], False
    if len(pairs) == 1:
        return pairs[0], None, True
    return None, None, True


# Reads one season's file line by line. Returns its matches and any lines it could not read.
def parse_file(path: Path, season: str):
    start = season_start_year(season)
    rows, failures = [], []
    stage_raw, cur_date = None, None
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.rstrip("\r\n").rstrip()
        m = STAGE_RE.match(line)
        if m:
            stage_raw = m.group(1)
            continue

        # Dates have no year. Aug-Dec are in the season's first year and Jan-Jul in its second,
        # except knockout games in August, which only happened in the 2019-20 restart (August 2020).
        m = DATE_RE.match(line)
        if m:
            mon, day, yr = MONTHS[m.group(1)], int(m.group(2)), m.group(3)
            is_knockout = stage_raw is not None and not re.search(r"Group|Gruppe|League", stage_raw)
            year = int(yr) if yr else (start if mon >= 8 and not is_knockout else start + 1)
            cur_date = datetime(year, mon, day).date()
            continue
        if " v " not in line or stage_raw is None:
            continue

        # A match row: optional kickoff time, the two clubs with their country codes, then the score.
        kick = None
        t = TIME_RE.match(line)
        if t:
            kick = t.group(1)
            line = line[t.end():]
        m = ROW_RE.match(line.strip())
        if not m:
            failures.append((season, lineno, "row", line))
            continue
        rec = dict(season=season, stage_raw=stage_raw, match_date=cur_date, kickoff=kick,
                   home_raw=m["home"].strip(), home_cc=m["hc"], away_raw=m["away"].strip(), away_cc=m["ac"],
                   home_goals_90=None, away_goals_90=None, home_goals_ht=None, away_goals_ht=None,
                   extra_time=False, home_goals_aet=None, away_goals_aet=None,
                   penalties=False, home_pens=None, away_pens=None, ft_inferred=False,
                   src_line=lineno)
        score = m["score"].strip()
        if (s := SCORE_PEN.match(score)):
            rec.update(penalties=True, extra_time=True, home_pens=int(s[1]), away_pens=int(s[2]),
                       home_goals_aet=int(s[3]), away_goals_aet=int(s[4]))
            inner = s["inner"]
        elif (s := SCORE_AET.match(score)):
            rec.update(extra_time=True, home_goals_aet=int(s[1]), away_goals_aet=int(s[2]))
            inner = s["inner"]
        elif (s := SCORE_REG.match(score)):
            rec.update(home_goals_90=int(s[1]), away_goals_90=int(s[2]))
            if s[3] is not None:
                rec.update(home_goals_ht=int(s[3]), away_goals_ht=int(s[4]))
            rows.append(rec)
            continue
        else:
            failures.append((season, lineno, "score", score))
            continue

        # Extra-time rows: the 90-minute score is in the brackets. If it is unclear, a 0-0 after extra time
        # must also have been 0-0 after 90 minutes; any other unclear score is left empty instead of guessed.
        ft, ht, single = parse_inner(inner)
        if not single:
            rec.update(home_goals_90=ft[0], away_goals_90=ft[1], home_goals_ht=ht[0], away_goals_ht=ht[1])
        elif (rec["home_goals_aet"], rec["away_goals_aet"]) == (0, 0):
            rec.update(home_goals_90=0, away_goals_90=0, ft_inferred=True)
        rows.append(rec)
    return rows, failures


# Turns the stage headings in the files into a stage, a group letter, and a matchday number.
# The 2023-24 file leaves out the group letter.
def stage_info(stage_raw: str, season_format: str):
    s = stage_raw.replace("Gruppe", "Group")
    md = re.search(r"Matchday (\d+)", s)
    matchday = int(md.group(1)) if md else None
    if s.startswith("Group, Matchday"):
        return "group", None, matchday
    if re.match(r"^Group [A-H]$", s):
        return "group", s, None
    if s.startswith("League,"):
        return "league_phase", None, matchday
    if s.startswith("Playoffs,"):
        return "knockout_playoff", None, matchday
    for key, name in [("Round of 16", "round_of_16"), ("Quarterfinals", "quarterfinal"),
                      ("Semifinals", "semifinal"), ("Final", "final")]:
        if s.endswith(key):
            return name, None, None
    raise ValueError(f"Unknown stage heading: {stage_raw!r}")


# Reads every season file in the folder into one DataFrame.
def load_all(raw_dir: Path):
    frames, all_fail = [], []
    for path in sorted(raw_dir.glob("20??-??.txt")):
        season = path.stem
        rows, fails = parse_file(path, season)
        all_fail += fails
        frames.append(pd.DataFrame(rows))
    df = pd.concat(frames, ignore_index=True)
    df["season_format"] = df["season"].map(lambda s: "league_phase" if season_start_year(s) >= 2024 else "group_stage")
    info = df.apply(lambda r: stage_info(r["stage_raw"], r["season_format"]), axis=1, result_type="expand")
    df[["stage", "stage_detail", "matchday"]] = info

    # Older group-stage files have no matchday numbers. Each group plays 2 games per matchday, listed in date order,
    # so the games are numbered in file order within each group.
    need = df["stage"].eq("group") & df["matchday"].isna()
    order = df[need].groupby(["season", "stage_raw"]).cumcount()
    df.loc[need, "matchday"] = order // 2 + 1
    df["matchday"] = df["matchday"].astype("Int64")
    return df, all_fail


# Running this file on its own reads all seasons and reports any lines it could not read.
if __name__ == "__main__":
    import sys
    raw = Path(sys.argv[1] if len(sys.argv) > 1 else "data/raw")
    df, fails = load_all(raw)
    print(f"{len(df)} matches read from {df.season.nunique()} seasons, {len(fails)} lines could not be read")
    for f in fails[:10]:
        print("  could not read:", f)

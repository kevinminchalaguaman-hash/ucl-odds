# Matches the different spellings of a club's name to one club.
#   1. Simplify each spelling: lowercase, no accents or punctuation, and no filler words like FC, CF or de.
#   2. Spellings from the same country that simplify to the same text are the same club.
#   3. The cases the rules miss ("Inter" and "FC Internazionale Milano") come from data/team_aliases_manual.csv.
#   4. Check the result: a season's file uses one spelling per club, so two spellings that appear
#      in the same season are two different clubs and must never be merged.

import difflib
import re
import unicodedata
from pathlib import Path

import pandas as pd

# Words that don't help tell clubs apart.
FILLER = {"fc", "cf", "afc", "sc", "sk", "fk", "ss", "ssc", "ac", "as", "vfl", "vfb", "kaa", "krc",
          "rsc", "club", "de", "04", "29", "1909", "1899", "1"}


# "Club Atlético de Madrid" -> "atletico madrid".
def normalise(name: str) -> str:
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    toks = [t for t in s.split() if t not in FILLER]
    return " ".join(toks) if toks else s.strip()


# One row per spelling (with its country), and the seasons it appears in.
def spellings(matches: pd.DataFrame) -> pd.DataFrame:
    a = matches[["season", "home_raw", "home_cc"]].set_axis(["season", "raw", "cc"], axis=1)
    b = matches[["season", "away_raw", "away_cc"]].set_axis(["season", "raw", "cc"], axis=1)
    both = pd.concat([a, b])
    g = both.groupby(["cc", "raw"]).season.agg(lambda s: sorted(set(s))).reset_index()
    g["first_season"] = g.season.map(min)
    g["last_season"] = g.season.map(max)
    return g


# Gives every spelling a club key. The manual list can point a spelling at a club in another country,
# for example AS Monaco is FRA in older files and MCO in newer ones.
# Each club is named by its most recent spelling.
def build_clusters(sp: pd.DataFrame, manual: pd.DataFrame | None = None) -> pd.DataFrame:
    sp = sp.copy()
    override = {}
    if manual is not None and len(manual):
        override = {(r.cc, r.raw): (r.merge_into_cc, r.merge_into) for r in manual.itertuples()}
    clusters = []
    for cc, raw in zip(sp.cc, sp.raw):
        tcc, traw = override.get((cc, raw), (cc, raw))
        clusters.append(f"{tcc}|{normalise(traw)}")
    sp["cluster"] = clusters
    latest = sp.sort_values("last_season").groupby("cluster").tail(1).set_index("cluster")
    sp["canonical"] = sp.cluster.map(latest.raw)
    sp["canonical_cc"] = sp.cluster.map(latest.cc)
    return sp


# Wrong merges: two spellings of the same "club" that appear in the same season.
def violations(sp: pd.DataFrame):
    bad = []
    for cluster, grp in sp.groupby("cluster"):
        if len(grp) < 2:
            continue
        rows = list(grp.itertuples())
        for i in range(len(rows)):
            for j in range(i + 1, len(rows)):
                shared = set(rows[i].season) & set(rows[j].season)
                if shared:
                    bad.append((cluster, rows[i].raw, rows[j].raw, sorted(shared)))
    return bad


# Possible missed merges to check by hand: similar spellings from one country that never share a season.
# This is how the entries in the manual list were found.
def candidate_pairs(sp: pd.DataFrame, min_ratio: float = 0.45):
    out = []
    for cc, grp in sp.groupby("cc"):
        rows = list(grp.itertuples())
        for i in range(len(rows)):
            for j in range(i + 1, len(rows)):
                a, b = rows[i], rows[j]
                if a.cluster == b.cluster or set(a.season) & set(b.season):
                    continue
                ratio = difflib.SequenceMatcher(None, normalise(a.raw), normalise(b.raw)).ratio()
                ta, tb = set(normalise(a.raw).split()), set(normalise(b.raw).split())
                shared_tok = any(len(t) >= 4 for t in ta & tb)
                if ratio >= min_ratio or shared_tok:
                    out.append((cc, a.raw, a.first_season, b.raw, b.first_season, round(ratio, 2)))
    return out


# Reads the manual list of merges (lines starting with # are skipped).
def load_manual(path: Path) -> pd.DataFrame:
    if path.exists():
        return pd.read_csv(path, comment="#")
    return pd.DataFrame(columns=["cc", "raw", "merge_into"])

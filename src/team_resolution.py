"""Entity resolution for club names.

Step 1: normalise spellings (lowercase, strip accents/punctuation, drop filler tokens like FC / CF / de).
Step 2: merge spellings that normalise identically within the same country.
Step 3: apply manual overrides from data/team_aliases_manual.csv for the cases rules cannot catch
        (e.g. "Inter" vs "FC Internazionale Milano", "SL Benfica" vs "Sport Lisboa e Benfica").
Step 4: validate. Within one season the source uses ONE spelling per club, so two spellings that
        appear in the same season can never be the same club. Any merged cluster that breaks this
        rule is a wrong merge.
"""
import difflib
import re
import unicodedata
from pathlib import Path

import pandas as pd

FILLER = {"fc", "cf", "afc", "sc", "sk", "fk", "ss", "ssc", "ac", "as", "vfl", "vfb", "kaa", "krc",
          "rsc", "club", "de", "04", "29", "1909", "1899", "1"}


def normalise(name: str) -> str:
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    toks = [t for t in s.split() if t not in FILLER]
    return " ".join(toks) if toks else s.strip()


def spellings(matches: pd.DataFrame) -> pd.DataFrame:
    """One row per (country, spelling) with the seasons it appears in."""
    a = matches[["season", "home_raw", "home_cc"]].set_axis(["season", "raw", "cc"], axis=1)
    b = matches[["season", "away_raw", "away_cc"]].set_axis(["season", "raw", "cc"], axis=1)
    both = pd.concat([a, b])
    g = both.groupby(["cc", "raw"]).season.agg(lambda s: sorted(set(s))).reset_index()
    g["first_season"] = g.season.map(min)
    g["last_season"] = g.season.map(max)
    return g


def build_clusters(sp: pd.DataFrame, manual: pd.DataFrame | None = None) -> pd.DataFrame:
    sp = sp.copy()
    # manual overrides: (country, spelling) -> (country, spelling) it should be merged into.
    # The target country may differ, e.g. AS Monaco is FRA in older files and MCO in newer ones.
    override = {}
    if manual is not None and len(manual):
        override = {(r.cc, r.raw): (r.merge_into_cc, r.merge_into) for r in manual.itertuples()}
    clusters = []
    for cc, raw in zip(sp.cc, sp.raw):
        tcc, traw = override.get((cc, raw), (cc, raw))
        clusters.append(f"{tcc}|{normalise(traw)}")
    sp["cluster"] = clusters
    # canonical name and country = the most recent spelling in the cluster
    latest = sp.sort_values("last_season").groupby("cluster").tail(1).set_index("cluster")
    sp["canonical"] = sp.cluster.map(latest.raw)
    sp["canonical_cc"] = sp.cluster.map(latest.cc)
    return sp


def violations(sp: pd.DataFrame):
    """Clusters whose spellings overlap in a season (must be different clubs, so the merge is wrong)."""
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


def candidate_pairs(sp: pd.DataFrame, min_ratio: float = 0.45):
    """Unmerged spellings in the same country that never share a season: possible duplicates to review."""
    out = []
    for cc, grp in sp.groupby("cc"):
        reps = grp.drop_duplicates("cluster")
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


def load_manual(path: Path) -> pd.DataFrame:
    if path.exists():
        return pd.read_csv(path, comment="#")
    return pd.DataFrame(columns=["cc", "raw", "merge_into"])

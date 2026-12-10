# A fun "what could happen" extension: takes the simulator's 10,000 final league tables and plays out the
# whole knockout bracket in each one, counting how often every club reaches each round and wins the trophy.
# It reuses the Elo goals model, but it is NOT backtested (two seasons of knockouts are too few to test it).
# Simplifications: ratings stay fixed until May; a tie level after two legs is decided by a weighted coin flip
# instead of extra time and penalties; the draws inside each bracket path are random, like the real ones.
#   python src/knockout.py              this season, after its last completed matchday
#   python src/knockout.py 2025-26 6    any league-phase season, as of any matchday

import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from simulate import DSN, N_SIMS, simulate  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# UEFA's bracket (Article 19): each path pairs two seeds from the top 8 with the winners of two playoff ties.
# For each path: (top-8 pair, seeded playoff pair 9-16, unseeded playoff pair 17-24), as league positions.
PATHS = {"A": ((1, 2), (15, 16), (17, 18)),
         "B": ((3, 4), (13, 14), (19, 20)),
         "C": ((5, 6), (11, 12), (21, 22)),
         "D": ((7, 8), (9, 10), (23, 24))}


def main():
    conn = psycopg2.connect(**DSN)
    label = sys.argv[1] if len(sys.argv) > 1 else None
    as_of = int(sys.argv[2]) if len(sys.argv) > 2 else None
    league, x = simulate(conn, label, as_of, quiet=True, keep=True)
    conn.close()

    order, elo, rng, b = x["order"], x["elo"], x["rng"], x["fit"].params
    N, T = order.shape

    # The team (as a column number) in a given league position, for every simulation at once.
    def at(position):
        return order[:, position - 1]

    # Expected goals from the Elo goals model. home=1 for the home side, 0 for the away side,
    # and 0.5 for both sides at the neutral-venue final.
    def goals(a, b_, home):
        lam = np.exp(b["Intercept"] + b["elo_diff"] * (elo[a] - elo[b_]) / 100 + b["home"] * home)
        return rng.poisson(lam)

    # If a tie is level, extra time and penalties are replaced by a coin flip weighted by the Elo gap.
    def coin(a, b_):
        return rng.random(N) < 1 / (1 + 10 ** (-(elo[a] - elo[b_]) / 400))

    # A two-legged tie: each side hosts once, so home advantage cancels out. Returns the winners.
    def two_legs(a, b_):
        ga = goals(a, b_, 1) + goals(a, b_, 0)
        gb = goals(b_, a, 0) + goals(b_, a, 1)
        a_wins = (ga > gb) | ((ga == gb) & coin(a, b_))
        return np.where(a_wins, a, b_)

    # The final: one game at a neutral venue.
    def final(a, b_):
        ga, gb = goals(a, b_, 0.5), goals(b_, a, 0.5)
        a_wins = (ga > gb) | ((ga == gb) & coin(a, b_))
        return np.where(a_wins, a, b_)

    # A random draw between two options, separately in every simulation.
    def draw(x1, x2):
        flip = rng.random(N) < 0.5
        return np.where(flip, x1, x2), np.where(flip, x2, x1)

    reached = {r: np.zeros(T) for r in ["R16", "QF", "SF", "Final", "Winner"]}

    def count(rnd, winners):
        np.add.at(reached[rnd], winners, 1)

    # Playoffs and Round of 16, path by path. Each top-8 club's slot is then drawn into one half of the bracket.
    halves = {1: {}, 2: {}}
    for path, (top, seeded, unseeded) in PATHS.items():
        u1, u2 = draw(at(unseeded[0]), at(unseeded[1]))
        w1 = two_legs(u1, at(seeded[0]))
        w2 = two_legs(u2, at(seeded[1]))
        t1, t2 = at(top[0]), at(top[1])
        for team in (t1, t2, w1, w2):
            count("R16", team)
        w1, w2 = draw(w1, w2)
        r1, r2 = two_legs(w1, t1), two_legs(w2, t2)
        count("QF", r1)
        count("QF", r2)
        h1, h2 = draw(r1, r2)
        halves[1][path], halves[2][path] = h1, h2

    # In each half: quarterfinals A v D and B v C, then the semifinal, then the two halves meet in the final.
    finalists = []
    for h in (1, 2):
        p = halves[h]
        q1, q2 = two_legs(p["A"], p["D"]), two_legs(p["B"], p["C"])
        count("SF", q1)
        count("SF", q2)
        s = two_legs(q1, q2)
        count("Final", s)
        finalists.append(s)
    count("Winner", final(*finalists))

    clubs = league.set_index("team_id").loc[x["teams"]]
    out = pd.DataFrame({"club": clubs.club.to_numpy(), "top24": clubs.p_top24.to_numpy()})
    for r in reached:
        out[r] = reached[r] / N
    out = out.sort_values(["Winner", "Final", "SF"], ascending=False)
    (ROOT / "reports").mkdir(exist_ok=True)
    out.to_csv(ROOT / "reports" / f"knockout_{x['label']}_md{x['as_of']}.csv", index=False)

    show = out.copy()
    for c in ["top24", "R16", "QF", "SF", "Final", "Winner"]:
        show[c] = (show[c] * 100).round(1)
    print(f"{x['label']} after matchday {x['as_of']}: chance (%) of reaching each round, {N:,} simulated seasons")
    print(show.head(16).to_string(index=False))

    # Each round has a fixed number of places, so the chances must add up to it.
    sums = {r: out[r].sum() for r in reached}
    expect = {"R16": 16, "QF": 8, "SF": 4, "Final": 2, "Winner": 1}
    ok = all(abs(sums[r] - expect[r]) < 1e-6 for r in expect)
    print(f"\n{'PASS' if ok else 'FAIL'}  chances add up to 16, 8, 4, 2 and 1 club per round "
          f"({', '.join(f'{sums[r]:.2f}' for r in expect)})")


if __name__ == "__main__":
    main()

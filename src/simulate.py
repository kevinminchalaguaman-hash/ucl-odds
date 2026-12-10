# Plays the rest of a league phase 10,000 times and counts how often each club finishes in the top 8
# (straight to the Round of 16) and the top 24 (into the knockout stage). The odds go into the odds table.
# Goals for each remaining game come from a Poisson model fitted only on seasons before the one being
# simulated, so a backtest never sees its own results.
#   python src/simulate.py              this season, after its last completed matchday
#   python src/simulate.py 2024-25 5    a past season as it stood after matchday 5 (a backtest)
#   python src/simulate.py 2024-25 8    no games left, so it must reproduce the real final table

import os
import sys
import warnings

import numpy as np
import pandas as pd
import psycopg2
import statsmodels.api as sm
import statsmodels.formula.api as smf
from psycopg2.extras import execute_values

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from elo import SETTINGS  # noqa: E402

warnings.filterwarnings("ignore", message="pandas only supports SQLAlchemy")

DSN = dict(host=os.getenv("PGHOST", "localhost"), port=int(os.getenv("PGPORT", "5432")),
           user=os.getenv("PGUSER", "postgres"), dbname=os.getenv("PGDATABASE", "ucl"))
N_SIMS = 10_000
MODEL = "elo_poisson"
SEED = 2026


# Runs a query with named parameters and returns a DataFrame.
def q(conn, sql, **params):
    return pd.read_sql(sql, conn, params=params)


# The goals model: log(expected goals) = a + b * (Elo gap / 100) + c * (playing at home).
# Fitted on group and league-phase games of earlier seasons, using each club's rating from before the match.
def fit_goal_model(conn, start_year):
    rows = q(conn, """
        SELECT m.home_goals_90 AS goals, eh.elo_before AS elo_for, ea.elo_before AS elo_against, 1 AS home
        FROM matches m JOIN seasons s USING (season_id)
        JOIN elo_history eh ON eh.match_id = m.match_id AND eh.team_id = m.home_team_id
        JOIN elo_history ea ON ea.match_id = m.match_id AND ea.team_id = m.away_team_id
        WHERE m.stage IN ('group', 'league_phase') AND s.start_year < %(y)s
        UNION ALL
        SELECT m.away_goals_90, ea.elo_before, eh.elo_before, 0
        FROM matches m JOIN seasons s USING (season_id)
        JOIN elo_history eh ON eh.match_id = m.match_id AND eh.team_id = m.home_team_id
        JOIN elo_history ea ON ea.match_id = m.match_id AND ea.team_id = m.away_team_id
        WHERE m.stage IN ('group', 'league_phase') AND s.start_year < %(y)s""", y=start_year)
    rows["elo_diff"] = (rows.elo_for - rows.elo_against) / 100
    return smf.glm("goals ~ elo_diff + home", data=rows, family=sm.families.Poisson()).fit()


# Every league-phase game of the season: played ones from matches (with goals), the rest from fixtures.
def league_games(conn, season_id):
    return q(conn, """
        SELECT home_team_id AS home, away_team_id AS away, matchday, match_date,
               home_goals_90 AS hg, away_goals_90 AS ag, TRUE AS in_matches
        FROM matches WHERE season_id = %(s)s AND stage = 'league_phase'
        UNION ALL
        SELECT home_team_id, away_team_id, matchday, match_date, NULL, NULL, FALSE
        FROM fixtures WHERE season_id = %(s)s AND stage = 'league_phase'""", s=season_id)


# Each club's latest Elo rating on or before a date (a window function picks its most recent match).
def ratings_on(conn, day):
    r = q(conn, """
        SELECT team_id, elo_after AS elo FROM (
            SELECT team_id, elo_after,
                   ROW_NUMBER() OVER (PARTITION BY team_id ORDER BY match_date DESC, match_id DESC) AS rn
            FROM elo_history WHERE match_date <= %(d)s) latest
        WHERE rn = 1""", d=day)
    return dict(zip(r.team_id, r.elo))


# Adds up the table columns UEFA uses, for all simulated seasons at once.
# hg and ag hold goals (one row per simulation, one column per game). H and A mark each game's home and
# away club (games x clubs), so a matrix product adds up each club's games.
def table_stats(hg, ag, H, A):
    home_win, away_win, draw = (hg > ag).astype(int), (hg < ag).astype(int), (hg == ag).astype(int)
    gf = hg @ H + ag @ A
    ga = ag @ H + hg @ A
    return dict(pts=(3 * home_win + draw) @ H + (3 * away_win + draw) @ A,
                gd=gf - ga, gf=gf, away_gf=ag @ A,
                wins=home_win @ H + away_win @ A, away_wins=away_win @ A)


# The clubs that really finished in the top 8 and top 24, read from who played which knockout round:
# Round of 16 clubs that skipped the playoff were the top 8, and the playoff clubs were 9th to 24th.
def real_qualifiers(conn, season_id):
    real = q(conn, """SELECT DISTINCT t.team_id, m.stage FROM matches m
                      JOIN LATERAL (VALUES (m.home_team_id), (m.away_team_id)) t(team_id) ON TRUE
                      WHERE m.season_id = %(s)s AND m.stage IN ('knockout_playoff', 'round_of_16')""", s=season_id)
    playoff = set(real[real.stage == "knockout_playoff"].team_id)
    top8 = set(real[real.stage == "round_of_16"].team_id) - playoff
    return top8, top8 | playoff


# Runs one simulation and saves its odds. label=None means the latest season, as_of=None its last
# completed matchday. Returns one row per club. quiet=True skips the printout (used by evaluate.py),
# and keep=True also returns the simulated tables and the model (used by knockout.py).
def simulate(conn, label=None, as_of=None, quiet=False, keep=False):
    seasons = q(conn, "SELECT season_id, label, start_year FROM seasons WHERE format = 'league_phase' ORDER BY start_year")
    label = label or seasons.label.iloc[-1]
    season = seasons[seasons.label == label].iloc[0]
    games = league_games(conn, int(season.season_id))

    # Results count only up to the chosen matchday (by default the last one where all 18 games are played).
    # Anything later is simulated, even if its result is already known.
    done = games[games.in_matches].matchday.value_counts()
    complete = [md for md in range(1, 9) if done.get(md, 0) == 18]
    if as_of is None:
        as_of = max(complete) if complete else 0
    if as_of < 1:
        raise SystemExit("Needs at least one completed matchday.")
    played = games.in_matches & (games.matchday <= as_of)
    past, future = games[played], games[~played]

    teams = sorted(set(games.home) | set(games.away))
    idx = {t: i for i, t in enumerate(teams)}
    T = len(teams)

    # One row per game and one column per club, with a 1 for the home club (H) or the away club (A).
    def incidence(df):
        H, A = np.zeros((len(df), T), int), np.zeros((len(df), T), int)
        H[np.arange(len(df)), df.home.map(idx)] = 1
        A[np.arange(len(df)), df.away.map(idx)] = 1
        return H, A

    # Expected goals for every remaining game, from each club's rating after the last counted game.
    fit = fit_goal_model(conn, int(season.start_year))
    cutoff = past.match_date.max()
    elo = ratings_on(conn, cutoff)
    eh = future.home.map(lambda t: elo.get(t, SETTINGS["NEW_START"])).to_numpy(float)
    ea = future.away.map(lambda t: elo.get(t, SETTINGS["NEW_START"])).to_numpy(float)
    lam_h = fit.predict(pd.DataFrame({"elo_diff": (eh - ea) / 100, "home": 1})).to_numpy()
    lam_a = fit.predict(pd.DataFrame({"elo_diff": (ea - eh) / 100, "home": 0})).to_numpy()

    # Simulate the remaining games and add them to the table so far.
    rng = np.random.default_rng(SEED)
    Hp, Ap = incidence(past)
    base = table_stats(past.hg.to_numpy(int)[None, :], past.ag.to_numpy(int)[None, :], Hp, Ap)
    Hf, Af = incidence(future)
    hg = rng.poisson(lam_h, size=(N_SIMS, len(future)))
    ag = rng.poisson(lam_a, size=(N_SIMS, len(future)))
    sim = table_stats(hg, ag, Hf, Af)
    tot = {k: base[k] + sim[k] for k in base}

    # Opponents' combined points, goal difference and goals: UEFA's 6th to 8th tiebreakers.
    O = np.zeros((T, T), int)
    O[games.home.map(idx), games.away.map(idx)] = 1
    O = O + O.T
    opp_pts, opp_gd, opp_gf = tot["pts"] @ O, tot["gd"] @ O, tot["gf"] @ O

    # Rank every simulated table by UEFA's order. lexsort sorts by the LAST key first, so the list runs
    # from the final tiebreaker (a random draw) up to points. Minus signs make bigger numbers rank higher.
    keys = (rng.random((N_SIMS, T)), -opp_gf, -opp_gd, -opp_pts, -tot["away_wins"], -tot["wins"],
            -tot["away_gf"], -tot["gf"], -tot["gd"], -tot["pts"])
    order = np.lexsort(keys, axis=1)
    rank = np.argsort(order, axis=1)

    names = q(conn, "SELECT team_id, name FROM teams").set_index("team_id").name
    out = pd.DataFrame({
        "team_id": teams,
        "club": [names[t] for t in teams],
        "pts": base["pts"][0], "gd": base["gd"][0],
        "p_top8": (rank < 8).mean(axis=0), "p_top24": (rank < 24).mean(axis=0),
        "mean_points": tot["pts"].mean(axis=0),
        "avg_pos": rank.mean(axis=0) + 1,
    }).sort_values("avg_pos")

    # Save, replacing any earlier run for the same season, matchday and model.
    cur = conn.cursor()
    cur.execute("DELETE FROM odds WHERE season_id = %s AND as_of_matchday = %s AND model = %s",
                (int(season.season_id), as_of, MODEL))
    execute_values(cur, """INSERT INTO odds (season_id, as_of_matchday, model, team_id, p_top8, p_top24,
                           mean_points, n_sims) VALUES %s""",
                   [(int(season.season_id), as_of, MODEL, int(r.team_id), float(r.p_top8), float(r.p_top24),
                     float(r.mean_points), N_SIMS) for r in out.itertuples()])
    conn.commit()
    extras = dict(order=order, teams=teams, fit=fit, rng=rng, label=label, as_of=as_of,
                  elo=np.array([elo.get(t, SETTINGS["NEW_START"]) for t in teams]))
    if quiet:
        return (out, extras) if keep else out

    # Print the model and the odds table.
    b = fit.params
    left = f"{len(future)} games left, played {N_SIMS:,} times" if len(future) else "all games played: replay test"
    print(f"{label} after matchday {as_of} ({left})")
    print(f"Goals model: playing at home x{np.exp(b['home']):.2f}, each 100 Elo points ahead x{np.exp(b['elo_diff']):.2f}")
    show = pd.DataFrame({"club": out.club, "points": out.pts, "goal_diff": out.gd,
                         "exp_points": out.mean_points.round(1), "avg_place": out.avg_pos.round(1),
                         "top8_%": (out.p_top8 * 100).round(1), "top24_%": (out.p_top24 * 100).round(1)})
    print(show.to_string(index=False))
    print()

    # Every simulated table has exactly 8 clubs in the top 8 and 24 in the top 24, so the chances must add up to that.
    ok = abs(out.p_top8.sum() - 8) < 1e-6 and abs(out.p_top24.sum() - 24) < 1e-6
    print(f"{'PASS' if ok else 'FAIL'}  Chances add up to 8 clubs in the top 8 and 24 in the top 24")

    # With no games left, the result must match what really happened.
    if len(future) == 0:
        top8, top24 = real_qualifiers(conn, int(season.season_id))
        sim8, sim24 = set(out[out.p_top8 == 1].team_id), set(out[out.p_top24 == 1].team_id)
        ok = sim8 == top8 and sim24 == top24
        print(f"{'PASS' if ok else 'FAIL'}  Replay gives the real top 8 and top 24")
    return (out, extras) if keep else out


def main():
    conn = psycopg2.connect(**DSN)
    label = sys.argv[1] if len(sys.argv) > 1 else None
    as_of = int(sys.argv[2]) if len(sys.argv) > 2 else None
    simulate(conn, label, as_of)
    conn.close()


if __name__ == "__main__":
    main()

# Backtest: reruns the simulator after matchdays 1 to 7 of the two finished league-phase seasons and scores
# its odds against what really happened, next to two simple baselines:
#   guess           every club gets 24/36 for the top 24 (and 8/36 for the top 8)
#   current table   a club is "in" if it is in the top 24 (or top 8) of the table at that matchday
# Saves every prediction and the scores in reports/, and draws the calibration and Brier-by-matchday charts.

import os
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import psycopg2  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from simulate import DSN, q, real_qualifiers, simulate  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
TEST_SEASONS = ["2024-25", "2025-26"]
MATCHDAYS = range(1, 8)

# A 0% or 100% that turns out wrong would make log loss infinite, so chances are kept between 0.1% and 99.9%
# for scoring. With 10,000 simulations that is about the smallest chance a run can show anyway.
EPS = 0.001

# Chart colours: model in blue, current table in orange, the 2/3 guess as a grey reference.
BLUE, ORANGE, GREY = "#257de0", "#f47230", "#9a9a9a"
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"


# Brier score: the average squared gap between the chance given and what happened (0 or 1). Lower is better.
def brier(p, y):
    return float(np.mean((p - y) ** 2))


# Log loss: like Brier, but punishes confident wrong calls much harder. Lower is better.
def log_loss(p, y):
    p = np.clip(p, EPS, 1 - EPS)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


# Every club's place in the table after a matchday, by points, goal difference, goals scored.
def table_places(conn, season_id, md):
    t = q(conn, """SELECT team_id, ROW_NUMBER() OVER (ORDER BY points DESC, goal_diff DESC, goals_for DESC, team_id)
                   AS place FROM standings_by_matchday WHERE season_id = %(s)s AND matchday = %(m)s""",
          s=season_id, m=md)
    return dict(zip(t.team_id, t.place))


# One row per club per matchday per season: the model's chances, the club's table place, and what happened.
def run_backtest(conn):
    rows = []
    for label in TEST_SEASONS:
        sid = int(q(conn, "SELECT season_id FROM seasons WHERE label = %(l)s", l=label).season_id[0])
        top8, top24 = real_qualifiers(conn, sid)
        for md in MATCHDAYS:
            out = simulate(conn, label, md, quiet=True)
            place = table_places(conn, sid, md)
            for r in out.itertuples():
                rows.append(dict(season=label, matchday=md, club=r.club, p_top24=r.p_top24, p_top8=r.p_top8,
                                 table_place=place[r.team_id],
                                 made_top24=int(r.team_id in top24), made_top8=int(r.team_id in top8)))
    return pd.DataFrame(rows)


# Scores one group of predictions (one matchday, or all of them) for the top 24 and the top 8.
def score(g):
    out = {}
    for target, n in [("top24", 24), ("top8", 8)]:
        y = g[f"made_{target}"].to_numpy(float)
        p = g[f"p_{target}"].to_numpy(float)
        guess = np.full_like(y, n / 36)
        table = (g.table_place <= n).to_numpy(float)
        out.update({
            f"{target}_brier_model": brier(p, y), f"{target}_brier_table": brier(table, y),
            f"{target}_brier_guess": brier(guess, y),
            f"{target}_logloss_model": log_loss(p, y), f"{target}_logloss_guess": log_loss(guess, y),
            f"{target}_right_model": float(np.mean((p >= 0.5) == (y == 1))),
            f"{target}_right_table": float(np.mean(table == y)),
        })
    return pd.Series(out)


# Light grid and no top or right border, for both charts.
def style(ax):
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ["top", "right"]:
        ax.spines[side].set_visible(False)
    for side in ["left", "bottom"]:
        ax.spines[side].set_color(AXIS)
    ax.tick_params(colors=INK2, labelsize=9)


# Calibration: predictions are grouped into 10 bins by their chance, and each dot shows how often clubs
# in that bin really made it. A well-calibrated model sits on the diagonal.
def calibration_chart(pred, path):
    fig, axes = plt.subplots(1, 2, figsize=(9, 4.2), dpi=150)
    for ax, (target, title) in zip(axes, [("top24", "Top 24"), ("top8", "Top 8")]):
        p, y = pred[f"p_{target}"], pred[f"made_{target}"]
        bins = np.minimum((p * 10).astype(int), 9)
        cal = pd.DataFrame({"p": p, "y": y, "bin": bins}).groupby("bin").agg(p=("p", "mean"), y=("y", "mean"),
                                                                              n=("y", "size"))
        style(ax)
        ax.plot([0, 1], [0, 1], color=GREY, linestyle="--", linewidth=1.2, label="Perfect calibration")
        ax.plot(cal.p, cal.y, color=BLUE, linewidth=1.5, zorder=2)
        ax.scatter(cal.p, cal.y, s=np.clip(cal.n * 1.5, 25, 350), color=BLUE, edgecolor="white", linewidth=1.5,
                   zorder=3, label="Elo model (dot size = predictions in bin)")
        ax.set_xlim(-0.02, 1.02)
        ax.set_ylim(-0.02, 1.05)
        ax.set_xlabel("Predicted chance", color=INK2, fontsize=9)
        ax.set_ylabel("Share that really made it", color=INK2, fontsize=9)
        ax.set_title(title, color=INK, fontsize=10, loc="left")
        ax.legend(frameon=False, fontsize=8, loc="upper left", labelcolor=INK2, markerscale=0.5)
    fig.suptitle("Calibration of the backtest odds (matchdays 1-7, 2024-25 and 2025-26, 504 predictions per panel)",
                 color=INK, fontsize=10, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


# Brier score after each matchday, averaged over both test seasons: lower is better.
def brier_chart(by_md, path):
    fig, axes = plt.subplots(1, 2, figsize=(9, 4.2), dpi=150)
    for ax, (target, title) in zip(axes, [("top24", "Top 24"), ("top8", "Top 8")]):
        style(ax)
        x = by_md.index
        ax.plot(x, by_md[f"{target}_brier_guess"], color=GREY, linestyle="--", linewidth=1.5, label="Guess (24/36 or 8/36)")
        ax.plot(x, by_md[f"{target}_brier_table"], color=ORANGE, linewidth=2, marker="o", markersize=6,
                label="Current table")
        ax.plot(x, by_md[f"{target}_brier_model"], color=BLUE, linewidth=2, marker="o", markersize=6,
                label="Elo model")
        ax.set_xticks(list(x))
        ax.set_xlabel("Odds made after matchday", color=INK2, fontsize=9)
        ax.set_ylabel("Brier score (lower is better)", color=INK2, fontsize=9)
        ax.set_ylim(0, None)
        ax.set_title(title, color=INK, fontsize=10, loc="left")
        ax.legend(frameon=False, fontsize=8, loc="lower left", labelcolor=INK2)
    fig.suptitle("Brier score by matchday, average of 2024-25 and 2025-26", color=INK, fontsize=10, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def main():
    REPORTS.mkdir(exist_ok=True)
    conn = psycopg2.connect(**DSN)
    print(f"Backtest: {' and '.join(TEST_SEASONS)}, odds after matchdays {MATCHDAYS.start} to {MATCHDAYS.stop - 1}")
    pred = run_backtest(conn)
    conn.close()

    by_md = pred.groupby("matchday").apply(score, include_groups=False)
    overall = score(pred)
    pred.to_csv(REPORTS / "backtest_predictions.csv", index=False)
    by_md.round(4).to_csv(REPORTS / "backtest_by_matchday.csv")
    overall.round(4).to_csv(REPORTS / "backtest_overall.csv", header=["value"])

    # Print the scores: Brier and log loss (lower is better) and the % of clubs called right at a 50% line.
    pd.set_option("display.width", 160)
    names = {"brier_model": "Brier model", "brier_table": "Brier table", "brier_guess": "Brier guess",
             "logloss_model": "log loss model", "logloss_guess": "log loss guess",
             "right_model": "% right model", "right_table": "% right table"}

    def tidy(df):
        df = df.copy()
        for c in ["right_model", "right_table"]:
            if c in df:
                df[c] = (100 * df[c]).round(1)
        return df.rename(columns=names).round(3)

    print(f"{len(pred)} predictions. Brier and log loss: lower is better.")
    print("\nTop 24, after each matchday")
    top24 = by_md[[f"top24_{k}" for k in ["brier_model", "brier_table", "brier_guess", "right_model", "right_table"]]]
    print(tidy(top24.rename(columns=lambda c: c[6:])).to_string())
    print("\nAll matchdays together")
    both = pd.DataFrame({t.replace("top", "top "): {k: overall[f"{t}_{k}"] for k in names} for t in ["top24", "top8"]}).T
    print(tidy(both).to_string())

    calibration_chart(pred, REPORTS / "calibration.png")
    brier_chart(by_md, REPORTS / "brier_by_matchday.png")
    print(f"\nSaved the predictions, scores and 2 charts in {REPORTS.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()

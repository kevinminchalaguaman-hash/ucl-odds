-- This schema builds the PostgreSQL database for my Champions League project. It drops and rebuilds
-- 7 tables (seasons, teams, team_aliases, matches, fixtures, elo_history, odds) with rules that block bad
-- data, like a club playing itself, and 3 views: each club's result in every match, the league table after
-- every matchday, and each club's latest Elo rating.
-- I designed it after cleaning the openfootball files with pandas, so each problem found there
-- (different club spellings, extra-time scores, missing kickoff times) became a table, column or rule here.

-- Remove the old views and tables first, so the whole database can be rebuilt from scratch.
DROP VIEW  IF EXISTS team_elo_current CASCADE;
DROP VIEW  IF EXISTS standings_by_matchday CASCADE;
DROP VIEW  IF EXISTS team_matches CASCADE;
DROP TABLE IF EXISTS odds, elo_history, fixtures, matches, team_aliases, teams, seasons CASCADE;

-- One row per season. format says whether it used the old group stage or the new league phase.
CREATE TABLE seasons (
    season_id   SERIAL PRIMARY KEY,
    label       TEXT NOT NULL UNIQUE,
    start_year  INT  NOT NULL UNIQUE,
    format      TEXT NOT NULL CHECK (format IN ('group_stage', 'league_phase'))
);

-- One row per club, stored under its most recent spelling and country code.
CREATE TABLE teams (
    team_id  SERIAL PRIMARY KEY,
    name     TEXT    NOT NULL,
    country  CHAR(3) NOT NULL,
    UNIQUE (name, country)
);

-- Every spelling of a club name found in a source, linked to the one club it belongs to.
CREATE TABLE team_aliases (
    alias    TEXT    NOT NULL,
    country  CHAR(3) NOT NULL,
    source   TEXT    NOT NULL,
    team_id  INT     NOT NULL REFERENCES teams (team_id),
    PRIMARY KEY (alias, country, source)
);

-- One row per match. The 90-minute score (what the model uses) is kept apart from extra time
-- and penalties, and the rules at the bottom block impossible rows, like a club playing itself
-- or the same match entered twice.
CREATE TABLE matches (
    match_id        SERIAL PRIMARY KEY,
    season_id       INT  NOT NULL REFERENCES seasons (season_id),
    stage           TEXT NOT NULL CHECK (stage IN
                      ('group', 'league_phase', 'knockout_playoff',
                       'round_of_16', 'quarterfinal', 'semifinal', 'final')),
    stage_detail    TEXT,
    matchday        INT  CHECK (matchday BETWEEN 1 AND 8),
    match_date      DATE NOT NULL,
    kickoff         TIME,
    home_team_id    INT  NOT NULL REFERENCES teams (team_id),
    away_team_id    INT  NOT NULL REFERENCES teams (team_id),
    home_goals_90   INT  NOT NULL CHECK (home_goals_90 >= 0),
    away_goals_90   INT  NOT NULL CHECK (away_goals_90 >= 0),
    home_goals_ht   INT  CHECK (home_goals_ht >= 0),
    away_goals_ht   INT  CHECK (away_goals_ht >= 0),
    ft_inferred     BOOLEAN NOT NULL DEFAULT FALSE,
    extra_time      BOOLEAN NOT NULL DEFAULT FALSE,
    home_goals_aet  INT,
    away_goals_aet  INT,
    penalties       BOOLEAN NOT NULL DEFAULT FALSE,
    home_pens       INT,
    away_pens       INT,
    source          TEXT NOT NULL DEFAULT 'openfootball',
    loaded_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (home_team_id <> away_team_id),
    CHECK (NOT penalties OR extra_time),
    CHECK (penalties = (home_pens IS NOT NULL AND away_pens IS NOT NULL)),
    UNIQUE (season_id, match_date, home_team_id, away_team_id)
);

-- Matches that are scheduled but not played yet. The simulator plays these, and when a result comes in,
-- reloading the season moves the match from here into matches.
CREATE TABLE fixtures (
    fixture_id    SERIAL PRIMARY KEY,
    season_id     INT  NOT NULL REFERENCES seasons (season_id),
    stage         TEXT NOT NULL CHECK (stage IN
                    ('league_phase', 'knockout_playoff', 'round_of_16', 'quarterfinal', 'semifinal', 'final')),
    matchday      INT  CHECK (matchday BETWEEN 1 AND 8),
    match_date    DATE NOT NULL,
    home_team_id  INT  NOT NULL REFERENCES teams (team_id),
    away_team_id  INT  NOT NULL REFERENCES teams (team_id),
    source        TEXT NOT NULL,
    CHECK (home_team_id <> away_team_id),
    UNIQUE (season_id, stage, home_team_id, away_team_id)
);

-- Indexes make lookups faster: a club's matches by date, and all matches in one stage or matchday.
CREATE INDEX idx_matches_home_date ON matches (home_team_id, match_date);
CREATE INDEX idx_matches_away_date ON matches (away_team_id, match_date);
CREATE INDEX idx_matches_stage     ON matches (season_id, stage, matchday);

-- Turns each match into two rows, one from each club's point of view, with that club's goals
-- and points (3 for a win, 1 for a draw, 0 for a loss, based on the 90-minute score).
CREATE VIEW team_matches AS
SELECT m.match_id, m.season_id, m.stage, m.matchday, m.match_date,
       m.home_team_id AS team_id, m.away_team_id AS opponent_id, TRUE AS is_home,
       m.home_goals_90 AS goals_for, m.away_goals_90 AS goals_against,
       CASE WHEN m.home_goals_90 > m.away_goals_90 THEN 3
            WHEN m.home_goals_90 = m.away_goals_90 THEN 1 ELSE 0 END AS points
FROM matches m
UNION ALL
SELECT m.match_id, m.season_id, m.stage, m.matchday, m.match_date,
       m.away_team_id, m.home_team_id, FALSE,
       m.away_goals_90, m.home_goals_90,
       CASE WHEN m.away_goals_90 > m.home_goals_90 THEN 3
            WHEN m.away_goals_90 = m.home_goals_90 THEN 1 ELSE 0 END
FROM matches m;

-- The league table after every matchday: adds up each club's points and goal difference so far,
-- then ranks clubs by points, goal difference, then goals scored.
CREATE VIEW standings_by_matchday AS
WITH cum AS (
    SELECT season_id, team_id, matchday,
           SUM(points)                    OVER w AS points,
           SUM(goals_for - goals_against) OVER w AS goal_diff,
           SUM(goals_for)                 OVER w AS goals_for
    FROM team_matches
    WHERE stage = 'league_phase'
    WINDOW w AS (PARTITION BY season_id, team_id ORDER BY matchday)
)
SELECT *,
       RANK() OVER (PARTITION BY season_id, matchday
                    ORDER BY points DESC, goal_diff DESC, goals_for DESC) AS rank_approx
FROM cum;

-- Each club's Elo rating before and after every match, built from the results by src/elo.py.
-- elo_before is what a model may use for that match; elo_after already includes the result.
CREATE TABLE elo_history (
    match_id    INT  NOT NULL REFERENCES matches (match_id),
    team_id     INT  NOT NULL REFERENCES teams (team_id),
    match_date  DATE NOT NULL,
    elo_before  REAL NOT NULL,
    elo_after   REAL NOT NULL,
    PRIMARY KEY (match_id, team_id)
);

-- Each club's latest rating: the rating after its most recent match, found with a window function.
CREATE VIEW team_elo_current AS
SELECT team_id, match_date AS as_of, elo_after AS elo
FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY team_id ORDER BY match_date DESC, match_id DESC) AS rn
      FROM elo_history) latest
WHERE rn = 1;

-- The simulator's output: each club's chance of finishing in the top 8 and the top 24, kept for every
-- season, matchday and model it was run for, so the odds after different matchdays can be compared.
CREATE TABLE odds (
    season_id       INT  NOT NULL REFERENCES seasons (season_id),
    as_of_matchday  INT  NOT NULL CHECK (as_of_matchday BETWEEN 0 AND 8),
    model           TEXT NOT NULL,
    team_id         INT  NOT NULL REFERENCES teams (team_id),
    p_top8          REAL NOT NULL CHECK (p_top8 BETWEEN 0 AND 1),
    p_top24         REAL NOT NULL CHECK (p_top24 BETWEEN 0 AND 1),
    mean_points     REAL NOT NULL,
    n_sims          INT  NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season_id, as_of_matchday, model, team_id),
    CHECK (p_top8 <= p_top24)
);

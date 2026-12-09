-- Schema that helps build the database for this project, it builds the PostgreSQL. 
--Drops and rebuilds the different seasons, teams, team_aliases and matches tables with
-- rules that stop bad data from being perceived. It also adds two views that gives the result for
-- each club for every match played and also the league table after every mtachday. This was made after 
-- cleaning the raw text files from openfootball with pandas, so the only problems presented were different 
-- spellings, extra time scores, or missing kick off times. These became either a table, column, or a rule here. 

DROP VIEW  IF EXISTS standings_by_matchday CASCADE;
DROP VIEW  IF EXISTS team_matches CASCADE;
DROP TABLE IF EXISTS matches, team_aliases, teams, seasons CASCADE;

-- One row per season. format also says whether it used the old group stage or the new league phase
CREATE TABLE seasons (
    season_id   SERIAL PRIMARY KEY,
    label       TEXT NOT NULL UNIQUE,                 
    start_year  INT  NOT NULL UNIQUE,
    format      TEXT NOT NULL CHECK (format IN ('group_stage', 'league_phase'))
);

-- One row per club. stored with its most recent spelling and country code
CREATE TABLE teams (
    team_id  SERIAL PRIMARY KEY,
    name     TEXT    NOT NULL,                        
    country  CHAR(3) NOT NULL,                        
    UNIQUE (name, country)
);

--  Every spelling of a club name found in a source which is linked to the one club it belongs to
CREATE TABLE team_aliases (
    alias    TEXT    NOT NULL,
    country  CHAR(3) NOT NULL,
    source   TEXT    NOT NULL,                        
    team_id  INT     NOT NULL REFERENCES teams (team_id),
    PRIMARY KEY (alias, country, source)
);

-- One row per match. The 90-minute score is kept apart from extra time and 
-- penalties, and the rules at the bottom block impossible rows. ex: a match can't have penalties without extra time, and a club can't play itself.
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
    -- 90-minute score: this is what the goals model trains on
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

-- Indexes to speed up queries that filter by team and date, or by season and stage.
CREATE INDEX idx_matches_home_date ON matches (home_team_id, match_date);
CREATE INDEX idx_matches_away_date ON matches (away_team_id, match_date);
CREATE INDEX idx_matches_stage     ON matches (season_id, stage, matchday);

-- A view that gives each club's result in every match, with the home and away rows stacked on top of each other.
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

-- The league table after every matchday, built with window functions.
-- rank_approx breaks ties by goal difference, then goals scored. UEFA's full tiebreak list is
-- longer (away goals, wins, ...); it is checked against reality in src/verify_load.py.
CREATE VIEW standings_by_matchday AS
WITH cum AS (
    SELECT season_id, team_id, matchday,
           SUM(points)                  OVER w AS points,
           SUM(goals_for - goals_against) OVER w AS goal_diff,
           SUM(goals_for)               OVER w AS goals_for
    FROM team_matches
    WHERE stage = 'league_phase'
    WINDOW w AS (PARTITION BY season_id, team_id ORDER BY matchday)
)
SELECT *,
       RANK() OVER (PARTITION BY season_id, matchday
                    ORDER BY points DESC, goal_diff DESC, goals_for DESC) AS rank_approx
FROM cum;

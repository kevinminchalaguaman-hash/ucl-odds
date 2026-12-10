-- 9 example queries on the Champions League odds database.
-- Run them in pgAdmin (right-click the ucl database > Query Tool), with psql -d ucl -f sql/queries.sql,
-- or in step 10 of run_on_codebench.ipynb. Build the database first (see README); query 9 also needs
-- the backtest from python src/evaluate.py.


-- 1. The league table after matchday 6 of this season (joins through the standings view).
SELECT st.rank_approx AS pos, t.name AS club, st.points, st.goal_diff, st.goals_for
FROM standings_by_matchday st
JOIN seasons s USING (season_id)
JOIN teams t USING (team_id)
WHERE s.label = '2026-27' AND st.matchday = 6
ORDER BY st.rank_approx
LIMIT 10;


-- 2. Points of 8th, 24th and 25th place in each finished league phase (CTE + FILTER).
WITH final AS (
    SELECT s.label, st.points, st.rank_approx
    FROM standings_by_matchday st JOIN seasons s USING (season_id)
    WHERE st.matchday = 8)
SELECT label,
       max(points) FILTER (WHERE rank_approx = 8)  AS pts_8th,
       max(points) FILTER (WHERE rank_approx = 24) AS pts_24th,
       max(points) FILTER (WHERE rank_approx = 25) AS pts_25th
FROM final
GROUP BY label
ORDER BY label;


-- 3. Results by season: home wins, draws and goals per game in group and league-phase games (GROUP BY).
SELECT s.label,
       count(*) AS games,
       round(100.0 * avg((m.home_goals_90 > m.away_goals_90)::int), 1) AS home_win_pct,
       round(100.0 * avg((m.home_goals_90 = m.away_goals_90)::int), 1) AS draw_pct,
       round(avg(m.home_goals_90 + m.away_goals_90), 2) AS goals_per_game
FROM matches m JOIN seasons s USING (season_id)
WHERE m.stage IN ('group', 'league_phase')
GROUP BY s.label
ORDER BY s.label;


-- 4. Data quality: clubs found under more than one spelling, across both sources (GROUP BY + HAVING).
SELECT t.name AS club, t.country, count(*) AS spellings,
       string_agg(a.alias || ' [' || a.source || ']', '; ' ORDER BY a.alias) AS all_spellings
FROM team_aliases a JOIN teams t USING (team_id)
GROUP BY t.team_id, t.name, t.country
HAVING count(*) > 1
ORDER BY spellings DESC, club
LIMIT 10;


-- 5. Debut clubs: in this season, with no Champions League game in any earlier season (NOT EXISTS).
SELECT t.name AS club, t.country
FROM teams t
WHERE EXISTS (SELECT 1 FROM team_matches tm JOIN seasons s USING (season_id)
              WHERE tm.team_id = t.team_id AND s.label = '2026-27')
  AND NOT EXISTS (SELECT 1 FROM team_matches tm JOIN seasons s USING (season_id)
                  WHERE tm.team_id = t.team_id AND s.start_year < 2026)
ORDER BY club;


-- 6. Each club's current Elo rating and how much it moved this season (FIRST_VALUE and LAST_VALUE windows).
WITH season_elo AS (
    SELECT e.team_id,
           FIRST_VALUE(e.elo_before) OVER w AS elo_start,
           LAST_VALUE(e.elo_after)   OVER w AS elo_now
    FROM elo_history e JOIN matches m USING (match_id) JOIN seasons s USING (season_id)
    WHERE s.label = '2026-27'
    WINDOW w AS (PARTITION BY e.team_id ORDER BY e.match_date, e.match_id
                 ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING))
SELECT DISTINCT t.name AS club, round(elo_start::numeric) AS elo_start, round(elo_now::numeric) AS elo_now,
       round((elo_now - elo_start)::numeric) AS change
FROM season_elo JOIN teams t USING (team_id)
ORDER BY change DESC
LIMIT 10;


-- 7. The goals model's training rows: each group or league-phase game with both clubs' ratings from before
--    the match (two joins to elo_history), so no result leaks into its own prediction.
SELECT s.label, count(*) AS games,
       round(avg(eh.elo_before - ea.elo_before)::numeric, 1) AS avg_home_elo_edge,
       round(avg(m.home_goals_90)::numeric, 2) AS avg_home_goals
FROM matches m
JOIN seasons s USING (season_id)
JOIN elo_history eh ON eh.match_id = m.match_id AND eh.team_id = m.home_team_id
JOIN elo_history ea ON ea.match_id = m.match_id AND ea.team_id = m.away_team_id
WHERE m.stage IN ('group', 'league_phase')
GROUP BY s.label
ORDER BY s.label;


-- 8. How each club's top-24 chance changed from matchday 5 to 6 (the odds table joined to itself).
SELECT t.name AS club,
       round((100 * prev.p_top24)::numeric, 1) AS top24_after_md5,
       round((100 * now.p_top24)::numeric, 1)  AS top24_after_md6,
       round((100 * (now.p_top24 - prev.p_top24))::numeric, 1) AS change
FROM odds now
JOIN odds prev ON prev.season_id = now.season_id AND prev.team_id = now.team_id
              AND prev.model = now.model AND prev.as_of_matchday = 5
JOIN seasons s ON s.season_id = now.season_id
JOIN teams t ON t.team_id = now.team_id
WHERE s.label = '2026-27' AND now.as_of_matchday = 6
ORDER BY abs(now.p_top24 - prev.p_top24) DESC
LIMIT 10;


-- 9. The backtest scored inside the database: Brier score of the top-24 odds after each matchday.
--    The real top 24 are the clubs that played in the knockout playoff or the Round of 16 (LATERAL join).
WITH real_top24 AS (
    SELECT DISTINCT m.season_id, t.team_id
    FROM matches m
    JOIN LATERAL (VALUES (m.home_team_id), (m.away_team_id)) t(team_id) ON TRUE
    WHERE m.stage IN ('knockout_playoff', 'round_of_16'))
SELECT s.label, o.as_of_matchday,
       round(avg(power(o.p_top24 - (r.team_id IS NOT NULL)::int, 2))::numeric, 3) AS brier_top24
FROM odds o
JOIN seasons s USING (season_id)
LEFT JOIN real_top24 r ON r.season_id = o.season_id AND r.team_id = o.team_id
WHERE s.label IN ('2024-25', '2025-26') AND o.model = 'elo_poisson' AND o.as_of_matchday BETWEEN 1 AND 7
GROUP BY s.label, o.as_of_matchday
ORDER BY s.label, o.as_of_matchday;

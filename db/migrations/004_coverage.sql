-- Cobertura da carga por time: minutos somados contra a mediana da liga.
-- Um time bem abaixo (ex.: < 90%) provavelmente teve jogadores cortados pelo limite de páginas do plano.
CREATE VIEW mart.team_coverage AS
WITH t AS (
  SELECT s.competition_id, s.season, s.team_id,
         count(*) AS players, count(*) FILTER (WHERE s.minutes > 0) AS played, sum(s.minutes) AS minutes
  FROM core.player_season_stats s
  GROUP BY 1, 2, 3
)
SELECT t.competition_id, t.season, t.team_id, tm.name AS team, t.players, t.played, t.minutes,
       round((100.0 * t.minutes / percentile_cont(0.5) WITHIN GROUP (ORDER BY t2.minutes))::numeric, 1) AS pct_of_median
FROM t
JOIN core.team tm USING (team_id)
JOIN t t2 ON t2.competition_id = t.competition_id AND t2.season = t.season
GROUP BY t.competition_id, t.season, t.team_id, tm.name, t.players, t.played, t.minutes;

-- Score do jogador considerando a liga, e histórico por temporada.
--
-- score_adj: mesma conta do score da função (média ponderada dos percentis das métricas do perfil), mas com
-- o percentil ajustado à dificuldade da liga (mart.player_metric_adj), calculado com todas as ligas da
-- temporada juntas. Um 80 na Série B vale o mesmo que um 80 na Série A: é a posição do jogador entre todos
-- os da mesma função daquela temporada, com a produção de cada liga levada à escala da referência.
-- mart.player_season_score junta as competições de uma temporada (média ponderada pelos minutos).

-- todo jogador com minutos ganha função (com poucos minutos ela é estimada; só entra no score com o mínimo de minutos)
UPDATE etl.setting SET value = '1' WHERE key = 'role_stats_min_minutes';

CREATE MATERIALIZED VIEW mart.player_score_adj AS
WITH w AS (
  SELECT pa.player_id, pa.competition_id, pa.season, pa.position_group,
         sum(pw.weight * pa.percentile_adj) AS wsum,
         sum(pw.weight) FILTER (WHERE pa.percentile_adj IS NOT NULL) AS wavail
  FROM mart.player_metric_adj pa
  JOIN mart.profile_weight pw ON pw.profile = pa.position_group AND pw.metric = pa.metric
  WHERE pa.eligible
  GROUP BY 1, 2, 3, 4
), tot AS (
  SELECT profile, sum(weight) AS wtotal FROM mart.profile_weight GROUP BY 1
)
SELECT w.player_id, w.competition_id, w.season, w.position_group,
       round(w.wavail / t.wtotal, 2) AS coverage,
       CASE WHEN w.wavail / t.wtotal >= 0.5 THEN round(w.wsum / w.wavail, 1) END AS score_adj
FROM w JOIN tot t ON t.profile = w.position_group;
CREATE UNIQUE INDEX ON mart.player_score_adj (player_id, competition_id, season);

-- Grão: jogador × temporada. Função e competição principais = as de mais minutos.
CREATE MATERIALIZED VIEW mart.player_season_score AS
SELECT ps.player_id, ps.season,
       sum(ps.minutes) AS minutes,
       round(sum(sa.score_adj * ps.minutes) FILTER (WHERE sa.score_adj IS NOT NULL)
             / nullif(sum(ps.minutes) FILTER (WHERE sa.score_adj IS NOT NULL), 0), 1) AS score_adj,
       round(sum(sc.score * ps.minutes) FILTER (WHERE sc.score IS NOT NULL)
             / nullif(sum(ps.minutes) FILTER (WHERE sc.score IS NOT NULL), 0), 1) AS score_own,
       (array_agg(g.position_group ORDER BY ps.minutes DESC NULLS LAST))[1] AS position_group,
       (array_agg(ps.competition_id ORDER BY ps.minutes DESC NULLS LAST))[1] AS main_competition_id,
       (array_agg(ps.main_team_id ORDER BY ps.minutes DESC NULLS LAST))[1] AS main_team_id
FROM mart.player_season ps
JOIN mart.player_group g USING (player_id, competition_id, season)
LEFT JOIN mart.player_score sc USING (player_id, competition_id, season)
LEFT JOIN mart.player_score_adj sa USING (player_id, competition_id, season)
GROUP BY ps.player_id, ps.season;
CREATE UNIQUE INDEX ON mart.player_season_score (player_id, season);

-- player_card ganha o score ajustado (colunas novas só no fim: CREATE OR REPLACE VIEW não aceita outra ordem)
CREATE OR REPLACE VIEW mart.player_card AS
SELECT ps.player_id, ps.competition_id, ps.season,
       c.name AS competition, p.name, p.nationality, p.birth_date,
       date_part('year', age(current_date, p.birth_date))::int AS age,
       p.photo_url, t.name AS team, ps.teams, ps.position, g.position_group, g.group_is_manual,
       g.group_source, g.role_starts, g.role_share, g.role_detail,
       ps.appearances, ps.minutes, round(ps.rating, 2) AS rating,
       sc.score, sc.coverage,
       wg.annual_gross AS wage_annual, wg.currency AS wage_currency, wg.verified AS wage_verified,
       mv.value AS market_value, mv.currency AS market_value_currency,
       p.height_cm, p.weight_kg, cl.strength AS competition_strength,
       sa.score_adj, sa.coverage AS coverage_adj
FROM mart.player_season ps
JOIN core.player p USING (player_id)
JOIN core.competition c USING (competition_id)
JOIN mart.competition_level cl USING (competition_id)
JOIN core.team t ON t.team_id = ps.main_team_id
JOIN mart.player_group g USING (player_id, competition_id, season)
LEFT JOIN mart.player_score sc USING (player_id, competition_id, season)
LEFT JOIN mart.player_score_adj sa USING (player_id, competition_id, season)
LEFT JOIN LATERAL (SELECT annual_gross, currency, verified FROM core.player_wage w
                   WHERE w.player_id = ps.player_id AND w.season = ps.season
                   ORDER BY w.verified DESC, w.as_of DESC LIMIT 1) wg ON true
LEFT JOIN LATERAL (SELECT value, currency FROM core.player_market_value v
                   WHERE v.player_id = ps.player_id ORDER BY v.as_of DESC LIMIT 1) mv ON true;

CREATE OR REPLACE FUNCTION mart.refresh() RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  REFRESH MATERIALIZED VIEW mart.player_season;
  REFRESH MATERIALIZED VIEW mart.player_group;
  REFRESH MATERIALIZED VIEW mart.player_metric;
  REFRESH MATERIALIZED VIEW mart.player_percentile;
  REFRESH MATERIALIZED VIEW mart.player_metric_adj;
  REFRESH MATERIALIZED VIEW mart.player_score;
  REFRESH MATERIALIZED VIEW mart.player_score_adj;
  REFRESH MATERIALIZED VIEW mart.player_skill;
  REFRESH MATERIALIZED VIEW mart.player_season_score;
END
$$;

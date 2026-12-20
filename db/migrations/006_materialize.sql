-- Materializa a cadeia do mart. Como views comuns, cada consulta recalculava temporada, métricas,
-- percentis e skills várias vezes; com ~3 mil jogadores a exportação passava de 10 minutos no Neon.
-- Agora cada etapa é calculada uma vez por carga (mart.refresh(), chamada pelo ingest e pelo export)
-- e lida com índice. player_card continua view comum: só junta tabelas já prontas.

DROP VIEW mart.player_card;
DROP VIEW mart.player_skill;
DROP VIEW mart.player_score;
DROP VIEW mart.player_metric_adj;
DROP VIEW mart.player_percentile;
DROP VIEW mart.player_metric;
DROP VIEW mart.player_group;
DROP VIEW mart.player_season;

CREATE MATERIALIZED VIEW mart.player_season AS
WITH s AS (
  SELECT st.*,
         row_number() OVER (PARTITION BY st.player_id, st.competition_id, st.season
                            ORDER BY st.minutes DESC NULLS LAST) AS rn
  FROM core.player_season_stats st
  WHERE st.source = 'api_football'
)
SELECT
  s.player_id, s.competition_id, s.season,
  max(CASE WHEN s.rn = 1 THEN s.team_id END)  AS main_team_id,
  count(*)                                    AS teams,
  max(CASE WHEN s.rn = 1 THEN s.position END) AS position,
  sum(s.appearances) AS appearances, sum(s.lineups) AS lineups, sum(s.minutes) AS minutes,
  sum(s.rating * s.minutes) FILTER (WHERE s.rating IS NOT NULL) / nullif(sum(s.minutes) FILTER (WHERE s.rating IS NOT NULL), 0) AS rating,
  sum(s.shots_total) AS shots_total, sum(s.shots_on) AS shots_on, sum(s.goals) AS goals, sum(s.assists) AS assists,
  sum(s.goals_conceded) AS goals_conceded, sum(s.saves) AS saves,
  sum(s.passes_total) AS passes_total, sum(s.passes_key) AS passes_key,
  sum(s.tackles) AS tackles, sum(s.blocks) AS blocks, sum(s.interceptions) AS interceptions,
  sum(s.duels_total) AS duels_total, sum(s.duels_won) AS duels_won,
  sum(s.dribbles_attempts) AS dribbles_attempts, sum(s.dribbles_success) AS dribbles_success, sum(s.dribbled_past) AS dribbled_past,
  sum(s.fouls_drawn) AS fouls_drawn, sum(s.fouls_committed) AS fouls_committed,
  sum(s.yellow) AS yellow, sum(s.yellow_red) AS yellow_red, sum(s.red) AS red,
  sum(s.pen_scored) AS pen_scored, sum(s.pen_missed) AS pen_missed, sum(s.pen_saved) AS pen_saved
FROM s
GROUP BY s.player_id, s.competition_id, s.season;
CREATE UNIQUE INDEX ON mart.player_season (player_id, competition_id, season);

CREATE MATERIALIZED VIEW mart.player_group AS
SELECT ps.player_id, ps.competition_id, ps.season,
       COALESCE(pr.profile,
         CASE ps.position WHEN 'Goalkeeper' THEN 'GK' WHEN 'Defender' THEN 'DEF'
                          WHEN 'Midfielder' THEN 'MID' WHEN 'Attacker' THEN 'ATT' ELSE 'UNK' END) AS position_group,
       pr.profile IS NOT NULL AS group_is_manual
FROM mart.player_season ps
LEFT JOIN core.player_role pr ON pr.player_id = ps.player_id AND pr.season = ps.season;
CREATE UNIQUE INDEX ON mart.player_group (player_id, competition_id, season);

CREATE MATERIALIZED VIEW mart.player_metric AS
WITH p AS (
  SELECT ps.*, ps.minutes / 90.0 AS n90,
         (SELECT value::int FROM etl.setting WHERE key = 'min_attempts') AS min_att
  FROM mart.player_season ps
  WHERE ps.minutes > 0
)
SELECT p.player_id, p.competition_id, p.season, m.metric, m.value
FROM p
CROSS JOIN LATERAL (VALUES
  ('rating',            p.rating),
  ('goals90',           p.goals / p.n90),
  ('np_goals90',        (p.goals - COALESCE(p.pen_scored, 0)) / p.n90),
  ('assists90',         p.assists / p.n90),
  ('ga90',              (p.goals + p.assists) / p.n90),
  ('shots90',           p.shots_total / p.n90),
  ('shots_on90',        p.shots_on / p.n90),
  ('shot_on_pct',       CASE WHEN p.shots_total >= p.min_att THEN p.shots_on::numeric / p.shots_total END),
  ('conversion',        CASE WHEN p.shots_total >= p.min_att THEN p.goals::numeric / p.shots_total END),
  ('key_passes90',      p.passes_key / p.n90),
  ('passes90',          p.passes_total / p.n90),
  ('tackles90',         p.tackles / p.n90),
  ('interceptions90',   p.interceptions / p.n90),
  ('blocks90',          p.blocks / p.n90),
  ('recoveries90',      (p.tackles + p.interceptions) / p.n90),
  ('duels_won90',       p.duels_won / p.n90),
  ('duel_pct',          CASE WHEN p.duels_total >= p.min_att THEN p.duels_won::numeric / p.duels_total END),
  ('dribbles90',        p.dribbles_success / p.n90),
  ('dribble_pct',       CASE WHEN p.dribbles_attempts >= p.min_att THEN p.dribbles_success::numeric / p.dribbles_attempts END),
  ('dribbled_past90',   p.dribbled_past / p.n90),
  ('fouls_drawn90',     p.fouls_drawn / p.n90),
  ('fouls_committed90', p.fouls_committed / p.n90),
  ('cards90',           (COALESCE(p.yellow, 0) + 2 * (COALESCE(p.red, 0) + COALESCE(p.yellow_red, 0))) / p.n90),
  ('saves90',           CASE WHEN p.position = 'Goalkeeper' THEN p.saves / p.n90 END),
  ('conceded90',        CASE WHEN p.position = 'Goalkeeper' THEN p.goals_conceded / p.n90 END),
  ('save_pct',          CASE WHEN p.position = 'Goalkeeper' AND p.saves + p.goals_conceded >= p.min_att
                             THEN p.saves::numeric / (p.saves + p.goals_conceded) END)
) AS m (metric, value)
WHERE m.value IS NOT NULL;
CREATE UNIQUE INDEX ON mart.player_metric (player_id, competition_id, season, metric);

CREATE MATERIALIZED VIEW mart.player_percentile AS
WITH base AS (
  SELECT pm.*, g.position_group, d.direction, ps.minutes,
         ps.minutes >= (SELECT value::int FROM etl.setting WHERE key = 'min_minutes') AS eligible
  FROM mart.player_metric pm
  JOIN mart.player_season ps USING (player_id, competition_id, season)
  JOIN mart.player_group  g  USING (player_id, competition_id, season)
  JOIN mart.metric_def    d  USING (metric)
)
SELECT player_id, competition_id, season, position_group, metric, value, minutes, eligible,
       CASE WHEN eligible THEN round((100 * percent_rank() OVER (
              PARTITION BY competition_id, season, position_group, metric, eligible
              ORDER BY value * direction))::numeric, 1) END AS percentile,
       count(*) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric) AS group_size
FROM base;
CREATE UNIQUE INDEX ON mart.player_percentile (player_id, competition_id, season, metric);

CREATE MATERIALIZED VIEW mart.player_metric_adj AS
WITH base AS (
  SELECT pm.player_id, pm.competition_id, pm.season, pm.metric, pm.value,
         g.position_group, d.direction, d.kind, cl.strength, ps.minutes,
         ps.minutes >= (SELECT value::int FROM etl.setting WHERE key = 'min_minutes') AS eligible
  FROM mart.player_metric pm
  JOIN mart.player_season ps USING (player_id, competition_id, season)
  JOIN mart.player_group g USING (player_id, competition_id, season)
  JOIN mart.metric_def d USING (metric)
  JOIN mart.competition_level cl USING (competition_id)
), adj AS (
  SELECT b.*,
         CASE b.kind
           WHEN 'per90' THEN CASE WHEN b.direction = 1 THEN b.value * b.strength ELSE b.value / b.strength END
           WHEN 'rate'  THEN CASE WHEN b.direction = 1 THEN b.value * sqrt(b.strength) ELSE b.value / sqrt(b.strength) END
           ELSE 6 + (b.value - 6) * b.strength
         END AS value_adj
  FROM base b
)
SELECT player_id, competition_id, season, position_group, metric, value, value_adj, strength, minutes, eligible,
       CASE WHEN eligible THEN round((100 * percent_rank() OVER (
              PARTITION BY season, position_group, metric, eligible
              ORDER BY value_adj * direction))::numeric, 1) END AS percentile_adj
FROM adj;
CREATE UNIQUE INDEX ON mart.player_metric_adj (player_id, competition_id, season, metric);

CREATE MATERIALIZED VIEW mart.player_score AS
WITH w AS (
  SELECT pp.player_id, pp.competition_id, pp.season, pp.position_group,
         sum(pw.weight * pp.percentile) AS wsum,
         sum(pw.weight) FILTER (WHERE pp.percentile IS NOT NULL) AS wavail
  FROM mart.player_percentile pp
  JOIN mart.profile_weight pw ON pw.profile = pp.position_group AND pw.metric = pp.metric
  WHERE pp.eligible
  GROUP BY 1, 2, 3, 4
), tot AS (
  SELECT profile, sum(weight) AS wtotal FROM mart.profile_weight GROUP BY 1
)
SELECT w.player_id, w.competition_id, w.season, w.position_group,
       round(w.wavail / t.wtotal, 2) AS coverage,
       CASE WHEN w.wavail / t.wtotal >= 0.5 THEN round(w.wsum / w.wavail, 1) END AS score
FROM w JOIN tot t ON t.profile = w.position_group;
CREATE UNIQUE INDEX ON mart.player_score (player_id, competition_id, season);

CREATE MATERIALIZED VIEW mart.player_skill AS
SELECT pa.player_id, pa.competition_id, pa.season, sm.skill,
       round(sum(sm.weight * pp.percentile) / nullif(sum(sm.weight) FILTER (WHERE pp.percentile IS NOT NULL), 0), 1) AS own_level,
       round(sum(sm.weight * pa.percentile_adj) / nullif(sum(sm.weight) FILTER (WHERE pa.percentile_adj IS NOT NULL), 0), 1) AS adj_level,
       round(sum(sm.weight) FILTER (WHERE pa.percentile_adj IS NOT NULL)
             / (SELECT sum(weight) FROM mart.skill_metric s2 WHERE s2.skill = sm.skill), 2) AS coverage
FROM mart.player_metric_adj pa
JOIN mart.player_percentile pp USING (player_id, competition_id, season, metric)
JOIN mart.skill_metric sm USING (metric)
WHERE pa.eligible
GROUP BY pa.player_id, pa.competition_id, pa.season, sm.skill;
CREATE UNIQUE INDEX ON mart.player_skill (player_id, competition_id, season, skill);

CREATE VIEW mart.player_card AS
SELECT ps.player_id, ps.competition_id, ps.season,
       c.name AS competition, p.name, p.nationality, p.birth_date,
       date_part('year', age(current_date, p.birth_date))::int AS age,
       p.photo_url, t.name AS team, ps.teams, ps.position, g.position_group, g.group_is_manual,
       ps.appearances, ps.minutes, round(ps.rating, 2) AS rating,
       sc.score, sc.coverage,
       wg.annual_gross AS wage_annual, wg.currency AS wage_currency, wg.verified AS wage_verified,
       mv.value AS market_value, mv.currency AS market_value_currency,
       p.height_cm, p.weight_kg, cl.strength AS competition_strength
FROM mart.player_season ps
JOIN core.player p USING (player_id)
JOIN core.competition c USING (competition_id)
JOIN mart.competition_level cl USING (competition_id)
JOIN core.team t ON t.team_id = ps.main_team_id
JOIN mart.player_group g USING (player_id, competition_id, season)
LEFT JOIN mart.player_score sc USING (player_id, competition_id, season)
LEFT JOIN LATERAL (SELECT annual_gross, currency, verified FROM core.player_wage w
                   WHERE w.player_id = ps.player_id AND w.season = ps.season
                   ORDER BY w.verified DESC, w.as_of DESC LIMIT 1) wg ON true
LEFT JOIN LATERAL (SELECT value, currency FROM core.player_market_value v
                   WHERE v.player_id = ps.player_id ORDER BY v.as_of DESC LIMIT 1) mv ON true;

-- Recalcula o mart na ordem das dependências. Rode depois de qualquer carga ou de mudar
-- pesos, nível de liga, perfis manuais ou etl.setting.
CREATE FUNCTION mart.refresh() RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  REFRESH MATERIALIZED VIEW mart.player_season;
  REFRESH MATERIALIZED VIEW mart.player_group;
  REFRESH MATERIALIZED VIEW mart.player_metric;
  REFRESH MATERIALIZED VIEW mart.player_percentile;
  REFRESH MATERIALIZED VIEW mart.player_metric_adj;
  REFRESH MATERIALIZED VIEW mart.player_score;
  REFRESH MATERIALIZED VIEW mart.player_skill;
END
$$;

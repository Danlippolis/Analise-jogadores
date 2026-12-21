-- Três correções de método, todas calculadas por código a cada carga:
--
-- 1. Posse de bola. Quem joga num time com pouca bola defende mais e acumula desarmes, interceptações e
--    bloqueios por oportunidade, não por qualidade. As ações defensivas passam pelo fator de posse (PAdj,
--    como o da StatsBomb): valor × 2 / (1 + e^(-0,1 × (posse do time − 50))). Com 50% de posse o fator é 1;
--    com 40%, 0,54; com 60%, 1,46. A posse vem das estatísticas de cada partida (core.fixture_team_stats),
--    média do time na competição e temporada, ponderada pelos minutos quando o jogador passou por dois times.
-- 2. Amostra pequena. Antes de comparar, cada métrica é puxada para a média da função na competição e
--    temporada, com peso de shrink_minutes: valor_modelo = (valor × minutos + média × K) / (minutos + K).
--    Com K = 450, quem tem 450 minutos fica no meio do caminho; quem tem 3.000 mantém 87% do próprio número.
--    A tabela mostra o número real (value); percentis e scores usam value_model.
-- 3. Nível das ligas medido. mart.competition_strength passa a guardar o nível a priori (Opta) e o medido com
--    jogadores que trocaram de liga (python -m moneyball calibrate); o nível usado é a mistura dos dois,
--    pesada pelo número de jogadores que trocaram.

CREATE TABLE core.fixture_team_stats (
  fixture_id  int NOT NULL REFERENCES core.fixture,
  team_id     int NOT NULL REFERENCES core.team,
  possession  numeric(5, 2) CHECK (possession BETWEEN 0 AND 100),
  xg          numeric(6, 2),
  shots_total int,
  raw_id      bigint REFERENCES raw.api_response,
  PRIMARY KEY (fixture_id, team_id)
);

INSERT INTO etl.setting (key, value, note) VALUES
  ('shrink_minutes',      '450', 'peso, em minutos, da média da função ao puxar números de amostra pequena'),
  ('movers_min_minutes',  '900', 'minutos mínimos em cada liga para um jogador entrar na calibração do nível'),
  ('movers_prior',        '40',  'quantos jogadores que trocaram de liga valem o nível a priori (Opta) na mistura')
ON CONFLICT (key) DO NOTHING;

ALTER TABLE mart.competition_strength
  ADD COLUMN strength_prior  numeric(6, 3),
  ADD COLUMN strength_movers numeric(6, 3),
  ADD COLUMN movers          int,
  ADD COLUMN calibrated_at   timestamptz;
UPDATE mart.competition_strength SET strength_prior = strength;

-- posse média de cada time na competição e temporada
CREATE MATERIALIZED VIEW mart.team_possession AS
SELECT ts.team_id, f.competition_id, f.season, round(avg(ts.possession), 2) AS possession, count(*) AS fixtures
FROM core.fixture_team_stats ts JOIN core.fixture f USING (fixture_id)
WHERE ts.possession IS NOT NULL
GROUP BY 1, 2, 3;
CREATE UNIQUE INDEX ON mart.team_possession (team_id, competition_id, season);

DROP VIEW mart.player_card;
DROP MATERIALIZED VIEW mart.player_season_score;
DROP MATERIALIZED VIEW mart.player_skill;
DROP MATERIALIZED VIEW mart.player_score_country;
DROP MATERIALIZED VIEW mart.player_score_adj;
DROP MATERIALIZED VIEW mart.player_score;
DROP MATERIALIZED VIEW mart.player_metric_country;
DROP MATERIALIZED VIEW mart.player_metric_adj;
DROP MATERIALIZED VIEW mart.player_percentile;
DROP MATERIALIZED VIEW mart.player_metric;

CREATE MATERIALIZED VIEW mart.player_metric AS
WITH poss AS (   -- posse do jogador = posse dos times por onde passou, ponderada pelos minutos
  SELECT st.player_id, st.competition_id, st.season,
         sum(tp.possession * st.minutes) / nullif(sum(st.minutes) FILTER (WHERE tp.possession IS NOT NULL), 0) AS possession
  FROM core.player_season_stats st
  JOIN mart.team_possession tp USING (team_id, competition_id, season)
  WHERE st.source = 'api_football' AND st.minutes > 0
  GROUP BY 1, 2, 3
), p AS (
  SELECT ps.*, ps.minutes / 90.0 AS n90, po.possession,
         CASE WHEN po.possession IS NULL THEN 1
              ELSE 2 / (1 + exp(-0.1 * (po.possession - 50))) END AS padj,
         (SELECT value::int FROM etl.setting WHERE key = 'min_attempts') AS min_att
  FROM mart.player_season ps
  LEFT JOIN poss po USING (player_id, competition_id, season)
  WHERE ps.minutes > 0
), raw AS (
  SELECT p.player_id, p.competition_id, p.season, p.minutes, p.possession, m.metric, m.value,
         CASE WHEN m.metric IN ('tackles90', 'interceptions90', 'blocks90', 'recoveries90')
              THEN m.value * p.padj ELSE m.value END AS value_padj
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
  WHERE m.value IS NOT NULL
), shr AS (
  SELECT r.*, g.position_group,
         sum(r.value_padj * r.minutes) OVER w / nullif(sum(r.minutes) OVER w, 0) AS group_mean,
         (SELECT value::numeric FROM etl.setting WHERE key = 'shrink_minutes') AS k
  FROM raw r
  JOIN mart.player_group g USING (player_id, competition_id, season)
  WINDOW w AS (PARTITION BY r.competition_id, r.season, g.position_group, r.metric)
)
SELECT player_id, competition_id, season, metric, value, value_padj, possession,
       (value_padj * minutes + group_mean * k) / (minutes + k) AS value_model
FROM shr;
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
SELECT player_id, competition_id, season, position_group, metric, value, value_model, minutes, eligible,
       CASE WHEN eligible THEN round((100 * percent_rank() OVER (
              PARTITION BY competition_id, season, position_group, metric, eligible
              ORDER BY value_model * direction))::numeric, 1) END AS percentile,
       count(*) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric) AS group_size
FROM base;
CREATE UNIQUE INDEX ON mart.player_percentile (player_id, competition_id, season, metric);

CREATE MATERIALIZED VIEW mart.player_metric_adj AS
WITH base AS (
  SELECT pm.player_id, pm.competition_id, pm.season, pm.metric, pm.value_model AS value,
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


CREATE MATERIALIZED VIEW mart.player_metric_country AS
SELECT pa.player_id, pa.competition_id, pa.season, pa.metric, pa.position_group, pa.eligible, c.country,
       CASE WHEN pa.eligible THEN round((100 * percent_rank() OVER (
              PARTITION BY pa.season, c.country, pa.position_group, pa.metric, pa.eligible
              ORDER BY pa.value_adj * d.direction))::numeric, 1) END AS percentile_country
FROM mart.player_metric_adj pa
JOIN core.competition c USING (competition_id)
JOIN mart.metric_def d USING (metric);
CREATE UNIQUE INDEX ON mart.player_metric_country (player_id, competition_id, season, metric);


CREATE MATERIALIZED VIEW mart.player_score_country AS
WITH w AS (
  SELECT pc.player_id, pc.competition_id, pc.season, pc.position_group,
         sum(pw.weight * pc.percentile_country) AS wsum,
         sum(pw.weight) FILTER (WHERE pc.percentile_country IS NOT NULL) AS wavail
  FROM mart.player_metric_country pc
  JOIN mart.profile_weight pw ON pw.profile = pc.position_group AND pw.metric = pc.metric
  WHERE pc.eligible
  GROUP BY 1, 2, 3, 4
), tot AS (
  SELECT profile, sum(weight) AS wtotal FROM mart.profile_weight GROUP BY 1
)
SELECT w.player_id, w.competition_id, w.season, w.position_group,
       round(w.wavail / t.wtotal, 2) AS coverage,
       CASE WHEN w.wavail / t.wtotal >= 0.5 THEN round(w.wsum / w.wavail, 1) END AS score_country
FROM w JOIN tot t ON t.profile = w.position_group;
CREATE UNIQUE INDEX ON mart.player_score_country (player_id, competition_id, season);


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


CREATE MATERIALIZED VIEW mart.player_season_score AS
SELECT ps.player_id, ps.season,
       sum(ps.minutes) AS minutes,
       round(sum(sa.score_adj * ps.minutes) FILTER (WHERE sa.score_adj IS NOT NULL)
             / nullif(sum(ps.minutes) FILTER (WHERE sa.score_adj IS NOT NULL), 0), 1) AS score_adj,
       round(sum(sc.score * ps.minutes) FILTER (WHERE sc.score IS NOT NULL)
             / nullif(sum(ps.minutes) FILTER (WHERE sc.score IS NOT NULL), 0), 1) AS score_own,
       (array_agg(g.position_group ORDER BY ps.minutes DESC NULLS LAST))[1] AS position_group,
       (array_agg(ps.competition_id ORDER BY ps.minutes DESC NULLS LAST))[1] AS main_competition_id,
       (array_agg(ps.main_team_id ORDER BY ps.minutes DESC NULLS LAST))[1] AS main_team_id,
       round(sum(sco.score_country * ps.minutes) FILTER (WHERE sco.score_country IS NOT NULL)
             / nullif(sum(ps.minutes) FILTER (WHERE sco.score_country IS NOT NULL), 0), 1) AS score_country
FROM mart.player_season ps
JOIN mart.player_group g USING (player_id, competition_id, season)
LEFT JOIN mart.player_score sc USING (player_id, competition_id, season)
LEFT JOIN mart.player_score_adj sa USING (player_id, competition_id, season)
LEFT JOIN mart.player_score_country sco USING (player_id, competition_id, season)
GROUP BY ps.player_id, ps.season;
CREATE UNIQUE INDEX ON mart.player_season_score (player_id, season);


CREATE VIEW mart.player_card AS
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
       sa.score_adj, sa.coverage AS coverage_adj,
       sco.score_country, sco.coverage AS coverage_country
FROM mart.player_season ps
JOIN core.player p USING (player_id)
JOIN core.competition c USING (competition_id)
JOIN mart.competition_level cl USING (competition_id)
JOIN core.team t ON t.team_id = ps.main_team_id
JOIN mart.player_group g USING (player_id, competition_id, season)
LEFT JOIN mart.player_score sc USING (player_id, competition_id, season)
LEFT JOIN mart.player_score_adj sa USING (player_id, competition_id, season)
LEFT JOIN mart.player_score_country sco USING (player_id, competition_id, season)
LEFT JOIN LATERAL (SELECT annual_gross, currency, verified FROM core.player_wage w
                   WHERE w.player_id = ps.player_id AND w.season = ps.season
                   ORDER BY w.verified DESC, w.as_of DESC LIMIT 1) wg ON true
LEFT JOIN LATERAL (SELECT value, currency FROM core.player_market_value v
                   WHERE v.player_id = ps.player_id ORDER BY v.as_of DESC LIMIT 1) mv ON true;

CREATE OR REPLACE FUNCTION mart.refresh() RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  REFRESH MATERIALIZED VIEW mart.team_possession;
  REFRESH MATERIALIZED VIEW mart.player_season;
  REFRESH MATERIALIZED VIEW mart.player_group;
  REFRESH MATERIALIZED VIEW mart.player_metric;
  REFRESH MATERIALIZED VIEW mart.player_percentile;
  REFRESH MATERIALIZED VIEW mart.player_metric_adj;
  REFRESH MATERIALIZED VIEW mart.player_metric_country;
  REFRESH MATERIALIZED VIEW mart.player_score;
  REFRESH MATERIALIZED VIEW mart.player_score_adj;
  REFRESH MATERIALIZED VIEW mart.player_score_country;
  REFRESH MATERIALIZED VIEW mart.player_skill;
  REFRESH MATERIALIZED VIEW mart.player_season_score;
END
$$;

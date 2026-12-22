-- Puxada para a média que leva em conta a minutagem.
--
-- Antes, o número de quem jogou pouco era puxado para a média da função na competição, pesada por minutos, ou
-- seja, a média dos titulares. Reserva costuma ser pior que titular, então isso favorecia quem jogou pouco
-- (score médio 51,9 com 180-449 min, que caía 5,7 pontos no ano seguinte). Agora o alvo é a média da função na
-- competição vezes quanto a faixa de minutos do jogador (menos de 450, 450-899, 900+) produz em relação a todos,
-- medido com todas as ligas e temporadas (mart.player_metric.band_ratio).
--
-- E o score passa a ser mostrado só a partir de score_show_minutes, escolhido a cada carga em predict.py:
-- a menor faixa de minutos (180, 300 ou 450) cujo score não cai no ano seguinte mais que o de quem jogou
-- 900+ min (tolerância em score_bias_tolerance). Abaixo disso a página mostra só as estatísticas.

INSERT INTO etl.setting (key, value, note) VALUES
  ('score_show_minutes', '450', 'minutos a partir dos quais o score aparece; escolhido em predict.py'),
  ('score_bias_tolerance', '2', 'quanto o score de uma faixa de minutos pode cair a mais no ano seguinte que o de quem jogou 900+ min')
ON CONFLICT (key) DO NOTHING;

DROP VIEW mart.player_card;
DROP MATERIALIZED VIEW mart.player_season_score;
DROP MATERIALIZED VIEW mart.player_skill;
DROP MATERIALIZED VIEW mart.player_score_country;
DROP MATERIALIZED VIEW mart.player_score_adj;
DROP MATERIALIZED VIEW mart.player_score;
DROP VIEW mart.player_metric_country;
DROP MATERIALIZED VIEW mart.player_metric_adj;
DROP VIEW mart.player_percentile;
DROP MATERIALIZED VIEW mart.player_metric;

-- valor bruto, valor tratado (posse + puxada para a média) e percentil na liga, numa linha por jogador × métrica
CREATE MATERIALIZED VIEW mart.player_metric AS
WITH poss AS (
  SELECT st.player_id, st.competition_id, st.season,
         sum(tp.possession * st.minutes) / nullif(sum(st.minutes) FILTER (WHERE tp.possession IS NOT NULL), 0) AS possession
  FROM core.player_season_stats st
  JOIN mart.team_possession tp USING (team_id, competition_id, season)
  WHERE st.source = 'api_football' AND st.minutes > 0
  GROUP BY 1, 2, 3
), p AS (
  SELECT ps.*, ps.minutes / 90.0 AS n90, po.possession, coalesce(pb.sub_share, 0) AS sub_share,
         CASE WHEN po.possession IS NULL THEN 1
              ELSE 2 / (1 + exp(-0.1 * (po.possession - 50))) END AS padj
  FROM mart.player_season ps
  LEFT JOIN poss po USING (player_id, competition_id, season)
  LEFT JOIN mart.player_bench pb USING (player_id, competition_id, season)
  WHERE ps.minutes > 0
), raw AS (
  -- value_padj: posse de bola (ações defensivas) e minutos saindo do banco (contagens por 90), ver o cabeçalho
  SELECT p.player_id, p.competition_id, p.season, p.minutes, p.possession, m.metric, m.value, m.succ, m.att,
         m.value
         * CASE WHEN m.metric IN ('tackles90', 'interceptions90', 'blocks90', 'recoveries90') THEN p.padj ELSE 1 END
         / (1 + (coalesce(bf.factor, 1) - 1) * p.sub_share) AS value_padj
  FROM p
  CROSS JOIN LATERAL (VALUES
    ('rating',            p.rating::numeric,                                          NULL::numeric, NULL::numeric),
    ('goals90',           p.goals / p.n90,                                             NULL, NULL),
    ('np_goals90',        (p.goals - COALESCE(p.pen_scored, 0)) / p.n90,               NULL, NULL),
    ('assists90',         p.assists / p.n90,                                           NULL, NULL),
    ('ga90',              (p.goals + p.assists) / p.n90,                               NULL, NULL),
    ('shots90',           p.shots_total / p.n90,                                       NULL, NULL),
    ('shots_on90',        p.shots_on / p.n90,                                          NULL, NULL),
    ('shot_on_pct',       CASE WHEN p.shots_total > 0 AND p.shots_on <= p.shots_total THEN p.shots_on::numeric / p.shots_total END,
                          p.shots_on::numeric, p.shots_total::numeric),
    ('conversion',        CASE WHEN p.shots_total > 0 AND p.goals <= p.shots_total THEN p.goals::numeric / p.shots_total END,
                          p.goals::numeric, p.shots_total::numeric),
    ('key_passes90',      p.passes_key / p.n90,                                        NULL, NULL),
    ('passes90',          p.passes_total / p.n90,                                      NULL, NULL),
    ('tackles90',         p.tackles / p.n90,                                           NULL, NULL),
    ('interceptions90',   p.interceptions / p.n90,                                     NULL, NULL),
    ('blocks90',          p.blocks / p.n90,                                            NULL, NULL),
    ('recoveries90',      (p.tackles + p.interceptions) / p.n90,                       NULL, NULL),
    ('duels_won90',       p.duels_won / p.n90,                                         NULL, NULL),
    ('duel_pct',          CASE WHEN p.duels_total > 0 THEN p.duels_won::numeric / p.duels_total END,
                          p.duels_won::numeric, p.duels_total::numeric),
    ('dribbles90',        p.dribbles_success / p.n90,                                  NULL, NULL),
    ('dribble_pct',       CASE WHEN p.dribbles_attempts > 0 THEN p.dribbles_success::numeric / p.dribbles_attempts END,
                          p.dribbles_success::numeric, p.dribbles_attempts::numeric),
    ('dribbled_past90',   p.dribbled_past / p.n90,                                     NULL, NULL),
    ('fouls_drawn90',     p.fouls_drawn / p.n90,                                       NULL, NULL),
    ('fouls_committed90', p.fouls_committed / p.n90,                                   NULL, NULL),
    ('cards90',           (COALESCE(p.yellow, 0) + 2 * (COALESCE(p.red, 0) + COALESCE(p.yellow_red, 0))) / p.n90, NULL, NULL),
    ('saves90',           CASE WHEN p.position = 'Goalkeeper' THEN p.saves / p.n90 END, NULL, NULL),
    ('conceded90',        CASE WHEN p.position = 'Goalkeeper' THEN p.goals_conceded / p.n90 END, NULL, NULL),
    ('save_pct',          CASE WHEN p.position = 'Goalkeeper' AND p.saves + p.goals_conceded > 0
                               THEN p.saves::numeric / (p.saves + p.goals_conceded) END,
                          p.saves::numeric, (p.saves + p.goals_conceded)::numeric)
  ) AS m (metric, value, succ, att)
  LEFT JOIN mart.metric_bench_factor bf ON bf.metric = m.metric AND m.att IS NULL
  WHERE m.value IS NOT NULL
), band AS (
  -- quanto a média de quem joga pouco difere da média de todos (função × métrica, todas as ligas e temporadas):
  -- reserva costuma ser pior, então a puxada vai para a média de quem tem minutagem parecida
  SELECT r.*, g.position_group,
         CASE WHEN r.minutes < 450 THEN 1 WHEN r.minutes < 900 THEN 2 ELSE 3 END AS mband,
         CASE WHEN r.att IS NOT NULL
              THEN (sum(r.succ) OVER b / nullif(sum(r.att) OVER b, 0)) / nullif(sum(r.succ) OVER a / nullif(sum(r.att) OVER a, 0), 0)
              ELSE (sum(r.value_padj * r.minutes) OVER b / nullif(sum(r.minutes) OVER b, 0))
                   / nullif(sum(r.value_padj * r.minutes) OVER a / nullif(sum(r.minutes) OVER a, 0), 0) END AS band_ratio
  FROM raw r
  JOIN mart.player_group g USING (player_id, competition_id, season)
  WINDOW b AS (PARTITION BY g.position_group, r.metric, CASE WHEN r.minutes < 450 THEN 1 WHEN r.minutes < 900 THEN 2 ELSE 3 END),
         a AS (PARTITION BY g.position_group, r.metric)
), shr AS (
  SELECT r.*,
         CASE WHEN r.att IS NOT NULL
              THEN LEAST(1, sum(r.succ) OVER w / nullif(sum(r.att) OVER w, 0) * coalesce(r.band_ratio, 1))
              ELSE sum(r.value_padj * r.minutes) OVER w / nullif(sum(r.minutes) OVER w, 0) * coalesce(r.band_ratio, 1) END AS group_mean,
         CASE WHEN r.att IS NOT NULL THEN r.att ELSE r.minutes END AS n,
         COALESCE(ms.k, CASE WHEN r.att IS NOT NULL
                             THEN (SELECT value::numeric FROM etl.setting WHERE key = 'shrink_attempts')
                             ELSE (SELECT value::numeric FROM etl.setting WHERE key = 'shrink_minutes') END) AS k
  FROM band r
  LEFT JOIN mart.metric_shrink ms ON ms.position_group = r.position_group AND ms.metric = r.metric
  WINDOW w AS (PARTITION BY r.competition_id, r.season, r.position_group, r.metric)
)
, vm AS (
  SELECT s.*,
         CASE WHEN s.att IS NOT NULL THEN (s.succ + s.group_mean * s.k) / (s.att + s.k)
              ELSE (s.value_padj * s.minutes + s.group_mean * s.k) / (s.minutes + s.k) END AS value_model
  FROM shr s
), base AS (
  SELECT v.*, d.direction, v.value_model * d.direction AS ord,
         v.minutes >= (SELECT value::int FROM etl.setting WHERE key = 'min_minutes') AS eligible,
         v.minutes >= LEAST((SELECT value::int FROM etl.setting WHERE key = 'score_min_minutes'),
                            (SELECT value::int FROM etl.setting WHERE key = 'min_minutes')) AS scored
  FROM vm v JOIN mart.metric_def d USING (metric)
), r AS (
  SELECT b.*,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric ORDER BY ord
                                                RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
       - count(*) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric, ord) AS below,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric) AS group_size
  FROM base b
)
SELECT player_id, competition_id, season, metric, position_group, minutes::int AS minutes, eligible, scored,
       value::float8 AS value, value_padj::float8 AS value_padj, possession::real AS possession,
       succ::real AS succ, att::real AS att, k::real AS k, round(n / (n + k), 3)::numeric(4, 3) AS share,
       value_model::float8 AS value_model,
       CASE WHEN scored AND ord IS NOT NULL AND group_size > 0
            THEN round(100 * LEAST(1, below::numeric / GREATEST(group_size - 1, 1)), 1)::numeric(4, 1) END AS percentile,
       group_size::int AS group_size
FROM r;
CREATE UNIQUE INDEX ON mart.player_metric (player_id, competition_id, season, metric);

CREATE VIEW mart.player_percentile AS
SELECT player_id, competition_id, season, position_group, metric, value, value_model, share, minutes, eligible, scored,
       percentile, group_size
FROM mart.player_metric;

-- produção levada ao nível da liga, com o percentil no mundo e no país (só quem tem score)
CREATE MATERIALIZED VIEW mart.player_metric_adj AS
WITH adj AS (
  SELECT pm.player_id, pm.competition_id, pm.season, pm.metric, pm.position_group, pm.minutes, pm.eligible, pm.scored,
         pm.value_model AS value, d.direction, cl.strength, c.country,
         CASE d.kind
           WHEN 'per90' THEN CASE WHEN d.direction = 1 THEN pm.value_model * cl.strength::float8 ELSE pm.value_model / cl.strength::float8 END
           WHEN 'rate'  THEN CASE WHEN d.direction = 1 THEN pm.value_model * sqrt(cl.strength::float8) ELSE pm.value_model / sqrt(cl.strength::float8) END
           ELSE 6 + (pm.value_model - 6) * cl.strength::float8
         END AS value_adj
  FROM mart.player_metric pm
  JOIN mart.metric_def d USING (metric)
  JOIN mart.competition_level cl USING (competition_id)
  JOIN core.competition c USING (competition_id)
  WHERE pm.scored
), r AS (
  SELECT a.*, a.value_adj * a.direction AS ord,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, position_group, metric ORDER BY a.value_adj * a.direction
                                                RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
       - count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, position_group, metric, a.value_adj * a.direction) AS below,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, position_group, metric) AS group_size,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, country, position_group, metric ORDER BY a.value_adj * a.direction
                                                RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
       - count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, country, position_group, metric, a.value_adj * a.direction) AS below_c,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, country, position_group, metric) AS group_size_c
  FROM adj a
)
SELECT player_id, competition_id, season, position_group, metric, country, value, value_adj, strength, minutes, eligible, scored,
       CASE WHEN ord IS NOT NULL AND group_size > 0
            THEN round(100 * LEAST(1, below::numeric / GREATEST(group_size - 1, 1)), 1)::numeric(4, 1) END AS percentile_adj,
       CASE WHEN ord IS NOT NULL AND group_size_c > 0
            THEN round(100 * LEAST(1, below_c::numeric / GREATEST(group_size_c - 1, 1)), 1)::numeric(4, 1) END AS percentile_country
FROM r;
CREATE UNIQUE INDEX ON mart.player_metric_adj (player_id, competition_id, season, metric);

CREATE VIEW mart.player_metric_country AS
SELECT player_id, competition_id, season, metric, position_group, eligible, scored, country, percentile_country
FROM mart.player_metric_adj;

-- reliability: média, com os pesos do perfil, da parte de cada métrica que é do próprio jogador
CREATE MATERIALIZED VIEW mart.player_score AS
WITH w AS (
  SELECT pp.player_id, pp.competition_id, pp.season, pp.position_group, bool_or(pp.eligible) AS eligible,
         sum(pw.weight * pp.percentile) AS wsum,
         sum(pw.weight) FILTER (WHERE pp.percentile IS NOT NULL) AS wavail,
         sum(pw.weight * pp.share) FILTER (WHERE pp.percentile IS NOT NULL) AS wshare
  FROM mart.player_percentile pp
  JOIN mart.profile_weight pw ON pw.profile = pp.position_group AND pw.metric = pp.metric
  WHERE pp.scored
  GROUP BY 1, 2, 3, 4
), tot AS (
  SELECT profile, sum(weight) AS wtotal FROM mart.profile_weight GROUP BY 1
)
SELECT w.player_id, w.competition_id, w.season, w.position_group, w.eligible,
       round(w.wavail / t.wtotal, 2) AS coverage,
       CASE WHEN w.wavail / t.wtotal >= 0.5 THEN round(w.wsum / w.wavail, 1) END AS score,
       round(w.wshare / nullif(w.wavail, 0), 2) AS reliability
FROM w JOIN tot t ON t.profile = w.position_group;
CREATE UNIQUE INDEX ON mart.player_score (player_id, competition_id, season);

CREATE MATERIALIZED VIEW mart.player_score_adj AS
WITH w AS (
  SELECT pa.player_id, pa.competition_id, pa.season, pa.position_group,
         sum(pw.weight * pa.percentile_adj) AS wsum,
         sum(pw.weight) FILTER (WHERE pa.percentile_adj IS NOT NULL) AS wavail
  FROM mart.player_metric_adj pa
  JOIN mart.profile_weight pw ON pw.profile = pa.position_group AND pw.metric = pa.metric
  WHERE pa.scored
  GROUP BY 1, 2, 3, 4
), tot AS (
  SELECT profile, sum(weight) AS wtotal FROM mart.profile_weight GROUP BY 1
)
SELECT w.player_id, w.competition_id, w.season, w.position_group,
       round(w.wavail / t.wtotal, 2) AS coverage,
       CASE WHEN w.wavail / t.wtotal >= 0.5 THEN round(w.wsum / w.wavail, 1) END AS score_adj
FROM w JOIN tot t ON t.profile = w.position_group;
CREATE UNIQUE INDEX ON mart.player_score_adj (player_id, competition_id, season);

CREATE MATERIALIZED VIEW mart.player_score_country AS
WITH w AS (
  SELECT pc.player_id, pc.competition_id, pc.season, pc.position_group,
         sum(pw.weight * pc.percentile_country) AS wsum,
         sum(pw.weight) FILTER (WHERE pc.percentile_country IS NOT NULL) AS wavail
  FROM mart.player_metric_country pc
  JOIN mart.profile_weight pw ON pw.profile = pc.position_group AND pw.metric = pc.metric
  WHERE pc.scored
  GROUP BY 1, 2, 3, 4
), tot AS (
  SELECT profile, sum(weight) AS wtotal FROM mart.profile_weight GROUP BY 1
)
SELECT w.player_id, w.competition_id, w.season, w.position_group,
       round(w.wavail / t.wtotal, 2) AS coverage,
       CASE WHEN w.wavail / t.wtotal >= 0.5 THEN round(w.wsum / w.wavail, 1) END AS score_country
FROM w JOIN tot t ON t.profile = w.position_group;
CREATE UNIQUE INDEX ON mart.player_score_country (player_id, competition_id, season);

-- own_level: percentil na própria liga; adj_level: mundo; country_level: país (os três com a mesma conta dos scores)
CREATE MATERIALIZED VIEW mart.player_skill AS
SELECT pa.player_id, pa.competition_id, pa.season, sm.skill, pa.position_group, bool_or(pa.eligible) AS eligible,
       round(sum(sm.weight * pp.percentile) / nullif(sum(sm.weight) FILTER (WHERE pp.percentile IS NOT NULL), 0), 1) AS own_level,
       round(sum(sm.weight * pa.percentile_adj) / nullif(sum(sm.weight) FILTER (WHERE pa.percentile_adj IS NOT NULL), 0), 1) AS adj_level,
       round(sum(sm.weight * pc.percentile_country) / nullif(sum(sm.weight) FILTER (WHERE pc.percentile_country IS NOT NULL), 0), 1) AS country_level,
       round(sum(sm.weight) FILTER (WHERE pa.percentile_adj IS NOT NULL)
             / (SELECT sum(weight) FROM mart.skill_metric s2 WHERE s2.skill = sm.skill), 2) AS coverage
FROM mart.player_metric_adj pa
JOIN mart.player_percentile pp USING (player_id, competition_id, season, metric)
JOIN mart.player_metric_country pc USING (player_id, competition_id, season, metric)
JOIN mart.skill_metric sm USING (metric)
WHERE pa.scored
GROUP BY pa.player_id, pa.competition_id, pa.season, sm.skill, pa.position_group;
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
             / nullif(sum(ps.minutes) FILTER (WHERE sco.score_country IS NOT NULL), 0), 1) AS score_country,
       round(sum(sc.reliability * ps.minutes) FILTER (WHERE sc.reliability IS NOT NULL)
             / nullif(sum(ps.minutes) FILTER (WHERE sc.reliability IS NOT NULL), 0), 2) AS reliability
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
       sc.score, sc.coverage, sc.reliability,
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
  REFRESH MATERIALIZED VIEW mart.team_season_result;
  REFRESH MATERIALIZED VIEW mart.player_season;
  REFRESH MATERIALIZED VIEW mart.player_group;
  REFRESH MATERIALIZED VIEW mart.player_bench;
  REFRESH MATERIALIZED VIEW mart.player_metric;
  REFRESH MATERIALIZED VIEW mart.player_metric_adj;
  REFRESH MATERIALIZED VIEW mart.player_score;
  REFRESH MATERIALIZED VIEW mart.player_score_adj;
  REFRESH MATERIALIZED VIEW mart.player_score_country;
  REFRESH MATERIALIZED VIEW mart.player_skill;
  REFRESH MATERIALIZED VIEW mart.player_season_score;
END
$$;

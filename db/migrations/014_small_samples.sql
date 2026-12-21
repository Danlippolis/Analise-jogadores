-- Amostra pequena tratada métrica a métrica, e score também para quem tem poucos minutos.
--
-- 1. Peso da média medido por métrica e função (mart.metric_shrink, calculado por shrink.py a cada carga).
--    Antes, toda métrica era puxada para a média da função com o mesmo K = 450 minutos. Só que finalizações
--    por 90 se firmam em poucos jogos e gols por 90 demoram muito mais. O K de cada métrica vem da comparação
--    entre quanto os jogadores variam entre si e quanto o número de um jogador varia só pelo acaso.
-- 2. Taxas (%) puxadas pelas tentativas, não pelos minutos. "Duelos ganhos %" com 10 duelos é ruído mesmo com
--    muitos minutos: valor_modelo = (acertos + média × K) / (tentativas + K). Sai o corte fixo de 5 tentativas.
-- 3. Score para quem tem pelo menos score_min_minutes (180). Quem está abaixo de min_minutes (450) ganha
--    percentil e score posicionados contra a régua dos que têm o mínimo, sem entrar nela, e a coluna
--    reliability diz quanto do número é do próprio jogador (o resto é a média da função).
-- 4. Skills com o nível no país (percentil entre todas as competições do país, como os scores).

CREATE TABLE mart.metric_shrink (
  position_group text    NOT NULL,
  metric         text    NOT NULL REFERENCES mart.metric_def,
  basis          text    NOT NULL CHECK (basis IN ('minutes', 'attempts')),
  k              numeric NOT NULL CHECK (k > 0),       -- minutos (ou tentativas) que valem a média da função
  signal_sd      numeric,                              -- desvio entre jogadores que sobra depois de tirar o acaso
  rows_used      int,
  pooled         boolean NOT NULL DEFAULT false,       -- true: poucos jogadores na função, K de todas as funções
  computed_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (position_group, metric)
);

INSERT INTO etl.setting (key, value, note) VALUES
  ('score_min_minutes', '180', 'minutos mínimos para ter score; abaixo de min_minutes ele sai com selo de amostra pequena'),
  ('shrink_attempts',   '20',  'peso padrão, em tentativas, da média da função nas taxas (%) enquanto não há K medido')
ON CONFLICT (key) DO NOTHING;
UPDATE etl.setting SET note = 'peso padrão, em minutos, da média da função enquanto não há K medido (mart.metric_shrink)'
WHERE key = 'shrink_minutes';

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

-- succ/att: acertos e tentativas das taxas (nulos nas métricas por 90); n: minutos ou tentativas;
-- share: n / (n + K), a parte do valor_modelo que é do próprio jogador
CREATE MATERIALIZED VIEW mart.player_metric AS
WITH poss AS (
  SELECT st.player_id, st.competition_id, st.season,
         sum(tp.possession * st.minutes) / nullif(sum(st.minutes) FILTER (WHERE tp.possession IS NOT NULL), 0) AS possession
  FROM core.player_season_stats st
  JOIN mart.team_possession tp USING (team_id, competition_id, season)
  WHERE st.source = 'api_football' AND st.minutes > 0
  GROUP BY 1, 2, 3
), p AS (
  SELECT ps.*, ps.minutes / 90.0 AS n90, po.possession,
         CASE WHEN po.possession IS NULL THEN 1
              ELSE 2 / (1 + exp(-0.1 * (po.possession - 50))) END AS padj
  FROM mart.player_season ps
  LEFT JOIN poss po USING (player_id, competition_id, season)
  WHERE ps.minutes > 0
), raw AS (
  SELECT p.player_id, p.competition_id, p.season, p.minutes, p.possession, m.metric, m.value, m.succ, m.att,
         CASE WHEN m.metric IN ('tackles90', 'interceptions90', 'blocks90', 'recoveries90')
              THEN m.value * p.padj ELSE m.value END AS value_padj
  FROM p
  CROSS JOIN LATERAL (VALUES
    ('rating',            p.rating::numeric,                                          NULL::numeric, NULL::numeric),
    ('goals90',           p.goals / p.n90,                                             NULL, NULL),
    ('np_goals90',        (p.goals - COALESCE(p.pen_scored, 0)) / p.n90,               NULL, NULL),
    ('assists90',         p.assists / p.n90,                                           NULL, NULL),
    ('ga90',              (p.goals + p.assists) / p.n90,                               NULL, NULL),
    ('shots90',           p.shots_total / p.n90,                                       NULL, NULL),
    ('shots_on90',        p.shots_on / p.n90,                                          NULL, NULL),
    ('shot_on_pct',       CASE WHEN p.shots_total > 0 THEN p.shots_on::numeric / p.shots_total END,
                          p.shots_on::numeric, p.shots_total::numeric),
    ('conversion',        CASE WHEN p.shots_total > 0 THEN p.goals::numeric / p.shots_total END,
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
  WHERE m.value IS NOT NULL
), shr AS (
  SELECT r.*, g.position_group,
         CASE WHEN r.att IS NOT NULL THEN sum(r.succ) OVER w / nullif(sum(r.att) OVER w, 0)
              ELSE sum(r.value_padj * r.minutes) OVER w / nullif(sum(r.minutes) OVER w, 0) END AS group_mean,
         CASE WHEN r.att IS NOT NULL THEN r.att ELSE r.minutes END AS n,
         COALESCE(ms.k, CASE WHEN r.att IS NOT NULL
                             THEN (SELECT value::numeric FROM etl.setting WHERE key = 'shrink_attempts')
                             ELSE (SELECT value::numeric FROM etl.setting WHERE key = 'shrink_minutes') END) AS k
  FROM raw r
  JOIN mart.player_group g USING (player_id, competition_id, season)
  LEFT JOIN mart.metric_shrink ms ON ms.position_group = g.position_group AND ms.metric = r.metric
  WINDOW w AS (PARTITION BY r.competition_id, r.season, g.position_group, r.metric)
)
SELECT player_id, competition_id, season, metric, value, value_padj, possession, succ, att, k,
       round(n / (n + k), 3) AS share,
       CASE WHEN att IS NOT NULL THEN (succ + group_mean * k) / (att + k)
            ELSE (value_padj * minutes + group_mean * k) / (minutes + k) END AS value_model
FROM shr;
CREATE UNIQUE INDEX ON mart.player_metric (player_id, competition_id, season, metric);

-- Percentil = quantos da régua (eligible: min_minutes ou mais) ficam abaixo, sobre o tamanho da régua − 1.
-- Para quem está na régua é o mesmo percent_rank de antes; quem está entre score_min_minutes e min_minutes
-- é posicionado contra ela sem mudá-la (scored, mas não eligible).
CREATE MATERIALIZED VIEW mart.player_percentile AS
WITH base AS (
  SELECT pm.*, g.position_group, d.direction, ps.minutes, pm.value_model * d.direction AS ord,
         ps.minutes >= (SELECT value::int FROM etl.setting WHERE key = 'min_minutes') AS eligible,
         ps.minutes >= LEAST((SELECT value::int FROM etl.setting WHERE key = 'score_min_minutes'),
                             (SELECT value::int FROM etl.setting WHERE key = 'min_minutes')) AS scored
  FROM mart.player_metric pm
  JOIN mart.player_season ps USING (player_id, competition_id, season)
  JOIN mart.player_group  g  USING (player_id, competition_id, season)
  JOIN mart.metric_def    d  USING (metric)
), r AS (
  SELECT b.*,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric ORDER BY ord
                                                RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
       - count(*) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric, ord) AS below,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric) AS group_size
  FROM base b
)
SELECT player_id, competition_id, season, position_group, metric, value, value_model, share, minutes, eligible, scored,
       CASE WHEN scored AND ord IS NOT NULL AND group_size > 0
            THEN round(100 * LEAST(1, below::numeric / GREATEST(group_size - 1, 1)), 1) END AS percentile,
       group_size
FROM r;
CREATE UNIQUE INDEX ON mart.player_percentile (player_id, competition_id, season, metric);

CREATE MATERIALIZED VIEW mart.player_metric_adj AS
WITH base AS (
  SELECT pm.player_id, pm.competition_id, pm.season, pm.metric, pm.value_model AS value,
         g.position_group, d.direction, d.kind, cl.strength, ps.minutes,
         ps.minutes >= (SELECT value::int FROM etl.setting WHERE key = 'min_minutes') AS eligible,
         ps.minutes >= LEAST((SELECT value::int FROM etl.setting WHERE key = 'score_min_minutes'),
                             (SELECT value::int FROM etl.setting WHERE key = 'min_minutes')) AS scored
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
), r AS (
  SELECT a.*, a.value_adj * a.direction AS ord,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, position_group, metric ORDER BY a.value_adj * a.direction
                                                RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
       - count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, position_group, metric, a.value_adj * a.direction) AS below,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, position_group, metric) AS group_size
  FROM adj a
)
SELECT player_id, competition_id, season, position_group, metric, value, value_adj, strength, minutes, eligible, scored,
       CASE WHEN scored AND ord IS NOT NULL AND group_size > 0
            THEN round(100 * LEAST(1, below::numeric / GREATEST(group_size - 1, 1)), 1) END AS percentile_adj
FROM r;
CREATE UNIQUE INDEX ON mart.player_metric_adj (player_id, competition_id, season, metric);

CREATE MATERIALIZED VIEW mart.player_metric_country AS
WITH base AS (
  SELECT pa.player_id, pa.competition_id, pa.season, pa.metric, pa.position_group, pa.eligible, pa.scored, c.country,
         pa.value_adj * d.direction AS ord
  FROM mart.player_metric_adj pa
  JOIN core.competition c USING (competition_id)
  JOIN mart.metric_def d USING (metric)
), r AS (
  SELECT b.*,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, country, position_group, metric ORDER BY ord
                                                RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
       - count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, country, position_group, metric, ord) AS below,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, country, position_group, metric) AS group_size
  FROM base b
)
SELECT player_id, competition_id, season, metric, position_group, eligible, scored, country,
       CASE WHEN scored AND ord IS NOT NULL AND group_size > 0
            THEN round(100 * LEAST(1, below::numeric / GREATEST(group_size - 1, 1)), 1) END AS percentile_country
FROM r;
CREATE UNIQUE INDEX ON mart.player_metric_country (player_id, competition_id, season, metric);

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

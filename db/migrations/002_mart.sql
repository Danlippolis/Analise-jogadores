-- Visões de análise. São views comuns (não materializadas): uma liga inteira dá poucos milhares
-- de linhas, e assim nunca ficam desatualizadas depois de uma carga.

-- Parâmetros que as views leem (mude com UPDATE, sem migration).
CREATE TABLE etl.setting (
  key   text PRIMARY KEY,
  value text NOT NULL,
  note  text
);
INSERT INTO etl.setting (key, value, note) VALUES
  ('min_minutes',  '450', 'minutos mínimos para entrar no grupo de comparação (percentis)'),
  ('min_attempts', '5',   'tentativas mínimas para uma taxa (%) valer');

-- Catálogo de métricas: rótulo, sentido (1 = mais é melhor, -1 = menos é melhor) e tipo.
CREATE TABLE mart.metric_def (
  metric    text PRIMARY KEY,
  label_pt  text     NOT NULL,
  direction smallint NOT NULL CHECK (direction IN (1, -1)),
  kind      text     NOT NULL CHECK (kind IN ('per90', 'rate', 'rating'))
);
INSERT INTO mart.metric_def VALUES
  ('rating',          'Nota média',                         1, 'rating'),
  ('goals90',         'Gols /90',                           1, 'per90'),
  ('np_goals90',      'Gols sem pênalti /90',               1, 'per90'),
  ('assists90',       'Assistências /90',                   1, 'per90'),
  ('ga90',            'Gols + assistências /90',            1, 'per90'),
  ('shots90',         'Finalizações /90',                   1, 'per90'),
  ('shots_on90',      'Finalizações no gol /90',            1, 'per90'),
  ('shot_on_pct',     'Finalizações no gol (%)',            1, 'rate'),
  ('conversion',      'Conversão (gols ÷ finalizações)',    1, 'rate'),
  ('key_passes90',    'Passes decisivos /90',               1, 'per90'),
  ('passes90',        'Passes /90',                         1, 'per90'),
  ('tackles90',       'Desarmes /90',                       1, 'per90'),
  ('interceptions90', 'Interceptações /90',                 1, 'per90'),
  ('blocks90',        'Bloqueios /90',                      1, 'per90'),
  ('recoveries90',    'Desarmes + interceptações /90',      1, 'per90'),
  ('duels_won90',     'Duelos ganhos /90',                  1, 'per90'),
  ('duel_pct',        'Duelos ganhos (%)',                  1, 'rate'),
  ('dribbles90',      'Dribles certos /90',                 1, 'per90'),
  ('dribble_pct',     'Dribles certos (%)',                 1, 'rate'),
  ('dribbled_past90', 'Vezes driblado /90',                -1, 'per90'),
  ('fouls_drawn90',   'Faltas sofridas /90',                1, 'per90'),
  ('fouls_committed90','Faltas cometidas /90',             -1, 'per90'),
  ('cards90',         'Cartões /90 (vermelho vale 2)',     -1, 'per90'),
  ('saves90',         'Defesas /90',                        1, 'per90'),
  ('conceded90',      'Gols sofridos /90',                 -1, 'per90'),
  ('save_pct',        'Defesas ÷ chutes no gol (%)',        1, 'rate');

-- Um jogador por competição e temporada, somando os times (troca no meio do campeonato).
CREATE VIEW mart.player_season AS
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
  -- nota média ponderada pelos minutos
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

-- Grupo de comparação: o perfil marcado à mão vence; senão, a posição da fonte.
CREATE VIEW mart.player_group AS
SELECT ps.player_id, ps.competition_id, ps.season,
       COALESCE(pr.profile,
         CASE ps.position WHEN 'Goalkeeper' THEN 'GK' WHEN 'Defender' THEN 'DEF'
                          WHEN 'Midfielder' THEN 'MID' WHEN 'Attacker' THEN 'ATT' ELSE 'UNK' END) AS position_group,
       pr.profile IS NOT NULL AS group_is_manual
FROM mart.player_season ps
LEFT JOIN core.player_role pr ON pr.player_id = ps.player_id AND pr.season = ps.season;

-- Métricas em formato longo: uma linha por jogador × métrica. Taxa com poucas tentativas fica NULL.
CREATE VIEW mart.player_metric AS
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

-- Percentil (0–100) dentro do grupo de comparação: mesma competição, temporada e grupo de posição,
-- só quem passou do mínimo de minutos. Para métrica "menos é melhor" o percentil é invertido.
CREATE VIEW mart.player_percentile AS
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

-- Nível da competição e skills por jogador.
--
-- Força da liga: fator que leva a produção de cada liga para a escala da referência (Série A = 1,00).
-- Fica por id externo da fonte, porque o id interno da competição só nasce na carga. Ajuste com UPDATE.
CREATE TABLE mart.competition_strength (
  source      text    NOT NULL,
  external_id text    NOT NULL,
  strength    numeric NOT NULL CHECK (strength > 0 AND strength <= 2),
  rating      numeric,                -- rating público da liga (0–100), quando houver
  note        text,
  PRIMARY KEY (source, external_id)
);
INSERT INTO mart.competition_strength (source, external_id, strength, rating, note) VALUES
  ('api_football', '71', 1.00, 80.1, 'Referência. Opta Power Rankings (ago/2026): 80,1 pontos.'),
  ('api_football', '72', 0.85, NULL, 'Estimativa: a Opta não publica rating da Série B. Ajuste com UPDATE quando tiver uma fonte.');

CREATE VIEW mart.competition_level AS
SELECT c.competition_id, c.name, c.country,
       COALESCE(cs.strength, 1.0) AS strength, cs.rating, cs.note, cs.strength IS NULL AS is_default
FROM core.competition c
LEFT JOIN LATERAL (
  SELECT s.* FROM core.external_id x
  JOIN mart.competition_strength s ON s.source = x.source AND s.external_id = x.external_id
  WHERE x.entity = 'competition' AND x.internal_id = c.competition_id
  LIMIT 1
) cs ON true;

-- Métrica ajustada pela força da liga e percentil num grupo único com todas as ligas da temporada
-- (mesma posição, mínimo de minutos). Assim um jogador da Série B é comparado na escala da Série A.
--   por 90:  mais é melhor -> valor × força;      menos é melhor -> valor ÷ força
--   taxas:   o mesmo com a raiz da força (uma taxa muda menos que o volume entre divisões)
--   nota:    6 + (nota − 6) × força
CREATE VIEW mart.player_metric_adj AS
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

-- Skills: grupos de métricas com peso. applies: 'field' (linha), 'gk' (goleiro) ou 'all'.
CREATE TABLE mart.skill_def (
  skill    text PRIMARY KEY,
  label_pt text NOT NULL,
  applies  text NOT NULL CHECK (applies IN ('field', 'gk', 'all')),
  sort     int  NOT NULL
);
INSERT INTO mart.skill_def VALUES
  ('finalizacao', 'Finalização',  'field', 1),
  ('criacao',     'Criação',      'field', 2),
  ('passe',       'Passe',        'all',   3),
  ('drible',      'Drible',       'field', 4),
  ('defesa',      'Defesa',       'field', 5),
  ('duelos',      'Duelos',       'field', 6),
  ('disciplina',  'Disciplina',   'field', 7),
  ('gk_defesas',  'Defesas',      'gk',    8),
  ('gk_vazado',   'Gols evitados','gk',    9);

CREATE TABLE mart.skill_metric (
  skill  text    NOT NULL REFERENCES mart.skill_def,
  metric text    NOT NULL REFERENCES mart.metric_def,
  weight numeric NOT NULL CHECK (weight > 0),
  PRIMARY KEY (skill, metric)
);
INSERT INTO mart.skill_metric VALUES
  ('finalizacao', 'np_goals90', 2), ('finalizacao', 'shots_on90', 1), ('finalizacao', 'conversion', 1), ('finalizacao', 'shot_on_pct', 0.5),
  ('criacao', 'key_passes90', 2), ('criacao', 'assists90', 1.5),
  ('passe', 'passes90', 1),
  ('drible', 'dribbles90', 1.5), ('drible', 'dribble_pct', 1), ('drible', 'fouls_drawn90', 0.5),
  ('defesa', 'tackles90', 1), ('defesa', 'interceptions90', 1.5), ('defesa', 'blocks90', 1), ('defesa', 'dribbled_past90', 1),
  ('duelos', 'duels_won90', 1), ('duelos', 'duel_pct', 1.5),
  ('disciplina', 'fouls_committed90', 1), ('disciplina', 'cards90', 1),
  ('gk_defesas', 'save_pct', 2), ('gk_defesas', 'saves90', 1),
  ('gk_vazado', 'conceded90', 1);

-- Nível de cada skill (0–100): média ponderada dos percentis das métricas da skill.
--   own_level: percentil dentro da própria liga;  adj_level: percentil ajustado à dificuldade (escala da referência).
CREATE VIEW mart.player_skill AS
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

-- player_card ganha altura, peso e o nível da liga (colunas novas só no fim, como o CREATE OR REPLACE exige).
CREATE OR REPLACE VIEW mart.player_card AS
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

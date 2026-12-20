-- Score por perfil (0–100): média ponderada dos percentis das métricas do perfil.
-- O grupo de comparação de cada jogador (mart.player_group) decide o perfil: os 4 grupos da API
-- (GK/DEF/MID/ATT) ou o perfil marcado à mão em core.player_role (gk, cb, fb, dm, b2b, am, w, st).
-- Mude os pesos com UPDATE/INSERT em mart.profile_weight, sem migration.

CREATE TABLE mart.profile_weight (
  profile text    NOT NULL,
  metric  text    NOT NULL REFERENCES mart.metric_def,
  weight  numeric NOT NULL CHECK (weight > 0),
  PRIMARY KEY (profile, metric)
);

INSERT INTO mart.profile_weight (profile, metric, weight) VALUES
  -- grupos da API
  ('GK',  'save_pct', 3), ('GK', 'conceded90', 2), ('GK', 'saves90', 1.5), ('GK', 'rating', 1.5),
  ('DEF', 'tackles90', 1), ('DEF', 'interceptions90', 1.5), ('DEF', 'blocks90', 1), ('DEF', 'duel_pct', 1.5),
  ('DEF', 'duels_won90', 1), ('DEF', 'dribbled_past90', 1), ('DEF', 'fouls_committed90', 0.5), ('DEF', 'passes90', 0.8),
  ('DEF', 'key_passes90', 0.5), ('DEF', 'rating', 1),
  ('MID', 'recoveries90', 1.2), ('MID', 'duel_pct', 1), ('MID', 'passes90', 1), ('MID', 'key_passes90', 1.2),
  ('MID', 'ga90', 1), ('MID', 'dribbles90', 0.6), ('MID', 'shots90', 0.5), ('MID', 'fouls_committed90', 0.4), ('MID', 'rating', 1),
  ('ATT', 'np_goals90', 2), ('ATT', 'shots_on90', 1), ('ATT', 'conversion', 1), ('ATT', 'assists90', 1),
  ('ATT', 'key_passes90', 0.8), ('ATT', 'dribbles90', 0.8), ('ATT', 'duels_won90', 0.5), ('ATT', 'rating', 1),
  -- perfis marcados à mão
  ('gk',  'save_pct', 3), ('gk', 'conceded90', 2), ('gk', 'saves90', 1.5), ('gk', 'rating', 1.5),
  ('cb',  'interceptions90', 1.5), ('cb', 'blocks90', 1.2), ('cb', 'duel_pct', 1.5), ('cb', 'duels_won90', 1.2),
  ('cb', 'tackles90', 1), ('cb', 'dribbled_past90', 1), ('cb', 'passes90', 0.8), ('cb', 'rating', 1),
  ('fb',  'tackles90', 1), ('fb', 'interceptions90', 1), ('fb', 'dribbled_past90', 1), ('fb', 'key_passes90', 1.2),
  ('fb', 'assists90', 1), ('fb', 'dribbles90', 0.8), ('fb', 'passes90', 0.8), ('fb', 'rating', 1),
  ('dm',  'recoveries90', 1.5), ('dm', 'interceptions90', 1.2), ('dm', 'duel_pct', 1.2), ('dm', 'passes90', 1.2),
  ('dm', 'dribbled_past90', 1), ('dm', 'fouls_committed90', 0.5), ('dm', 'rating', 1),
  ('b2b', 'recoveries90', 1.2), ('b2b', 'duels_won90', 1), ('b2b', 'passes90', 1), ('b2b', 'key_passes90', 1),
  ('b2b', 'ga90', 1.2), ('b2b', 'shots90', 0.6), ('b2b', 'dribbles90', 0.6), ('b2b', 'rating', 1),
  ('am',  'key_passes90', 1.5), ('am', 'assists90', 1.2), ('am', 'np_goals90', 1), ('am', 'dribbles90', 1),
  ('am', 'passes90', 0.8), ('am', 'shots_on90', 0.6), ('am', 'fouls_drawn90', 0.5), ('am', 'rating', 1),
  ('w',   'dribbles90', 1.2), ('w', 'dribble_pct', 0.8), ('w', 'key_passes90', 1), ('w', 'assists90', 1),
  ('w', 'np_goals90', 1.2), ('w', 'shots_on90', 0.8), ('w', 'fouls_drawn90', 0.5), ('w', 'rating', 1),
  ('st',  'np_goals90', 2), ('st', 'shots_on90', 1), ('st', 'conversion', 1), ('st', 'assists90', 0.8),
  ('st', 'duels_won90', 0.6), ('st', 'dribbles90', 0.5), ('st', 'rating', 1);

-- Score só para quem está no grupo de comparação e tem pelo menos metade do peso do perfil com dado.
CREATE VIEW mart.player_score AS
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

-- Uma linha por jogador, pronta para a página: identidade, time, minutos, score e custo mais recente.
CREATE VIEW mart.player_card AS
SELECT ps.player_id, ps.competition_id, ps.season,
       c.name AS competition, p.name, p.nationality, p.birth_date,
       date_part('year', age(current_date, p.birth_date))::int AS age,
       p.photo_url, t.name AS team, ps.teams, ps.position, g.position_group, g.group_is_manual,
       ps.appearances, ps.minutes, round(ps.rating, 2) AS rating,
       sc.score, sc.coverage,
       wg.annual_gross AS wage_annual, wg.currency AS wage_currency, wg.verified AS wage_verified,
       mv.value AS market_value, mv.currency AS market_value_currency
FROM mart.player_season ps
JOIN core.player p USING (player_id)
JOIN core.competition c USING (competition_id)
JOIN core.team t ON t.team_id = ps.main_team_id
JOIN mart.player_group g USING (player_id, competition_id, season)
LEFT JOIN mart.player_score sc USING (player_id, competition_id, season)
LEFT JOIN LATERAL (SELECT annual_gross, currency, verified FROM core.player_wage w
                   WHERE w.player_id = ps.player_id AND w.season = ps.season
                   ORDER BY w.verified DESC, w.as_of DESC LIMIT 1) wg ON true
LEFT JOIN LATERAL (SELECT value, currency FROM core.player_market_value v
                   WHERE v.player_id = ps.player_id ORDER BY v.as_of DESC LIMIT 1) mv ON true;

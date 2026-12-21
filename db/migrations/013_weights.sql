-- Pesos do score validados contra resultado.
--
-- Até aqui os pesos de cada métrica na função eram escolha manual. Agora:
--   * a "nota" da API sai do score: a conta dela não é pública e repete métricas que já estão lá;
--   * os pesos são ajustados por código (weights.py) para o score médio do elenco acompanhar o saldo de gols
--     por jogo do time (padronizado dentro da liga e temporada), misturados com os manuais;
--   * mart.score_validation guarda a prova: correlação entre score do time e saldo de gols numa temporada
--     que não entrou no ajuste, para os pesos manuais, os ajustados e a nota da API sozinha.

ALTER TABLE core.fixture ADD COLUMN home_goals int, ADD COLUMN away_goals int;

ALTER TABLE mart.profile_weight ADD COLUMN weight_prior numeric, ADD COLUMN weight_fit numeric;
UPDATE mart.profile_weight SET weight_prior = weight;
DELETE FROM mart.profile_weight WHERE metric = 'rating';

INSERT INTO etl.setting (key, value, note) VALUES
  ('weights_prior_share', '0.5', 'quanto dos pesos manuais fica no peso final (o resto vem do ajuste contra resultado)'),
  ('weights_min_teams',   '200', 'times-temporada mínimos para ajustar os pesos')
ON CONFLICT (key) DO NOTHING;

-- resultado de cada time na competição e temporada
CREATE MATERIALIZED VIEW mart.team_season_result AS
WITH g AS (
  SELECT competition_id, season, home_team_id AS team_id, home_goals AS gf, away_goals AS ga
  FROM core.fixture WHERE status IN ('FT', 'AET', 'PEN') AND home_goals IS NOT NULL
  UNION ALL
  SELECT competition_id, season, away_team_id, away_goals, home_goals
  FROM core.fixture WHERE status IN ('FT', 'AET', 'PEN') AND home_goals IS NOT NULL
)
SELECT team_id, competition_id, season, count(*) AS games, sum(gf) AS gf, sum(ga) AS ga,
       sum(CASE WHEN gf > ga THEN 3 WHEN gf = ga THEN 1 ELSE 0 END) AS points,
       round((sum(gf) - sum(ga))::numeric / count(*), 3) AS gd_per_game
FROM g GROUP BY 1, 2, 3;
CREATE UNIQUE INDEX ON mart.team_season_result (team_id, competition_id, season);

CREATE TABLE mart.score_validation (
  variant       text PRIMARY KEY,           -- manual_com_nota | manual | ajustado | nota_api
  label         text NOT NULL,
  train_seasons text,
  test_season   int,
  teams         int,
  corr          numeric(5, 3),              -- correlação de Pearson (score do time × saldo de gols por jogo)
  computed_at   timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION mart.refresh() RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  REFRESH MATERIALIZED VIEW mart.team_possession;
  REFRESH MATERIALIZED VIEW mart.team_season_result;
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

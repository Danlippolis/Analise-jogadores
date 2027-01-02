-- Faixa de incerteza do score e do nível, diagnóstico da régua mundo e componente de construção desligado.
-- γ não é alterado aqui.

CREATE TABLE IF NOT EXISTS mart.player_uncertainty (
  player_id        int  NOT NULL,
  competition_id   int  NOT NULL,
  season           int  NOT NULL,
  role             text NOT NULL DEFAULT '',  -- '' = score da temporada; senão, nível naquela função
  season_hw        real,   -- meia-largura de 80% do desempenho na liga
  season_hw_world  real,   -- a mesma, na régua mundo, com a incerteza de γ e do prior
  level_hw         real,
  level_hw_world   real,
  PRIMARY KEY (player_id, competition_id, season, role)
);

INSERT INTO etl.setting (key, value, note) VALUES
  ('build_up_weight', '0', '0 = componente de construção desligado; > 0 só vale se a avaliação passar'),
  ('uncertainty_fit', '{}', 'faixa de 80% do score e do nível'),
  ('regua_mundo', '{}', 'diagnóstico anual da régua mundo; não altera γ'),
  ('build_up_fit', '{}', 'avaliação do componente de construção')
ON CONFLICT (key) DO NOTHING;

-- Jogo a jogo e teste de previsão.
--
-- core.player_match_stats: as estatísticas de cada jogador em cada partida, que vêm na mesma chamada
-- /fixtures?ids= das escalações (antes eram descartadas). Dão forma recente, regularidade, casa × fora,
-- contra os de cima × de baixo, e uma medição melhor de quanto de cada métrica é sorte (metade dos jogos
-- contra a outra metade, em shrink.py).
-- core.fixture_goal: o minuto de cada gol, para o saldo de gols com o jogador em campo.
-- mart.predictive_check: o score de um ano prevê o do ano seguinte? E o resultado do time? (predict.py)

ALTER TABLE core.fixture
  ADD COLUMN match_stats_attempts  int NOT NULL DEFAULT 0,
  ADD COLUMN match_stats_loaded_at timestamptz;

CREATE TABLE core.player_match_stats (
  fixture_id      int      NOT NULL REFERENCES core.fixture,
  player_id       int      NOT NULL REFERENCES core.player,
  team_id         int      NOT NULL REFERENCES core.team,
  minutes         smallint,
  rating          real,
  substitute      boolean,
  captain         boolean,
  goals           smallint, assists smallint, conceded smallint, saves smallint,
  shots           smallint, shots_on smallint,
  passes          smallint, key_passes smallint,
  tackles         smallint, blocks smallint, interceptions smallint,
  duels           smallint, duels_won smallint,
  dribbles        smallint, dribbles_won smallint,
  fouls_drawn     smallint, fouls_committed smallint,
  yellow          smallint, red smallint,
  pen_scored      smallint,
  PRIMARY KEY (fixture_id, player_id)
);
CREATE INDEX ON core.player_match_stats (player_id);

CREATE TABLE core.fixture_goal (
  fixture_id int      NOT NULL REFERENCES core.fixture,
  seq        smallint NOT NULL,          -- ordem do gol na partida
  minute     smallint,
  extra      smallint,                   -- acréscimos
  team_id    int REFERENCES core.team,   -- o time do evento, como a API manda
  own_goal   boolean NOT NULL DEFAULT false,
  penalty    boolean NOT NULL DEFAULT false,
  PRIMARY KEY (fixture_id, seq)
);

ALTER TABLE mart.metric_shrink ADD COLUMN method text NOT NULL DEFAULT 'poisson'
  CHECK (method IN ('poisson', 'split_half'));

CREATE TABLE mart.predictive_check (
  check_key      text PRIMARY KEY,
  label          text NOT NULL,
  n              int,
  value          numeric,
  baseline       numeric,
  baseline_label text,
  extra          jsonb,
  computed_at    timestamptz NOT NULL DEFAULT now()
);

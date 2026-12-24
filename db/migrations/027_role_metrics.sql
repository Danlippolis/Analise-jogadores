-- Métricas e skills de cada bloco do score por função (roles_split.py), para o perfil mostrar a tabela de
-- métricas e o radar de skills por função e combinados (média dos blocos pesada pelos minutos). Só para as
-- temporadas que têm score combinado (mart.player_role_blend).

CREATE TABLE mart.player_role_metric (
  player_id          int     NOT NULL,
  competition_id     int     NOT NULL,
  season             int     NOT NULL,
  role               text    NOT NULL,
  metric             text    NOT NULL,
  value              float8,               -- número real do bloco (jogo a jogo; sem jogo a jogo, o da temporada)
  percentile         numeric(4, 1),        -- contra os da função do bloco na liga
  percentile_adj     numeric(4, 1),        -- no mundo
  percentile_country numeric(4, 1),        -- no país
  PRIMARY KEY (player_id, competition_id, season, role, metric)
);

CREATE TABLE mart.player_role_skill (
  player_id      int     NOT NULL,
  competition_id int     NOT NULL,
  season         int     NOT NULL,
  role           text    NOT NULL,
  skill          text    NOT NULL,
  own_level      numeric(4, 1),
  adj_level      numeric(4, 1),
  country_level  numeric(4, 1),
  PRIMARY KEY (player_id, competition_id, season, role, skill)
);

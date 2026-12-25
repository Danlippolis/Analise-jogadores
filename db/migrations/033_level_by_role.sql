-- Nível por função: quem jogou em mais de uma função na temporada tem um nível em cada (level.py). A tabela é
-- refeita a cada recálculo do mart.
DROP TABLE mart.player_level;
CREATE TABLE mart.player_level (
  player_id      int      NOT NULL,
  competition_id int      NOT NULL,
  season         int      NOT NULL,
  role           text     NOT NULL,
  level          real     NOT NULL,   -- nível em σ do mundo (temporada × função)
  score          numeric(4, 1),       -- régua da liga, na função
  score_country  numeric(4, 1),
  score_adj      numeric(4, 1),       -- régua do mundo, na função
  seasons        smallint,            -- temporadas naquela função que entraram
  minutes_used   int,                 -- minutos naquela função nessas temporadas
  minutes_role   int,                 -- minutos naquela função nesta temporada
  weight_current real,
  sd_world       real,
  sd_league      real,
  sd_country     real,
  schedule       real,
  PRIMARY KEY (player_id, competition_id, season, role)
);

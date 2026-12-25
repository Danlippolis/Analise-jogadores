-- Nível do jogador (level.py): o score passa a medir o quanto ele é bom, não só a temporada. Junta as três últimas
-- temporadas (score mundo em desvios-padrão), desconta a força dos adversários enfrentados e a idade, e puxa para a
-- média da liga × função quando há poucos minutos. Vira score 0-100 nas réguas do mundo, da liga e do país.
CREATE TABLE mart.player_level (
  player_id      int      NOT NULL,
  competition_id int      NOT NULL,
  season         int      NOT NULL,
  level          real     NOT NULL,   -- nível em σ do mundo (temporada × função)
  score          numeric(4, 1),       -- régua da liga
  score_country  numeric(4, 1),
  score_adj      numeric(4, 1),       -- régua do mundo
  seasons        smallint,            -- temporadas que entraram
  minutes_used   int,
  weight_current real,                -- peso da temporada atual no nível (0 a 1)
  sd_world       real,                -- desvio do nível nas réguas (para o nível por função no site)
  sd_league      real,
  sd_country     real,
  schedule       real,                -- força média dos adversários menos a média da liga (z)
  PRIMARY KEY (player_id, competition_id, season)
);

-- Características de jogo (traits.py): o que o jogador faz muito mais que os da mesma função na temporada.
-- Campos novos da linha detalhada da PitchAPI (/matches/{id}/players). NULL = a partida não traz o campo.
ALTER TABLE core.player_match_detail
  ADD COLUMN offsides      smallint,
  ADD COLUMN touches_box   smallint,   -- toques na área adversária
  ADD COLUMN long_balls    smallint,   -- bolas longas certas
  ADD COLUMN line_breaking smallint,   -- passes que quebram linhas
  ADD COLUMN recoveries    smallint,
  ADD COLUMN sprints       smallint;

-- baixa de novo só as partidas que têm a estatística detalhada (a Série B não tem)
UPDATE core.pitch_match SET detail_status = NULL
WHERE fixture_id IN (SELECT fixture_id FROM core.player_match_detail);

CREATE TABLE mart.player_trait (
  player_id      int          NOT NULL REFERENCES core.player,
  competition_id int          NOT NULL REFERENCES core.competition,
  season         int          NOT NULL,
  trait          text         NOT NULL,
  pct            numeric(4,1) NOT NULL,   -- percentil do índice entre os da função na temporada, em todas as ligas
  evidence       jsonb        NOT NULL,   -- [[medida, valor dele, média da função], ...]
  PRIMARY KEY (player_id, competition_id, season, trait)
);

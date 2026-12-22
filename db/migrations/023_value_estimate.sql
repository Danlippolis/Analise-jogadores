-- Valor estimado de hoje para a temporada em andamento, quando o último valor oficial é antigo (value.py).
-- est_eur/est_date: estimativa e a data em que foi feita; official_eur/official_date: o valor oficial de
-- partida. Nessas linhas a razão (ratio) é calculada contra a estimativa.
ALTER TABLE mart.player_value
  ADD COLUMN est_eur       bigint,
  ADD COLUMN est_date      date,
  ADD COLUMN official_eur  bigint,
  ADD COLUMN official_date date;

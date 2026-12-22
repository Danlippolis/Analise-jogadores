-- Faixa provável do valor estimado (percentis 10 e 90 do modelo, alargados para cobrir 80% no teste).
ALTER TABLE mart.player_value
  ADD COLUMN est_lo_eur bigint,
  ADD COLUMN est_hi_eur bigint;

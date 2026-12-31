-- Diagnóstico do efeito de liga com grupo de controle.
-- Grava a proposta de γ; não altera league_shift_gamma. γ em uso continua ≥ 0.

INSERT INTO etl.setting (key, value, note) VALUES
  ('league_shift_gamma_hat', '{}', 'γ estimado com grupo de controle; proposta apenas, não substitui league_shift_gamma')
ON CONFLICT (key) DO NOTHING;

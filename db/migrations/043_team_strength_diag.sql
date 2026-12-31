-- Diagnóstico da força do time por temporada. Não altera score nem league_shift_gamma.

INSERT INTO etl.setting (key, value, note) VALUES
  ('team_strength_diag', '{}', 'diagnóstico da força do time por temporada; não altera score nem γ')
ON CONFLICT (key) DO NOTHING;

-- Diagnóstico do modelo conjunto. Não altera score nem league_shift_gamma.

INSERT INTO etl.setting (key, value, note) VALUES
  ('joint_model_diag', '{}', 'diagnóstico do modelo conjunto; não altera score nem γ')
ON CONFLICT (key) DO NOTHING;

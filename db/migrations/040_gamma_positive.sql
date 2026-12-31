-- γ do deslocamento do nível fica ≥ 0. O padrão provisório é 2 (segundo valor da tabela
-- de sensibilidade). Quem já tiver um γ negativo gravado volta para esse padrão.
-- O valor final será escolhido pelo Danilo.

INSERT INTO etl.setting (key, value, note) VALUES
  ('league_shift_gamma', '2', 'deslocamento do nível em σ por ln(prior Opta); γ ≥ 0, provisório até o Danilo escolher')
ON CONFLICT (key) DO UPDATE
  SET value = CASE WHEN etl.setting.value::float <= 0 THEN '2' ELSE etl.setting.value END,
      note = EXCLUDED.note;

DELETE FROM etl.setting WHERE key = 'league_shift_gamma_fixed';

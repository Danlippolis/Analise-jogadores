-- Força da liga ancorada no Opta Power Rankings (009_league_levels.sql).
-- O λ baixo achatava o prior e a Série B ficava perto de 1,0. A força usada passa a ficar
-- a ± league_prior_band do prior; o prior pesa pelo menos movers_prior_min_share na mistura;
-- o viés de quem troca de liga é descontado do θ medido (calibrate.py).
-- rho_max limita o peso das outras funções no nível (level.py).

INSERT INTO etl.setting (key, value, note) VALUES
  ('league_prior_band', '0.05', 'faixa relativa em torno do prior Opta para a força usada no score (±5%)'),
  ('movers_prior_min_share', '0.5', 'peso mínimo do prior Opta na mistura com o nível medido'),
  ('rho_max', '0.5', 'teto do peso, no nível de uma função, do que o jogador fez em outra')
ON CONFLICT (key) DO NOTHING;

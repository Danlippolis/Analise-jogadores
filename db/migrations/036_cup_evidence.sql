-- Copa nacional no nível do jogador (cup.py): jogos e minutos de copa que contaram e quanto mudaram o nível.
ALTER TABLE mart.player_level
  ADD COLUMN cup_matches smallint NOT NULL DEFAULT 0,
  ADD COLUMN cup_minutes int      NOT NULL DEFAULT 0,
  ADD COLUMN cup_effect  real     NOT NULL DEFAULT 0;   -- nível com a copa menos nível sem ela, em σ

INSERT INTO etl.setting (key, value, note) VALUES
  ('cup_weight_fixed', '-1', 'peso do minuto de copa no nível: -1 = o que os dados escolherem; 0 a 1 fixa à mão (0, 0.25, 0.5, 0.75 ou 1)')
ON CONFLICT (key) DO NOTHING;

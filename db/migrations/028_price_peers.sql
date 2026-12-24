-- Produção pelo preço (value.py): em vez de dividir o valor pela produção pelo valor de mercado (razão que pune
-- quem é caro, porque dentro da liga o score explica pouco do preço), compara o score do jogador com o de quem
-- custa parecido. Vizinhos: mesma competição e função, todas as temporadas carregadas, perto no ln(valor) e na
-- idade; regressão local (score contra ln(valor) e idade) dá o score esperado no preço dele, e o percentil é o
-- do resíduo dele entre os resíduos dos vizinhos. Pelo valor pago na contratação (buy_*), o mesmo com o valor
-- pago no lugar do valor de mercado.
ALTER TABLE mart.player_value
  ADD COLUMN price_pct      real,
  ADD COLUMN price_expected real,
  ADD COLUMN price_peers    int,
  ADD COLUMN buy_pct        real,
  ADD COLUMN buy_expected   real;

INSERT INTO etl.setting (key, value, note) VALUES
  ('price_peer_k', '60', 'vizinhos de preço e idade na produção pelo preço (value.py)'),
  ('style_drop', '', 'métricas de estilo tiradas do score, por função (weights.py; calculado, não editar)')
ON CONFLICT (key) DO NOTHING;

-- o teste de estilo (weights.py) pode zerar o peso de uma métrica; o peso manual fica guardado para voltar
UPDATE mart.profile_weight SET weight_prior = weight WHERE weight_prior IS NULL;
ALTER TABLE mart.profile_weight DROP CONSTRAINT IF EXISTS profile_weight_weight_check;
ALTER TABLE mart.profile_weight ADD CONSTRAINT profile_weight_weight_check CHECK (weight >= 0);

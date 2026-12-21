-- Volante: sai o perfil quase só defensivo (62% defesa, 0% criação) e entra um equilibrado,
-- ~50% defesa, ~40% construção e ~10% disciplina. Os pesos abaixo são os manuais (weight_prior);
-- o ajuste contra resultado (weights.py) roda de novo na carga e mistura os dois, agora com as métricas
-- de construção disponíveis para ele pesar.
--
-- "Vezes driblado" sai de todos os perfis e skills: a API não preenche esse número nas estatísticas da
-- temporada (zero jogadores com o dado), então ele só ocupava lugar.

DELETE FROM mart.profile_weight WHERE metric = 'dribbled_past90';
DELETE FROM mart.skill_metric WHERE metric = 'dribbled_past90';

INSERT INTO mart.profile_weight (profile, metric, weight, weight_prior, weight_fit) VALUES
  ('dm', 'recoveries90',      1.4, 1.4, NULL),   -- defesa
  ('dm', 'interceptions90',   1.0, 1.0, NULL),
  ('dm', 'duel_pct',          1.0, 1.0, NULL),
  ('dm', 'passes90',          1.2, 1.2, NULL),   -- construção
  ('dm', 'key_passes90',      1.0, 1.0, NULL),
  ('dm', 'assists90',         0.5, 0.5, NULL),
  ('dm', 'dribbles90',        0.4, 0.4, NULL),   -- conduzir sob pressão
  ('dm', 'fouls_drawn90',     0.4, 0.4, NULL),   -- segurar a bola
  ('dm', 'fouls_committed90', 0.5, 0.5, NULL)    -- disciplina
ON CONFLICT (profile, metric) DO UPDATE
  SET weight = EXCLUDED.weight, weight_prior = EXCLUDED.weight_prior, weight_fit = NULL;

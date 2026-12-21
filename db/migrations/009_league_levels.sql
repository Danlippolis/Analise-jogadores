-- Nível das ligas a partir do Opta Power Rankings (média dos ratings dos times da liga, escala 0–100),
-- atualização de julho/2026 (divulgada pela DataFut). Nível = rating da liga ÷ rating do Brasileirão.
-- É uma convenção simples (proporção dos ratings); troque os números com UPDATE quando houver nova atualização.
INSERT INTO mart.competition_strength (source, external_id, strength, rating, note) VALUES
  ('api_football', '71', 1.000, 84.8, 'Referência. Opta Power Rankings (jul/2026): média 84,8.'),
  ('api_football', '72', 0.853, 72.3, 'Opta Power Rankings (jul/2026): média 72,3; nível = 72,3 ÷ 84,8.'),
  ('api_football', '39', 1.098, 93.1, 'Opta Power Rankings (jul/2026): média 93,1; nível = 93,1 ÷ 84,8.')
ON CONFLICT (source, external_id) DO UPDATE
  SET strength = EXCLUDED.strength, rating = EXCLUDED.rating, note = EXCLUDED.note;

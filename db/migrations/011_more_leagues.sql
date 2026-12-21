-- La Liga, Serie A (Itália) e Ligue 1, pela mesma régua da 009: média do Opta Power Rankings (jul/2026)
-- dividida pela do Brasileirão (84,8).
INSERT INTO mart.competition_strength (source, external_id, strength, rating, note) VALUES
  ('api_football', '140', 1.031, 87.4, 'Opta Power Rankings (jul/2026): média 87,4; nível = 87,4 ÷ 84,8.'),
  ('api_football', '135', 1.029, 87.3, 'Opta Power Rankings (jul/2026): média 87,3; nível = 87,3 ÷ 84,8.'),
  ('api_football', '61',  1.021, 86.6, 'Opta Power Rankings (jul/2026): média 86,6; nível = 86,6 ÷ 84,8.')
ON CONFLICT (source, external_id) DO UPDATE
  SET strength = EXCLUDED.strength, rating = EXCLUDED.rating, note = EXCLUDED.note;

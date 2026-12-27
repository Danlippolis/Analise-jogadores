-- Sondagem (workflow probe, "tracos"): o que está preenchido para as características de jogo, por liga e temporada.
\echo impedimentos no raw da API-Football
WITH it AS (
  SELECT DISTINCT ON (it -> 'fixture' ->> 'id') it -> 'fixture' ->> 'id' AS fx, it -> 'league' ->> 'id' AS lg, it -> 'league' ->> 'season' AS se, it -> 'players' AS pl
  FROM raw.api_response r CROSS JOIN LATERAL jsonb_array_elements(r.payload -> 'response') it
  WHERE r.source = 'api_football' AND r.endpoint = 'fixtures' AND r.params ? 'ids'
  ORDER BY 1, r.fetched_at DESC)
SELECT lg, se, count(DISTINCT fx) AS jogos, count(e) AS linhas, count(e -> 'statistics' -> 0 ->> 'offsides') AS com_valor,
       round(sum((e -> 'statistics' -> 0 ->> 'offsides')::int)::numeric / count(DISTINCT fx), 2) AS por_jogo
FROM it LEFT JOIN LATERAL jsonb_array_elements(pl) t ON true LEFT JOIN LATERAL jsonb_array_elements(t -> 'players') e ON true
GROUP BY 1, 2 ORDER BY 1, 2;
\echo PitchAPI advanced por jogo
SELECT c.name, c.country, f.season, count(DISTINCT fixture_id) AS jogos,
       round(sum(crosses)::numeric / count(DISTINCT fixture_id), 1) AS cruz, round(sum(through_balls)::numeric / count(DISTINCT fixture_id), 1) AS enfiadas,
       round(sum(carries_box)::numeric / count(DISTINCT fixture_id), 1) AS cond_area, round(sum(take_ons)::numeric / count(DISTINCT fixture_id), 1) AS dribles,
       round(sum(gk_launches)::numeric / count(DISTINCT fixture_id), 1) AS gk_longas, round(sum(gk_distributions)::numeric / count(DISTINCT fixture_id), 1) AS gk_dist
FROM core.player_match_advanced a JOIN core.fixture f USING (fixture_id) JOIN core.competition c USING (competition_id) GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;
\echo finalizacoes por jogo
SELECT c.name, c.country, f.season, count(DISTINCT fixture_id) AS jogos, round(count(*)::numeric / count(DISTINCT fixture_id), 1) AS chutes,
       round(100.0 * avg((shot_type = 'Header')::int), 1) AS pct_cabeca, round(100.0 * avg((NOT inside_box)::int), 1) AS pct_fora, round(100.0 * avg((situation = 'FastBreak')::int), 1) AS pct_contra
FROM core.match_shot s JOIN core.fixture f USING (fixture_id) JOIN core.competition c USING (competition_id) GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;
\echo campos do advanced_players no raw
SELECT g.key AS grupo, string_agg(DISTINCT k.key, ' ') AS campos
FROM (SELECT payload FROM raw.api_response WHERE source = 'pitchapi' AND endpoint = 'advanced_players' ORDER BY fetched_at DESC LIMIT 5) r
CROSS JOIN LATERAL jsonb_array_elements(r.payload -> 'players') p CROSS JOIN LATERAL jsonb_each(p) g
CROSS JOIN LATERAL jsonb_each(CASE WHEN jsonb_typeof(g.value) = 'object' THEN g.value ELSE '{}' END) k GROUP BY 1;

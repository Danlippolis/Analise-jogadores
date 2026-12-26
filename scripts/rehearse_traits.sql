-- Ensaio (workflow probe): cobertura, repetição e exemplos das características de jogo (traits.py).
\echo repeticao de um ano para o outro
SELECT t.key AS traco, t.value->>'pares' AS pares, t.value->>'corr' AS corr, t.value->>'mantem_pct' AS mantem_pct, t.value->>'publica' AS publica
FROM etl.setting s CROSS JOIN LATERAL jsonb_each(s.value::jsonb) t WHERE s.key = 'trait_test' ORDER BY (t.value->>'corr')::numeric DESC NULLS LAST;
\echo campos detalhados por jogo
SELECT c.name, c.country, f.season, count(DISTINCT fixture_id) AS jogos,
       round(sum(offsides)::numeric / count(DISTINCT fixture_id), 1) AS imped, round(sum(touches_box)::numeric / count(DISTINCT fixture_id), 1) AS toques_area,
       round(sum(long_balls)::numeric / count(DISTINCT fixture_id), 1) AS longas, round(sum(line_breaking)::numeric / count(DISTINCT fixture_id), 1) AS quebra_linha,
       round(sum(recoveries)::numeric / count(DISTINCT fixture_id), 1) AS recup, round(sum(sprints)::numeric / count(DISTINCT fixture_id), 1) AS sprints
FROM core.player_match_detail d JOIN core.fixture f USING (fixture_id) JOIN core.competition c USING (competition_id) GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;
\echo tracos por jogador (quem tem o minimo de minutos)
SELECT s.season, c.name, c.country, count(*) AS jogadores, round(avg(coalesce(t.n, 0)), 1) AS media, round(100.0 * avg((t.n IS NULL)::int)) AS pct_sem_traco
FROM mart.player_season s JOIN core.competition c USING (competition_id)
LEFT JOIN (SELECT player_id, competition_id, season, count(*) AS n FROM mart.player_trait GROUP BY 1, 2, 3) t USING (player_id, competition_id, season)
WHERE s.minutes >= (SELECT value::int FROM etl.setting WHERE key = 'min_minutes') GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;
\echo exemplos de 2026
SELECT trait, position_group AS funcao, string_agg(name, ', ' ORDER BY pct DESC) AS jogadores
FROM (SELECT t.trait, g.position_group, p.name, t.pct, row_number() OVER (PARTITION BY t.trait, g.position_group ORDER BY t.pct DESC, s.minutes DESC) AS rn
      FROM mart.player_trait t JOIN mart.player_group g USING (player_id, competition_id, season)
      JOIN mart.player_season s USING (player_id, competition_id, season) JOIN core.player p USING (player_id)
      WHERE t.season = 2026 AND s.minutes >= 900) x WHERE rn <= 5 GROUP BY 1, 2 ORDER BY 1, 2;

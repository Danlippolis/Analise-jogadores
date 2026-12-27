-- Ensaio da copa (workflow probe): cobertura, o que tinha que ficar igual e o que mudou no nível.
\echo cobertura: jogos de copa por temporada e com estatistica de jogador
SELECT f.season, count(*) AS jogos, count(*) FILTER (WHERE f.status IN ('FT', 'AET', 'PEN')) AS encerrados,
       count(*) FILTER (WHERE s.n >= 11) AS com_estatistica, min(f.kickoff)::date AS primeiro, max(f.kickoff)::date AS ultimo
FROM core.fixture f JOIN core.competition c USING (competition_id)
LEFT JOIN (SELECT fixture_id, count(passes) AS n FROM core.player_match_stats GROUP BY 1) s USING (fixture_id)
WHERE c.kind = 'Cup' GROUP BY 1 ORDER BY 1;
\echo cobertura por fase
SELECT f.season, f.round, count(*) AS jogos, count(*) FILTER (WHERE s.n >= 11) AS com_estatistica
FROM core.fixture f JOIN core.competition c USING (competition_id)
LEFT JOIN (SELECT fixture_id, count(passes) AS n FROM core.player_match_stats GROUP BY 1) s USING (fixture_id)
WHERE c.kind = 'Cup' GROUP BY 1, 2 ORDER BY 1, min(f.kickoff);
\echo tinha que ser zero: linhas que mudaram na temporada, nas funcoes, nos pesos e na forca das ligas
SELECT 'temporada e ranking' AS o_que, (SELECT count(*) FROM ensaio.card) AS linhas, count(*) AS mudaram FROM (
  (SELECT * FROM ensaio.card EXCEPT SELECT player_id, competition_id, season, position_group, minutes, score, score_adj, score_country, reliability FROM mart.player_card)
  UNION ALL (SELECT player_id, competition_id, season, position_group, minutes, score, score_adj, score_country, reliability FROM mart.player_card EXCEPT SELECT * FROM ensaio.card)) x
UNION ALL SELECT 'score por funcao', (SELECT count(*) FROM ensaio.role_score), count(*) FROM (
  SELECT * FROM ensaio.role_score EXCEPT SELECT player_id, competition_id, season, role, minutes, score, score_adj, score_country FROM mart.player_role_score) x
UNION ALL SELECT 'pesos', (SELECT count(*) FROM ensaio.peso), count(*) FROM (SELECT * FROM ensaio.peso EXCEPT SELECT profile, metric, weight FROM mart.profile_weight) x
UNION ALL SELECT 'forca das ligas', (SELECT count(*) FROM ensaio.forca), count(*) FROM (
  SELECT * FROM ensaio.forca EXCEPT SELECT l.competition_id, l.strength FROM mart.competition_level l) x
UNION ALL SELECT 'nivel de quem nao jogou copa', count(*), count(*) FILTER (WHERE n.level <> o.level OR n.score_adj <> o.score_adj)
FROM mart.player_level n JOIN ensaio.nivel o USING (player_id, competition_id, season, role) WHERE n.cup_minutes = 0;
\echo ajuste do nivel: antes e depois
SELECT 'antes' AS quando, v->'check' AS checagem, NULL::jsonb AS copa FROM ensaio.fit
UNION ALL SELECT 'depois', value::jsonb->'check', value::jsonb->'cup' FROM etl.setting WHERE key = 'level_fit';
\echo nivel de quem jogou copa: mudanca em pontos por temporada (score mundo)
SELECT n.season, count(*) AS jogadores, round(avg(n.cup_minutes)) AS min_copa, round(avg(n.score_adj - o.score_adj), 2) AS media,
       round(avg(abs(n.score_adj - o.score_adj)), 2) AS media_abs,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY abs(n.score_adj - o.score_adj)) AS p95, max(abs(n.score_adj - o.score_adj)) AS maior
FROM mart.player_level n JOIN ensaio.nivel o USING (player_id, competition_id, season, role) WHERE n.cup_minutes > 0 GROUP BY 1 ORDER BY 1;
\echo quem mais mudou em 2026
SELECT p.name, c.name AS liga, n.role, n.minutes_role AS min_liga, n.cup_minutes AS min_copa, o.score_adj AS antes, n.score_adj AS depois
FROM mart.player_level n JOIN ensaio.nivel o USING (player_id, competition_id, season, role)
JOIN core.player p USING (player_id) JOIN core.competition c ON c.competition_id = n.competition_id
WHERE n.season = 2026 AND n.cup_minutes > 0 AND n.minutes_role >= 900 ORDER BY abs(n.score_adj - o.score_adj) DESC LIMIT 20;

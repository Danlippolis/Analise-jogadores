-- Sondagem (workflow probe): de onde vem o nível de um jogador e se o caso dele é comum. Uso: psql -v nome='Crystopher'
CREATE TEMP TABLE alvo AS SELECT DISTINCT player_id FROM mart.player_card WHERE name = :'nome';
\echo temporadas (score da temporada)
SELECT c.player_id AS id, c.season, c.competition AS liga, c.team, c.position_group AS funcao, c.role_starts AS titular, c.minutes AS min, c.rating AS nota,
       c.score, c.score_adj AS mundo, c.score_adj_base AS mundo_uma_funcao, c.reliability AS conf, c.birth_date
FROM mart.player_card c JOIN alvo USING (player_id) ORDER BY 1, 2;
\echo por funcao
SELECT r.season, r.role, r.minutes, r.matches, r.score, r.score_adj AS mundo FROM mart.player_role_score r JOIN alvo USING (player_id) ORDER BY 1, 3 DESC;
\echo nivel
SELECT l.season, l.role, round(l.level::numeric, 2) AS sigma, l.score AS liga, l.score_country AS pais, l.score_adj AS mundo, l.seasons, l.minutes_used, l.minutes_role,
       round(l.weight_current::numeric, 2) AS peso_atual, round(l.sd_world::numeric, 2) AS sd_mundo, l.schedule, l.cup_minutes
FROM mart.player_level l JOIN alvo USING (player_id) ORDER BY 1, 2;
\echo metricas do score nas duas ultimas temporadas: ele, a media e o desvio da liga e do mundo (quem tem o minimo de minutos)
WITH ref AS (
  SELECT season, position_group, metric, avg(value_adj) AS mu, stddev_pop(value_adj) AS sd, count(*) AS n, count(DISTINCT competition_id) AS ligas
  FROM mart.player_metric_adj WHERE eligible GROUP BY 1, 2, 3),
lref AS (
  SELECT season, position_group, metric, competition_id, avg(value_adj) AS mu, stddev_pop(value_adj) AS sd
  FROM mart.player_metric_adj WHERE eligible GROUP BY 1, 2, 3, 4)
SELECT m.season, m.metric, w.weight::numeric(5, 2) AS peso, m.value::numeric(9, 3) AS valor, a.value_adj::numeric(9, 3) AS tratado,
       l.mu::numeric(9, 3) AS media_liga, l.sd::numeric(9, 3) AS dp_liga, r.mu::numeric(9, 3) AS media_mundo, r.sd::numeric(9, 3) AS dp_mundo,
       ((a.value_adj - l.mu) * d.direction / nullif(l.sd, 0))::numeric(6, 2) AS z_liga, ((a.value_adj - r.mu) * d.direction / nullif(r.sd, 0))::numeric(6, 2) AS z_mundo, r.ligas, r.n
FROM mart.player_metric m JOIN alvo ON alvo.player_id = m.player_id
JOIN mart.metric_def d ON d.metric = m.metric
JOIN mart.profile_weight w ON w.profile = m.position_group AND w.metric = m.metric AND w.weight > 0
JOIN mart.player_metric_adj a ON a.player_id = m.player_id AND a.competition_id = m.competition_id AND a.season = m.season AND a.metric = m.metric
JOIN ref r ON r.season = m.season AND r.position_group = m.position_group AND r.metric = m.metric
JOIN lref l ON l.season = m.season AND l.position_group = m.position_group AND l.metric = m.metric AND l.competition_id = m.competition_id
WHERE m.season >= (SELECT max(season) - 1 FROM mart.player_card JOIN alvo USING (player_id)) ORDER BY 1, 3 DESC, 2;
\echo score da temporada na regua do mundo, por liga e ano (minimo de minutos)
SELECT c.name, c.country, s.season, count(*) AS n, round(avg(s.minutes)) AS min_medio, round(avg(s.reliability), 2) AS conf, round(avg(s.score_adj_base), 1) AS mundo, round(stddev_pop(s.score_adj_base), 1) AS dp,
       round(avg(s.score_adj_base) FILTER (WHERE s.position_group = 'b2b'), 1) AS mundo_mc, round(100.0 * avg((s.score_adj_base >= 90)::int), 1) AS pct_90, max(cl.strength) AS forca
FROM mart.player_card s JOIN core.competition c USING (competition_id) JOIN mart.competition_level cl USING (competition_id)
WHERE s.minutes >= 450 AND s.score_adj_base IS NOT NULL GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;
\echo Serie B na regua do mundo, por funcao e ano
SELECT s.position_group AS funcao, s.season, count(*) AS n, round(avg(s.score_adj_base), 1) AS mundo, round(avg(s.score_base), 1) AS liga, round(max(s.score_adj_base), 1) AS maior
FROM mart.player_card s JOIN core.external_id e ON e.entity = 'competition' AND e.source = 'api_football' AND e.internal_id = s.competition_id AND e.external_id = '72'
WHERE s.minutes >= 450 AND s.score_adj_base IS NOT NULL GROUP BY 1, 2 ORDER BY 1, 2;
\echo jogos na temporada mais recente, por casa na escalacao
SELECT CASE WHEN fl.starter THEN coalesce(fl.slot_role, '?') ELSE 'banco' END AS casa, count(*) AS jogos, sum(ms.minutes) AS min, round(avg(ms.rating)::numeric, 2) AS nota,
       sum(ms.goals) AS gols, sum(ms.assists) AS assist, round(90.0 * sum(ms.passes) / sum(ms.minutes), 1) AS passes90, round(90.0 * sum(ms.duels_won) / sum(ms.minutes), 1) AS duelos90
FROM core.player_match_stats ms JOIN alvo USING (player_id) JOIN core.fixture f USING (fixture_id) JOIN core.competition c USING (competition_id)
LEFT JOIN core.fixture_lineup fl USING (fixture_id, player_id)
WHERE c.kind IS DISTINCT FROM 'Cup' AND ms.minutes > 0 AND f.season = (SELECT max(season) FROM mart.player_card JOIN alvo USING (player_id)) GROUP BY 1 ORDER BY 3 DESC;
\echo salto do nivel de um ano para o outro na mesma funcao, pelos minutos na funcao no ano anterior (900+ no atual)
WITH l AS (SELECT DISTINCT ON (player_id, season, role) player_id, season, role, score_adj, minutes_role FROM mart.player_level WHERE score_adj IS NOT NULL ORDER BY 1, 2, 3, minutes_role DESC)
SELECT CASE WHEN a.minutes_role < 450 THEN '1. ate 449' WHEN a.minutes_role < 900 THEN '2. 450-899' WHEN a.minutes_role < 1800 THEN '3. 900-1799' ELSE '4. 1800+' END AS min_antes,
       count(*) AS pares, round(avg(abs(b.score_adj - a.score_adj)), 1) AS salto_medio, round(100.0 * avg((abs(b.score_adj - a.score_adj) >= 50)::int), 1) AS pct_50_mais,
       round(100.0 * avg((abs(b.score_adj - a.score_adj) >= 70)::int), 2) AS pct_70_mais
FROM l a JOIN l b ON b.player_id = a.player_id AND b.role = a.role AND b.season = a.season + 1 WHERE b.minutes_role >= 900 GROUP BY 1 ORDER BY 1;
\echo regua do mundo por liga: todas as funcoes e meia central (900+ min na funcao)
SELECT c.name, c.country, l.season, count(*) AS n, round(avg(l.score_adj), 1) AS media, round(100.0 * avg((l.score_adj >= 90)::int), 1) AS pct_90_mais,
       count(*) FILTER (WHERE l.role = 'b2b') AS n_mc, round(avg(l.score_adj) FILTER (WHERE l.role = 'b2b'), 1) AS media_mc, round(100.0 * avg((l.score_adj >= 90)::int) FILTER (WHERE l.role = 'b2b'), 1) AS pct_90_mc
FROM mart.player_level l JOIN core.competition c USING (competition_id) WHERE l.minutes_role >= 900 AND l.season >= 2025 GROUP BY 1, 2, 3 ORDER BY 3, 1, 2;
\echo quem subiu da Serie B para a Serie A: nivel antes e score da temporada depois, contra quem ja estava na A com nivel parecido
WITH x AS (SELECT e.internal_id AS comp, e.external_id AS ext FROM core.external_id e WHERE e.entity = 'competition' AND e.source = 'api_football' AND e.external_id IN ('71', '72')),
l AS (SELECT DISTINCT ON (l.player_id, l.season) l.player_id, l.season, l.score_adj, x.ext FROM mart.player_level l JOIN x ON x.comp = l.competition_id
      WHERE l.minutes_role >= 900 ORDER BY 1, 2, l.minutes_role DESC)
SELECT width_bucket(a.score_adj, ARRAY[0, 40, 60, 75, 85]) AS faixa, min(a.score_adj) AS de, max(a.score_adj) AS ate,
       count(*) FILTER (WHERE a.ext = '72') AS n_subiu, round(avg(s.score_adj) FILTER (WHERE a.ext = '72'), 1) AS depois_subiu, round(avg(a.score_adj) FILTER (WHERE a.ext = '72'), 1) AS antes_subiu,
       count(*) FILTER (WHERE a.ext = '71') AS n_na_a, round(avg(s.score_adj) FILTER (WHERE a.ext = '71'), 1) AS depois_na_a, round(avg(a.score_adj) FILTER (WHERE a.ext = '71'), 1) AS antes_na_a
FROM l a JOIN mart.player_card s ON s.player_id = a.player_id AND s.season = a.season + 1 AND s.minutes >= 900
JOIN x ON x.comp = s.competition_id AND x.ext = '71' WHERE s.score_adj IS NOT NULL GROUP BY 1 ORDER BY 1;
\echo meias centrais no topo do mundo na temporada mais recente do alvo
SELECT p.name, c.name AS liga, l.score_adj AS mundo, l.score AS liga_, l.seasons, l.minutes_used FROM mart.player_level l JOIN core.player p USING (player_id) JOIN core.competition c USING (competition_id)
WHERE l.role = 'b2b' AND l.minutes_role >= 900 AND l.season = (SELECT max(season) FROM mart.player_card JOIN alvo USING (player_id)) ORDER BY 3 DESC LIMIT 45;

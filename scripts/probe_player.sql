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
\echo metricas do score na temporada mais recente
SELECT m.metric, w.weight, round(m.value::numeric, 3) AS valor, round(m.value_model::numeric, 3) AS tratado, a.percentile_adj AS pct_mundo, pp.percentile AS pct_liga, round(m.att::numeric, 0) AS base, round(m.k::numeric, 0) AS k
FROM mart.player_metric m JOIN alvo USING (player_id)
JOIN mart.profile_weight w ON w.profile = m.position_group AND w.metric = m.metric AND w.weight > 0
LEFT JOIN mart.player_metric_adj a USING (player_id, competition_id, season, metric)
LEFT JOIN mart.player_percentile pp USING (player_id, competition_id, season, metric)
WHERE m.season = (SELECT max(season) FROM mart.player_card JOIN alvo USING (player_id)) ORDER BY 2 DESC, 1;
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

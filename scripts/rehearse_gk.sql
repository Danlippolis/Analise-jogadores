-- Ensaio dos goleiros (workflow probe): antes e depois da distância própria entre as ligas.
ANALYZE;
\echo distancia das ligas (desvios-padrao; liga principal do pais = 0)
SELECT c.name, c.country, g.gap AS usado, g.gap_gk AS so_goleiros, g.gap_field AS linha, g.movers FROM mart.gk_league_gap g JOIN core.competition c USING (competition_id) ORDER BY 3;
\echo o que mudou: linha tinha que ser zero no score da temporada; o score na liga tinha que ser zero para todos
SELECT CASE WHEN n.position_group IN ('gk', 'GK') THEN 'goleiro' ELSE 'linha' END AS quem, count(*) AS linhas,
       count(*) FILTER (WHERE n.score IS DISTINCT FROM o.score) AS mudou_liga, count(*) FILTER (WHERE n.score_adj IS DISTINCT FROM o.score_adj) AS mudou_mundo,
       count(*) FILTER (WHERE n.score_country IS DISTINCT FROM o.score_country) AS mudou_pais
FROM mart.player_card n JOIN ensaio.card o USING (player_id, competition_id, season) GROUP BY 1;
SELECT CASE WHEN n.role IN ('gk', 'GK') THEN 'goleiro' ELSE 'linha' END AS nivel_de, count(*) AS linhas, count(*) FILTER (WHERE n.score_adj <> o.score_adj) AS mudou_mundo,
       round(avg(abs(n.score_country - o.score_country)), 2) AS media_pais, max(abs(n.score_country - o.score_country)) AS maior_pais, count(*) FILTER (WHERE abs(n.score_country - o.score_country) >= 1) AS pais_1_ponto,
       round(avg(abs(n.score_adj - o.score_adj)), 2) AS media, max(abs(n.score_adj - o.score_adj)) AS maior, count(*) FILTER (WHERE abs(n.score_adj - o.score_adj) >= 1) AS mudou_1_ponto
FROM mart.player_level n JOIN ensaio.nivel o USING (player_id, competition_id, season, role) GROUP BY 1;
SELECT 'antes' AS quando, v->'check' AS checagem, v->>'beta' AS beta FROM ensaio.fit UNION ALL SELECT 'depois', value::jsonb->'check', value::jsonb->>'beta' FROM etl.setting WHERE key = 'level_fit';
CREATE TEMP TABLE t AS
SELECT 'antes' AS q, player_id, competition_id, season, score_adj::float AS s, minutes FROM ensaio.card WHERE position_group = 'gk' AND score_adj IS NOT NULL
UNION ALL SELECT 'depois', player_id, competition_id, season, score_adj::float, minutes FROM mart.player_card WHERE position_group = 'gk' AND score_adj IS NOT NULL;
CREATE TEMP TABLE n AS
SELECT 'antes' AS q, player_id, competition_id, season, score_adj::float AS s, minutes_role AS minutes FROM ensaio.nivel WHERE role = 'gk' AND score_adj IS NOT NULL
UNION ALL SELECT 'depois', player_id, competition_id, season, score_adj::float, minutes_role FROM mart.player_level WHERE role = 'gk' AND score_adj IS NOT NULL;
ANALYZE t; ANALYZE n;
\echo goleiro medio por liga (900+ min): score da temporada e nivel, mundo
SELECT c.name, c.country, count(*) FILTER (WHERE t.q = 'antes') AS n, round(avg(t.s) FILTER (WHERE t.q = 'antes')::numeric, 1) AS temporada_antes, round(avg(t.s) FILTER (WHERE t.q = 'depois')::numeric, 1) AS temporada_depois,
       round(avg(n.s) FILTER (WHERE t.q = 'antes')::numeric, 1) AS nivel_antes, round(avg(n.s) FILTER (WHERE t.q = 'depois')::numeric, 1) AS nivel_depois
FROM t JOIN core.competition c USING (competition_id) LEFT JOIN n USING (q, player_id, competition_id, season) WHERE t.minutes >= 900 GROUP BY 1, 2 ORDER BY 5 DESC;
\echo goleiro: o score mundo de um ano preve o do seguinte? (900+ min nos dois)
SELECT a.q, count(*) FILTER (WHERE a.competition_id = b.competition_id) AS n_ficou, round(corr(a.s, b.s) FILTER (WHERE a.competition_id = b.competition_id)::numeric, 3) AS corr_ficou,
       count(*) FILTER (WHERE a.competition_id <> b.competition_id) AS n_trocou, round(corr(a.s, b.s) FILTER (WHERE a.competition_id <> b.competition_id)::numeric, 3) AS corr_trocou
FROM t a JOIN t b ON b.q = a.q AND b.player_id = a.player_id AND b.season = a.season + 1 WHERE a.minutes >= 900 AND b.minutes >= 900 GROUP BY 1 ORDER BY 1;
\echo o mesmo na regua pais (a que o site mostra), so Brasil
SELECT c.name, count(*) AS n, round(avg(o.score_country), 1) AS nivel_antes, round(avg(l.score_country), 1) AS nivel_depois
FROM mart.player_level l JOIN ensaio.nivel o USING (player_id, competition_id, season, role) JOIN core.competition c USING (competition_id)
WHERE role = 'gk' AND l.minutes_role >= 900 AND c.country = 'Brazil' GROUP BY 1 ORDER BY 1;
\echo variante: o goleiro tambem com o deslocamento gama*ln(Opta) no nivel (desconto duas vezes)
CREATE TEMP TABLE gk_cru AS
SELECT l.player_id, l.competition_id, l.season, l.minutes_role AS minutes, l.level + k * (SELECT value::float FROM etl.setting WHERE key = 'league_shift_gamma') * ln(coalesce(cs.strength_prior, 1)::float) AS v, k AS com_gama
FROM mart.player_level l JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition' AND x.internal_id = l.competition_id
JOIN mart.competition_strength cs ON cs.source = x.source AND cs.external_id = x.external_id CROSS JOIN (VALUES (0), (1)) g(k) WHERE l.role = 'gk';
INSERT INTO n SELECT 'variante com gama', player_id, competition_id, season, 100 / (1 + exp(-1.7017 * (v - r.mu) / r.sd)), minutes
FROM gk_cru JOIN (SELECT season, avg(v) AS mu, stddev_pop(v) AS sd FROM gk_cru WHERE com_gama = 1 AND minutes >= 900 GROUP BY 1) r USING (season) WHERE com_gama = 1;
INSERT INTO t SELECT 'variante com gama', player_id, competition_id, season, s, minutes FROM t WHERE q = 'depois';
SELECT c.name, round(avg(n.s)::numeric, 1) AS nivel_mundo_com_gama FROM n JOIN core.competition c USING (competition_id) WHERE q = 'variante com gama' AND n.minutes >= 900 GROUP BY 1 ORDER BY 2 DESC;
\echo quem subiu da Serie B para a Serie A: nivel antes, score da temporada na A
WITH x AS (SELECT internal_id AS comp, external_id AS ext FROM core.external_id WHERE entity = 'competition' AND source = 'api_football'),
p AS (SELECT a.q, a.player_id, a.season, xa.ext, a.s AS antes, b.s AS depois, ln(least(greatest(a.s, 0.5), 99.5) / (100 - least(greatest(a.s, 0.5), 99.5))) / 1.7017 AS xz,
             ln(least(greatest(b.s, 0.5), 99.5) / (100 - least(greatest(b.s, 0.5), 99.5))) / 1.7017 AS yz
      FROM n a JOIN x xa ON xa.comp = a.competition_id AND xa.ext IN ('71', '72') JOIN t b ON b.q = a.q AND b.player_id = a.player_id AND b.season = a.season + 1 AND b.minutes >= 900
      JOIN x xb ON xb.comp = b.competition_id AND xb.ext = '71' WHERE a.minutes >= 900),
f AS (SELECT q, regr_slope(yz, xz) AS b, regr_intercept(yz, xz) AS a FROM p WHERE ext = '71' GROUP BY 1)
SELECT q, count(*) AS n, round(avg(antes)::numeric, 1) AS nivel_na_b, round(avg(depois)::numeric, 1) AS temporada_na_a, round(avg(yz - f.a - f.b * xz)::numeric, 2) AS desvio, round((stddev_samp(yz - f.a - f.b * xz) / sqrt(count(*)))::numeric, 2) AS erro
FROM p JOIN f USING (q) WHERE ext = '72' GROUP BY 1 ORDER BY 1;
\echo teste neutro: nivel em t contra o score DENTRO DA LIGA em t+1 (igual nas duas versoes). desvio = quem chegou de outra divisao menos quem ja estava, com o mesmo nivel; 0 = regua certa
CREATE TEMP TABLE neutro AS
WITH x AS (SELECT internal_id AS comp, external_id AS ext FROM core.external_id WHERE entity = 'competition' AND source = 'api_football'),
r AS (SELECT v.*, ln(least(greatest(s, 0.5), 99.5) / (100 - least(greatest(s, 0.5), 99.5))) / 1.7017 AS xz FROM (
        SELECT 'pais antes' AS q, player_id, competition_id, season, score_country::float AS s, minutes_role AS m FROM ensaio.nivel WHERE role = 'gk'
        UNION ALL SELECT 'pais depois', player_id, competition_id, season, score_country::float, minutes_role FROM mart.player_level WHERE role = 'gk'
        UNION ALL SELECT 'mundo antes', player_id, competition_id, season, score_adj::float, minutes_role FROM ensaio.nivel WHERE role = 'gk'
        UNION ALL SELECT 'mundo depois', player_id, competition_id, season, score_adj::float, minutes_role FROM mart.player_level WHERE role = 'gk'
        UNION ALL SELECT 'mundo variante', player_id, competition_id, season, s, minutes FROM n WHERE q = 'variante com gama') v)
SELECT r.q, xa.ext AS de, xb.ext AS para, r.xz, ln(least(greatest(c.score::float, 0.5), 99.5) / (100 - least(greatest(c.score::float, 0.5), 99.5))) / 1.7017 AS yz
FROM r JOIN x xa ON xa.comp = r.competition_id JOIN ensaio.card c ON c.player_id = r.player_id AND c.season = r.season + 1 AND c.minutes >= 900 AND c.position_group = 'gk'
JOIN x xb ON xb.comp = c.competition_id WHERE r.m >= 900 AND r.s IS NOT NULL AND c.score IS NOT NULL AND xa.ext IN ('71', '72') AND xb.ext IN ('71', '72');
WITH f AS (SELECT q, para, regr_slope(yz, xz) AS b, regr_intercept(yz, xz) AS a, count(*) AS n FROM neutro WHERE de = para GROUP BY 1, 2)
SELECT q, CASE para WHEN '71' THEN 'subiu para a A' ELSE 'caiu para a B' END AS quem, max(f.n) AS ja_estavam, count(*) AS n, round(avg(yz - a - b * xz)::numeric, 2) AS desvio, round((stddev_samp(yz - a - b * xz) / sqrt(count(*)))::numeric, 2) AS erro
FROM neutro JOIN f USING (q, para) WHERE de <> para GROUP BY 1, 2 ORDER BY 2, 1;
SELECT q, CASE para WHEN '71' THEN 'na Serie A em t+1' ELSE 'na Serie B em t+1' END AS destino, count(*) AS n, round(corr(xz, yz)::numeric, 3) AS corr FROM neutro GROUP BY 1, 2 ORDER BY 2, 1;
\echo jogador de linha: o nivel pais preve o score na liga do ano seguinte (quem ficou)?
SELECT q, count(*) AS n, round(corr(s, y)::numeric, 4) AS corr FROM (
  SELECT 'antes' AS q, o.score_country::float AS s, c.score::float AS y FROM ensaio.nivel o JOIN ensaio.card c ON c.player_id = o.player_id AND c.season = o.season + 1 AND c.competition_id = o.competition_id AND c.position_group = o.role WHERE o.role <> 'gk' AND o.minutes_role >= 900 AND c.minutes >= 900
  UNION ALL SELECT 'depois', o.score_country::float, c.score::float FROM mart.player_level o JOIN ensaio.card c ON c.player_id = o.player_id AND c.season = o.season + 1 AND c.competition_id = o.competition_id AND c.position_group = o.role WHERE o.role <> 'gk' AND o.minutes_role >= 900 AND c.minutes >= 900) z GROUP BY 1 ORDER BY 1;
\echo goleiros da Serie B em 2026 com 900+ min: nivel mundo e pais
SELECT p.name, m.team, o.minutes_role AS min, o.score AS liga, o.score_adj AS mundo_antes, l.score_adj AS mundo_depois, o.score_country AS pais_antes, l.score_country AS pais_depois
FROM ensaio.nivel o JOIN mart.player_level l USING (player_id, competition_id, season, role) JOIN core.player p USING (player_id) JOIN mart.player_card m USING (player_id, competition_id, season)
JOIN core.external_id x ON x.entity = 'competition' AND x.source = 'api_football' AND x.internal_id = competition_id AND x.external_id = '72'
WHERE role = 'gk' AND season = 2026 AND o.minutes_role >= 900 ORDER BY 5 DESC LIMIT 15;
\echo goleiros brasileiros no topo da regua pais em 2026 (900+ min)
SELECT p.name, m.team, m.competition, o.score_country AS antes, l.score_country AS depois FROM mart.player_level l JOIN ensaio.nivel o USING (player_id, competition_id, season, role) JOIN core.player p USING (player_id)
JOIN mart.player_card m USING (player_id, competition_id, season) JOIN core.competition c USING (competition_id) WHERE role = 'gk' AND season = 2026 AND c.country = 'Brazil' AND l.minutes_role >= 900 ORDER BY 5 DESC LIMIT 15;
\echo goleiros no topo do mundo em 2026, depois (900+ min)
SELECT p.name, m.team, m.competition, o.score_adj AS antes, l.score_adj AS depois FROM mart.player_level l JOIN ensaio.nivel o USING (player_id, competition_id, season, role) JOIN core.player p USING (player_id)
JOIN mart.player_card m USING (player_id, competition_id, season) WHERE role = 'gk' AND season = 2026 AND l.minutes_role >= 900 ORDER BY 5 DESC LIMIT 20;
\echo preco: quanto o score mundo explica do valor de mercado (r2; valor de mercado nao entra no score)
SELECT m.position_group, m.kind, o.n, o.r2 AS antes, m.r2 AS depois FROM mart.value_model m JOIN ensaio.modelo o USING (position_group, kind) WHERE m.position_group = 'gk' OR m.r2 <> o.r2 ORDER BY 1, 2;
SELECT q, count(*) AS goleiros, round(corr(s, ln(v.value_eur))::numeric, 3) AS corr_score_valor FROM t JOIN mart.player_value v USING (player_id, competition_id, season) WHERE t.minutes >= 900 AND v.value_eur > 0 GROUP BY 1 ORDER BY 1;
SELECT CASE WHEN c.position_group = 'gk' THEN 'goleiro' ELSE 'linha' END AS preco_de, count(*) AS linhas, count(*) FILTER (WHERE n.fair_eur <> o.fair_eur) AS mudou_justo, count(*) FILTER (WHERE n.est_eur <> o.est_eur) AS mudou_estimado,
       round(avg(abs(ln(n.est_eur::numeric / o.est_eur))) FILTER (WHERE n.est_eur > 0 AND o.est_eur > 0) * 100, 1) AS media_estimado_pct, round(max(abs(ln(n.est_eur::numeric / o.est_eur))) FILTER (WHERE n.est_eur > 0 AND o.est_eur > 0) * 100, 1) AS maior_pct
FROM mart.player_value n JOIN ensaio.valor o USING (player_id, competition_id, season) JOIN mart.player_card c USING (player_id, competition_id, season) GROUP BY 1;
\echo jogadores de linha: maiores mudancas no nivel mundo
SELECT p.name, l.season, l.role, o.score_adj AS antes, l.score_adj AS depois FROM mart.player_level l JOIN ensaio.nivel o USING (player_id, competition_id, season, role) JOIN core.player p USING (player_id) WHERE role <> 'gk' ORDER BY abs(l.score_adj - o.score_adj) DESC NULLS LAST LIMIT 8;
SELECT p.name, l.season, l.role, o.score_adj AS antes, l.score_adj AS depois, o.score_country AS pais_antes, l.score_country AS pais_depois FROM mart.player_level l JOIN ensaio.nivel o USING (player_id, competition_id, season, role) JOIN core.player p USING (player_id) WHERE p.name ILIKE '%crystopher%' ORDER BY 2, 3;

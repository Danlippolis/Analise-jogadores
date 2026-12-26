-- Ensaio (workflow probe): o que mudou no score depois de recalcular o mart. Lê a foto tirada em ensaio.antes_*.
\echo falhas por liga
SELECT c.name, d.season, count(*) AS jogadores, sum(errors_goal) AS erros_gol, sum(pens_conceded) AS penaltis, sum(own_goals) AS gols_contra
FROM mart.player_detail d JOIN core.competition c USING (competition_id) GROUP BY c.competition_id, c.name, d.season ORDER BY 1, 2;
\echo distribuicao: jogadores com 900+ min por numero de falhas
SELECT errors_goal + pens_conceded + own_goals AS falhas, count(*) FROM mart.player_detail WHERE minutes >= 900 GROUP BY 1 ORDER BY 1;
\echo teste de dribbled_past90
SELECT r.key AS funcao, r.value->'alvo' AS alvo, r.value->'sem' AS sem, r.value->'com_cada'->'dribbled_past90' AS com, r.value->'quase_iguais'->'dribbled_past90' AS copia_de,
       (a.v->'roles'->r.key->'entram') AS entravam, r.value->'entram' AS entram
FROM etl.setting s CROSS JOIN LATERAL jsonb_each(s.value::jsonb->'roles') r CROSS JOIN ensaio.antes_teste a
WHERE s.key = 'adv_test' ORDER BY 1;
\echo score da temporada (liga): antes x depois
SELECT n.position_group, n.season, count(*) AS n, round(corr(n.score, o.score)::numeric, 3) AS corr, round(avg(abs(n.score - o.score)), 1) AS dif_media, max(abs(n.score - o.score)) AS dif_max
FROM mart.player_score n JOIN ensaio.antes_score o USING (player_id, competition_id, season)
WHERE n.eligible AND n.score IS NOT NULL AND o.score IS NOT NULL AND n.season >= 2025 GROUP BY 1, 2 ORDER BY 1, 2;

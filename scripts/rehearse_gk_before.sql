-- Ensaio dos goleiros: foto do mart recalculado com o código da main.
CREATE SCHEMA ensaio;
CREATE TABLE ensaio.card AS SELECT player_id, competition_id, season, position_group, minutes, score, score_adj, score_country FROM mart.player_card;
CREATE TABLE ensaio.nivel AS SELECT player_id, competition_id, season, role, minutes_role, score, score_adj, score_country FROM mart.player_level;
CREATE TABLE ensaio.fit AS SELECT value::jsonb AS v FROM etl.setting WHERE key = 'level_fit';
CREATE TABLE ensaio.valor AS SELECT player_id, competition_id, season, value_eur, fair_eur, fair_world_eur, est_eur FROM mart.player_value;
CREATE TABLE ensaio.modelo AS SELECT position_group, kind, n, r2 FROM mart.value_model;
\echo defeito do calibrate: score publicado contra o recalculado com a forca certa (jogador de linha)
SELECT count(*) AS linhas, count(*) FILTER (WHERE p.mundo <> c.score_adj_base::float) AS mudou_mundo, max(abs(p.mundo - c.score_adj_base::float)) AS maior_mundo,
       count(*) FILTER (WHERE p.pais <> c.score_country_base::float) AS mudou_pais, max(abs(p.pais - c.score_country_base::float)) AS maior_pais
FROM public.publicado p JOIN mart.player_card c USING (player_id, competition_id, season) WHERE p.position_group <> 'gk';

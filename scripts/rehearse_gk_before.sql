-- Ensaio dos goleiros: foto do mart recalculado com o código da main.
CREATE SCHEMA ensaio;
CREATE TABLE ensaio.card AS SELECT player_id, competition_id, season, position_group, minutes, score, score_adj, score_country FROM mart.player_card;
CREATE TABLE ensaio.nivel AS SELECT player_id, competition_id, season, role, minutes_role, score, score_adj, score_country FROM mart.player_level;
CREATE TABLE ensaio.fit AS SELECT value::jsonb AS v FROM etl.setting WHERE key = 'level_fit';

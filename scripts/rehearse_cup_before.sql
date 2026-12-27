-- Ensaio da copa: foto do mart já recalculado com o código novo, antes de carregar a copa.
CREATE SCHEMA ensaio;
CREATE TABLE ensaio.card AS SELECT player_id, competition_id, season, position_group, minutes, score, score_adj, score_country, reliability FROM mart.player_card;
CREATE TABLE ensaio.role_score AS SELECT player_id, competition_id, season, role, minutes, score, score_adj, score_country FROM mart.player_role_score;
CREATE TABLE ensaio.nivel AS SELECT * FROM mart.player_level;
CREATE TABLE ensaio.peso AS SELECT profile, metric, weight FROM mart.profile_weight;
CREATE TABLE ensaio.forca AS SELECT competition_id, strength FROM mart.competition_level;
CREATE TABLE ensaio.fit AS SELECT value::jsonb AS v FROM etl.setting WHERE key = 'level_fit';

-- Score pela função de cada jogo.
--
-- Até aqui cada temporada tinha uma função só (a casa mais ocupada como titular) e toda a produção era julgada
-- por ela: um volante que fez 8 dos 26 jogos como meia central tinha os jogos de meia somados à produção de
-- volante, com menos desarmes e com gols que o perfil de volante quase não conta.
--
-- Agora (roles_split.py) a produção jogo a jogo é separada pela função de cada partida (casa na escalação;
-- quem entrou do banco conta na função principal). Cada bloco é tratado como a temporada (posse, banco, puxada
-- para a média da função com o K medido), comparado com os jogadores da função dele (liga, país e mundo) e
-- somado com os pesos dela; o score da temporada é a média dos blocos pesada pelos minutos.
--
-- O score combinado só vale se prever o ano seguinte pelo menos tão bem quanto o de uma função só, testado em
-- predict.py, que grava role_blend = 1 ou 0. mart.player_score_final entrega o score que vale (o combinado,
-- quando ligado e existe; senão o de sempre), e é dele que leem o card, a temporada e os modelos de valor.

CREATE TABLE mart.player_role_score (
  player_id      int          NOT NULL,
  competition_id int          NOT NULL,
  season         int          NOT NULL,
  role           text         NOT NULL,
  minutes        int          NOT NULL,
  matches        int          NOT NULL,
  score          numeric(4, 1),
  score_adj      numeric(4, 1),
  score_country  numeric(4, 1),
  coverage       numeric(3, 2),
  PRIMARY KEY (player_id, competition_id, season, role)
);

CREATE TABLE mart.player_role_blend (
  player_id      int          NOT NULL,
  competition_id int          NOT NULL,
  season         int          NOT NULL,
  score          numeric(4, 1),
  score_adj      numeric(4, 1),
  score_country  numeric(4, 1),
  minutes        int          NOT NULL,       -- minutos com função conhecida, que entram na média
  roles          int          NOT NULL,       -- blocos com minutos suficientes
  PRIMARY KEY (player_id, competition_id, season)
);

INSERT INTO etl.setting (key, value, note) VALUES
  ('role_blend', '0', 'usa o score combinado pela função de cada jogo (1) ou o de uma função só (0); escolhido em predict.py'),
  ('role_blend_fixed', '-1', '-1 = decide pelo teste em predict.py; 0 ou 1 força'),
  ('role_chunk_min_minutes', '90', 'minutos mínimos numa função para ela virar um bloco do score combinado'),
  ('role_split_min_other', '180', 'minutos fora da função principal para separar a temporada por função'),
  ('role_blend_tolerance', '0.005', 'quanto a correlação com o ano seguinte pode cair e o combinado ainda valer')
ON CONFLICT (key) DO NOTHING;

CREATE VIEW mart.player_score_final AS
SELECT ps.player_id, ps.competition_id, ps.season, g.position_group, sc.eligible,
       CASE WHEN o.blend_on AND rb.score IS NOT NULL THEN rb.score ELSE sc.score END AS score,
       sc.coverage, sc.reliability,
       CASE WHEN o.blend_on AND rb.score_adj IS NOT NULL THEN rb.score_adj ELSE sa.score_adj END AS score_adj,
       sa.coverage AS coverage_adj,
       CASE WHEN o.blend_on AND rb.score_country IS NOT NULL THEN rb.score_country ELSE sco.score_country END AS score_country,
       sco.coverage AS coverage_country,
       sc.score AS score_base, sa.score_adj AS score_adj_base, sco.score_country AS score_country_base,
       (o.blend_on AND rb.player_id IS NOT NULL) AS blended
FROM mart.player_season ps
JOIN mart.player_group g USING (player_id, competition_id, season)
CROSS JOIN (SELECT coalesce((SELECT value FROM etl.setting WHERE key = 'role_blend'), '0') = '1' AS blend_on) o
LEFT JOIN mart.player_score sc USING (player_id, competition_id, season)
LEFT JOIN mart.player_score_adj sa USING (player_id, competition_id, season)
LEFT JOIN mart.player_score_country sco USING (player_id, competition_id, season)
LEFT JOIN mart.player_role_blend rb USING (player_id, competition_id, season);

DROP VIEW mart.player_card;
DROP MATERIALIZED VIEW mart.player_season_score;

CREATE MATERIALIZED VIEW mart.player_season_score AS
SELECT ps.player_id, ps.season,
       sum(ps.minutes) AS minutes,
       round(sum(f.score_adj * ps.minutes) FILTER (WHERE f.score_adj IS NOT NULL)
             / nullif(sum(ps.minutes) FILTER (WHERE f.score_adj IS NOT NULL), 0), 1) AS score_adj,
       round(sum(f.score * ps.minutes) FILTER (WHERE f.score IS NOT NULL)
             / nullif(sum(ps.minutes) FILTER (WHERE f.score IS NOT NULL), 0), 1) AS score_own,
       (array_agg(f.position_group ORDER BY ps.minutes DESC NULLS LAST))[1] AS position_group,
       (array_agg(ps.competition_id ORDER BY ps.minutes DESC NULLS LAST))[1] AS main_competition_id,
       (array_agg(ps.main_team_id ORDER BY ps.minutes DESC NULLS LAST))[1] AS main_team_id,
       round(sum(f.score_country * ps.minutes) FILTER (WHERE f.score_country IS NOT NULL)
             / nullif(sum(ps.minutes) FILTER (WHERE f.score_country IS NOT NULL), 0), 1) AS score_country,
       round(sum(f.reliability * ps.minutes) FILTER (WHERE f.reliability IS NOT NULL)
             / nullif(sum(ps.minutes) FILTER (WHERE f.reliability IS NOT NULL), 0), 2) AS reliability
FROM mart.player_season ps
JOIN mart.player_score_final f USING (player_id, competition_id, season)
GROUP BY ps.player_id, ps.season;
CREATE UNIQUE INDEX ON mart.player_season_score (player_id, season);

CREATE VIEW mart.player_card AS
SELECT ps.player_id, ps.competition_id, ps.season,
       c.name AS competition, p.name, p.nationality, p.birth_date,
       date_part('year', age(current_date, p.birth_date))::int AS age,
       p.photo_url, t.name AS team, ps.teams, ps.position, g.position_group, g.group_is_manual,
       g.group_source, g.role_starts, g.role_share, g.role_detail,
       ps.appearances, ps.minutes, round(ps.rating, 2) AS rating,
       f.score, f.coverage, f.reliability,
       wg.annual_gross AS wage_annual, wg.currency AS wage_currency, wg.verified AS wage_verified,
       mv.value AS market_value, mv.currency AS market_value_currency,
       p.height_cm, p.weight_kg, cl.strength AS competition_strength,
       f.score_adj, f.coverage_adj,
       f.score_country, f.coverage_country,
       f.blended, f.score_base, f.score_adj_base, f.score_country_base
FROM mart.player_season ps
JOIN core.player p USING (player_id)
JOIN core.competition c USING (competition_id)
JOIN mart.competition_level cl USING (competition_id)
JOIN core.team t ON t.team_id = ps.main_team_id
JOIN mart.player_group g USING (player_id, competition_id, season)
JOIN mart.player_score_final f USING (player_id, competition_id, season)
LEFT JOIN LATERAL (SELECT annual_gross, currency, verified FROM core.player_wage w
                   WHERE w.player_id = ps.player_id AND w.season = ps.season
                   ORDER BY w.verified DESC, w.as_of DESC LIMIT 1) wg ON true
LEFT JOIN LATERAL (SELECT value, currency FROM core.player_market_value v
                   WHERE v.player_id = ps.player_id ORDER BY v.as_of DESC LIMIT 1) mv ON true;

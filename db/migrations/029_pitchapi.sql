-- Métricas avançadas da PitchAPI (pitchapi.dev): passes e conduções progressivas, passes para a área, ações que
-- geram finalização, xA, xG na construção, ameaça esperada (xT), cortes e duelos aéreos, jogo a jogo.
--
-- core.pitch_league_season / core.pitch_match: o que já foi pedido à PitchAPI e a partida nossa de cada uma
-- (mesma competição e temporada, data com até 1 dia de diferença, placar e nomes dos times). O jogador da
-- PitchAPI vira nosso pelo nome dentro do mesmo time e jogo (core.external_id, source 'pitchapi').
-- core.player_match_advanced: a linha de cada jogador casado em cada jogo coberto.
--
-- As métricas novas entram em mart.player_metric com a mesma puxada para a média e os mesmos percentis das
-- outras, mas por 90 só dos minutos dos jogos que a PitchAPI cobre. Sem peso no score nem nas skills: ficam à
-- vista até o teste (resultado do time fora da amostra e estabilidade de um ano para o outro) dizer que ajudam.

CREATE TABLE core.pitch_league_season (
  league_ext     text    NOT NULL,
  season_ext     text    NOT NULL,
  competition_id int     NOT NULL REFERENCES core.competition,
  season         int     NOT NULL,
  status         text    NOT NULL CHECK (status IN ('ok', 'plan', 'error')),
  matches        int,
  fetched_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (league_ext, season_ext)
);

CREATE TABLE core.pitch_match (
  match_ext      text PRIMARY KEY,
  league_ext     text    NOT NULL,
  competition_id int     NOT NULL REFERENCES core.competition,
  season         int     NOT NULL,
  match_date     date,
  home_ext       text, home_name text, away_ext text, away_name text,
  score_home     smallint, score_away smallint,
  fixture_id     int UNIQUE REFERENCES core.fixture,
  adv_status     text CHECK (adv_status IN ('ok', 'unavailable', 'plan', 'error')),
  adv_fetched_at timestamptz,
  players_total  smallint,
  players_matched smallint
);
CREATE INDEX ON core.pitch_match (competition_id, season);

CREATE TABLE core.player_match_advanced (
  fixture_id       int      NOT NULL REFERENCES core.fixture,
  player_id        int      NOT NULL REFERENCES core.player,
  team_id          int      REFERENCES core.team,
  minutes          smallint NOT NULL,
  actions          smallint,
  passes           smallint,
  prog_passes      smallint,
  passes_box       smallint,
  through_balls    smallint,
  crosses          smallint,
  carries          smallint,
  prog_carries     smallint,
  carries_final3   smallint,
  carries_box      smallint,
  take_ons         smallint,
  take_ons_won     smallint,
  sca              smallint,
  gca              smallint,
  xag              real,
  xg_chain         real,
  xg_buildup       real,
  tackles          smallint,
  interceptions    smallint,
  clearances       smallint,
  aerials          smallint,
  aerials_won      smallint,
  xt               real,
  vaep             real,
  PRIMARY KEY (fixture_id, player_id)
);

-- soma por jogador × competição × temporada (só jogos com minutos)
CREATE VIEW mart.player_advanced AS
SELECT a.player_id, f.competition_id, f.season,
       sum(a.minutes) AS adv_minutes, count(*) AS adv_matches,
       sum(a.prog_passes) AS prog_passes, sum(a.passes_box) AS passes_box, sum(a.prog_carries) AS prog_carries,
       sum(a.carries_final3) AS carries_final3, sum(a.sca) AS sca, sum(a.xag) AS xag,
       sum(a.xg_buildup) AS xg_buildup, sum(a.clearances) AS clearances, sum(a.aerials) AS aerials,
       sum(a.aerials_won) AS aerials_won, sum(a.xt) AS xt
FROM core.player_match_advanced a
JOIN core.fixture f USING (fixture_id)
WHERE a.minutes > 0
GROUP BY 1, 2, 3;

INSERT INTO mart.metric_def VALUES
  ('prog_passes90',     'Passes progressivos /90',               1, 'per90'),
  ('passes_box90',      'Passes para a área /90',                1, 'per90'),
  ('prog_carries90',    'Conduções progressivas /90',            1, 'per90'),
  ('carries_final3_90', 'Conduções até o último terço /90',      1, 'per90'),
  ('sca90',             'Ações que geram finalização /90',       1, 'per90'),
  ('xag90',             'xA: assistências esperadas /90',        1, 'per90'),
  ('xg_buildup90',      'xG na construção /90',                  1, 'per90'),
  ('xt90',              'Ameaça esperada (xT) /90',              1, 'per90'),
  ('clearances90',      'Cortes /90',                            1, 'per90'),
  ('aerials_won90',     'Duelos aéreos ganhos /90',              1, 'per90'),
  ('aerial_pct',        'Duelos aéreos ganhos (%)',              1, 'rate')
ON CONFLICT (metric) DO NOTHING;

INSERT INTO etl.setting (key, value, note) VALUES
  ('pitchapi_leagues', '{}', 'liga da API-Football -> id da liga na PitchAPI, só para corrigir o casamento automático (JSON)')
ON CONFLICT (key) DO NOTHING;

-- mart.player_metric ganha as métricas novas. As views que dependem dela são guardadas como estão no banco,
-- apagadas junto e recriadas na mesma ordem, com os mesmos índices.
CREATE TEMP TABLE _redo ON COMMIT DROP AS
WITH RECURSIVE d(oid, lvl) AS (
  SELECT 'mart.player_metric'::regclass::oid, 0
  UNION
  SELECT r.ev_class, d.lvl + 1
  FROM d
  JOIN pg_depend dp ON dp.refobjid = d.oid AND dp.classid = 'pg_rewrite'::regclass
  JOIN pg_rewrite r ON r.oid = dp.objid
  WHERE r.ev_class <> d.oid
)
SELECT max(d.lvl) AS lvl, c.oid::regclass::text AS name, c.relkind, pg_get_viewdef(c.oid) AS def,
       array(SELECT i.indexdef FROM pg_indexes i WHERE format('%I.%I', i.schemaname, i.tablename)::regclass = c.oid) AS idx
FROM d JOIN pg_class c ON c.oid = d.oid
WHERE d.lvl > 0
GROUP BY c.oid, c.relkind;

DROP MATERIALIZED VIEW mart.player_metric CASCADE;

-- valor bruto, valor tratado (posse + puxada para a média) e percentil na liga, numa linha por jogador × métrica
CREATE MATERIALIZED VIEW mart.player_metric AS
WITH poss AS (
  SELECT st.player_id, st.competition_id, st.season,
         sum(tp.possession * st.minutes) / nullif(sum(st.minutes) FILTER (WHERE tp.possession IS NOT NULL), 0) AS possession
  FROM core.player_season_stats st
  JOIN mart.team_possession tp USING (team_id, competition_id, season)
  WHERE st.source = 'api_football' AND st.minutes > 0
  GROUP BY 1, 2, 3
), p AS (
  SELECT ps.*, ps.minutes / 90.0 AS n90, po.possession, coalesce(pb.sub_share, 0) AS sub_share,
         CASE WHEN po.possession IS NULL THEN 1
              ELSE 2 / (1 + exp(-0.1 * (po.possession - 50))) END AS padj
  FROM mart.player_season ps
  LEFT JOIN poss po USING (player_id, competition_id, season)
  LEFT JOIN mart.player_bench pb USING (player_id, competition_id, season)
  WHERE ps.minutes > 0
), pa AS (
  SELECT p.*, adv.adv_minutes, adv.adv_minutes / 90.0 AS a90, adv.prog_passes, adv.passes_box, adv.prog_carries,
         adv.carries_final3, adv.sca, adv.xag, adv.xg_buildup, adv.clearances, adv.aerials, adv.aerials_won, adv.xt
  FROM p LEFT JOIN mart.player_advanced adv USING (player_id, competition_id, season)
), raw AS (
  -- value_padj: posse de bola (ações defensivas) e minutos saindo do banco (contagens por 90), ver o cabeçalho
  -- mins: minutos que valem para a puxada (os das métricas avançadas são só os dos jogos que a PitchAPI cobre)
  SELECT p.player_id, p.competition_id, p.season, p.minutes, coalesce(m.basis, p.minutes) AS mins, p.possession,
         m.metric, m.value, m.succ, m.att,
         m.value
         * CASE WHEN m.metric IN ('tackles90', 'interceptions90', 'blocks90', 'recoveries90') THEN p.padj ELSE 1 END
         / (1 + (coalesce(bf.factor, 1) - 1) * p.sub_share) AS value_padj
  FROM pa p
  CROSS JOIN LATERAL (VALUES
    ('rating',            p.rating::numeric,                                          NULL::numeric, NULL::numeric, NULL::numeric),
    ('goals90',           p.goals / p.n90,                                             NULL, NULL, NULL),
    ('np_goals90',        (p.goals - COALESCE(p.pen_scored, 0)) / p.n90,               NULL, NULL, NULL),
    ('assists90',         p.assists / p.n90,                                           NULL, NULL, NULL),
    ('ga90',              (p.goals + p.assists) / p.n90,                               NULL, NULL, NULL),
    ('shots90',           p.shots_total / p.n90,                                       NULL, NULL, NULL),
    ('shots_on90',        p.shots_on / p.n90,                                          NULL, NULL, NULL),
    ('shot_on_pct',       CASE WHEN p.shots_total > 0 AND p.shots_on <= p.shots_total THEN p.shots_on::numeric / p.shots_total END,
                          p.shots_on::numeric, p.shots_total::numeric, NULL),
    ('conversion',        CASE WHEN p.shots_total > 0 AND p.goals <= p.shots_total THEN p.goals::numeric / p.shots_total END,
                          p.goals::numeric, p.shots_total::numeric, NULL),
    ('key_passes90',      p.passes_key / p.n90,                                        NULL, NULL, NULL),
    ('passes90',          p.passes_total / p.n90,                                      NULL, NULL, NULL),
    ('tackles90',         p.tackles / p.n90,                                           NULL, NULL, NULL),
    ('interceptions90',   p.interceptions / p.n90,                                     NULL, NULL, NULL),
    ('blocks90',          p.blocks / p.n90,                                            NULL, NULL, NULL),
    ('recoveries90',      (p.tackles + p.interceptions) / p.n90,                       NULL, NULL, NULL),
    ('duels_won90',       p.duels_won / p.n90,                                         NULL, NULL, NULL),
    ('duel_pct',          CASE WHEN p.duels_total > 0 THEN p.duels_won::numeric / p.duels_total END,
                          p.duels_won::numeric, p.duels_total::numeric, NULL),
    ('dribbles90',        p.dribbles_success / p.n90,                                  NULL, NULL, NULL),
    ('dribble_pct',       CASE WHEN p.dribbles_attempts > 0 THEN p.dribbles_success::numeric / p.dribbles_attempts END,
                          p.dribbles_success::numeric, p.dribbles_attempts::numeric, NULL),
    ('dribbled_past90',   p.dribbled_past / p.n90,                                     NULL, NULL, NULL),
    ('fouls_drawn90',     p.fouls_drawn / p.n90,                                       NULL, NULL, NULL),
    ('fouls_committed90', p.fouls_committed / p.n90,                                   NULL, NULL, NULL),
    ('cards90',           (COALESCE(p.yellow, 0) + 2 * (COALESCE(p.red, 0) + COALESCE(p.yellow_red, 0))) / p.n90, NULL, NULL, NULL),
    ('saves90',           CASE WHEN p.position = 'Goalkeeper' THEN p.saves / p.n90 END, NULL, NULL, NULL),
    ('conceded90',        CASE WHEN p.position = 'Goalkeeper' THEN p.goals_conceded / p.n90 END, NULL, NULL, NULL),
    ('save_pct',          CASE WHEN p.position = 'Goalkeeper' AND p.saves + p.goals_conceded > 0
                               THEN p.saves::numeric / (p.saves + p.goals_conceded) END,
                          p.saves::numeric, (p.saves + p.goals_conceded)::numeric, NULL),
    -- PitchAPI (jogo a jogo, só nos jogos cobertos): por 90 dos minutos desses jogos
    ('prog_passes90',     p.prog_passes / nullif(p.a90, 0),                            NULL, NULL, p.adv_minutes),
    ('passes_box90',      p.passes_box / nullif(p.a90, 0),                             NULL, NULL, p.adv_minutes),
    ('prog_carries90',    p.prog_carries / nullif(p.a90, 0),                           NULL, NULL, p.adv_minutes),
    ('carries_final3_90', p.carries_final3 / nullif(p.a90, 0),                         NULL, NULL, p.adv_minutes),
    ('sca90',             p.sca / nullif(p.a90, 0),                                    NULL, NULL, p.adv_minutes),
    ('xag90',             p.xag / nullif(p.a90, 0),                                    NULL, NULL, p.adv_minutes),
    ('xg_buildup90',      p.xg_buildup / nullif(p.a90, 0),                             NULL, NULL, p.adv_minutes),
    ('xt90',              p.xt / nullif(p.a90, 0),                                     NULL, NULL, p.adv_minutes),
    ('clearances90',      p.clearances / nullif(p.a90, 0),                             NULL, NULL, p.adv_minutes),
    ('aerials_won90',     p.aerials_won / nullif(p.a90, 0),                            NULL, NULL, p.adv_minutes),
    ('aerial_pct',        CASE WHEN p.aerials > 0 AND p.aerials_won <= p.aerials THEN p.aerials_won::numeric / p.aerials END,
                          p.aerials_won::numeric, p.aerials::numeric, p.adv_minutes)
  ) AS m (metric, value, succ, att, basis)
  LEFT JOIN mart.metric_bench_factor bf ON bf.metric = m.metric AND m.att IS NULL
  WHERE m.value IS NOT NULL
), shr AS (
  SELECT r.*, g.position_group,
         CASE WHEN r.att IS NOT NULL THEN sum(r.succ) OVER w / nullif(sum(r.att) OVER w, 0)
              ELSE sum(r.value_padj * r.mins) OVER w / nullif(sum(r.mins) OVER w, 0) END AS group_mean,
         CASE WHEN r.att IS NOT NULL THEN r.att ELSE r.mins END AS n,
         COALESCE(ms.k, CASE WHEN r.att IS NOT NULL
                             THEN (SELECT value::numeric FROM etl.setting WHERE key = 'shrink_attempts')
                             ELSE (SELECT value::numeric FROM etl.setting WHERE key = 'shrink_minutes') END) AS k
  FROM raw r
  JOIN mart.player_group g USING (player_id, competition_id, season)
  LEFT JOIN mart.metric_shrink ms ON ms.position_group = g.position_group AND ms.metric = r.metric
  WINDOW w AS (PARTITION BY r.competition_id, r.season, g.position_group, r.metric)
)
, vm AS (
  SELECT s.*,
         CASE WHEN s.att IS NOT NULL THEN (s.succ + s.group_mean * s.k) / (s.att + s.k)
              ELSE (s.value_padj * s.mins + s.group_mean * s.k) / (s.mins + s.k) END AS value_model
  FROM shr s
), base AS (
  SELECT v.*, d.direction, v.value_model * d.direction AS ord,
         v.mins >= (SELECT value::int FROM etl.setting WHERE key = 'min_minutes') AS eligible,
         v.mins >= LEAST((SELECT value::int FROM etl.setting WHERE key = 'score_min_minutes'),
                            (SELECT value::int FROM etl.setting WHERE key = 'min_minutes')) AS scored
  FROM vm v JOIN mart.metric_def d USING (metric)
), r AS (
  SELECT b.*,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric ORDER BY ord
                                                RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
       - count(*) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric, ord) AS below,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric) AS group_size
  FROM base b
)
SELECT player_id, competition_id, season, metric, position_group, minutes::int AS minutes, eligible, scored,
       value::float8 AS value, value_padj::float8 AS value_padj, possession::real AS possession,
       succ::real AS succ, att::real AS att, k::real AS k, round(n / (n + k), 3)::numeric(4, 3) AS share,
       value_model::float8 AS value_model,
       CASE WHEN scored AND ord IS NOT NULL AND group_size > 0
            THEN round(100 * LEAST(1, below::numeric / GREATEST(group_size - 1, 1)), 1)::numeric(4, 1) END AS percentile,
       group_size::int AS group_size
FROM r;
CREATE UNIQUE INDEX ON mart.player_metric (player_id, competition_id, season, metric);


DO $$
DECLARE r record; i text;
BEGIN
  FOR r IN SELECT * FROM _redo ORDER BY lvl, name LOOP
    EXECUTE format('CREATE %s %s AS %s', CASE r.relkind WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'VIEW' END, r.name, r.def);
    FOREACH i IN ARRAY r.idx LOOP
      EXECUTE i;
    END LOOP;
  END LOOP;
END $$;

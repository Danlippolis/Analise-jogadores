-- PitchAPI, segunda leva:
-- 1. finalizações (/matches/{id}/shots): xG e xGOT de cada chute. Dão xG sem pênalti por 90, xG por finalização,
--    gols acima do xG e, para o goleiro, gols evitados (xGOT dos chutes no alvo que ele enfrentou − gols sofridos).
-- 2. a análise por jogador baixada de novo, guardando a resposta inteira (raw.api_response) e mais campos: ações que
--    geram finalização só com bola rolando (sem escanteio e falta), perdas de bola (domínio errado + desarmado),
--    VAEP ofensivo e defensivo, distância progressiva e o bloco de goleiro (saídas, bolas aéreas, reposição).
-- 3. estatísticas de time por jogo (/matches/{id}/advanced): posse, PPDA, field tilt, recuperações altas...
-- Tipo novo de métrica 'diff' (saldo, pode ser negativo): sem ajuste de nível de liga.

ALTER TABLE mart.metric_def DROP CONSTRAINT IF EXISTS metric_def_kind_check;
ALTER TABLE mart.metric_def ADD CONSTRAINT metric_def_kind_check CHECK (kind IN ('per90', 'rate', 'rating', 'diff'));

ALTER TABLE core.pitch_match
  ADD COLUMN adv_version   smallint NOT NULL DEFAULT 1,
  ADD COLUMN shots_status  text CHECK (shots_status IN ('ok', 'unavailable', 'plan', 'error')),
  ADD COLUMN shots_fetched_at timestamptz,
  ADD COLUMN team_status   text CHECK (team_status IN ('ok', 'unavailable', 'plan', 'error')),
  ADD COLUMN team_fetched_at timestamptz;

ALTER TABLE core.player_match_advanced
  ADD COLUMN sca_dead smallint, ADD COLUMN miscontrols smallint, ADD COLUMN dispossessed smallint,
  ADD COLUMN vaep_off real, ADD COLUMN vaep_def real, ADD COLUMN prog_pass_dist real, ADD COLUMN prog_carry_dist real,
  ADD COLUMN gk_claims smallint, ADD COLUMN gk_claims_won smallint, ADD COLUMN gk_sweeper smallint,
  ADD COLUMN gk_distributions smallint, ADD COLUMN gk_launches smallint, ADD COLUMN gk_dist_acc real;

CREATE TABLE core.match_shot (
  fixture_id  int  NOT NULL REFERENCES core.fixture,
  shot_ext    text NOT NULL,
  team_id     int  REFERENCES core.team,
  player_ext  text,
  player_id   int  REFERENCES core.player,
  keeper_ext  text,
  keeper_id   int  REFERENCES core.player,
  minute      smallint,
  xg          real,
  xgot        real,
  on_target   boolean,
  inside_box  boolean,
  blocked     boolean,
  own_goal    boolean NOT NULL DEFAULT false,
  goal        boolean NOT NULL DEFAULT false,
  penalty     boolean NOT NULL DEFAULT false,
  situation   text,
  shot_type   text,
  event_type  text,
  PRIMARY KEY (fixture_id, shot_ext)
);
CREATE INDEX ON core.match_shot (player_id);
CREATE INDEX ON core.match_shot (keeper_id);

CREATE TABLE core.team_match_advanced (
  fixture_id          int NOT NULL REFERENCES core.fixture,
  team_id             int NOT NULL REFERENCES core.team,
  possession          real,
  field_tilt          real,
  ppda                real,
  high_turnovers      smallint,
  counterpress_regains smallint,
  final_third_entries smallint,
  box_entries         smallint,
  avg_def_x           real,
  passes_per_sequence real,
  direct_speed        real,
  xt                  real,
  PRIMARY KEY (fixture_id, team_id)
);

-- a soma por temporada ganha os campos novos (só dos jogos baixados de novo: adv2_minutes)
CREATE OR REPLACE VIEW mart.player_advanced AS
SELECT a.player_id, f.competition_id, f.season,
       sum(a.minutes) AS adv_minutes, count(*) AS adv_matches,
       sum(a.prog_passes) AS prog_passes, sum(a.passes_box) AS passes_box, sum(a.prog_carries) AS prog_carries,
       sum(a.carries_final3) AS carries_final3, sum(a.sca) AS sca, sum(a.xag) AS xag,
       sum(a.xg_buildup) AS xg_buildup, sum(a.clearances) AS clearances, sum(a.aerials) AS aerials,
       sum(a.aerials_won) AS aerials_won, sum(a.xt) AS xt,
       sum(a.minutes) FILTER (WHERE a.sca_dead IS NOT NULL) AS adv2_minutes,
       sum(a.sca - a.sca_dead) FILTER (WHERE a.sca_dead IS NOT NULL) AS sca_open,
       sum(coalesce(a.miscontrols, 0) + coalesce(a.dispossessed, 0)) FILTER (WHERE a.sca_dead IS NOT NULL) AS losses,
       sum(a.vaep_off) FILTER (WHERE a.sca_dead IS NOT NULL) AS vaep_off,
       sum(a.vaep_def) FILTER (WHERE a.sca_dead IS NOT NULL) AS vaep_def,
       sum(a.gk_sweeper) FILTER (WHERE a.sca_dead IS NOT NULL) AS gk_sweeper,
       sum(a.gk_claims) FILTER (WHERE a.sca_dead IS NOT NULL) AS gk_claims,
       sum(a.gk_claims_won) FILTER (WHERE a.sca_dead IS NOT NULL) AS gk_claims_won
FROM core.player_match_advanced a
JOIN core.fixture f USING (fixture_id)
WHERE a.minutes > 0
GROUP BY 1, 2, 3;

-- finalizações por jogador × competição × temporada, nos jogos com finalizações baixadas (minutos: os da análise
-- por jogador nesses jogos). Goleiro: xGOT dos chutes no alvo contra ele e gols sofridos (sem gol contra)
CREATE VIEW mart.player_shooting AS
WITH cov AS (SELECT fixture_id FROM core.pitch_match WHERE shots_status = 'ok' AND fixture_id IS NOT NULL),
mins AS (
  SELECT a.player_id, f.competition_id, f.season, sum(a.minutes) AS shot_minutes
  FROM core.player_match_advanced a JOIN cov USING (fixture_id) JOIN core.fixture f USING (fixture_id)
  WHERE a.minutes > 0 GROUP BY 1, 2, 3
), sh AS (
  SELECT s.player_id, f.competition_id, f.season,
         sum(s.xg) FILTER (WHERE NOT s.penalty AND NOT s.own_goal) AS npxg,
         count(*) FILTER (WHERE NOT s.penalty AND NOT s.own_goal) AS np_shots,
         count(*) FILTER (WHERE s.goal AND NOT s.penalty AND NOT s.own_goal) AS np_goals
  FROM core.match_shot s JOIN core.fixture f USING (fixture_id)
  WHERE s.player_id IS NOT NULL GROUP BY 1, 2, 3
), gk AS (
  SELECT s.keeper_id AS player_id, f.competition_id, f.season,
         sum(coalesce(s.xgot, 0)) FILTER (WHERE s.on_target AND NOT s.own_goal) AS xgot_faced,
         count(*) FILTER (WHERE s.goal AND NOT s.own_goal) AS goals_faced
  FROM core.match_shot s JOIN core.fixture f USING (fixture_id)
  WHERE s.keeper_id IS NOT NULL GROUP BY 1, 2, 3
)
SELECT m.player_id, m.competition_id, m.season, m.shot_minutes,
       coalesce(sh.npxg, 0) AS npxg, coalesce(sh.np_shots, 0) AS np_shots, coalesce(sh.np_goals, 0) AS np_goals,
       gk.xgot_faced, gk.goals_faced
FROM mins m
LEFT JOIN sh USING (player_id, competition_id, season)
LEFT JOIN gk USING (player_id, competition_id, season);

-- time × temporada: médias por jogo dos jogos com estatística de time da PitchAPI
CREATE VIEW mart.team_season_style AS
SELECT t.team_id, f.competition_id, f.season, count(*) AS matches,
       avg(t.possession) AS possession, avg(t.field_tilt) AS field_tilt, avg(t.ppda) AS ppda,
       avg(t.high_turnovers) AS high_turnovers, avg(t.box_entries) AS box_entries, avg(t.direct_speed) AS direct_speed
FROM core.team_match_advanced t JOIN core.fixture f USING (fixture_id)
GROUP BY 1, 2, 3;

INSERT INTO mart.metric_def VALUES
  ('sca_open90',     'Ações que geram finalização, bola rolando /90', 1, 'per90'),
  ('losses90',       'Perdas de bola /90',                     -1, 'per90'),
  ('vaep_off90',     'VAEP ofensivo /90',                       1, 'diff'),
  ('vaep_def90',     'VAEP defensivo /90',                      1, 'diff'),
  ('gk_sweeper90',   'Saídas como líbero /90',                  1, 'per90'),
  ('gk_claim_pct',   'Bolas aéreas seguras (%)',                1, 'rate'),
  ('npxg90',         'xG sem pênalti /90',                      1, 'per90'),
  ('npxg_shot',      'xG por finalização',                      1, 'rate'),
  ('goals_xg90',     'Gols acima do xG /90',                    1, 'diff'),
  ('gk_prevented90', 'Gols evitados /90',                       1, 'diff')
ON CONFLICT (metric) DO NOTHING;

-- mart.player_metric ganha as métricas novas (mesmo jeito de 029); mart.player_metric_adj ganha o tipo 'diff'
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
         adv.carries_final3, adv.sca, adv.xag, adv.xg_buildup, adv.clearances, adv.aerials, adv.aerials_won, adv.xt,
         adv.adv2_minutes, adv.adv2_minutes / 90.0 AS b90, adv.sca_open, adv.losses, adv.vaep_off, adv.vaep_def,
         adv.gk_sweeper, adv.gk_claims, adv.gk_claims_won,
         sh.shot_minutes, sh.shot_minutes / 90.0 AS s90, sh.npxg, sh.np_shots, sh.np_goals, sh.xgot_faced, sh.goals_faced
  FROM p
  LEFT JOIN mart.player_advanced adv USING (player_id, competition_id, season)
  LEFT JOIN mart.player_shooting sh USING (player_id, competition_id, season)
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
                          p.aerials_won::numeric, p.aerials::numeric, p.adv_minutes),
    -- PitchAPI, segunda leva (030): bola rolando, perdas, VAEP e goleiro, por 90 dos jogos baixados de novo
    ('sca_open90',        p.sca_open / nullif(p.b90, 0),                               NULL, NULL, p.adv2_minutes),
    ('losses90',          p.losses / nullif(p.b90, 0),                                 NULL, NULL, p.adv2_minutes),
    ('vaep_off90',        p.vaep_off / nullif(p.b90, 0),                               NULL, NULL, p.adv2_minutes),
    ('vaep_def90',        p.vaep_def / nullif(p.b90, 0),                               NULL, NULL, p.adv2_minutes),
    ('gk_sweeper90',      p.gk_sweeper / nullif(p.b90, 0),                             NULL, NULL, p.adv2_minutes),
    ('gk_claim_pct',      CASE WHEN p.gk_claims > 0 AND p.gk_claims_won <= p.gk_claims THEN p.gk_claims_won::numeric / p.gk_claims END,
                          p.gk_claims_won::numeric, p.gk_claims::numeric, p.adv2_minutes),
    -- finalizações (PitchAPI /shots), por 90 dos jogos com finalizações baixadas; sem pênalti nem gol contra
    ('npxg90',            p.npxg / nullif(p.s90, 0),                                   NULL, NULL, p.shot_minutes),
    ('npxg_shot',         CASE WHEN p.np_shots > 0 THEN p.npxg / p.np_shots END,       p.npxg, p.np_shots::numeric, p.shot_minutes),
    ('goals_xg90',        (p.np_goals - p.npxg) / nullif(p.s90, 0),                    NULL, NULL, p.shot_minutes),
    ('gk_prevented90',    (p.xgot_faced - p.goals_faced) / nullif(p.s90, 0),           NULL, NULL, p.shot_minutes)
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

DO $do$
DECLARE r record; i text;
BEGIN
  FOR r IN SELECT * FROM _redo ORDER BY lvl, name LOOP
    IF r.name = 'mart.player_metric_adj' THEN
      EXECUTE $adj$CREATE MATERIALIZED VIEW mart.player_metric_adj AS
WITH adj AS (
  SELECT pm.player_id, pm.competition_id, pm.season, pm.metric, pm.position_group, pm.minutes, pm.eligible, pm.scored,
         pm.value_model AS value, d.direction, cl.strength, c.country,
         CASE d.kind
           WHEN 'per90' THEN CASE WHEN d.direction = 1 THEN pm.value_model * cl.strength::float8 ELSE pm.value_model / cl.strength::float8 END
           WHEN 'rate'  THEN CASE WHEN d.direction = 1 THEN pm.value_model * sqrt(cl.strength::float8) ELSE pm.value_model / sqrt(cl.strength::float8) END
           WHEN 'diff'  THEN pm.value_model          -- saldo (pode ser negativo): sem ajuste de nível
           ELSE 6 + (pm.value_model - 6) * cl.strength::float8
         END AS value_adj
  FROM mart.player_metric pm
  JOIN mart.metric_def d USING (metric)
  JOIN mart.competition_level cl USING (competition_id)
  JOIN core.competition c USING (competition_id)
  WHERE pm.scored
), r AS (
  SELECT a.*, a.value_adj * a.direction AS ord,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, position_group, metric ORDER BY a.value_adj * a.direction
                                                RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
       - count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, position_group, metric, a.value_adj * a.direction) AS below,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, position_group, metric) AS group_size,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, country, position_group, metric ORDER BY a.value_adj * a.direction
                                                RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
       - count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, country, position_group, metric, a.value_adj * a.direction) AS below_c,
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, country, position_group, metric) AS group_size_c
  FROM adj a
)
SELECT player_id, competition_id, season, position_group, metric, country, value, value_adj, strength, minutes, eligible, scored,
       CASE WHEN ord IS NOT NULL AND group_size > 0
            THEN round(100 * LEAST(1, below::numeric / GREATEST(group_size - 1, 1)), 1)::numeric(4, 1) END AS percentile_adj,
       CASE WHEN ord IS NOT NULL AND group_size_c > 0
            THEN round(100 * LEAST(1, below_c::numeric / GREATEST(group_size_c - 1, 1)), 1)::numeric(4, 1) END AS percentile_country
FROM r$adj$;
    ELSE
      EXECUTE format('CREATE %s %s AS %s', CASE r.relkind WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'VIEW' END, r.name, r.def);
    END IF;
    FOREACH i IN ARRAY r.idx LOOP
      EXECUTE i;
    END LOOP;
  END LOOP;
END $do$;

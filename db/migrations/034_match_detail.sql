-- PitchAPI, terceira leva: a linha de estatísticas por jogador de /matches/{id}/players.
-- 1. Falhas graves (erro que levou a gol, pênalti cometido, gol contra): raras demais para o score, só aparecem no
--    perfil.
-- 2. Vezes driblado: a API-Football não preenche; passa a vir daqui e concorre a peso no score (weights.adv_test).
-- A Série B não tem esses campos: a partida fica 'ok' sem nenhuma linha em core.player_match_detail (sem dado, não zero).

ALTER TABLE core.pitch_match
  ADD COLUMN detail_status     text CHECK (detail_status IN ('ok', 'unavailable', 'plan', 'error')),
  ADD COLUMN detail_fetched_at timestamptz;

CREATE TABLE core.player_match_detail (
  fixture_id     int      NOT NULL REFERENCES core.fixture,
  player_id      int      NOT NULL REFERENCES core.player,
  dribbled_past  smallint NOT NULL,
  errors_goal    smallint NOT NULL,
  pens_conceded  smallint NOT NULL,
  own_goals      smallint NOT NULL,
  PRIMARY KEY (fixture_id, player_id)
);
CREATE INDEX ON core.player_match_detail (player_id);

CREATE VIEW mart.player_detail AS
SELECT d.player_id, f.competition_id, f.season, sum(a.minutes) AS minutes, count(*) AS matches,
       sum(d.dribbled_past) AS dribbled_past, sum(d.errors_goal) AS errors_goal,
       sum(d.pens_conceded) AS pens_conceded, sum(d.own_goals) AS own_goals
FROM core.player_match_detail d
JOIN core.player_match_advanced a USING (fixture_id, player_id)
JOIN core.fixture f USING (fixture_id)
WHERE a.minutes > 0
GROUP BY 1, 2, 3;

-- mart.player_metric igual ao de 031, com a fonte nova de dribbled_past90; as views que dependem dele voltam como estavam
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
         sh.shot_minutes, sh.shot_minutes / 90.0 AS s90, sh.npxg, sh.np_shots, sh.np_goals, sh.xgot_faced, sh.goals_faced,
         dt.minutes AS det_minutes, dt.dribbled_past AS det_dribbled_past
  FROM p
  LEFT JOIN mart.player_advanced adv USING (player_id, competition_id, season)
  LEFT JOIN mart.player_shooting sh USING (player_id, competition_id, season)
  LEFT JOIN mart.player_detail dt USING (player_id, competition_id, season)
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
    -- vezes driblado: da PitchAPI, só nos jogos com estatística detalhada (a API-Football não preenche)
    ('dribbled_past90',   p.det_dribbled_past * 90.0 / nullif(p.det_minutes, 0),       NULL, NULL, p.det_minutes),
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
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric) AS group_size,
         avg(ord) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric) AS mu,
         stddev_pop(ord) FILTER (WHERE eligible) OVER (PARTITION BY competition_id, season, position_group, metric) AS sd
  FROM base b
)
SELECT player_id, competition_id, season, metric, position_group, minutes::int AS minutes, eligible, scored,
       value::float8 AS value, value_padj::float8 AS value_padj, possession::real AS possession,
       succ::real AS succ, att::real AS att, k::real AS k, round(n / (n + k), 3)::numeric(4, 3) AS share,
       value_model::float8 AS value_model,
       CASE WHEN scored AND ord IS NOT NULL AND group_size > 0
            THEN round(100 * LEAST(1, below::numeric / GREATEST(group_size - 1, 1)), 1)::numeric(4, 1) END AS percentile,
       group_size::int AS group_size,
       -- pontos: 50 + 50/3 × desvios-padrão acima da média da liga e função (limitado a ±3), sem o teto do percentil
       CASE WHEN scored AND ord IS NOT NULL AND group_size > 0
            THEN round(50 + 50.0 / 3 * GREATEST(-3, LEAST(3, (CASE WHEN sd > 1e-9 * (abs(mu) + 1) THEN (ord - mu) / sd ELSE 0 END)::numeric)), 1)::numeric(4, 1) END AS zp
FROM r;
CREATE UNIQUE INDEX ON mart.player_metric (player_id, competition_id, season, metric);

DO $do$
DECLARE r record; i text;
BEGIN
  FOR r IN SELECT * FROM _redo ORDER BY lvl, name LOOP
    EXECUTE format('CREATE %s %s AS %s', CASE r.relkind WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'VIEW' END, r.name, r.def);
    FOREACH i IN ARRAY r.idx LOOP
      EXECUTE i;
    END LOOP;
  END LOOP;
END $do$;

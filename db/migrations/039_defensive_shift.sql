-- Volume defensivo sem o fator multiplicativo da liga, e deslocamento do nível calibrado.
-- O repositório só tem Opta de jul/2026 (009 e 011); não há prior por temporada.
-- Desarmes, interceptações, recuperações, bloqueios e cortes ficam com força 1: no dado
-- publicado, ligas mais fortes têm mais desse volume, e multiplicar pela Opta exagera o vão.
-- league_shift_gamma é γ ≥ 0 em nível = γ·ln(prior Opta). Padrão provisório 2; o Danilo escolhe o final.
-- O viés de quem troca de liga é só diagnóstico e não escolhe γ.

INSERT INTO etl.setting (key, value, note) VALUES
  ('league_scale_defensive', '0', '1 = multiplicar volume defensivo pela força da liga; 0 = não multiplicar'),
  ('league_shift_gamma', '2', 'deslocamento do nível em σ por ln(força Opta); γ ≥ 0, provisório até o Danilo escolher')
ON CONFLICT (key) DO NOTHING;

CREATE TEMP TABLE _card ON COMMIT DROP AS
SELECT pg_get_viewdef('mart.player_card'::regclass) AS def;
DROP VIEW mart.player_card;

CREATE TEMP TABLE _redo ON COMMIT DROP AS
WITH RECURSIVE d(oid, lvl) AS (
  SELECT 'mart.player_metric_adj'::regclass::oid, 0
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

DROP MATERIALIZED VIEW mart.player_metric_adj CASCADE;

CREATE MATERIALIZED VIEW mart.player_metric_adj AS
WITH adj AS (
  SELECT pm.player_id, pm.competition_id, pm.season, pm.metric, pm.position_group, pm.minutes, pm.eligible, pm.scored,
         pm.value_model AS value, d.direction, c.country,
         CASE WHEN pm.metric IN ('tackles90','interceptions90','recoveries90','blocks90','clearances90')
              THEN 1.0
            WHEN pm.metric IN ('goals90','np_goals90','assists90','ga90','shots90','shots_on90','shot_on_pct','conversion',
            'key_passes90','dribbles90','fouls_drawn90','npxg90','npxg_shot','goals_xg90','xag90','sca90',
            'sca_open90','xt90','passes_box90','prog_carries90','carries_final3_90','xg_buildup90')
              THEN coalesce(cl.strength_attack, cl.strength) ELSE coalesce(cl.strength_other, cl.strength) END AS strength,
         CASE d.kind
           WHEN 'per90' THEN CASE WHEN d.direction = 1 THEN pm.value_model * (CASE WHEN pm.metric IN ('tackles90','interceptions90','recoveries90','blocks90','clearances90') THEN 1.0 WHEN pm.metric IN ('goals90','np_goals90','assists90','ga90','shots90','shots_on90','shot_on_pct','conversion',
            'key_passes90','dribbles90','fouls_drawn90','npxg90','npxg_shot','goals_xg90','xag90','sca90',
            'sca_open90','xt90','passes_box90','prog_carries90','carries_final3_90','xg_buildup90') THEN coalesce(cl.strength_attack, cl.strength) ELSE coalesce(cl.strength_other, cl.strength) END)::float8
                                  ELSE pm.value_model / (CASE WHEN pm.metric IN ('tackles90','interceptions90','recoveries90','blocks90','clearances90') THEN 1.0 WHEN pm.metric IN ('goals90','np_goals90','assists90','ga90','shots90','shots_on90','shot_on_pct','conversion',
            'key_passes90','dribbles90','fouls_drawn90','npxg90','npxg_shot','goals_xg90','xag90','sca90',
            'sca_open90','xt90','passes_box90','prog_carries90','carries_final3_90','xg_buildup90') THEN coalesce(cl.strength_attack, cl.strength) ELSE coalesce(cl.strength_other, cl.strength) END)::float8 END
           WHEN 'rate'  THEN CASE WHEN d.direction = 1 THEN pm.value_model * sqrt((CASE WHEN pm.metric IN ('tackles90','interceptions90','recoveries90','blocks90','clearances90') THEN 1.0 WHEN pm.metric IN ('goals90','np_goals90','assists90','ga90','shots90','shots_on90','shot_on_pct','conversion',
            'key_passes90','dribbles90','fouls_drawn90','npxg90','npxg_shot','goals_xg90','xag90','sca90',
            'sca_open90','xt90','passes_box90','prog_carries90','carries_final3_90','xg_buildup90') THEN coalesce(cl.strength_attack, cl.strength) ELSE coalesce(cl.strength_other, cl.strength) END)::float8)
                                  ELSE pm.value_model / sqrt((CASE WHEN pm.metric IN ('tackles90','interceptions90','recoveries90','blocks90','clearances90') THEN 1.0 WHEN pm.metric IN ('goals90','np_goals90','assists90','ga90','shots90','shots_on90','shot_on_pct','conversion',
            'key_passes90','dribbles90','fouls_drawn90','npxg90','npxg_shot','goals_xg90','xag90','sca90',
            'sca_open90','xt90','passes_box90','prog_carries90','carries_final3_90','xg_buildup90') THEN coalesce(cl.strength_attack, cl.strength) ELSE coalesce(cl.strength_other, cl.strength) END)::float8) END
           WHEN 'diff'  THEN pm.value_model
           ELSE 6 + (pm.value_model - 6) * (CASE WHEN pm.metric IN ('tackles90','interceptions90','recoveries90','blocks90','clearances90') THEN 1.0 WHEN pm.metric IN ('goals90','np_goals90','assists90','ga90','shots90','shots_on90','shot_on_pct','conversion',
            'key_passes90','dribbles90','fouls_drawn90','npxg90','npxg_shot','goals_xg90','xag90','sca90',
            'sca_open90','xt90','passes_box90','prog_carries90','carries_final3_90','xg_buildup90') THEN coalesce(cl.strength_attack, cl.strength) ELSE coalesce(cl.strength_other, cl.strength) END)::float8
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
         count(*) FILTER (WHERE eligible) OVER (PARTITION BY season, country, position_group, metric) AS group_size_c,
         avg(a.value_adj * a.direction) FILTER (WHERE eligible) OVER (PARTITION BY season, position_group, metric) AS mu,
         stddev_pop(a.value_adj * a.direction) FILTER (WHERE eligible) OVER (PARTITION BY season, position_group, metric) AS sd,
         avg(a.value_adj * a.direction) FILTER (WHERE eligible) OVER (PARTITION BY season, country, position_group, metric) AS mu_c,
         stddev_pop(a.value_adj * a.direction) FILTER (WHERE eligible) OVER (PARTITION BY season, country, position_group, metric) AS sd_c
  FROM adj a
)
SELECT player_id, competition_id, season, position_group, metric, country, value, value_adj, strength, minutes, eligible, scored,
       CASE WHEN ord IS NOT NULL AND group_size > 0
            THEN round(100 * LEAST(1, below::numeric / GREATEST(group_size - 1, 1)), 1)::numeric(4, 1) END AS percentile_adj,
       CASE WHEN ord IS NOT NULL AND group_size_c > 0
            THEN round(100 * LEAST(1, below_c::numeric / GREATEST(group_size_c - 1, 1)), 1)::numeric(4, 1) END AS percentile_country,
       CASE WHEN ord IS NOT NULL AND group_size > 0
            THEN round(50 + 50.0 / 3 * GREATEST(-3, LEAST(3, (CASE WHEN sd > 1e-9 * (abs(mu) + 1) THEN (ord - mu) / sd ELSE 0 END)::numeric)), 1)::numeric(4, 1) END AS zp_adj,
       CASE WHEN ord IS NOT NULL AND group_size_c > 0
            THEN round(50 + 50.0 / 3 * GREATEST(-3, LEAST(3, (CASE WHEN sd_c > 1e-9 * (abs(mu_c) + 1) THEN (ord - mu_c) / sd_c ELSE 0 END)::numeric)), 1)::numeric(4, 1) END AS zp_country
FROM r;

CREATE UNIQUE INDEX ON mart.player_metric_adj (player_id, competition_id, season, metric);

DO $do$
DECLARE r record; i text;
BEGIN
  FOR r IN SELECT * FROM _redo ORDER BY lvl, name LOOP
    EXECUTE format('CREATE %s %s AS %s', CASE r.relkind WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'VIEW' END, r.name, r.def);
    FOREACH i IN ARRAY r.idx LOOP
      EXECUTE i;
    END LOOP;
  END LOOP;
  EXECUTE 'CREATE VIEW mart.player_card AS ' || (SELECT def FROM _card);
END $do$;

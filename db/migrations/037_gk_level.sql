-- Goleiro no score mundo e país: gols sofridos e % de defesas dependem dos ataques da liga, então comparar goleiros de
-- ligas diferentes por eles dá nota alta a quem joga contra ataques fracos (o goleiro médio da Série B ficava com ~75).
-- Agora o goleiro é medido contra os da própria liga (mart.player_score) e somado à distância da liga, em desvios-padrão,
-- medida com quem trocou de liga no mesmo país (gk_level.py). Jogador de linha não muda.
CREATE TABLE mart.gk_league_gap (
  competition_id int PRIMARY KEY REFERENCES core.competition,
  gap            numeric(6, 3) NOT NULL,     -- usado: distância até a liga principal do país, em desvios-padrão do score na liga
  gap_gk         numeric(6, 3),              -- medida só com goleiros
  gap_field      numeric(6, 3),              -- medida com jogadores de linha (a referência para onde a dos goleiros é puxada)
  movers         int NOT NULL DEFAULT 0,
  computed_at    timestamptz NOT NULL DEFAULT now()
);
INSERT INTO etl.setting (key, value, note) VALUES
  ('gk_gap_prior', '40', 'goleiros que trocaram de liga equivalentes à distância medida nos jogadores de linha (gk_level.py)')
ON CONFLICT (key) DO NOTHING;

CREATE TEMP TABLE _custom (name text PRIMARY KEY, sql text) ON COMMIT DROP;
INSERT INTO _custom VALUES
  ('mart.player_score_adj', $q$CREATE MATERIALIZED VIEW mart.player_score_adj AS
WITH cfg AS (SELECT coalesce((SELECT value FROM etl.setting WHERE key = 'score_method'), 'z') AS method),
w AS (
  SELECT x.player_id, x.competition_id, x.season, x.position_group, bool_or(x.eligible) AS eligible,
         sum(pw.weight * CASE WHEN cfg.method = 'pct' THEN x.percentile_adj ELSE x.zp_adj END) AS wsum,
         sum(pw.weight) FILTER (WHERE x.percentile_adj IS NOT NULL) AS wavail
  FROM mart.player_metric_adj x
  CROSS JOIN cfg
  JOIN mart.profile_weight pw ON pw.profile = x.position_group AND pw.metric = x.metric AND pw.weight > 0
  WHERE x.scored
  GROUP BY 1, 2, 3, 4
), tot AS (
  SELECT profile, sum(weight) AS wtotal FROM mart.profile_weight WHERE weight > 0 GROUP BY 1
), s AS (
  SELECT w.*, w.wavail / t.wtotal AS cov,
         CASE WHEN w.wavail / t.wtotal < 0.5 THEN NULL
              -- goleiro: desvios acima da média da própria liga + distância da liga (gk_level.py)
              WHEN w.position_group IN ('gk', 'GK') AND (SELECT method FROM cfg) <> 'pct'
              THEN 50 + 50.0 / 3 * (coalesce((l.raw - l.raw_mu) / nullif(l.raw_sd, 0), 0) + coalesce(gg.gap, 0))
              ELSE w.wsum / w.wavail END AS raw
  FROM w JOIN tot t ON t.profile = w.position_group
  LEFT JOIN mart.player_score l ON l.player_id = w.player_id AND l.competition_id = w.competition_id AND l.season = w.season
  LEFT JOIN mart.gk_league_gap gg ON gg.competition_id = w.competition_id
), d AS (
  SELECT s.*, avg(raw) FILTER (WHERE eligible) OVER p AS mu, stddev_pop(raw) FILTER (WHERE eligible) OVER p AS sd
  FROM s WINDOW p AS (PARTITION BY season, position_group)
)
-- 'pct': média dos percentis (o método antigo). 'z': média dos pontos levada à escala 0-100 pela distribuição normal
-- dos que têm o mínimo de minutos na mesma régua (1/(1+e^(-1,7017x)) ≈ Φ(x))
SELECT d.player_id, d.competition_id, d.season, d.position_group,
       round(d.cov, 2) AS coverage,
       CASE WHEN d.raw IS NULL THEN NULL
            WHEN (SELECT method FROM cfg) = 'pct' THEN round(d.raw, 1)
            ELSE round(100 / (1 + exp(-1.7017 * (d.raw - d.mu) / nullif(d.sd, 0))), 1) END AS score_adj,
       round(d.raw, 2) AS raw, round(d.mu, 3) AS raw_mu, round(d.sd, 3) AS raw_sd
FROM d$q$),
  ('mart.player_score_country', $q$CREATE MATERIALIZED VIEW mart.player_score_country AS
WITH cfg AS (SELECT coalesce((SELECT value FROM etl.setting WHERE key = 'score_method'), 'z') AS method),
w AS (
  SELECT x.player_id, x.competition_id, x.season, x.position_group, x.country, bool_or(x.eligible) AS eligible,
         sum(pw.weight * CASE WHEN cfg.method = 'pct' THEN x.percentile_country ELSE x.zp_country END) AS wsum,
         sum(pw.weight) FILTER (WHERE x.percentile_country IS NOT NULL) AS wavail
  FROM mart.player_metric_country x
  CROSS JOIN cfg
  JOIN mart.profile_weight pw ON pw.profile = x.position_group AND pw.metric = x.metric AND pw.weight > 0
  WHERE x.scored
  GROUP BY 1, 2, 3, 4, 5
), tot AS (
  SELECT profile, sum(weight) AS wtotal FROM mart.profile_weight WHERE weight > 0 GROUP BY 1
), s AS (
  SELECT w.*, w.wavail / t.wtotal AS cov,
         CASE WHEN w.wavail / t.wtotal < 0.5 THEN NULL
              -- goleiro: desvios acima da média da própria liga + distância da liga (gk_level.py)
              WHEN w.position_group IN ('gk', 'GK') AND (SELECT method FROM cfg) <> 'pct'
              THEN 50 + 50.0 / 3 * (coalesce((l.raw - l.raw_mu) / nullif(l.raw_sd, 0), 0) + coalesce(gg.gap, 0))
              ELSE w.wsum / w.wavail END AS raw
  FROM w JOIN tot t ON t.profile = w.position_group
  LEFT JOIN mart.player_score l ON l.player_id = w.player_id AND l.competition_id = w.competition_id AND l.season = w.season
  LEFT JOIN mart.gk_league_gap gg ON gg.competition_id = w.competition_id
), d AS (
  SELECT s.*, avg(raw) FILTER (WHERE eligible) OVER p AS mu, stddev_pop(raw) FILTER (WHERE eligible) OVER p AS sd
  FROM s WINDOW p AS (PARTITION BY season, country, position_group)
)
-- 'pct': média dos percentis (o método antigo). 'z': média dos pontos levada à escala 0-100 pela distribuição normal
-- dos que têm o mínimo de minutos na mesma régua (1/(1+e^(-1,7017x)) ≈ Φ(x))
SELECT d.player_id, d.competition_id, d.season, d.position_group,
       round(d.cov, 2) AS coverage,
       CASE WHEN d.raw IS NULL THEN NULL
            WHEN (SELECT method FROM cfg) = 'pct' THEN round(d.raw, 1)
            ELSE round(100 / (1 + exp(-1.7017 * (d.raw - d.mu) / nullif(d.sd, 0))), 1) END AS score_country,
       round(d.raw, 2) AS raw, round(d.mu, 3) AS raw_mu, round(d.sd, 3) AS raw_sd
FROM d$q$);

CREATE TEMP TABLE _redo ON COMMIT DROP AS
WITH RECURSIVE d(oid, lvl) AS (
  SELECT v::regclass::oid, 1 FROM unnest(ARRAY['mart.player_score_adj', 'mart.player_score_country']) v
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

DROP MATERIALIZED VIEW mart.player_score_adj, mart.player_score_country CASCADE;

DO $do$
DECLARE r record; i text; c text;
BEGIN
  FOR r IN SELECT * FROM _redo ORDER BY lvl, name LOOP
    SELECT sql INTO c FROM _custom WHERE name = r.name;
    IF c IS NOT NULL THEN
      EXECUTE c;
    ELSE
      EXECUTE format('CREATE %s %s AS %s', CASE r.relkind WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'VIEW' END, r.name, r.def);
    END IF;
    FOREACH i IN ARRAY r.idx LOOP
      EXECUTE i;
    END LOOP;
  END LOOP;
END $do$;

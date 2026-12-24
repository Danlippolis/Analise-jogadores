"""Validação preditiva: o score de uma temporada diz algo sobre a seguinte?

Três checagens, gravadas em mart.predictive_check e mostradas no site:

  ano_a_ano   correlação entre o score mundial de um jogador no ano t e no ano t+1 (mínimo de minutos
              nos dois). Comparação: a mesma correlação para a nota média da API.
  trocou_liga jogadores cuja liga principal mudou de t para t+1. Se o score mundial faz o ajuste de liga
              direito, ele deve prever o ano seguinte melhor que o score dentro da liga, e quem sobe de
              liga deve cair no score da liga mais do que no mundial.
  times       o elenco de t+1, avaliado pelo score que cada jogador teve em t (peso = minutos em t+1),
              contra o saldo de gols por jogo do time em t+1 (padronizado dentro da liga). Comparação:
              o próprio saldo do time em t, no mesmo grupo de times. Os pesos do score foram ajustados com
              saldos de gols de temporadas passadas, então há um pouco de vazamento: leia como indício.
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict

import psycopg
from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)

STRENGTH_GAP = 0.05      # diferença de força que conta como "liga mais forte/mais fraca"
TEAM_COVERAGE = 0.5      # parte dos minutos de t+1 que precisa ter score em t


def pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def _r(v: float | None) -> float | None:
    return None if v is None else round(v, 3)


def _min_minutes(conn) -> int:
    row = conn.execute("SELECT value FROM etl.setting WHERE key = 'min_minutes'").fetchone()
    return int(row[0]) if row else 450


def year_to_year(conn, min_minutes: int) -> dict:
    rows = conn.execute(
        """WITH s AS (
             SELECT pss.player_id, pss.season, pss.score_adj::float AS adj, pss.score_own::float AS own,
                    pss.minutes, coalesce(cs.strength_full, cl.strength)::float AS strength, pss.main_competition_id AS comp,
                    (SELECT sum(ps.rating * ps.minutes) / nullif(sum(ps.minutes) FILTER (WHERE ps.rating IS NOT NULL), 0)
                     FROM mart.player_season ps
                     WHERE ps.player_id = pss.player_id AND ps.season = pss.season AND ps.rating IS NOT NULL)::float AS rating
             FROM mart.player_season_score pss
             JOIN mart.competition_level cl ON cl.competition_id = pss.main_competition_id
             -- direção da troca pela diferença de produção entre as ligas (o nível inteiro, não o que o score usa)
             LEFT JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition'
                                         AND x.internal_id = pss.main_competition_id
             LEFT JOIN mart.competition_strength cs ON cs.source = x.source AND cs.external_id = x.external_id
             WHERE pss.minutes >= %s AND pss.score_adj IS NOT NULL AND pss.position_group NOT IN ('gk', 'GK'))
           SELECT a.adj, b.adj, a.own, b.own, a.rating, b.rating, a.strength, b.strength, a.comp <> b.comp
           FROM s a JOIN s b ON b.player_id = a.player_id AND b.season = a.season + 1""", (min_minutes,)).fetchall()
    return [dict(zip(("adj0", "adj1", "own0", "own1", "rat0", "rat1", "str0", "str1", "moved"), r)) for r in rows]


def _corr(rows, a, b):
    pairs = [(r[a], r[b]) for r in rows if r[a] is not None and r[b] is not None]
    return pearson([p[0] for p in pairs], [p[1] for p in pairs]), len(pairs)


def check_players(conn, min_minutes: int) -> list[dict]:
    rows = year_to_year(conn, min_minutes)
    out = []
    r_adj, n = _corr(rows, "adj0", "adj1")
    r_rat, n_rat = _corr(rows, "rat0", "rat1")
    r_own, _ = _corr(rows, "own0", "own1")
    if r_adj is not None:
        out.append({"check_key": "ano_a_ano", "label": "Score mundial no ano t × ano t+1 (mesmo jogador)", "n": n,
                    "value": _r(r_adj), "baseline": _r(r_rat), "baseline_label": "Nota média da API, t × t+1",
                    "extra": {"score_liga": _r(r_own), "n_rating": n_rat}})
    movers = [r for r in rows if r["moved"]]
    m_adj, n_m = _corr(movers, "adj0", "adj1")
    m_own, _ = _corr(movers, "own0", "own1")
    if m_adj is not None:
        groups = {}
        for name, test in (("subiu", lambda r: r["str1"] - r["str0"] > STRENGTH_GAP),
                           ("desceu", lambda r: r["str0"] - r["str1"] > STRENGTH_GAP),
                           ("mesmo_nivel", lambda r: abs(r["str1"] - r["str0"]) <= STRENGTH_GAP)):
            g = [r for r in movers if test(r) and r["own0"] is not None and r["own1"] is not None]
            if g:
                groups[name] = {"n": len(g),
                                "delta_liga": round(sum(r["own1"] - r["own0"] for r in g) / len(g), 1),
                                "delta_mundo": round(sum(r["adj1"] - r["adj0"] for r in g) / len(g), 1)}
        stay = [r for r in rows if not r["moved"] and r["own0"] is not None and r["own1"] is not None]
        if stay:
            groups["ficou"] = {"n": len(stay),
                               "delta_liga": round(sum(r["own1"] - r["own0"] for r in stay) / len(stay), 1),
                               "delta_mundo": round(sum(r["adj1"] - r["adj0"] for r in stay) / len(stay), 1)}
        out.append({"check_key": "trocou_liga", "label": "Quem trocou de liga: score mundial t × t+1", "n": n_m,
                    "value": _r(m_adj), "baseline": _r(m_own), "baseline_label": "Score dentro da liga, t × t+1",
                    "extra": groups})
    return out


def check_teams(conn) -> dict | None:
    rows = conn.execute(
        """WITH roster AS (
             SELECT ps.main_team_id AS team_id, ps.competition_id, ps.season, ps.minutes::float AS minutes,
                    prev.score_adj::float AS prev_score
             FROM mart.player_season ps
             JOIN mart.player_group g USING (player_id, competition_id, season)
             LEFT JOIN mart.player_season_score prev ON prev.player_id = ps.player_id AND prev.season = ps.season - 1
             WHERE ps.main_team_id IS NOT NULL AND ps.minutes > 0 AND g.position_group NOT IN ('gk', 'GK'))
           SELECT r.competition_id, r.season, r.team_id,
                  sum(r.prev_score * r.minutes) FILTER (WHERE r.prev_score IS NOT NULL)
                    / nullif(sum(r.minutes) FILTER (WHERE r.prev_score IS NOT NULL), 0) AS roster_score,
                  sum(r.minutes) FILTER (WHERE r.prev_score IS NOT NULL) / sum(r.minutes) AS coverage,
                  t.gd_per_game::float, prev_t.gd_per_game::float
           FROM roster r
           JOIN mart.team_season_result t ON t.team_id = r.team_id AND t.competition_id = r.competition_id
                                         AND t.season = r.season
           LEFT JOIN mart.team_season_result prev_t ON prev_t.team_id = r.team_id
                                                   AND prev_t.competition_id = r.competition_id
                                                   AND prev_t.season = r.season - 1
           GROUP BY r.competition_id, r.season, r.team_id, t.gd_per_game, prev_t.gd_per_game""").fetchall()
    by_cs = defaultdict(list)
    for comp, season, team, score, cov, gd, gd_prev in rows:
        by_cs[(comp, season)].append({"score": score, "cov": cov or 0, "gd": gd, "gd_prev": gd_prev})

    def z(vals):
        n = len(vals)
        if n < 3:
            return None
        m = sum(vals) / n
        sd = math.sqrt(sum((v - m) ** 2 for v in vals) / n)
        return [(v - m) / sd for v in vals] if sd > 0 else None

    xs, ys, sub_x, sub_y, sub_base = [], [], [], [], []
    for teams in by_cs.values():
        ok = [t for t in teams if t["score"] is not None and t["cov"] >= TEAM_COVERAGE and t["gd"] is not None]
        if len(ok) < 4:
            continue
        zs, zg = z([t["score"] for t in ok]), z([t["gd"] for t in ok])
        if not zs or not zg:
            continue
        xs += zs
        ys += zg
        both = [i for i, t in enumerate(ok) if t["gd_prev"] is not None]
        zp = z([ok[i]["gd_prev"] for i in both]) if len(both) >= 4 else None
        zs2, zg2 = (z([ok[i]["score"] for i in both]), z([ok[i]["gd"] for i in both])) if zp else (None, None)
        if zp and zs2 and zg2:
            sub_x += zs2
            sub_y += zg2
            sub_base += zp
    r_all = pearson(xs, ys)
    if r_all is None:
        return None
    r_sub, r_base = pearson(sub_x, sub_y), pearson(sub_base, sub_y)
    return {"check_key": "times", "label": "Elenco de t+1 avaliado pelo score de t × saldo de gols em t+1",
            "n": len(xs), "value": _r(r_all), "baseline": _r(r_base),
            "baseline_label": "Saldo de gols do próprio time em t",
            "extra": {"n_comparavel": len(sub_x), "score_no_mesmo_grupo": _r(r_sub),
                      "cobertura_minima": TEAM_COVERAGE}}


BANDS = (("180-299", 180, 300), ("300-449", 300, 450), ("450-899", 450, 900), ("900+", 900, 10 ** 6))
MIN_PAIRS = 30


def check_small_samples(conn) -> dict | None:
    """Score de quem jogou pouco está inflado? Mesmo jogador, mesma competição: score em t (por faixa de
    minutos) e em t+1 com 900+ min. Se o score de uma faixa estivesse inflado, ele cairia mais no ano seguinte
    que o de quem jogou muito. Também escolhe score_show_minutes: a menor faixa abaixo de 450 min a partir da
    qual todas as faixas passam (pelo menos MIN_PAIRS pares e diferença para a de 900+ dentro da tolerância)."""
    case = " ".join(f"WHEN a.minutes < {hi} THEN '{k}'" for k, lo, hi in BANDS)
    rows = conn.execute(
        f"""WITH s AS (
             SELECT ps.player_id, ps.competition_id, ps.season, ps.minutes, sc.score::float8 AS score
             FROM mart.player_season ps
             JOIN mart.player_score sc USING (player_id, competition_id, season)
             JOIN mart.player_group g USING (player_id, competition_id, season)
             WHERE sc.score IS NOT NULL AND g.position_group NOT IN ('gk', 'GK'))
           SELECT CASE {case} END, count(*), avg(b.score - a.score), avg(a.score)
           FROM s a JOIN s b ON b.player_id = a.player_id AND b.competition_id = a.competition_id
                            AND b.season = a.season + 1 AND b.minutes >= 900
           WHERE a.minutes >= 180
           GROUP BY 1""").fetchall()
    groups = {k: {"n": n, "queda": round(d, 1), "media": round(m, 1)} for k, n, d, m in rows}
    if "900+" not in groups:
        return None
    tol = _setting(conn, "score_bias_tolerance", 2.0)
    ref = groups["900+"]["queda"]
    for k, g in groups.items():
        g["ok"] = k == "900+" or (g["n"] >= MIN_PAIRS and abs(g["queda"] - ref) <= tol)
    show = 450
    for k, lo, hi in reversed(BANDS[:2]):          # 300-449, depois 180-299
        if groups.get(k, {}).get("ok"):
            show = lo
        else:
            break
    with conn.transaction():
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('score_show_minutes', %s,
                        'minutos a partir dos quais o score aparece; escolhido em predict.py')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", (str(show),))
    small = groups.get("180-299") or groups.get("300-449") or groups.get("450-899")
    return {"check_key": "poucos_minutos", "label": "Variação do score no ano seguinte (900+ min), por minutos no ano",
            "n": sum(g["n"] for g in groups.values()), "value": small["queda"] if small else None, "baseline": ref,
            "baseline_label": "Quem jogou 900+ min", "extra": {**groups, "mostra_a_partir_de": show, "tolerancia": tol}}


def check_role_blend(conn, min_minutes: int) -> dict | None:
    """O score pela função de cada jogo (roles_split.py) prevê o ano seguinte pelo menos tão bem quanto o de uma
    função só? Só muda para quem jogou em mais de uma função, então o teste é nesses jogadores (no ano t), contra os
    dois alvos no ano t+1 (o score combinado e o de uma função só), para não favorecer nenhum dos dois. Passa se o
    combinado não perde mais que role_blend_tolerance de correlação em nenhum dos alvos. Grava role_blend."""
    rows = conn.execute(
        """WITH s AS (
             SELECT f.player_id, f.season, sum(ps.minutes) AS minutes,
                    sum(f.score_adj_base * ps.minutes) / nullif(sum(ps.minutes) FILTER (WHERE f.score_adj_base IS NOT NULL), 0) AS base,
                    sum(coalesce(rb.score_adj, f.score_adj_base) * ps.minutes)
                      / nullif(sum(ps.minutes) FILTER (WHERE f.score_adj_base IS NOT NULL), 0) AS blend,
                    bool_or(rb.player_id IS NOT NULL) AS mixed
             FROM mart.player_score_final f
             JOIN mart.player_season ps USING (player_id, competition_id, season)
             LEFT JOIN mart.player_role_blend rb USING (player_id, competition_id, season)
             WHERE f.position_group NOT IN ('gk', 'GK')
             GROUP BY 1, 2)
           SELECT a.base::float, a.blend::float, b.base::float, b.blend::float, a.mixed
           FROM s a JOIN s b ON b.player_id = a.player_id AND b.season = a.season + 1
           WHERE a.minutes >= %s AND b.minutes >= %s AND a.base IS NOT NULL AND b.base IS NOT NULL""",
        (min_minutes, min_minutes)).fetchall()
    mixed = [r for r in rows if r[4]]
    tol = _setting(conn, "role_blend_tolerance", 0.005)
    fixed = int(_setting(conn, "role_blend_fixed", -1))
    corr = lambda rs, i, j: pearson([r[i] for r in rs], [r[j] for r in rs])
    res = {"n_mista": len(mixed), "n_todos": len(rows), "tolerancia": tol}
    if len(mixed) >= MIN_PAIRS:
        res.update({
            "uma_funcao_alvo_uma": _r(corr(mixed, 0, 2)), "combinado_alvo_uma": _r(corr(mixed, 1, 2)),
            "uma_funcao_alvo_combinado": _r(corr(mixed, 0, 3)), "combinado_alvo_combinado": _r(corr(mixed, 1, 3)),
            "uma_funcao_todos": _r(corr(rows, 0, 2)), "combinado_todos": _r(corr(rows, 1, 3)),
            "mudanca_media": round(sum(r[1] - r[0] for r in mixed) / len(mixed), 1),
        })
        ok = all(v is not None for v in (res["combinado_alvo_uma"], res["uma_funcao_alvo_uma"],
                                         res["combinado_alvo_combinado"], res["uma_funcao_alvo_combinado"]))
        passed = ok and res["combinado_alvo_uma"] >= res["uma_funcao_alvo_uma"] - tol \
            and res["combinado_alvo_combinado"] >= res["uma_funcao_alvo_combinado"] - tol
    else:
        passed = False
    res["passou"] = passed
    on = passed if fixed < 0 else fixed == 1
    res["ligado"] = on
    conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('role_blend', %s,
                    'usa o score combinado pela função de cada jogo (1) ou o de uma função só (0); escolhido em predict.py')
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", ("1" if on else "0",))
    conn.execute("REFRESH MATERIALIZED VIEW mart.player_season_score")
    log.info("score por função de cada jogo: %s", res)
    if len(mixed) < MIN_PAIRS:
        return None
    return {"check_key": "funcao_mista", "label": "Quem jogou em mais de uma função: score no ano t × score no ano t+1",
            "n": len(mixed), "value": res["combinado_alvo_uma"], "baseline": res["uma_funcao_alvo_uma"],
            "baseline_label": "Score de uma função só", "extra": res}


def _setting(conn, key: str, default: float) -> float:
    row = conn.execute("SELECT value FROM etl.setting WHERE key = %s", (key,)).fetchone()
    return float(row[0]) if row else default


def run(conn: psycopg.Connection) -> list[dict]:
    role = check_role_blend(conn, _min_minutes(conn))   # primeiro: decide qual score vale para as outras
    checks = check_players(conn, _min_minutes(conn))
    if role:
        checks.append(role)
    small = check_small_samples(conn)
    if small:
        checks.append(small)
    team = check_teams(conn)
    if team:
        checks.append(team)
    style = conn.execute("SELECT value FROM etl.setting WHERE key = 'style_drop'").fetchone()
    if style and style[0]:
        import json
        st = json.loads(style[0])
        roles = st.get("roles") or {}
        if roles:
            checks.append({"check_key": "estilo", "label": "Métricas de estilo no score de volante e meia central",
                           "n": sum(r.get("times", 0) for r in roles.values()),
                           "value": float(sum(len(r.get("fora", [])) for r in roles.values())), "baseline": None,
                           "baseline_label": "Com todas as métricas", "extra": st})
    adv = conn.execute("SELECT value FROM etl.setting WHERE key = 'adv_test'").fetchone()
    if adv and adv[0]:
        import json
        at = json.loads(adv[0])
        roles = at.get("roles") or {}
        if roles:
            checks.append({"check_key": "avancadas", "label": "Métricas da PitchAPI no score",
                           "n": sum(r.get("times", 0) for r in roles.values()),
                           "value": float(sum(len(r.get("entram", [])) for r in roles.values())), "baseline": None,
                           "baseline_label": "Sem as métricas da PitchAPI", "extra": at})
    conn.execute("DELETE FROM mart.predictive_check")
    for c in checks:
        conn.execute("""INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                     (c["check_key"], c["label"], c["n"], c["value"], c["baseline"], c["baseline_label"],
                      Jsonb(c["extra"])))
    for c in checks:
        log.info("preditivo %s: %s (comparação %s) n=%s", c["check_key"], c["value"], c["baseline"], c["n"])
    return checks

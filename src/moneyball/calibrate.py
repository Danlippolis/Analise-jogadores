"""Nível das ligas medido com jogadores que trocaram de liga.

Ideia: o mesmo jogador, em duas ligas, em temporadas vizinhas. Se a produção por 90 dele cai 20% ao subir
de liga, a liga nova é ~25% mais difícil. Modelo, por jogador i, métrica m e liga L:

    log(valor) = habilidade(i, m) − θ(L)          θ(Série A do Brasil) = 0;  nível = e^θ

Cada par de passagens do mesmo jogador dá uma equação θ(a) − θ(b) = log(valor em b) − log(valor em a),
pesada pelos minutos das duas. As equações viram um problema de mínimos quadrados (poucas ligas: resolvido
à mão, sem numpy). O nível usado mistura o medido com o a priori (Opta), pesado pelo número de jogadores:

    θ = (n × θ_medido + n0 × θ_Opta) / (n + n0)        n0 = etl.setting movers_prior

Idade: entre uma temporada e a seguinte, o jogador também envelhece. Quem sai do Brasil costuma ser jovem e ainda
melhorar, e essa melhora esconderia parte da queda pela liga mais difícil. Por isso, em cada par de temporadas
vizinhas, tiramos a variação esperada para a idade: a média, por métrica e faixa de idade de 2 anos, de quem ficou
na mesma liga (age_trend). Pares da mesma temporada (troca no meio do ano) não mudam.

Limitações: quem troca de liga também troca de time e de papel; quem sobe costuma ter feito uma temporada
acima do normal (volta à média). Com muitos jogadores esses efeitos se diluem, mas não somem.

Escala do nível no score (fit_level_scale): a produção ofensiva cai ao subir de liga, mas o score mundo é
feito de percentis de muitas métricas (passes, duelos, taxas) que mudam bem menos, e em métricas de
distribuição estreita (duelos %, finalizações no gol %) um ajuste pequeno vira um salto grande de percentil.
Por isso o nível entra no score como e^(λ·θ). Há um λ para o ataque (gols, finalizações, xG, criação) e outro
para passe e ações defensivas: cada um é medido para que, em média, o score mundo daquele grupo de quem troca
de liga não mude por causa da troca. Um λ único subcorrigia o ataque (a Série B quase não era descontada nas
métricas de finalização) e o topo da Série B com perfil de finalizador inflava no nível mundo.

n0 (movers_prior) também é escolhido nos dados: grade de candidatos, cada um com os λ refeitos, e fica o n0
em que o score mundo de t prevê melhor o de t+1 entre quem trocou de liga. O viés de seleção (quem sai da
Série B costuma vir de temporada acima da média) puxa o medido para cima; o prior da Opta segura isso.
"""
from __future__ import annotations

import json
import logging
import math
from collections import defaultdict

import psycopg

from .metrics import ATTACK_METRICS, anchor_strength, mix_theta

log = logging.getLogger(__name__)

REFERENCE = "71"  # Brasileirão Série A
# produção ofensiva individual por 90. Ficam de fora as ações defensivas e os passes: quem troca de liga
# costuma ir para um time de outro patamar (o promovido vira azarão), e aí defende mais e tem menos a bola,
# o que mexe nesses números por causa do time e esconde a diferença de nível.
BASKET = ("goals90", "assists90", "shots90", "shots_on90", "key_passes90", "dribbles90", "fouls_drawn90")
CLIP = 1.5  # |log da razão| acima disso é erro de dado ou papel muito diferente


AGE_MIN_PAIRS = 30   # pares de quem ficou na mesma liga para usar a faixa de idade; abaixo, a média da métrica


def age_band(age: int | None) -> int | None:
    """Faixa de 2 anos: ≤18, 19–20, ..., ≥31 (0 a 7)."""
    return None if age is None else min(max((age - 17) // 2, 0), 7)


def age_trend(stints: dict) -> dict:
    """{(métrica, faixa): log da variação média de uma temporada para a seguinte de quem ficou na mesma liga},
    pesada pelos minutos. stints[jogador][(liga, temporada)] = {"minutes", "age", "m": {métrica: valor}}."""
    acc = defaultdict(lambda: [0.0, 0.0, 0])
    for s in stints.values():
        for (lg, season), a in s.items():
            b = s.get((lg, season + 1))
            if not b or age_band(a.get("age")) is None:
                continue
            w = 1 / (1 / a["minutes"] + 1 / b["minutes"])
            for m in set(a["m"]) & set(b["m"]):
                d = math.log(b["m"][m]) - math.log(a["m"][m])
                if abs(d) <= CLIP:
                    for key in ((m, age_band(a["age"])), (m, None)):
                        x = acc[key]
                        x[0] += w * d
                        x[1] += w
                        x[2] += 1
    out = {}
    for (m, band), (sd, sw, n) in acc.items():
        if band is not None and n >= AGE_MIN_PAIRS:
            out[(m, band)] = sd / sw
    for (m, band), (sd, sw, n) in acc.items():   # faixa com poucos pares: a média da métrica
        if band is None and n >= AGE_MIN_PAIRS:
            for b in range(8):
                out.setdefault((m, b), sd / sw)
    return out


def _setting(conn: psycopg.Connection, key: str, default: float) -> float:
    row = conn.execute("SELECT value FROM etl.setting WHERE key = %s", (key,)).fetchone()
    return float(row[0]) if row else default


def solve(n: int, eqs: list[tuple[int, int, float, float]], ridge: float = 1e-6) -> list[float]:
    """Mínimos quadrados de θ(a) − θ(b) = d com peso w; índice −1 = referência (θ = 0)."""
    A = [[ridge if i == j else 0.0 for j in range(n)] for i in range(n)]
    b = [0.0] * n
    for a, c, d, w in eqs:
        for i, si in ((a, 1.0), (c, -1.0)):
            if i < 0:
                continue
            b[i] += w * si * d
            for j, sj in ((a, 1.0), (c, -1.0)):
                if j >= 0:
                    A[i][j] += w * si * sj
    # eliminação de Gauss com pivô parcial
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(A[r][col]))
        A[col], A[piv], b[col], b[piv] = A[piv], A[col], b[piv], b[col]
        for r in range(n):
            if r != col and A[col][col]:
                f = A[r][col] / A[col][col]
                A[r] = [x - f * y for x, y in zip(A[r], A[col])]
                b[r] -= f * b[col]
    return [b[i] / A[i][i] if A[i][i] else 0.0 for i in range(n)]


LAMBDAS = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)
MIN_SCALE_MOVERS = 30  # abaixo disso o nível entra inteiro (λ = 1)
N0_GRID = (40.0, 80.0, 120.0, 160.0, 200.0, 240.0, 320.0, 480.0)
MIN_N0_MOVERS = 30
PRIOR_BAND = 0.05          # força usada fica a ±5% do prior Opta
PRIOR_MIN_SHARE = 0.5      # o prior pesa pelo menos tanto quanto a amostra medida


def _crossing(points: list[tuple[float, float]]) -> float:
    """λ em que a inclinação cruza zero (interpolação linear); fica nas pontas se não cruzar."""
    if points[0][1] >= 0:
        return points[0][0]
    for (l0, s0), (l1, s1) in zip(points, points[1:]):
        if s0 < 0 <= s1:
            return l0 + (l1 - l0) * (-s0) / (s1 - s0)
    return points[-1][0]


def _metric_filter(group: str | None) -> str:
    if group == "attack":
        return "AND pa.metric = ANY(%s)"
    if group == "other":
        return "AND pa.metric <> ALL(%s)"
    return ""


def fit_level_scale(conn: psycopg.Connection, theta: dict[int, float], group: str | None = None) -> dict:
    """Mede λ: para cada λ da grade, recalcula percentil no mundo e score (sem goleiros, só quem tem o mínimo
    de minutos) e mede a inclinação da variação do score de quem trocou de liga contra a diferença de nível.
    theta = {competition_id: log do nível completo}. group = 'attack' | 'other' | None (todas as métricas).
    Devolve {"scale", "slopes", "movers"}."""
    if not theta:
        return {"scale": 1.0, "slopes": [], "movers": 0}
    ids, ths = list(theta), [theta[i] for i in theta]
    # a mesma conta do score: pontos por desvio-padrão (score_method 'z') ou percentil ('pct')
    method = conn.execute("SELECT value FROM etl.setting WHERE key = 'score_method'").fetchone()
    pc = ("percent_rank() OVER (PARTITION BY l, season, g, metric ORDER BY o)" if method and method[0] == "pct" else
          """(50 + 50.0 / 3 * GREATEST(-3, LEAST(3, CASE
                 WHEN stddev_pop(o) OVER w > 1e-9 * (abs(avg(o) OVER w) + 1)
                 THEN (o - avg(o) OVER w) / stddev_pop(o) OVER w ELSE 0 END))) / 100""")
    extra = _metric_filter(group)
    args: list = [list(LAMBDAS), ids, ths]
    if group in ("attack", "other"):
        args.append(list(ATTACK_METRICS))
    args.append(AGE_MIN_PAIRS)
    rows = conn.execute(
        """WITH lam AS (SELECT unnest(%s::float8[]) AS l),
           th AS (SELECT unnest(%s::int[]) AS competition_id, unnest(%s::float8[]) AS th),
           a AS (
             SELECT lam.l, pa.player_id, pa.competition_id, pa.season, pa.position_group AS g, pa.metric,
                    pa.value * exp(d.direction * (CASE d.kind WHEN 'rate' THEN 0.5 ELSE 1 END) * lam.l * th.th) * d.direction AS o
             FROM mart.player_metric_adj pa
             JOIN mart.metric_def d USING (metric)
             JOIN th USING (competition_id)
             CROSS JOIN lam
             WHERE pa.eligible AND d.kind IN ('per90', 'rate') AND pa.value IS NOT NULL
               AND pa.position_group NOT IN ('gk', 'GK') """ + extra + """),
           p AS (SELECT a.*, """ + pc + """ AS pc FROM a WINDOW w AS (PARTITION BY l, season, g, metric)),
           sc AS (SELECT p.l, p.player_id, p.competition_id, p.season, p.g, sum(w.weight * p.pc) / nullif(sum(w.weight), 0) AS s
                  FROM p JOIN mart.profile_weight w ON w.profile = p.g AND w.metric = p.metric AND w.weight > 0
                  GROUP BY 1, 2, 3, 4, 5),
           s AS (SELECT sc.*, th.th,
                        LEAST(GREATEST((sc.season - extract(year FROM pl.birth_date)::int - 17) / 2, 0), 7) AS band
                 FROM sc JOIN th USING (competition_id) JOIN core.player pl USING (player_id) WHERE sc.s IS NOT NULL),
           pr AS (SELECT a.l, b.th - a.th AS dth, b.s - a.s AS ds, a.competition_id = b.competition_id AS stay,
                         b.season = a.season AS same, a.band
                  FROM s a JOIN s b ON b.l = a.l AND b.player_id = a.player_id AND b.g = a.g
                   AND (b.season = a.season + 1 OR (b.season = a.season AND b.th > a.th AND b.competition_id <> a.competition_id))),
           -- variação de quem ficou na mesma liga, por faixa de idade (a da idade de quem trocou)
           tr AS (SELECT l, avg(ds) AS t FROM pr WHERE stay AND NOT same GROUP BY l),
           trb AS (SELECT l, band, avg(ds) AS t FROM pr WHERE stay AND NOT same GROUP BY l, band HAVING count(*) >= %s)
           SELECT pr.l, sum(dth * (ds - CASE WHEN same THEN 0 ELSE coalesce(trb.t, tr.t, 0) END)) FILTER (WHERE NOT stay)
                        / nullif(sum(dth ^ 2) FILTER (WHERE NOT stay), 0),
                  count(*) FILTER (WHERE NOT stay)
           FROM pr LEFT JOIN tr USING (l) LEFT JOIN trb ON trb.l = pr.l AND trb.band IS NOT DISTINCT FROM pr.band
           GROUP BY pr.l ORDER BY pr.l""",
        tuple(args)).fetchall()
    points = [(float(l), float(sl)) for l, sl, _ in rows if sl is not None]
    movers = max((int(n) for _, _, n in rows), default=0)
    # sem nenhuma liga dividindo temporada com outra, o score não muda com λ (inclinação ~0 em toda a grade):
    # não dá para medir, então o nível entra inteiro
    if len(points) < 2 or movers < MIN_SCALE_MOVERS or max(abs(sl) for _, sl in points) < 1e-4:
        return {"scale": 1.0, "slopes": points, "movers": movers}
    return {"scale": round(_crossing(points), 3), "slopes": [(l, round(sl * 100, 1)) for l, sl in points], "movers": movers}


def measure_mover_slope(conn: psycopg.Connection, theta: dict[int, float],
                        lam_attack: float, lam_other: float) -> dict:
    """Inclinação da variação do score mundo de quem trocou de liga, já com os dois λ aplicados.
    Perto de zero = a troca de liga, em média, não mexe no score mundo."""
    if not theta:
        return {"slope": None, "movers": 0, "mean_abs": None}
    ids, ths = list(theta), [theta[i] for i in theta]
    method = conn.execute("SELECT value FROM etl.setting WHERE key = 'score_method'").fetchone()
    pc = ("percent_rank() OVER (PARTITION BY season, g, metric ORDER BY o)" if method and method[0] == "pct" else
          """(50 + 50.0 / 3 * GREATEST(-3, LEAST(3, CASE
                 WHEN stddev_pop(o) OVER w > 1e-9 * (abs(avg(o) OVER w) + 1)
                 THEN (o - avg(o) OVER w) / stddev_pop(o) OVER w ELSE 0 END))) / 100""")
    row = conn.execute(
        """WITH th AS (SELECT unnest(%s::int[]) AS competition_id, unnest(%s::float8[]) AS th),
           a AS (
             SELECT pa.player_id, pa.competition_id, pa.season, pa.position_group AS g, pa.metric,
                    pa.value * exp(d.direction * (CASE d.kind WHEN 'rate' THEN 0.5 ELSE 1 END)
                      * CASE WHEN pa.metric = ANY(%s) THEN %s ELSE %s END * th.th) * d.direction AS o
             FROM mart.player_metric_adj pa
             JOIN mart.metric_def d USING (metric)
             JOIN th USING (competition_id)
             WHERE pa.eligible AND d.kind IN ('per90', 'rate') AND pa.value IS NOT NULL
               AND pa.position_group NOT IN ('gk', 'GK')),
           p AS (SELECT a.*, """ + pc + """ AS pc FROM a WINDOW w AS (PARTITION BY season, g, metric)),
           sc AS (SELECT p.player_id, p.competition_id, p.season, p.g, sum(w.weight * p.pc) / nullif(sum(w.weight), 0) AS s
                  FROM p JOIN mart.profile_weight w ON w.profile = p.g AND w.metric = p.metric AND w.weight > 0
                  GROUP BY 1, 2, 3, 4),
           s AS (SELECT sc.*, th.th,
                        LEAST(GREATEST((sc.season - extract(year FROM pl.birth_date)::int - 17) / 2, 0), 7) AS band
                 FROM sc JOIN th USING (competition_id) JOIN core.player pl USING (player_id) WHERE sc.s IS NOT NULL),
           pr AS (SELECT b.th - a.th AS dth, b.s - a.s AS ds, a.competition_id = b.competition_id AS stay,
                         b.season = a.season AS same, a.band
                  FROM s a JOIN s b ON b.player_id = a.player_id AND b.g = a.g
                   AND (b.season = a.season + 1 OR (b.season = a.season AND b.th > a.th AND b.competition_id <> a.competition_id))),
           tr AS (SELECT avg(ds) AS t FROM pr WHERE stay AND NOT same),
           trb AS (SELECT band, avg(ds) AS t FROM pr WHERE stay AND NOT same GROUP BY band HAVING count(*) >= %s)
           SELECT sum(dth * (ds - CASE WHEN same THEN 0 ELSE coalesce(trb.t, tr.t, 0) END)) FILTER (WHERE NOT stay)
                        / nullif(sum(dth ^ 2) FILTER (WHERE NOT stay), 0),
                  count(*) FILTER (WHERE NOT stay),
                  avg(abs(ds - CASE WHEN same THEN 0 ELSE coalesce(trb.t, tr.t, 0) END)) FILTER (WHERE NOT stay)
           FROM pr LEFT JOIN tr ON true LEFT JOIN trb ON trb.band IS NOT DISTINCT FROM pr.band""",
        (ids, ths, list(ATTACK_METRICS), lam_attack, lam_other, AGE_MIN_PAIRS)).fetchone()
    slope, movers, mean_abs = row if row else (None, 0, None)
    return {"slope": None if slope is None else round(float(slope) * 100, 2),
            "movers": int(movers or 0),
            "mean_abs": None if mean_abs is None else round(float(mean_abs) * 100, 2)}


def selection_gap(conn: psycopg.Connection, min_minutes: float) -> dict[str, float]:
    """Por liga: média do log da produção ofensiva de quem sai menos a de quem fica, na mesma temporada.

    Quem troca de liga costuma vir de temporada acima da média. Esse excesso encolhe a queda observada
    ao subir de liga e infla a força medida. O gap sai da cesta de ataque já usada na calibração.
    """
    rows = conn.execute(
        """WITH base AS (
             SELECT pm.player_id, x.external_id AS league, pm.season,
                    avg(ln(pm.value_padj)) AS lp
             FROM mart.player_metric pm
             JOIN mart.player_season ps USING (player_id, competition_id, season)
             JOIN mart.player_group g USING (player_id, competition_id, season)
             JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition'
                                    AND x.internal_id = pm.competition_id
             WHERE pm.metric = ANY(%s) AND ps.minutes >= %s AND pm.value_padj > 0
               AND g.position_group NOT IN ('gk', 'GK')
             GROUP BY 1, 2, 3),
           nxt AS (
             SELECT player_id, season, league FROM base)
           SELECT a.league,
                  avg(a.lp) FILTER (WHERE b.league IS NOT NULL AND b.league <> a.league) AS leavers,
                  avg(a.lp) FILTER (WHERE b.league IS NULL OR b.league = a.league) AS stayers,
                  count(*) FILTER (WHERE b.league IS NOT NULL AND b.league <> a.league) AS n_leave,
                  count(*) FILTER (WHERE b.league IS NULL OR b.league = a.league) AS n_stay
           FROM base a
           LEFT JOIN nxt b ON b.player_id = a.player_id AND b.season = a.season + 1
           GROUP BY a.league""",
        (list(BASKET), min_minutes)).fetchall()
    out = {}
    for lg, leavers, stayers, n_leave, n_stay in rows:
        if leavers is None or stayers is None or n_leave < 15 or n_stay < 15:
            continue
        gap = float(leavers) - float(stayers)
        if gap > 0:
            out[lg] = gap
    return out


def _theta_for_n0(prior: dict, movers: dict, theta_meas: list, idx: dict, n0: float,
                 min_share: float = PRIOR_MIN_SHARE) -> dict[str, tuple]:
    """Mistura medido + Opta. O prior pesa pelo menos min_share: n0 efetivo >= n × share/(1−share).
    prior[lg] = (strength_prior, strength_atual)."""
    full = {}
    for lg, (sp, _) in prior.items():
        n = len(movers.get(lg, ()))
        th = theta_meas[idx[lg]] if lg in idx and lg != REFERENCE and n else None
        n0_eff = n0
        if n and 0 < min_share < 1:
            n0_eff = max(n0, n * min_share / (1.0 - min_share))
        full[lg] = (0.0 if lg == REFERENCE else mix_theta(n, th, n0_eff, math.log(sp)), n, th)
    return full


def _write_strengths(conn, prior, movers, full, lam_attack: float, lam_other: float,
                     band: float = PRIOR_BAND) -> tuple[dict, bool]:
    out, changed = {}, False
    for lg, (sp, current) in prior.items():
        th_full, n, th = full[lg]
        if lg == REFERENCE:
            conn.execute("""UPDATE mart.competition_strength SET strength = 1, strength_attack = 1, strength_other = 1,
                            strength_movers = 1, movers = %s, calibrated_at = now() WHERE external_id = %s""",
                         (len(movers[lg]), lg))
            continue
        used_a = anchor_strength(math.exp(lam_attack * th_full), sp, band)
        used_o = anchor_strength(math.exp(lam_other * th_full), sp, band)
        used = math.sqrt(used_a * used_o)   # média geométrica, só para a página e o que ainda lê strength
        changed |= abs(used - current) > 0.0005
        conn.execute("""UPDATE mart.competition_strength
                        SET strength = %s, strength_attack = %s, strength_other = %s,
                            strength_full = %s, strength_movers = %s, movers = %s, calibrated_at = now()
                        WHERE external_id = %s""",
                     (round(used, 3), round(used_a, 3), round(used_o, 3),
                      round(math.exp(th_full), 3), None if th is None else round(math.exp(th), 3), n, lg))
        out[lg] = {"opta": sp, "movers": n, "medido": None if th is None else round(math.exp(th), 3),
                   "producao": round(math.exp(th_full), 3), "usado": round(used, 3),
                   "ataque": round(used_a, 3), "passe_defesa": round(used_o, 3)}
    return out, changed


def _refresh_scores(conn: psycopg.Connection) -> None:
    conn.execute("REFRESH MATERIALIZED VIEW mart.player_metric_adj")
    conn.execute("REFRESH MATERIALIZED VIEW mart.player_score")
    conn.execute("REFRESH MATERIALIZED VIEW mart.player_score_adj")
    conn.execute("REFRESH MATERIALIZED VIEW mart.player_score_country")
    conn.execute("REFRESH MATERIALIZED VIEW mart.player_season_score")


def _mover_predict(conn: psycopg.Connection) -> tuple[float | None, int]:
    """Correlação score mundo t × t+1 de quem trocou de liga (900+ min, sem goleiro)."""
    rows = conn.execute(
        """WITH s AS (
             SELECT pss.player_id, pss.season, pss.score_adj::float AS adj, pss.main_competition_id AS comp
             FROM mart.player_season_score pss
             WHERE pss.minutes >= 900 AND pss.score_adj IS NOT NULL AND pss.position_group NOT IN ('gk', 'GK'))
           SELECT a.adj, b.adj FROM s a JOIN s b ON b.player_id = a.player_id AND b.season = a.season + 1
           WHERE a.comp <> b.comp""").fetchall()
    if len(rows) < MIN_N0_MOVERS:
        return None, len(rows)
    xs, ys = [r[0] for r in rows], [r[1] for r in rows]
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    sxx = sum((a - mx) ** 2 for a in xs)
    syy = sum((b - my) ** 2 for b in ys)
    corr = sxy / math.sqrt(sxx * syy) if sxx and syy else None
    return corr, n


def fit_movers_prior(conn: psycopg.Connection, prior: dict, movers: dict, theta_meas: list, idx: dict,
                     comp_of: dict[str, int]) -> dict:
    """Escolhe n0 na grade: para cada candidato mistura θ, reestima os dois λ, grava as forças, recalcula
    o score mundo e mede a correlação t × t+1 de quem trocou de liga. Sem pares suficientes, fica 40."""
    fixed = _setting(conn, "movers_prior_fixed", -1)
    if fixed >= 0:
        return {"n0": fixed, "grid": [], "fixo": True, "movers": 0}
    old_n0 = _setting(conn, "movers_prior", 40)
    grid = []
    best = None
    n_movers = 0
    for n0 in N0_GRID:
        full = _theta_for_n0(prior, movers, theta_meas, idx, n0)
        theta = {comp_of[lg]: full[lg][0] for lg in full if lg in comp_of}
        lam_a = fit_level_scale(conn, theta, "attack")["scale"]
        lam_o = fit_level_scale(conn, theta, "other")["scale"]
        with conn.transaction():
            _write_strengths(conn, prior, movers, full, lam_a, lam_o)
        _refresh_scores(conn)
        corr, n_movers = _mover_predict(conn)
        grid.append({"n0": n0, "corr": None if corr is None else round(corr, 4),
                     "lambda_ataque": lam_a, "lambda_passe": lam_o, "movers": n_movers})
        if corr is None:
            continue
        if best is None or corr > best[0] + 1e-6 or (abs(corr - best[0]) <= 1e-6 and n0 > best[1]):
            # empate: n0 maior (prior mais forte), para o viés de seleção
            best = (corr, n0)
    if best is None:
        return {"n0": old_n0, "grid": grid, "movers": n_movers, "motivo": "poucos pares"}
    return {"n0": best[1], "corr": round(best[0], 4), "grid": grid, "movers": n_movers}


def calibrate(conn: psycopg.Connection) -> dict:
    min_minutes = _setting(conn, "movers_min_minutes", 900)
    n0 = _setting(conn, "movers_prior", 40)

    stints: dict[int, dict[tuple[str, int], dict]] = defaultdict(dict)
    for pid, league, season, metric, value, minutes, age in conn.execute(
            """SELECT pm.player_id, x.external_id, pm.season, pm.metric, pm.value_padj::float, ps.minutes,
                      pm.season - extract(year FROM p.birth_date)::int
               FROM mart.player_metric pm
               JOIN mart.player_season ps USING (player_id, competition_id, season)
               JOIN core.player p USING (player_id)
               JOIN mart.player_group g USING (player_id, competition_id, season)
               JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition'
                                      AND x.internal_id = pm.competition_id
               WHERE pm.metric = ANY(%s) AND ps.minutes >= %s AND pm.value_padj > 0
                 AND g.position_group NOT IN ('gk', 'GK')""", (list(BASKET), min_minutes)):
        st = stints[pid].setdefault((league, season), {"minutes": minutes, "age": age, "m": {}})
        st["m"][metric] = value

    leagues = sorted({lg for s in stints.values() for lg, _ in s} - {REFERENCE})
    idx = {lg: i for i, lg in enumerate(leagues)}
    idx[REFERENCE] = -1
    trend = age_trend(stints)
    eqs, movers = [], defaultdict(set)
    for pid, s in stints.items():
        keys = sorted(s)
        for i, ka in enumerate(keys):
            for kb in keys[i + 1:]:
                if ka[0] == kb[0] or abs(ka[1] - kb[1]) > 1:
                    continue
                a, b = s[ka], s[kb]
                w = 1 / (1 / a["minutes"] + 1 / b["minutes"]) / 900
                common = set(a["m"]) & set(b["m"])
                # o mais velho dos dois tem um ano a mais: tira a variação esperada para a idade
                early, sign = (a, 1) if kb[1] > ka[1] else (b, -1) if ka[1] > kb[1] else (None, 0)
                band = age_band(early.get("age")) if early else None
                for m in common:
                    d = math.log(b["m"][m]) - math.log(a["m"][m])  # = θ(liga a) − θ(liga b)
                    if band is not None:
                        d -= sign * trend.get((m, band), 0.0)
                    if abs(d) <= CLIP:
                        eqs.append((idx[ka[0]], idx[kb[0]], d, w / len(common)))
                if common:
                    movers[ka[0]].add(pid)
                    movers[kb[0]].add(pid)

    theta = solve(len(leagues), eqs) if leagues else []
    gaps = selection_gap(conn, min_minutes)
    for lg, gap in gaps.items():
        if lg in idx and lg != REFERENCE:
            theta[idx[lg]] -= gap          # força medida alta demais: o viés de quem sai
    prior = {lg: (sp, ex) for lg, sp, ex in conn.execute(
        "SELECT external_id, coalesce(strength_prior, strength)::float, strength::float FROM mart.competition_strength")}
    comp_of = {ext: cid for cid, ext in conn.execute(
        """SELECT internal_id, external_id FROM core.external_id
           WHERE source = 'api_football' AND entity = 'competition'""")}
    band = _setting(conn, "league_prior_band", PRIOR_BAND)
    min_share = _setting(conn, "movers_prior_min_share", PRIOR_MIN_SHARE)
    n0_fit = fit_movers_prior(conn, prior, movers, theta, idx, comp_of)
    n0 = float(n0_fit["n0"])
    full = _theta_for_n0(prior, movers, theta, idx, n0, min_share)
    comp_theta = {comp_of[ext]: full[ext][0] for ext in full if ext in comp_of}
    fixed = _setting(conn, "level_scale_fixed", -1)
    if fixed >= 0:
        scale_a = scale_o = {"scale": fixed, "slopes": [], "movers": 0}
    else:
        scale_a = fit_level_scale(conn, comp_theta, "attack")
        scale_o = fit_level_scale(conn, comp_theta, "other")
    lam_a, lam_o = scale_a["scale"], scale_o["scale"]
    slope_before = measure_mover_slope(conn, comp_theta, _setting(conn, "level_scale", 1.0),
                                       _setting(conn, "level_scale", 1.0))
    slope_after = measure_mover_slope(conn, comp_theta, lam_a, lam_o)
    out, changed = {"escala_ataque": scale_a, "escala_passe": scale_o, "n0": n0_fit,
                    "inclinacao_antes": slope_before, "inclinacao_depois": slope_after}, False
    with conn.transaction():
        old_a = _setting(conn, "level_scale_attack", _setting(conn, "level_scale", 1.0))
        old_o = _setting(conn, "level_scale_other", _setting(conn, "level_scale", 1.0))
        old_n0 = _setting(conn, "movers_prior", 40)
        changed |= abs(old_a - lam_a) > 0.005 or abs(old_o - lam_o) > 0.005 or abs(old_n0 - n0) > 0.5
        for key, val, note in (
            ("level_scale", str(round((lam_a + lam_o) / 2, 3)),
             "média dos dois λ (ataque e passe/defesa); o score usa cada um no seu grupo"),
            ("level_scale_attack", str(lam_a),
             "λ do ataque no score mundo/país (0 a 1), medido em calibrate.py"),
            ("level_scale_other", str(lam_o),
             "λ de passe e ações defensivas no score mundo/país (0 a 1), medido em calibrate.py"),
            ("movers_prior", str(n0),
             "quantos jogadores que trocaram de liga valem o nível a priori (Opta) na mistura"),
            ("level_scale_fit", json.dumps({"ataque": scale_a, "passe": scale_o, "n0": n0_fit,
                                            "inclinacao_antes": slope_before, "inclinacao_depois": slope_after},
                                           ensure_ascii=False),
             "calibração de λ por grupo, n0 e estabilidade de quem troca de liga"),
        ):
            conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES (%s, %s, %s)
                            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", (key, val, note))
        written, ch = _write_strengths(conn, prior, movers, full, lam_a, lam_o, band)
        changed |= ch
        out.update(written)
    if n0_fit["grid"]:
        _refresh_scores(conn)     # a grade deixou os scores com a força do último n0 testado, não com a do escolhido
    log.info("nível das ligas: %s", out)
    return {"leagues": out, "changed": changed, "equations": len(eqs),
            "scale": round((lam_a + lam_o) / 2, 3), "scale_attack": lam_a, "scale_other": lam_o, "n0": n0,
            "band": band, "selection_gap": {k: round(v, 3) for k, v in gaps.items()}}

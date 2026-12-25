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
Por isso o nível entra no score como e^(λ·θ), com λ medido de modo que, em média, o score mundo de quem troca
de liga não mude por causa da troca: a inclinação da variação do score (menos a variação de quem ficou na
mesma liga) contra a diferença de nível entre as ligas deve ser zero.
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict

import psycopg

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


def _crossing(points: list[tuple[float, float]]) -> float:
    """λ em que a inclinação cruza zero (interpolação linear); fica nas pontas se não cruzar."""
    if points[0][1] >= 0:
        return points[0][0]
    for (l0, s0), (l1, s1) in zip(points, points[1:]):
        if s0 < 0 <= s1:
            return l0 + (l1 - l0) * (-s0) / (s1 - s0)
    return points[-1][0]


def fit_level_scale(conn: psycopg.Connection, theta: dict[int, float]) -> dict:
    """Mede λ: para cada λ da grade, recalcula percentil no mundo e score (sem goleiros, só quem tem o mínimo
    de minutos) e mede a inclinação da variação do score de quem trocou de liga contra a diferença de nível.
    theta = {competition_id: log do nível completo}. Devolve {"scale", "slopes", "movers"}."""
    if not theta:
        return {"scale": 1.0, "slopes": [], "movers": 0}
    ids, ths = list(theta), [theta[i] for i in theta]
    # a mesma conta do score: pontos por desvio-padrão (score_method 'z') ou percentil ('pct')
    method = conn.execute("SELECT value FROM etl.setting WHERE key = 'score_method'").fetchone()
    pc = ("percent_rank() OVER (PARTITION BY l, season, g, metric ORDER BY o)" if method and method[0] == "pct" else
          """(50 + 50.0 / 3 * GREATEST(-3, LEAST(3, CASE
                 WHEN stddev_pop(o) OVER w > 1e-9 * (abs(avg(o) OVER w) + 1)
                 THEN (o - avg(o) OVER w) / stddev_pop(o) OVER w ELSE 0 END))) / 100""")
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
               AND pa.position_group NOT IN ('gk', 'GK')),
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
        (list(LAMBDAS), ids, ths, AGE_MIN_PAIRS)).fetchall()
    points = [(float(l), float(sl)) for l, sl, _ in rows if sl is not None]
    movers = max((int(n) for _, _, n in rows), default=0)
    # sem nenhuma liga dividindo temporada com outra, o score não muda com λ (inclinação ~0 em toda a grade):
    # não dá para medir, então o nível entra inteiro
    if len(points) < 2 or movers < MIN_SCALE_MOVERS or max(abs(sl) for _, sl in points) < 1e-4:
        return {"scale": 1.0, "slopes": points, "movers": movers}
    return {"scale": round(_crossing(points), 3), "slopes": [(l, round(sl * 100, 1)) for l, sl in points], "movers": movers}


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
    prior = {lg: (sp, ex) for lg, sp, ex in conn.execute(
        "SELECT external_id, coalesce(strength_prior, strength)::float, strength::float FROM mart.competition_strength")}
    full = {}   # nível completo da produção (medido + Opta), por liga
    for lg, (sp, _) in prior.items():
        n = len(movers.get(lg, ()))
        th = theta[idx[lg]] if lg in idx and lg != REFERENCE and n else None
        full[lg] = (0.0 if lg == REFERENCE else
                    (n * th + n0 * math.log(sp)) / (n + n0) if th is not None else math.log(sp), n, th)
    comp_theta = {cid: full[ext][0] for cid, ext in conn.execute(
        """SELECT internal_id, external_id FROM core.external_id
           WHERE source = 'api_football' AND entity = 'competition'""") if ext in full}
    fixed = _setting(conn, "level_scale_fixed", -1)
    scale = fit_level_scale(conn, comp_theta) if fixed < 0 else {"scale": fixed, "slopes": [], "movers": 0}
    lam = scale["scale"]
    out, changed = {"escala": scale}, False
    with conn.transaction():
        old = _setting(conn, "level_scale", 1.0)
        changed |= abs(old - lam) > 0.005
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('level_scale', %s,
                        'quanto do nível medido entra no score mundo/país (0 a 1), medido em calibrate.py')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", (str(lam),))
        for lg, (sp, current) in prior.items():
            th_full, n, th = full[lg]
            if lg == REFERENCE:
                conn.execute("""UPDATE mart.competition_strength SET strength = 1, strength_movers = 1, movers = %s,
                                calibrated_at = now() WHERE external_id = %s""", (len(movers[lg]), lg))
                continue
            used = math.exp(lam * th_full)
            changed |= abs(used - current) > 0.0005
            conn.execute("""UPDATE mart.competition_strength
                            SET strength = %s, strength_full = %s, strength_movers = %s, movers = %s, calibrated_at = now()
                            WHERE external_id = %s""",
                         (round(used, 3), round(math.exp(th_full), 3), None if th is None else round(math.exp(th), 3), n, lg))
            out[lg] = {"opta": sp, "movers": n, "medido": None if th is None else round(math.exp(th), 3),
                       "producao": round(math.exp(th_full), 3), "usado": round(used, 3)}
    log.info("nível das ligas: %s", out)
    return {"leagues": out, "changed": changed, "equations": len(eqs), "scale": lam}

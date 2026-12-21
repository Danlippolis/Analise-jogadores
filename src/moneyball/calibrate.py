"""Nível das ligas medido com jogadores que trocaram de liga.

Ideia: o mesmo jogador, em duas ligas, em temporadas vizinhas. Se a produção por 90 dele cai 20% ao subir
de liga, a liga nova é ~25% mais difícil. Modelo, por jogador i, métrica m e liga L:

    log(valor) = habilidade(i, m) − θ(L)          θ(Série A do Brasil) = 0;  nível = e^θ

Cada par de passagens do mesmo jogador dá uma equação θ(a) − θ(b) = log(valor em b) − log(valor em a),
pesada pelos minutos das duas. As equações viram um problema de mínimos quadrados (poucas ligas: resolvido
à mão, sem numpy). O nível usado mistura o medido com o a priori (Opta), pesado pelo número de jogadores:

    θ = (n × θ_medido + n0 × θ_Opta) / (n + n0)        n0 = etl.setting movers_prior

Limitações: quem troca de liga também troca de time e de papel; quem sobe costuma ter feito uma temporada
acima do normal (volta à média). Com muitos jogadores esses efeitos se diluem, mas não somem.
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


def calibrate(conn: psycopg.Connection) -> dict:
    min_minutes = _setting(conn, "movers_min_minutes", 900)
    n0 = _setting(conn, "movers_prior", 40)

    stints: dict[int, dict[tuple[str, int], dict]] = defaultdict(dict)
    for pid, league, season, metric, value, minutes in conn.execute(
            """SELECT pm.player_id, x.external_id, pm.season, pm.metric, pm.value_padj::float, ps.minutes
               FROM mart.player_metric pm
               JOIN mart.player_season ps USING (player_id, competition_id, season)
               JOIN mart.player_group g USING (player_id, competition_id, season)
               JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition'
                                      AND x.internal_id = pm.competition_id
               WHERE pm.metric = ANY(%s) AND ps.minutes >= %s AND pm.value_padj > 0
                 AND g.position_group NOT IN ('gk', 'GK')""", (list(BASKET), min_minutes)):
        st = stints[pid].setdefault((league, season), {"minutes": minutes, "m": {}})
        st["m"][metric] = value

    leagues = sorted({lg for s in stints.values() for lg, _ in s} - {REFERENCE})
    idx = {lg: i for i, lg in enumerate(leagues)}
    idx[REFERENCE] = -1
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
                for m in common:
                    d = math.log(b["m"][m]) - math.log(a["m"][m])  # = θ(liga a) − θ(liga b)
                    if abs(d) <= CLIP:
                        eqs.append((idx[ka[0]], idx[kb[0]], d, w / len(common)))
                if common:
                    movers[ka[0]].add(pid)
                    movers[kb[0]].add(pid)

    theta = solve(len(leagues), eqs) if leagues else []
    prior = {lg: (sp, ex) for lg, sp, ex in conn.execute(
        "SELECT external_id, coalesce(strength_prior, strength)::float, strength::float FROM mart.competition_strength")}
    out, changed = {}, False
    with conn.transaction():
        for lg, (sp, current) in prior.items():
            if lg == REFERENCE:
                conn.execute("""UPDATE mart.competition_strength SET strength = 1, strength_movers = 1, movers = %s,
                                calibrated_at = now() WHERE external_id = %s""", (len(movers[lg]), lg))
                continue
            n = len(movers.get(lg, ()))
            th = theta[idx[lg]] if lg in idx and n else None
            blended = math.exp((n * th + n0 * math.log(sp)) / (n + n0)) if th is not None else sp
            changed |= abs(blended - current) > 0.0005
            conn.execute("""UPDATE mart.competition_strength
                            SET strength = %s, strength_movers = %s, movers = %s, calibrated_at = now()
                            WHERE external_id = %s""",
                         (round(blended, 3), None if th is None else round(math.exp(th), 3), n, lg))
            out[lg] = {"opta": sp, "movers": n, "medido": None if th is None else round(math.exp(th), 3),
                       "usado": round(blended, 3)}
    log.info("nível das ligas: %s", out)
    return {"leagues": out, "changed": changed, "equations": len(eqs)}

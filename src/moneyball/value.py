"""Produção × custo: quanto um jogador "deveria" valer pela produção, contra quanto o mercado diz que vale.

Para cada função, uma regressão com os jogadores que têm valor de mercado e pelo menos value_min_minutes
minutos na temporada:

    ln(valor de mercado no fim da temporada) = a + b·score mundo + c·idade + d·idade² [+ desvio da liga]

- "liga": com o desvio de cada liga. O valor pela produção é quanto o mercado daquela liga paga, em média,
  por um jogador da mesma função, idade e score mundo. É a comparação justa para quem contrata ali.
- "mundo": sem o desvio de liga. Quanto valeria a mesma produção no mercado de todas as ligas carregadas;
  a diferença para o de cima é o desconto (ou prêmio) da liga.

A razão valor pela produção ÷ valor de mercado (pela liga) acima de 1 quer dizer que ele custa menos do que
produz; abaixo de 1, que custa mais. A idade entra porque o mercado paga potencial: sem ela, todo jovem
pareceria caro e todo veterano, barato.

Valor no fim da temporada: o último valor da Transfermarkt até 30 dias depois do último jogo da competição
na temporada, desde que não seja de mais de 400 dias antes dele.

Checagem (mart.predictive_check 'valor_mercado'): o valor de mercado em t prevê o score em t+1 além do que o
score em t já prevê? Se sim, o mercado enxerga algo que o score não mede (ou o score erra algo).
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict
from datetime import timedelta

import psycopg
from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)

MIN_ROWS = 60
FIRST_SEASON = 2021


def solve(xs: list[list[float]], ys: list[float], ridge: float = 1e-6) -> list[float] | None:
    """Mínimos quadrados pelas equações normais (Gauss com pivô). Poucas colunas: não precisa de numpy."""
    k = len(xs[0])
    a = [[sum(r[i] * r[j] for r in xs) + (ridge if i == j else 0) for j in range(k)] + [sum(r[i] * y for r, y in zip(xs, ys))]
         for i in range(k)]
    for c in range(k):
        p = max(range(c, k), key=lambda r: abs(a[r][c]))
        if abs(a[p][c]) < 1e-12:
            return None
        a[c], a[p] = a[p], a[c]
        for r in range(k):
            if r != c:
                f = a[r][c] / a[c][c]
                a[r] = [x - f * y for x, y in zip(a[r], a[c])]
    return [a[i][k] / a[i][i] for i in range(k)]


def _rows(conn) -> list[dict]:
    q = conn.execute(
        """WITH ends AS (
             SELECT competition_id, season, max(kickoff)::date AS end_date
             FROM core.fixture WHERE kickoff IS NOT NULL GROUP BY 1, 2)
           SELECT sa.player_id, sa.competition_id, sa.season, sa.position_group, sa.score_adj::float,
                  ps.minutes, coalesce(e.end_date, make_date(sa.season, 12, 31)), p.birth_date, x.external_id::bigint
           FROM mart.player_score_adj sa
           JOIN mart.player_season ps USING (player_id, competition_id, season)
           LEFT JOIN ends e USING (competition_id, season)  -- sem jogos carregados: fim do ano
           JOIN core.player p USING (player_id)
           LEFT JOIN core.external_id x ON x.source = 'transfermarkt' AND x.entity = 'player' AND x.internal_id = sa.player_id
           WHERE sa.score_adj IS NOT NULL AND sa.season >= %s""", (FIRST_SEASON,)).fetchall()
    values = defaultdict(list)
    for tid, d, v in conn.execute("SELECT tm_player_id, value_date, value_eur FROM core.market_value ORDER BY tm_player_id, value_date"):
        values[tid].append((d, v))
    out = []
    for pid, comp, season, group, score, mins, end, born, tid in q:
        val = vdate = None
        for d, v in reversed(values.get(tid, [])):
            if d <= end + timedelta(days=30):
                if d >= end - timedelta(days=400):
                    val, vdate = v, d
                break
        age = (end - born).days / 365.25 if born else None
        out.append({"player_id": pid, "comp": comp, "season": season, "group": group, "score": score,
                    "minutes": mins or 0, "value": val, "value_date": vdate, "age": age})
    return out


def _features(r: dict, comps: list[int] | None) -> list[float]:
    a = r["age"] - 25
    f = [1.0, r["score"] / 10, a, a * a / 10]
    if comps is not None:
        f += [1.0 if r["comp"] == c else 0.0 for c in comps[1:]]
    return f


def fit(rows: list[dict], min_minutes: int) -> dict:
    """{(função, 'liga'|'mundo'): modelo}. Modelo: {"beta", "comps", "n", "r2", "sd"}."""
    models = {}
    by_group = defaultdict(list)
    for r in rows:
        if r["value"] and r["value"] > 0 and r["age"] and r["minutes"] >= min_minutes:
            by_group[r["group"]].append(r)
    for group, rs in by_group.items():
        if len(rs) < MIN_ROWS:
            continue
        ys = [math.log(r["value"]) for r in rs]
        counts = defaultdict(int)
        for r in rs:
            counts[r["comp"]] += 1
        comps = sorted((c for c, n in counts.items() if n >= min(10, MIN_ROWS)), key=lambda c: -counts[c])
        for kind, cs in (("mundo", None), ("liga", comps)):
            use = [r for r in rs if cs is None or r["comp"] in cs]
            if len(use) < MIN_ROWS or (cs is not None and not cs):
                continue
            y = [math.log(r["value"]) for r in use]
            beta = solve([_features(r, cs) for r in use], y)
            if beta is None:
                continue
            pred = [sum(b * x for b, x in zip(beta, _features(r, cs))) for r in use]
            my = sum(y) / len(y)
            sse = sum((a - b) ** 2 for a, b in zip(y, pred))
            sst = sum((a - my) ** 2 for a in y) or 1
            models[(group, kind)] = {"beta": beta, "comps": cs, "n": len(use), "r2": 1 - sse / sst,
                                     "sd": math.sqrt(sse / max(1, len(use) - len(beta)))}
    return models


def predict(model: dict, r: dict) -> float | None:
    cs = model["comps"]
    if cs is not None and r["comp"] not in cs:
        return None
    return math.exp(sum(b * x for b, x in zip(model["beta"], _features(r, cs))))


def market_check(rows: list[dict], min_minutes: int) -> dict | None:
    """Score em t+1 explicado pelo score em t e pelo valor de mercado em t (mesmo jogador, mesma função)."""
    by = {(r["player_id"], r["season"]): r for r in sorted(rows, key=lambda r: r["minutes"])}
    pairs = []
    for (pid, season), a in by.items():
        b = by.get((pid, season + 1))
        if (b and a["value"] and a["minutes"] >= min_minutes and b["minutes"] >= min_minutes
                and a["group"] == b["group"]):
            pairs.append((a["score"], math.log(a["value"]), b["score"], a["group"]))
    if len(pairs) < MIN_ROWS:
        return None
    # tira a média de cada função, para comparar dentro da função
    means = defaultdict(lambda: [0.0, 0.0, 0.0, 0])
    for s, v, s1, g in pairs:
        m = means[g]
        m[0] += s
        m[1] += v
        m[2] += s1
        m[3] += 1
    cen = [(s - means[g][0] / means[g][3], v - means[g][1] / means[g][3], s1 - means[g][2] / means[g][3]) for s, v, s1, g in pairs]

    def corr(i, j):
        xi, xj = [c[i] for c in cen], [c[j] for c in cen]
        sij = sum(a * b for a, b in zip(xi, xj))
        return sij / math.sqrt(sum(a * a for a in xi) * sum(b * b for b in xj))

    r_s, r_v, r_sv = corr(0, 2), corr(1, 2), corr(0, 1)
    r2_both = (r_s ** 2 + r_v ** 2 - 2 * r_s * r_v * r_sv) / (1 - r_sv ** 2)
    beta = solve([[c[0], c[1]] for c in cen], [c[2] for c in cen])
    return {"check_key": "valor_mercado", "label": "Score no ano t+1 explicado pelo score e pelo valor de mercado em t",
            "n": len(pairs), "value": round(r_s, 3), "baseline": round(r_v, 3),
            "baseline_label": "Valor de mercado em t (ln), t × score em t+1",
            "extra": {"r2_score": round(r_s ** 2, 3), "r2_valor": round(r_v ** 2, 3), "r2_os_dois": round(r2_both, 3),
                      "pontos_por_dobrar_valor": round(beta[1] * math.log(2), 2) if beta else None,
                      "corr_score_valor": round(r_sv, 3)}}


def run(conn: psycopg.Connection) -> dict:
    row = conn.execute("SELECT value FROM etl.setting WHERE key = 'value_min_minutes'").fetchone()
    min_minutes = int(row[0]) if row else 900
    rows = _rows(conn)
    models = fit(rows, min_minutes)
    out = []
    for r in rows:
        r["age"] = r["age"] or None
        if r["age"] is None:
            continue
        ml, mw = models.get((r["group"], "liga")), models.get((r["group"], "mundo"))
        fl = predict(ml, r) if ml else None
        fw = predict(mw, r) if mw else None
        if r["value"] is None and fl is None and fw is None:
            continue
        ratio = fl / r["value"] if fl and r["value"] else None
        out.append((r["player_id"], r["comp"], r["season"], r["value"], r["value_date"],
                    None if fl is None else round(fl), None if fw is None else round(fw),
                    None if ratio is None else round(ratio, 3), round(r["age"], 1)))
    check = market_check(rows, min_minutes)
    with conn.transaction():
        conn.execute("DELETE FROM mart.player_value")
        with conn.cursor() as cur, cur.copy("""COPY mart.player_value (player_id, competition_id, season, value_eur, value_date,
                                                  fair_eur, fair_world_eur, ratio, age) FROM STDIN""") as cp:
            for t in out:
                cp.write_row(t)
        conn.execute("DELETE FROM mart.value_model")
        for (group, kind), m in models.items():
            b = m["beta"]
            coef = {"a": b[0], "score": b[1] / 10, "age": b[2], "age2": b[3] / 10, "center": 25, "sd": m["sd"],
                    "league": {str(c): b[3 + i] for i, c in enumerate(m["comps"][1:], start=1)} if m["comps"] else None}
            conn.execute("""INSERT INTO mart.value_model (position_group, kind, n, r2, coef) VALUES (%s, %s, %s, %s, %s)""",
                         (group, kind, m["n"], round(m["r2"], 3), Jsonb(coef)))
        conn.execute("DELETE FROM mart.predictive_check WHERE check_key = 'valor_mercado'")
        if check:
            conn.execute("""INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
                            VALUES (%(check_key)s, %(label)s, %(n)s, %(value)s, %(baseline)s, %(baseline_label)s, %(extra)s)""",
                         {**check, "extra": Jsonb(check["extra"])})
    with_value = sum(1 for t in out if t[3])
    log.info("valor pela produção: %s linhas (%s com valor de mercado), %s modelos", len(out), with_value, len(models))
    return {"rows": len(out), "with_value": with_value, "models": len(models), "check": check}

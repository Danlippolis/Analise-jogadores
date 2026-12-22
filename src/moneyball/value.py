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

Valor estimado (nowcast): quando o último valor oficial da temporada em andamento é antigo (a base aberta parou
em 06/2026), estima o valor de hoje a partir dele. Com o histórico, mede como o valor muda entre duas datas:

    ln(valor novo / valor antigo) = a + b·anos + c·[ln(valor pela produção) − ln(valor antigo)] + d·(idade − 25)·anos

O termo c é o mercado corrigindo o preço na direção do que o jogador produz; b e d, a deriva com o tempo e a
idade. Antes de usar, o modelo é testado fora do tempo: ajustado com as temporadas até T−2 (inclusive o valor
pela produção, reajustado só com elas) e testado nas duas últimas temporadas completas, contra repetir o valor
antigo. Só é publicado se errar menos (mart.predictive_check 'valor_estimado').
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict
from datetime import date, timedelta

import psycopg
from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)

MIN_ROWS = 60
FIRST_SEASON = 2021
MIN_COVERAGE = 0.6   # liga com menos que isso dos jogadores com valor de mercado fica fora (amostra enviesada)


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
                  ps.minutes, coalesce(e.end_date, make_date(sa.season, 12, 31)), p.birth_date, x.external_id::bigint,
                  sa.season = max(sa.season) OVER (PARTITION BY sa.competition_id) AS current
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
    for pid, comp, season, group, score, mins, end, born, tid, current in q:
        val = vdate = None
        for d, v in reversed(values.get(tid, [])):
            if d <= end + timedelta(days=30):
                if d >= end - timedelta(days=400):
                    val, vdate = v, d
                break
        age = (end - born).days / 365.25 if born else None
        out.append({"player_id": pid, "comp": comp, "season": season, "group": group, "score": score,
                    "minutes": mins or 0, "value": val, "value_date": vdate, "age": age, "end": end,
                    "current": current, "history": values.get(tid, [])})
    return out


def _features(r: dict, comps: list[int] | None) -> list[float]:
    a = r["age"] - 25
    f = [1.0, r["score"] / 10, a, a * a / 10]
    if comps is not None:
        f += [1.0 if r["comp"] == c else 0.0 for c in comps[1:]]
    return f


def covered(rows: list[dict], min_minutes: int) -> set:
    """Competições em que pelo menos MIN_COVERAGE de quem tem min_minutes tem valor de mercado. Na Série B, por
    exemplo, a base só tem quem já passou pela A ou pela Europa: o valor típico dali sairia enviesado."""
    tot, has = defaultdict(int), defaultdict(int)
    for r in rows:
        if r["minutes"] >= min_minutes:
            tot[r["comp"]] += 1
            has[r["comp"]] += bool(r["value"])
    return {c for c in tot if has[c] / tot[c] >= MIN_COVERAGE}


def fit(rows: list[dict], min_minutes: int) -> dict:
    """{(função, 'liga'|'mundo'): modelo}. Modelo: {"beta", "comps", "n", "r2", "sd"}."""
    models = {}
    by_group = defaultdict(list)
    ok = covered(rows, min_minutes)
    for r in rows:
        if r["comp"] in ok and r["value"] and r["value"] > 0 and r["age"] and r["minutes"] >= min_minutes:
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


NOW_MIN_GAP = 120     # dias entre o valor antigo e o novo nos pares de treino
NOW_MAX_GAP = 400
NOW_STALE = 60        # valor oficial mais velho que isso, na temporada em andamento, ganha estimativa


def _prior_value(history: list, before: date, after: date):
    """Último valor com after <= data <= before."""
    for d, v in reversed(history):
        if d <= before:
            return (d, v) if d >= after else None
    return None


def _now_features(gap_years: float, fair: float, v0: float, age: float) -> list[float]:
    return [1.0, gap_years, math.log(fair) - math.log(v0), (age - 25) * gap_years]


def nowcast_pairs(rows: list[dict], fair_of) -> list[tuple]:
    """Pares (features, y, season) de temporadas completas: valor no fim da temporada contra um valor oficial
    de 120 a 400 dias antes, com o valor pela produção da temporada (fair_of(row))."""
    pairs = []
    for r in rows:
        if r["current"] or not r["value"] or not r["value_date"] or not r["age"]:
            continue
        prior = _prior_value(r["history"], r["value_date"] - timedelta(days=NOW_MIN_GAP), r["value_date"] - timedelta(days=NOW_MAX_GAP))
        fair = fair_of(r)
        if not prior or not prior[1] or not fair:
            continue
        gap = (r["value_date"] - prior[0]).days / 365.25
        pairs.append((_now_features(gap, fair, prior[1], r["age"]), math.log(r["value"] / prior[1]), r["season"]))
    return pairs


def nowcast_backtest(rows: list[dict], min_minutes: int) -> dict | None:
    """Ajusta com as temporadas completas até T−2 e testa nas duas últimas (T−1 e T), fora do tempo."""
    done = sorted({r["season"] for r in rows if not r["current"]})
    if len(done) < 4:
        return None
    test = set(done[-2:])
    train_rows = [r for r in rows if r["season"] not in test and not r["current"]]
    models = fit(train_rows, min_minutes)

    def fair_of(r):
        m = models.get((r["group"], "liga"))
        return predict(m, r) if m else None

    pairs = nowcast_pairs(rows, fair_of)
    tr = [p for p in pairs if p[2] not in test]
    te = [p for p in pairs if p[2] in test]
    if len(tr) < MIN_ROWS or len(te) < MIN_ROWS:
        return None
    beta = solve([p[0] for p in tr], [p[1] for p in tr])
    if beta is None:
        return None
    err_m = sorted(abs(p[1] - sum(b * x for b, x in zip(beta, p[0]))) for p in te)
    err_n = sorted(abs(p[1]) for p in te)
    med = lambda e: math.exp(e[len(e) // 2]) - 1
    rmse = lambda e: math.sqrt(sum(x * x for x in e) / len(e))
    return {"n_treino": len(tr), "n_teste": len(te), "temporadas_teste": sorted(test),
            "erro_mediano_modelo": round(med(err_m), 3), "erro_mediano_repetir": round(med(err_n), 3),
            "rmse_modelo": round(rmse(err_m), 3), "rmse_repetir": round(rmse(err_n), 3),
            "beta": [round(b, 4) for b in beta]}


def nowcast(rows: list[dict], fair: dict, today: date) -> tuple[dict, list[float] | None]:
    """Coeficientes com todas as temporadas completas e a estimativa de hoje para as temporadas em andamento
    com valor oficial antigo. fair: {(player, comp, season): valor pela produção}. Devolve ({chave: valor}, beta)."""
    pairs = nowcast_pairs(rows, lambda r: fair.get((r["player_id"], r["comp"], r["season"])))
    if len(pairs) < MIN_ROWS:
        return {}, None
    beta = solve([p[0] for p in pairs], [p[1] for p in pairs])
    if beta is None:
        return {}, None
    out = {}
    for r in rows:
        k = (r["player_id"], r["comp"], r["season"])
        last = r["history"][-1] if r["history"] else None
        if not r["current"] or not last or not last[1] or not fair.get(k) or not r["age"]:
            continue
        if not NOW_STALE <= (today - last[0]).days <= NOW_MAX_GAP:   # fora disso o modelo não aprendeu: sem estimativa
            continue
        gap = (today - last[0]).days / 365.25
        x = _now_features(gap, fair[k], last[1], r["age"])
        out[k] = round(last[1] * math.exp(sum(b * v for b, v in zip(beta, x))))
    return out, beta


def run(conn: psycopg.Connection, today: date | None = None) -> dict:
    row = conn.execute("SELECT value FROM etl.setting WHERE key = 'value_min_minutes'").fetchone()
    min_minutes = int(row[0]) if row else 900
    rows = _rows(conn)
    models = fit(rows, min_minutes)
    ok = covered(rows, min_minutes)
    out = []
    for r in rows:
        r["age"] = r["age"] or None
        if r["age"] is None:
            continue
        ml, mw = models.get((r["group"], "liga")), models.get((r["group"], "mundo"))
        fl = predict(ml, r) if ml and r["comp"] in ok else None
        fw = predict(mw, r) if mw else None
        if r["value"] is None and fl is None and fw is None:
            continue
        ratio = fl / r["value"] if fl and r["value"] else None
        out.append((r["player_id"], r["comp"], r["season"], r["value"], r["value_date"],
                    None if fl is None else round(fl), None if fw is None else round(fw),
                    None if ratio is None else round(ratio, 3), round(r["age"], 1)))
    check = market_check(rows, min_minutes)
    # valor estimado de hoje: só se o teste fora do tempo mostrar que erra menos que repetir o valor antigo
    today = today or date.today()
    fair_map = {(t[0], t[1], t[2]): t[5] for t in out if t[5]}
    bt = nowcast_backtest(rows, min_minutes)
    use_now = bool(bt and bt["rmse_modelo"] < bt["rmse_repetir"])
    est, now_beta = nowcast(rows, fair_map, today) if use_now else ({}, None)
    hist = {(r["player_id"], r["comp"], r["season"]): r["history"] for r in rows}
    final = []
    for t in out:
        k = (t[0], t[1], t[2])
        e = est.get(k)
        last = hist.get(k)[-1] if hist.get(k) else None
        if e and last:
            ratio = t[5] / e if t[5] else None
            final.append((*t[:7], None if ratio is None else round(ratio, 3), t[8], e, today, last[1], last[0]))
        else:
            final.append((*t, None, None, None, None))
    out = final
    with conn.transaction():
        conn.execute("DELETE FROM mart.player_value")
        with conn.cursor() as cur, cur.copy("""COPY mart.player_value (player_id, competition_id, season, value_eur, value_date,
                                                  fair_eur, fair_world_eur, ratio, age, est_eur, est_date,
                                                  official_eur, official_date) FROM STDIN""") as cp:
            for t in out:
                cp.write_row(t)
        conn.execute("DELETE FROM mart.value_model")
        for (group, kind), m in models.items():
            b = m["beta"]
            coef = {"a": b[0], "score": b[1] / 10, "age": b[2], "age2": b[3] / 10, "center": 25, "sd": m["sd"],
                    "league": {str(c): b[3 + i] for i, c in enumerate(m["comps"][1:], start=1)} if m["comps"] else None}
            conn.execute("""INSERT INTO mart.value_model (position_group, kind, n, r2, coef) VALUES (%s, %s, %s, %s, %s)""",
                         (group, kind, m["n"], round(m["r2"], 3), Jsonb(coef)))
        conn.execute("DELETE FROM mart.predictive_check WHERE check_key IN ('valor_mercado', 'valor_estimado')")
        if bt:
            conn.execute("""INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
                            VALUES ('valor_estimado', 'Erro mediano do valor estimado (teste fora do tempo)', %s, %s, %s,
                                    'Repetir o último valor oficial', %s)""",
                         (bt["n_teste"], bt["erro_mediano_modelo"], bt["erro_mediano_repetir"],
                          Jsonb({**bt, "publicado": use_now, "beta_final": [round(b, 4) for b in now_beta] if now_beta else None,
                                 "estimados": len(est)})))
        if check:
            conn.execute("""INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
                            VALUES (%(check_key)s, %(label)s, %(n)s, %(value)s, %(baseline)s, %(baseline_label)s, %(extra)s)""",
                         {**check, "extra": Jsonb(check["extra"])})
    with_value = sum(1 for t in out if t[3])
    log.info("valor pela produção: %s linhas (%s com valor de mercado), %s modelos; valor estimado: %s (%s)",
             len(out), with_value, len(models), len(est), bt)
    return {"rows": len(out), "with_value": with_value, "models": len(models), "check": check,
            "backtest": bt, "estimated": len(est)}

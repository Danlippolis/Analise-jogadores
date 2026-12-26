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
em 06/2026), estima o valor de hoje a partir dele. Com o histórico de pares de valores oficiais (um no fim de uma
temporada completa, outro de 120 a 400 dias antes), modelos de árvores (gradient boosting) aprendem
ln(valor novo / valor antigo) a partir de: tempo entre os dois, distância entre o valor pela produção e o valor
antigo, idade, valor antigo, score mundo, parte dos minutos do time que o jogador jogou, e a variação de score e
de minutos para a temporada anterior. Três modelos: mediana e percentis 10 e 90; a faixa é alargada (conformal)
até cobrir 80% dos casos do teste. Antes de usar, teste fora do tempo: ajuste com as temporadas até T−2 (o valor
pela produção também, só com elas) e teste nas duas últimas completas, contra repetir o valor antigo. Só é
publicado se errar menos (mart.predictive_check 'valor_estimado').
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
                  sa.season = max(sa.season) OVER (PARTITION BY sa.competition_id) AS current,
                  ps.minutes::float / nullif(90 * tr.games, 0) AS share,
                  prev.score_adj::float AS prev_score,
                  prev.minutes::float / nullif(90 * ptr.games, 0) AS prev_share,
                  ps.main_team_id, tm.name AS team_name
           FROM mart.player_score_final sa   -- o score que vale (combinado por função, se ligado)
           JOIN mart.player_season ps USING (player_id, competition_id, season)
           LEFT JOIN mart.team_season_result tr ON tr.team_id = ps.main_team_id AND tr.competition_id = ps.competition_id
                                               AND tr.season = ps.season
           LEFT JOIN mart.player_season_score prev ON prev.player_id = sa.player_id AND prev.season = sa.season - 1
           LEFT JOIN mart.team_season_result ptr ON ptr.team_id = prev.main_team_id
                                                AND ptr.competition_id = prev.main_competition_id AND ptr.season = prev.season
           LEFT JOIN ends e ON e.competition_id = sa.competition_id AND e.season = sa.season  -- sem jogos: fim do ano
           JOIN core.player p ON p.player_id = sa.player_id
           LEFT JOIN core.team tm ON tm.team_id = ps.main_team_id
           LEFT JOIN core.external_id x ON x.source = 'transfermarkt' AND x.entity = 'player' AND x.internal_id = sa.player_id
           WHERE sa.score_adj IS NOT NULL AND sa.season >= %s""", (FIRST_SEASON,)).fetchall()
    values = defaultdict(list)
    for tid, d, v in conn.execute("SELECT tm_player_id, value_date, value_eur FROM core.market_value ORDER BY tm_player_id, value_date"):
        values[tid].append((d, v))
    out = []
    for pid, comp, season, group, score, mins, end, born, tid, current, share, prev_score, prev_share, team_id, team_name in q:
        val = vdate = None
        for d, v in reversed(values.get(tid, [])):
            if d <= end + timedelta(days=30):
                if d >= end - timedelta(days=400):
                    val, vdate = v, d
                break
        age = (end - born).days / 365.25 if born else None
        out.append({"player_id": pid, "comp": comp, "season": season, "group": group, "score": score,
                    "minutes": mins or 0, "value": val, "value_date": vdate, "age": age, "end": end,
                    "current": current, "history": values.get(tid, []),
                    "share": min(1.0, share) if share is not None else None, "prev_score": prev_score,
                    "prev_share": min(1.0, prev_share) if prev_share is not None else None,
                    "team_id": team_id, "team_name": team_name})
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


CLUB_STOP = {"fc", "ec", "sc", "cf", "ac", "afc", "club", "clube", "de", "da", "do", "dos", "das", "futebol", "esporte",
             "cr", "se", "ca", "cd", "ud", "ss", "as", "us", "rc", "fk", "sk", "ssc", "acf", "sv", "vfb", "vfl", "the"}


def _club_words(name: str | None) -> set[str]:
    from .market import words
    return words(name) - CLUB_STOP


def arrival(transfers: list[tuple], team_id: int | None, team_name: str | None, end) -> tuple | None:
    """A chegada que trouxe o jogador ao time da temporada: a transferência mais recente até 30 dias depois do
    fim da temporada para esse time (pelo id do time, na API-Football, ou pelo nome do clube, na Transfermarkt).
    Em duas chegadas próximas (até 45 dias) de fontes diferentes, fica a que tem valor.
    transfers: [(data, de, para, id do time, valor, tipo, fonte)] em ordem de data."""
    from .market import name_score
    mine = _club_words(team_name)
    hits = []
    for t in transfers:
        d, _, to, to_id, *_ = t
        if d > end + timedelta(days=30):
            continue
        if (to_id is not None and to_id == team_id) or (mine and name_score(_club_words(to), mine) >= 0.5):
            hits.append(t)
    if not hits:
        return None
    last = hits[-1]
    close = [t for t in hits if abs((t[0] - last[0]).days) <= 45]
    with_fee = [t for t in close if t[4]]
    return with_fee[-1] if with_fee else last


NOW_MIN_GAP = 120     # dias entre o valor antigo e o novo nos pares de treino
NOW_MAX_GAP = 400
NOW_STALE = 60        # valor oficial mais velho que isso, na temporada em andamento, ganha estimativa


def _prior_value(history: list, before: date, after: date):
    """Último valor com after <= data <= before."""
    for d, v in reversed(history):
        if d <= before:
            return (d, v) if d >= after else None
    return None


QUANTILES = (0.1, 0.5, 0.9)
COVERAGE = 0.8


def _now_features(gap_years: float, fair: float, v0: float, r: dict) -> list[float]:
    share = r.get("share")
    prev = r.get("prev_share")
    return [gap_years, math.log(fair) - math.log(v0), r["age"], math.log(v0), r["score"],
            share if share is not None else -1.0,
            (r["score"] - r["prev_score"]) / 10 if r.get("prev_score") is not None else 0.0,
            math.log((share + 0.05) / (prev + 0.05)) if share is not None and prev is not None else 0.0,
            1.0 if r.get("prev_score") is not None else 0.0]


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
        pairs.append((_now_features(gap, fair, prior[1], r), math.log(r["value"] / prior[1]), r["season"]))
    return pairs


def _train(pairs: list[tuple]) -> dict:
    import numpy as np
    from sklearn.ensemble import HistGradientBoostingRegressor
    x = np.array([p[0] for p in pairs])
    y = np.array([p[1] for p in pairs])
    out = {}
    for q in QUANTILES:
        m = HistGradientBoostingRegressor(loss="quantile", quantile=q, max_iter=300, learning_rate=0.05,
                                          max_leaf_nodes=15, min_samples_leaf=min(40, max(5, len(pairs) // 20)),
                                          early_stopping=False, random_state=0)
        out[q] = m.fit(x, y)
    return out


def _predict(models: dict, feats: list[list[float]]):
    import numpy as np
    x = np.array(feats)
    return {q: models[q].predict(x) for q in QUANTILES}


def nowcast_backtest(rows: list[dict], min_minutes: int) -> dict | None:
    """Ajusta com as temporadas completas até T−2 e testa nas duas últimas (T−1 e T), fora do tempo. Devolve
    também quanto alargar a faixa (em ln) para cobrir COVERAGE dos casos do teste."""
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
    pred = _predict(_train(tr), [p[0] for p in te])
    ys = [p[1] for p in te]
    err_m = sorted(abs(y - m) for y, m in zip(ys, pred[0.5]))
    err_n = sorted(abs(y) for y in ys)
    # conformal: quanto a faixa precisa crescer para cobrir COVERAGE dos casos do teste
    need = sorted(max(lo - y, y - hi, 0.0) for y, lo, hi in zip(ys, pred[0.1], pred[0.9]))
    widen = need[min(len(need) - 1, int(math.ceil(COVERAGE * len(need))) - 1)]
    raw_cov = sum(1 for y, lo, hi in zip(ys, pred[0.1], pred[0.9]) if lo <= y <= hi) / len(ys)
    big = [abs(y - m) for y, m in zip(ys, pred[0.5]) if y > math.log(3)]
    med = lambda e: math.exp(e[len(e) // 2]) - 1
    rmse = lambda e: math.sqrt(sum(x * x for x in e) / len(e))
    return {"n_treino": len(tr), "n_teste": len(te), "temporadas_teste": sorted(test),
            "erro_mediano_modelo": round(med(err_m), 3), "erro_mediano_repetir": round(med(err_n), 3),
            "rmse_modelo": round(rmse(err_m), 3), "rmse_repetir": round(rmse(err_n), 3),
            "cobertura_faixa_bruta": round(raw_cov, 3), "alargamento_ln": round(widen, 3),
            "saltos_3x": len(big), "erro_mediano_saltos": round(med(sorted(big)), 3) if big else None}


def nowcast(rows: list[dict], fair: dict, today: date, widen: float = 0.0) -> tuple[dict, int]:
    """Treina com todas as temporadas completas e estima hoje as temporadas em andamento com valor oficial de
    60 a 400 dias atrás. Devolve ({chave: (mediana, p10, p90)}, pares de treino)."""
    pairs = nowcast_pairs(rows, lambda r: fair.get((r["player_id"], r["comp"], r["season"])))
    if len(pairs) < MIN_ROWS:
        return {}, len(pairs)
    keys, feats, base = [], [], []
    for r in rows:
        k = (r["player_id"], r["comp"], r["season"])
        last = r["history"][-1] if r["history"] else None
        if not r["current"] or not last or not last[1] or not fair.get(k) or not r["age"]:
            continue
        if not NOW_STALE <= (today - last[0]).days <= NOW_MAX_GAP:   # fora disso o modelo não aprendeu: sem estimativa
            continue
        keys.append(k)
        feats.append(_now_features((today - last[0]).days / 365.25, fair[k], last[1], r))
        base.append(last[1])
    if not keys:
        return {}, len(pairs)
    pred = _predict(_train(pairs), feats)
    out = {}
    for i, k in enumerate(keys):
        lo, mid, hi = sorted((pred[0.1][i] - widen, pred[0.5][i], pred[0.9][i] + widen))
        out[k] = tuple(round(base[i] * math.exp(v)) for v in (mid, lo, hi))
    return out, len(pairs)

PEER_K = 60
PEER_SCALE_LN = 0.5    # distância: meio ln de valor (≈ 1,65×) pesa como...
PEER_SCALE_AGE = 3.0   # ...três anos de idade
PEER_MIN_POOL = 40
SHOW_MINUTES = 450


def _local(pool, lnv0: float, age0: float, score0: float, pid0, k: int):
    """Score esperado de quem custa lnv0 e tem age0 anos, e o percentil de score0 contra ele.
    pool: (ln valor, idade, score, player_id) em arrays numpy. Os k vizinhos mais perto (sem o próprio jogador,
    em nenhuma temporada) entram numa regressão local ponderada (tricúbica) score ~ ln(valor) + idade; o
    percentil é o do resíduo dele entre os resíduos dos vizinhos. A regressão, e não a média dos vizinhos, evita
    que o mais caro da liga seja comparado só com gente mais barata (e pareça bom por isso)."""
    import numpy as np
    lnv, age, score, pid = pool
    keep = pid != pid0
    if keep.sum() < PEER_MIN_POOL:
        return None
    lv, ag, sc = lnv[keep], age[keep], score[keep]
    d = np.sqrt(((lv - lnv0) / PEER_SCALE_LN) ** 2 + ((ag - age0) / PEER_SCALE_AGE) ** 2)
    idx = np.argsort(d)[:k]
    dd = d[idx]
    w = (1 - (dd / (dd.max() * 1.0001 + 1e-9)) ** 3) ** 3
    x = np.column_stack([np.ones(len(idx)), lv[idx] - lnv0, ag[idx] - age0])
    sw = np.sqrt(w)
    beta, *_ = np.linalg.lstsq(x * sw[:, None], sc[idx] * sw, rcond=None)
    resid = sc[idx] - x @ beta
    mine = score0 - beta[0]
    pct = 100.0 * (np.sum(resid < mine) + 0.5 * np.sum(resid == mine)) / len(idx)
    return float(pct), float(beta[0]), int(len(idx))


def price_peers(rows: list[dict], price: dict, min_minutes: int, ok: set, k: int = PEER_K,
                fee: dict | None = None) -> dict:
    """{chave: (percentil, score esperado, vizinhos, percentil pelo valor pago, esperado pelo valor pago)}.
    price: {chave: valor de mercado da temporada (estimado de hoje na temporada em andamento)}.
    Régua: quem tem min_minutes, na mesma competição e função (todas as temporadas). Ganha percentil quem tem
    score visível (SHOW_MINUTES) e preço. fee: {chave: valor pago na contratação}."""
    import numpy as np
    fee = fee or {}
    pools = defaultdict(list)
    for r in rows:
        key = (r["player_id"], r["comp"], r["season"])
        v = price.get(key)
        if r["comp"] in ok and v and v > 0 and r["age"] and r["minutes"] >= min_minutes and r["score"] is not None:
            pools[(r["comp"], r["group"])].append((math.log(v), r["age"], r["score"], r["player_id"]))
    arr = {g: tuple(np.array(c) for c in zip(*vs)) for g, vs in pools.items() if len(vs) >= PEER_MIN_POOL}
    out = {}
    for r in rows:
        key = (r["player_id"], r["comp"], r["season"])
        pool = arr.get((r["comp"], r["group"]))
        if pool is None or not r["age"] or r["score"] is None or r["minutes"] < SHOW_MINUTES:
            continue
        v, f = price.get(key), fee.get(key)
        a = _local(pool, math.log(v), r["age"], r["score"], r["player_id"], k) if v and v > 0 else None
        b = _local(pool, math.log(f), r["age"], r["score"], r["player_id"], k) if f and f > 0 else None
        if a or b:
            out[key] = (*(a or (None, None, None)), *(b[:2] if b else (None, None)))
    return out


def price_check(rows: list[dict], price: dict, peers: dict, ratio: dict, min_minutes: int) -> dict | None:
    """A régua nova não pode pender para o caro nem para o barato: dentro de cada competição, a mediana do
    percentil em cada quinto de preço tem de ficar perto de 50, e a correlação com o ln(valor), perto de zero.
    Mostra a razão antiga (valor pela produção ÷ valor de mercado) ao lado, para comparar."""
    by = defaultdict(list)
    for r in rows:
        key = (r["player_id"], r["comp"], r["season"])
        if r["minutes"] >= min_minutes and key in peers and peers[key][0] is not None and price.get(key):
            by[r["comp"]].append((math.log(price[key]), peers[key][0], ratio.get(key)))
    if sum(len(v) for v in by.values()) < MIN_ROWS:
        return None
    quint = [[] for _ in range(5)]
    old = [[] for _ in range(5)]
    xs, ys, zs = [], [], []
    for vs in by.values():
        vs.sort()
        n = len(vs)
        for i, (lv, pct, rt) in enumerate(vs):
            q = min(4, i * 5 // n)
            quint[q].append(pct)
            if rt:
                old[q].append(rt)
                zs.append((lv, math.log(rt)))
            xs.append(lv)
            ys.append(pct)
    med = lambda v: sorted(v)[len(v) // 2] if v else None

    def corr(a, b):
        ma, mb = sum(a) / len(a), sum(b) / len(b)
        sab = sum((x - ma) * (y - mb) for x, y in zip(a, b))
        return sab / math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))

    new_q = [round(med(q), 1) for q in quint]
    c_new = corr(xs, ys)
    c_old = corr([z[0] for z in zs], [z[1] for z in zs]) if len(zs) > 2 else None
    passed = abs(c_new) <= 0.1 and all(40 <= m <= 60 for m in new_q)
    return {"check_key": "custo_beneficio", "label": "Produção pelo preço: não pende para o caro nem para o barato",
            "n": len(xs), "value": round(c_new, 3), "baseline": None if c_old is None else round(c_old, 3),
            "baseline_label": "Razão antiga (valor pela produção ÷ valor de mercado), correlação com ln(valor)",
            "extra": {"mediana_por_quinto_de_preco": new_q,
                      "razao_antiga_por_quinto": [None if not q else round(med(q), 2) for q in old],
                      "passou": passed}}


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
    est, n_pairs = nowcast(rows, fair_map, today, bt["alargamento_ln"]) if use_now else ({}, 0)
    hist = {(r["player_id"], r["comp"], r["season"]): r["history"] for r in rows}
    trs = defaultdict(list)
    for pid, d, frm, to, to_id, fee, kind, src in conn.execute(
            """SELECT player_id, transfer_date, from_club, to_club, to_team_id, fee_eur, kind, source
               FROM core.transfer ORDER BY player_id, transfer_date"""):
        trs[pid].append((d, frm, to, to_id, fee, kind, src))
    buys = {}
    for r in rows:
        a = arrival(trs.get(r["player_id"], []), r.get("team_id"), r.get("team_name"), r["end"]) if trs.get(r["player_id"]) else None
        if a:
            buys[(r["player_id"], r["comp"], r["season"])] = (a[4], a[0], a[1], a[5], a[6])
    final = []
    for t in out:
        k = (t[0], t[1], t[2])
        e = est.get(k)
        last = hist.get(k)[-1] if hist.get(k) else None
        if e and last:
            ratio = t[5] / e[0] if t[5] else None
            final.append((*t[:7], None if ratio is None else round(ratio, 3), t[8], e[0], today, last[1], last[0], e[1], e[2],
                          *buys.get(k, (None,) * 5)))
        else:
            final.append((*t, None, None, None, None, None, None, *buys.get(k, (None,) * 5)))
    out = final
    # produção pelo preço: contra quem custa parecido (o estimado de hoje, se houver, na temporada em andamento)
    price = {(t[0], t[1], t[2]): (t[9] or t[3]) for t in out if (t[9] or t[3])}
    fees = {k: b[0] for k, b in buys.items() if b[0]}
    krow = conn.execute("SELECT value FROM etl.setting WHERE key = 'price_peer_k'").fetchone()
    peers = price_peers(rows, price, min_minutes, ok, int(krow[0]) if krow else PEER_K, fees)
    ratios = {(t[0], t[1], t[2]): t[7] for t in out if t[7]}
    pcheck = price_check(rows, price, peers, ratios, min_minutes)
    rnd = lambda v: None if v is None else round(v, 1)
    out = [(*t, *(lambda p: (rnd(p[0]), rnd(p[1]), p[2], rnd(p[3]), rnd(p[4])))(peers.get((t[0], t[1], t[2]), (None,) * 5)))
           for t in out]
    with conn.transaction():
        conn.execute("DELETE FROM mart.player_value")
        with conn.cursor() as cur, cur.copy("""COPY mart.player_value (player_id, competition_id, season, value_eur, value_date,
                                                  fair_eur, fair_world_eur, ratio, age, est_eur, est_date,
                                                  official_eur, official_date, est_lo_eur, est_hi_eur,
                                                  buy_fee_eur, buy_date, buy_from, buy_kind, buy_source,
                                                  price_pct, price_expected, price_peers, buy_pct, buy_expected) FROM STDIN""") as cp:
            for t in out:
                cp.write_row(t)
        conn.execute("DELETE FROM mart.value_model")
        for (group, kind), m in models.items():
            b = m["beta"]
            coef = {"a": b[0], "score": b[1] / 10, "age": b[2], "age2": b[3] / 10, "center": 25, "sd": m["sd"],
                    "league": {str(c): b[3 + i] for i, c in enumerate(m["comps"][1:], start=1)} if m["comps"] else None,
                    "base": str(m["comps"][0]) if m["comps"] else None}   # liga de referência (desvio zero)
            conn.execute("""INSERT INTO mart.value_model (position_group, kind, n, r2, coef) VALUES (%s, %s, %s, %s, %s)""",
                         (group, kind, m["n"], round(m["r2"], 3), Jsonb(coef)))
        conn.execute("DELETE FROM mart.predictive_check WHERE check_key IN ('valor_mercado', 'valor_estimado', 'custo_beneficio')")
        if pcheck:
            conn.execute("""INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
                            VALUES (%(check_key)s, %(label)s, %(n)s, %(value)s, %(baseline)s, %(baseline_label)s, %(extra)s)""",
                         {**pcheck, "extra": Jsonb(pcheck["extra"])})
        if bt:
            conn.execute("""INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
                            VALUES ('valor_estimado', 'Erro mediano do valor estimado (teste fora do tempo)', %s, %s, %s,
                                    'Repetir o último valor oficial', %s)""",
                         (bt["n_teste"], bt["erro_mediano_modelo"], bt["erro_mediano_repetir"],
                          Jsonb({**bt, "publicado": use_now, "pares_treino_final": n_pairs, "estimados": len(est)})))
        if check:
            conn.execute("""INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
                            VALUES (%(check_key)s, %(label)s, %(n)s, %(value)s, %(baseline)s, %(baseline_label)s, %(extra)s)""",
                         {**check, "extra": Jsonb(check["extra"])})
    with_value = sum(1 for t in out if t[3])
    log.info("valor pela produção: %s linhas (%s com valor de mercado), %s modelos; valor estimado: %s (%s); "
             "produção pelo preço: %s (%s)", len(out), with_value, len(models), len(est), bt, len(peers), pcheck)
    return {"rows": len(out), "with_value": with_value, "models": len(models), "check": check,
            "backtest": bt, "estimated": len(est), "price_check": pcheck}

"""Nível do jogador: o quanto ele é bom, não só o quanto jogou bem numa temporada.

O score da temporada (mart.player_score_final) mede quão acima dos pares, já descontado o nível da liga, o jogador
ficou naquele ano. Um pico de uma temporada (ou de 1.000 minutos) empata com quem faz isso todo ano. O nível junta:

1. o score mundo de cada temporada, em desvios-padrão (σ = ln(s/(100−s))/1,7017, a volta da escala do score);
2. a dificuldade dos jogos: força média dos adversários enfrentados (saldo de xG por jogo do adversário na
   temporada, padronizado na liga; sem xG, saldo de gols), pesada pelos minutos. β vem dos dados: quanto o σ de
   quem pegou adversários mais fortes que a média da liga fica abaixo (regressão dentro de liga × temporada ×
   função). σ' = σ − β × (força enfrentada − média da liga);
3. a idade: a variação média de σ' de uma temporada para a seguinte, por faixa de 2 anos (de quem jogou 900+
   minutos nas duas). Uma temporada antiga é trazida para hoje com essa variação;
4. as últimas três temporadas, com peso minutos/900 × d^(anos atrás), puxadas para a média da liga × função
   (peso k): nível = (Σ peso × σ' + k × média) / (Σ peso + k).

d e k são escolhidos pelos dados: os que melhor preveem o σ' da temporada seguinte (erro quadrático, pesado pelos
minutos) com o nível calculado só com o que se sabia até ali. A checagem 'nivel' compara essa previsão com a da
temporada isolada. O nível vira score 0-100 na mesma escala do score: na régua do mundo (temporada × função), da liga
e do país, pela média e desvio do nível de quem tem 900+ minutos nessa régua.
"""
from __future__ import annotations

import json
import logging
import math
from collections import defaultdict

import psycopg

log = logging.getLogger(__name__)
K_LOGIT = 1.7017
DECAYS = (0.3, 0.45, 0.6, 0.75, 0.9, 1.0)
KS = (0.25, 0.5, 1.0, 1.5, 2.0, 3.0)
FULL = 900          # minutos de uma temporada "cheia" no peso e nas réguas
SPAN = 3            # temporadas que entram (a atual e as duas anteriores)


def sigma(score: float | None) -> float | None:
    """Volta da escala do score: desvios-padrão acima da média da régua."""
    if score is None:
        return None
    s = min(99.95, max(0.05, float(score)))
    return math.log(s / (100 - s)) / K_LOGIT


def to_score(z: float) -> float:
    return round(100 / (1 + math.exp(-K_LOGIT * z)), 1)


def band(age: int | None) -> int | None:
    return None if age is None else min(max((age - 17) // 2, 0), 7)


def _wmean(pairs) -> float | None:
    sw = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / sw if sw else None


def _wcorr(x, y, w) -> float | None:
    sw = sum(w)
    if len(x) < 30 or not sw:
        return None
    mx, my = sum(a * c for a, c in zip(x, w)) / sw, sum(b * c for b, c in zip(y, w)) / sw
    sxy = sum(c * (a - mx) * (b - my) for a, b, c in zip(x, y, w))
    sxx = sum(c * (a - mx) ** 2 for a, c in zip(x, w))
    syy = sum(c * (b - my) ** 2 for b, c in zip(y, w))
    return sxy / math.sqrt(sxx * syy) if sxx > 0 and syy > 0 else None


def schedule(conn: psycopg.Connection) -> dict:
    """{(jogador, temporada): força média dos adversários (z na liga), pesada pelos minutos}."""
    xg = defaultdict(lambda: [0, 0.0])
    for team, comp, season, d in conn.execute(
            """SELECT a.team_id, f.competition_id, f.season, (a.xg - b.xg)::float
               FROM core.fixture_team_stats a
               JOIN core.fixture_team_stats b ON b.fixture_id = a.fixture_id AND b.team_id <> a.team_id
               JOIN core.fixture f ON f.fixture_id = a.fixture_id
               WHERE a.xg IS NOT NULL AND b.xg IS NOT NULL AND f.status IN ('FT', 'AET', 'PEN')"""):
        x = xg[(team, comp, season)]
        x[0] += 1
        x[1] += d
    gd = defaultdict(lambda: [0, 0.0])
    for comp, season, h, a, hg, ag in conn.execute(
            """SELECT competition_id, season, home_team_id, away_team_id, home_goals, away_goals FROM core.fixture
               WHERE status IN ('FT', 'AET', 'PEN') AND home_goals IS NOT NULL"""):
        for t, d in ((h, hg - ag), (a, ag - hg)):
            g = gd[(t, comp, season)]
            g[0] += 1
            g[1] += d
    raw = {}
    for key, (n, tot) in gd.items():
        nx, tx = xg.get(key, (0, 0.0))
        raw[key] = tx / nx if nx >= 0.8 * n and nx else tot / n
    by_cs = defaultdict(list)
    for (t, c, s), v in raw.items():
        by_cs[(c, s)].append(v)
    strength = {}
    for (t, c, s), v in raw.items():
        vals = by_cs[(c, s)]
        mu = sum(vals) / len(vals)
        sd = math.sqrt(sum((u - mu) ** 2 for u in vals) / len(vals)) or 1.0
        strength[(t, c, s)] = (v - mu) / sd
    acc = defaultdict(lambda: [0.0, 0.0])
    for pid, season, comp, opp, mins in conn.execute(
            """SELECT ms.player_id, f.season, f.competition_id,
                      CASE WHEN ms.team_id = f.home_team_id THEN f.away_team_id ELSE f.home_team_id END, ms.minutes
               FROM core.player_match_stats ms JOIN core.fixture f USING (fixture_id)
               WHERE ms.minutes > 0"""):
        z = strength.get((opp, comp, season))
        if z is not None:
            a = acc[(pid, season)]
            a[0] += z * mins
            a[1] += mins
    return {k: a[0] / a[1] for k, a in acc.items() if a[1]}


def compute(conn: psycopg.Connection) -> dict:
    # temporadas com score mundo (todas as competições do ano juntas, pelos minutos)
    rows = conn.execute(
        """SELECT c.player_id, c.competition_id, c.season, c.minutes, c.score_adj::float, c.position_group,
                  co.country, extract(year FROM c.birth_date)::int
           FROM mart.player_card c JOIN core.competition co USING (competition_id)
           WHERE c.minutes > 0""").fetchall()
    show_min = int(float((conn.execute("SELECT value FROM etl.setting WHERE key = 'score_show_minutes'").fetchone()
                          or ["450"])[0]))
    seasons = defaultdict(lambda: {"m": 0, "acc": [], "comp": None, "cm": -1, "group": None, "by": None})
    for pid, comp, season, mins, sadj, group, country, by in rows:
        s = seasons[(pid, season)]
        s["by"] = by
        if mins > s["cm"]:
            s["comp"], s["cm"], s["group"] = comp, mins, group
        if sadj is not None and mins >= show_min:
            s["acc"].append((sigma(sadj), mins))
            s["m"] += mins
    sched = schedule(conn)
    # σ da temporada e força enfrentada, centrada na média da liga × temporada
    obs = {}
    for (pid, season), s in seasons.items():
        if s["acc"]:
            obs[(pid, season)] = {"sig": _wmean(s["acc"]), "min": s["m"], "comp": s["comp"], "group": s["group"],
                                  "age": season - s["by"] if s["by"] else None, "d": sched.get((pid, season))}
    dmean = defaultdict(list)
    for (pid, season), o in obs.items():
        if o["d"] is not None:
            dmean[(o["comp"], season)].append((o["d"], o["min"]))
    dmu = {k: _wmean(v) for k, v in dmean.items()}
    for (pid, season), o in obs.items():
        o["dd"] = o["d"] - dmu[(o["comp"], season)] if o["d"] is not None else 0.0
    # β: σ contra a força enfrentada, dentro de liga × temporada × função (900+ min)
    cell = defaultdict(list)
    for (pid, season), o in obs.items():
        if o["min"] >= FULL:
            cell[(o["comp"], season, o["group"])].append(o)
    sxy = sxx = 0.0
    n_beta = 0
    for os_ in cell.values():
        if len(os_) < 5:
            continue
        ms = _wmean([(o["sig"], o["min"]) for o in os_])
        md = _wmean([(o["dd"], o["min"]) for o in os_])
        for o in os_:
            sxy += o["min"] * (o["sig"] - ms) * (o["dd"] - md)
            sxx += o["min"] * (o["dd"] - md) ** 2
            n_beta += 1
    beta_fit = sxy / sxx if sxx else 0.0
    beta = beta_fit if beta_fit < 0 else 0.0        # adversário mais forte deve puxar o σ para baixo
    for o in obs.values():
        o["s1"] = o["sig"] - beta * o["dd"]
    # variação por idade de uma temporada para a seguinte (900+ nas duas)
    tr_acc = defaultdict(list)
    for (pid, season), o in obs.items():
        nx = obs.get((pid, season + 1))
        if nx and o["min"] >= FULL and nx["min"] >= FULL and band(o["age"]) is not None:
            tr_acc[band(o["age"])].append((nx["s1"] - o["s1"], min(o["min"], nx["min"])))
    trend = {b: _wmean(v) for b, v in tr_acc.items() if len(v) >= 30}
    tr = lambda age: trend.get(band(age), 0.0) if age is not None else 0.0
    # média da liga × função (prior), por temporada
    pm = defaultdict(list)
    for (pid, season), o in obs.items():
        pm[(o["comp"], season, o["group"])].append((o["s1"], o["min"]))
    prior = {k: _wmean(v) for k, v in pm.items()}
    by_player = defaultdict(dict)
    for (pid, season), o in obs.items():
        by_player[pid][season] = o

    def estimate(pid: int, t: int, d: float, k: float) -> tuple[float, int, int, float]:
        """Nível em t com as temporadas t, t-1, t-2 (as que existirem). Devolve (nível, temporadas, minutos, peso
        da temporada t)."""
        hist = by_player[pid]
        cur = hist[t]
        num = den = 0.0
        used = mins = 0
        w_t = 0.0
        for back in range(SPAN):
            s = t - back
            o = hist.get(s)
            if not o:
                continue
            carry = sum(tr(o["age"] + y) if o["age"] is not None else 0.0 for y in range(back))
            w = (o["min"] / FULL) * d ** back
            num += w * (o["s1"] + carry)
            den += w
            used += 1
            mins += o["min"]
            if back == 0:
                w_t = w
        mu = prior.get((cur["comp"], t, cur["group"]), 0.0) or 0.0
        return (num + k * mu) / (den + k), used, mins, w_t / (den + k)

    # escolhe d e k pelo erro na temporada seguinte
    targets = [(pid, t) for (pid, t), o in obs.items() if (pid, t + 1) in obs and obs[(pid, t + 1)]["min"] >= FULL]
    best = None
    for d in DECAYS:
        for k in KS:
            err = wsum = 0.0
            for pid, t in targets:
                nx = obs[(pid, t + 1)]
                pred = estimate(pid, t, d, k)[0] + tr(obs[(pid, t)]["age"])
                err += nx["min"] * (nx["s1"] - pred) ** 2
                wsum += nx["min"]
            mse = err / wsum if wsum else float("inf")
            if best is None or mse < best[0]:
                best = (mse, d, k)
    _, d, k = best if best else (None, 0.6, 1.0)
    # checagem: nível × temporada isolada prevendo a temporada seguinte
    xs, xb, ys, ws = [], [], [], []
    for pid, t in targets:
        nx = obs[(pid, t + 1)]
        xs.append(estimate(pid, t, d, k)[0] + tr(obs[(pid, t)]["age"]))
        xb.append(obs[(pid, t)]["sig"])
        ys.append(nx["s1"])
        ws.append(nx["min"])
    check = {"nivel": _wcorr(xs, ys, ws), "temporada": _wcorr(xb, ys, ws), "pares": len(xs)}
    # nível de cada temporada e score 0-100 nas três réguas (média e desvio de quem tem 900+ min na régua)
    lvl = {}
    for (pid, t), o in obs.items():
        lvl[(pid, t)] = estimate(pid, t, d, k)
    out_rows = [(pid, comp, season, group, country) for pid, comp, season, mins, sadj, group, country, by in rows
                if (pid, season) in lvl]
    reg = {"w": defaultdict(list), "l": defaultdict(list), "c": defaultdict(list)}
    for pid, comp, season, group, country in out_rows:
        o = obs[(pid, season)]
        if o["min"] < FULL:
            continue
        v = lvl[(pid, season)][0]
        reg["w"][(season, group)].append(v)
        reg["l"][(comp, season, group)].append(v)
        reg["c"][(country, season, group)].append(v)
    stat = {}
    for r, g in reg.items():
        for key, vals in g.items():
            if len(vals) >= 5:
                mu = sum(vals) / len(vals)
                sd = math.sqrt(sum((v - mu) ** 2 for v in vals) / len(vals))
                if sd > 1e-9:
                    stat[(r, key)] = (mu, sd)
    res = []
    for pid, comp, season, group, country in out_rows:
        v, used, mins, w_t = lvl[(pid, season)]
        sc = {}
        for r, key in (("w", (season, group)), ("l", (comp, season, group)), ("c", (country, season, group))):
            st_ = stat.get((r, key))
            sc[r] = to_score((v - st_[0]) / st_[1]) if st_ else None
        sw = stat.get(("w", (season, group)), (None, None))[1]
        sl = stat.get(("l", (comp, season, group)), (None, None))[1]
        scn = stat.get(("c", (country, season, group)), (None, None))[1]
        res.append((pid, comp, season, round(v, 4), sc["l"], sc["c"], sc["w"], used, mins, round(w_t, 4),
                    None if sw is None else round(sw, 4), None if sl is None else round(sl, 4),
                    None if scn is None else round(scn, 4), round(obs[(pid, season)]["dd"], 3)))
    with conn.transaction():
        conn.execute("DELETE FROM mart.player_level")
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO mart.player_level (player_id, competition_id, season, level, score, score_country,
                       score_adj, seasons, minutes_used, weight_current, sd_world, sd_league, sd_country, schedule)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", res)
        info = {"decay": d, "k": k, "beta": round(beta, 3), "beta_fit": round(beta_fit, 3), "beta_n": n_beta,
                "age_trend": {str(b): round(v, 3) for b, v in sorted(trend.items())},
                "check": {kk: (round(v, 3) if isinstance(v, float) else v) for kk, v in check.items()}}
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('level_fit', %s,
                            'nível do jogador (level.py): decaimento, puxada, β dos adversários, idade, checagem')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", (json.dumps(info),))
        if check["nivel"] is not None:
            conn.execute("DELETE FROM mart.predictive_check WHERE check_key = 'nivel'")
            conn.execute(
                """INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
                   VALUES ('nivel', 'Nível prevê a temporada seguinte', %s, %s, %s,
                           'Só a temporada atual', %s)""",
                (check["pares"], round(check["nivel"], 3), None if check["temporada"] is None else round(check["temporada"], 3),
                 json.dumps(info)))
    log.info("nível: %s", json.dumps(info))
    return {"rows": len(res), **info}

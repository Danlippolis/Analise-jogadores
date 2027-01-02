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
4. por função: as últimas três temporadas naquela função, com peso minutos/900 × d^(anos atrás); o que ele fez
   em outras funções entra com peso ρ (teto 0,5); puxadas para a média da função NA LIGA do jogador, já na
   régua mundo (peso k, maior quando há poucos minutos na função): nível = (Σ peso × σ' + k × média) / (Σ peso + k).
   A média da liga já está em σ mundo, com o ajuste de força. Puxar para a média mundo favorecia quem joga
   abaixo dela. Quem jogou em duas funções na temporada tem um nível em cada.
   Depois da puxada, o nível soma γ·ln(prior Opta), com γ ≥ 0: liga abaixo da referência desce, liga acima sobe.
   Goleiro não recebe esse deslocamento: a distância da liga dele já está no score (gk_level.py).
5. os jogos de copa nacional (cup.py), na função principal da temporada, com o peso que melhor prevê a temporada
   seguinte. Tudo acima (β, idade, médias, d, k, ρ e as réguas) é calculado sem a copa: quem não a jogou tem
   exatamente o mesmo nível de antes.

d, k e ρ são escolhidos pelos dados: os que melhor preveem o σ' da temporada seguinte na mesma função (erro
quadrático, pesado pelos minutos) com o nível calculado só com o que se sabia até ali. β, idade, d, k, ρ e o peso da
copa são medidos só com jogadores de linha: o score do goleiro tem outra régua (gk_level.py) e, junto, uma mudança
nele mexeria no nível de todos. A checagem 'nivel' compara essa previsão com a da
temporada isolada. O nível vira score 0-100 na mesma escala do score: na régua do mundo (temporada × função), da liga
e do país, pela média e desvio do nível de quem tem 900+ minutos nessa régua.
"""
from __future__ import annotations

import json
import logging
import math
from collections import defaultdict

import psycopg

from . import cup
from .metrics import adaptive_k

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


def team_strength(conn: psycopg.Connection) -> tuple[dict, dict, dict]:
    """Força de cada time na liga: ({(time, liga, temporada): z}, {idem: saldo por jogo}, {(liga, temporada): desvio}).
    Só ligas: numa copa o saldo sai de poucos jogos contra adversários de nível muito diferente."""
    xg = defaultdict(lambda: [0, 0.0])
    for team, comp, season, d in conn.execute(
            """SELECT a.team_id, f.competition_id, f.season, (a.xg - b.xg)::float
               FROM core.fixture_team_stats a
               JOIN core.fixture_team_stats b ON b.fixture_id = a.fixture_id AND b.team_id <> a.team_id
               JOIN core.fixture f ON f.fixture_id = a.fixture_id
               JOIN core.competition c ON c.competition_id = f.competition_id AND c.kind IS DISTINCT FROM 'Cup'
               WHERE a.xg IS NOT NULL AND b.xg IS NOT NULL AND f.status IN ('FT', 'AET', 'PEN')"""):
        x = xg[(team, comp, season)]
        x[0] += 1
        x[1] += d
    gd = defaultdict(lambda: [0, 0.0])
    for comp, season, h, a, hg, ag in conn.execute(
            """SELECT competition_id, season, home_team_id, away_team_id, home_goals, away_goals
               FROM core.fixture JOIN core.competition c USING (competition_id)
               WHERE c.kind IS DISTINCT FROM 'Cup' AND status IN ('FT', 'AET', 'PEN') AND home_goals IS NOT NULL"""):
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
    strength, spread = {}, {}
    for (t, c, s), v in raw.items():
        vals = by_cs[(c, s)]
        mu = sum(vals) / len(vals)
        sd = math.sqrt(sum((u - mu) ** 2 for u in vals) / len(vals)) or 1.0
        strength[(t, c, s)] = (v - mu) / sd
        spread[(c, s)] = sd
    return strength, raw, spread


def schedule(conn: psycopg.Connection, strength: dict) -> dict:
    """{(jogador, temporada): força média dos adversários nas ligas (z), pesada pelos minutos}."""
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


GK = ("gk", "GK")
RHOS = (0.0, 0.25, 0.5)   # quanto vale, para uma função, o que ele fez em outra; 1,0 trata outra função como a mesma


def league_prior(conn: psycopg.Connection) -> dict[int, float]:
    return {cid: float(p) for cid, p in conn.execute(
        """SELECT cl.competition_id, coalesce(cs.strength_prior, cl.strength, 1)
           FROM mart.competition_level cl
           LEFT JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition'
                                       AND x.internal_id = cl.competition_id
           LEFT JOIN mart.competition_strength cs ON cs.source = x.source AND cs.external_id = x.external_id""")}


GAMMA_DEFAULT = 2.0   # provisório: segundo valor da tabela de sensibilidade; o Danilo escolhe o final


def league_shift(gamma: float, prior: float) -> float:
    """Deslocamento do nível em σ. γ ≥ 0: liga abaixo da referência nunca ganha bônus."""
    g = max(0.0, float(gamma))
    if prior <= 0:
        return 0.0
    return g * math.log(prior)


def read_gamma(conn) -> float:
    row = conn.execute("SELECT value FROM etl.setting WHERE key = 'league_shift_gamma'").fetchone()
    gamma = float(row[0]) if row else GAMMA_DEFAULT
    return max(0.0, gamma)


def mover_bias(obs, lvl) -> dict:
    """Diagnóstico: nível em t menos score mundo em t+1 de quem trocou de liga.

    Não escolhe γ. Quem troca de liga é amostra selecionada (costuma sair depois de temporada acima da média).
    """
    diffs = []
    for (pid, season, role), o in obs.items():
        nx = obs.get((pid, season + 1, role))
        if not nx or nx["min"] < FULL or o["comp"] == nx["comp"]:
            continue
        diffs.append((lvl[(pid, season, role)][0] - nx["sig"], nx["min"]))
    if len(diffs) < 30:
        return {"pares": len(diffs)}
    w = sum(m for _, m in diffs)
    bias = sum(d * m for d, m in diffs) / w
    return {"pares": len(diffs), "vies_sigma": round(bias, 3),
            "nota": "Diagnóstico apenas. Quem troca de liga é amostra selecionada e não escolhe o ajuste."}


def compute(conn: psycopg.Connection) -> dict:
    """Nível por função: para cada função em que o jogador atuou na temporada, as três últimas temporadas naquela
    função (o que fez em outras funções entra com peso ρ), réguas da liga, do país e do mundo por função."""
    show_min = int(float((conn.execute("SELECT value FROM etl.setting WHERE key = 'score_show_minutes'").fetchone()
                          or ["450"])[0]))
    cards = conn.execute(
        """SELECT c.player_id, c.competition_id, c.season, c.minutes, c.score_adj::float, c.position_group,
                  co.country, extract(year FROM c.birth_date)::int
           FROM mart.player_card c JOIN core.competition co USING (competition_id)
           WHERE c.minutes > 0""").fetchall()
    # blocos por função de quem jogou em mais de uma (o score combinado da temporada mistura funções)
    blocks = defaultdict(list)
    for pid, comp, season, role, mins, sadj in conn.execute(
            """SELECT r.player_id, r.competition_id, r.season, r.role, r.minutes, r.score_adj::float
               FROM mart.player_role_score r
               JOIN mart.player_role_blend b USING (player_id, competition_id, season)"""):
        blocks[(pid, comp, season)].append((role, mins, sadj))
    acc = defaultdict(list)                      # (jogador, temporada, função) -> [(σ, min)]
    season_info = {}                             # (jogador, temporada) -> liga principal, ano de nascimento, minutos
    for pid, comp, season, mins, sadj, group, country, by in cards:
        si = season_info.setdefault((pid, season), {"comp": comp, "cm": -1, "by": by, "group": group})
        if mins > si["cm"]:
            si.update(comp=comp, cm=mins, group=group)
        if sadj is None or mins < show_min:
            continue
        bl = blocks.get((pid, comp, season))
        if bl:
            for role, bm, bs in bl:
                if bs is not None and bm:
                    acc[(pid, season, role)].append((sigma(bs), bm))
        else:
            acc[(pid, season, group)].append((sigma(sadj), mins))
    obs = {}
    for (pid, season, role), v in acc.items():
        si = season_info[(pid, season)]
        obs[(pid, season, role)] = {"sig": _wmean(v), "min": sum(m for _, m in v), "comp": si["comp"],
                                    "age": season - si["by"] if si["by"] else None}
    # temporada inteira (todas as funções), para a força dos adversários e a idade
    tot = defaultdict(list)
    for (pid, season, role), o in obs.items():
        tot[(pid, season)].append((o["sig"], o["min"]))
    whole = {k: {"sig": _wmean(v), "min": sum(m for _, m in v), "comp": season_info[k]["comp"],
                 "group": season_info[k]["group"], "age": obs_age} for k, v in tot.items()
             for obs_age in [k[1] - season_info[k]["by"] if season_info[k]["by"] else None]}
    strength, rating, spread = team_strength(conn)
    sched = schedule(conn, strength)
    dmean = defaultdict(list)
    for (pid, season), o in whole.items():
        o["d"] = sched.get((pid, season))
        if o["d"] is not None:
            dmean[(o["comp"], season)].append((o["d"], o["min"]))
    dmu = {k: _wmean(v) for k, v in dmean.items()}
    for (pid, season), o in whole.items():
        o["dd"] = o["d"] - dmu[(o["comp"], season)] if o["d"] is not None else 0.0
    # β: σ contra a força enfrentada, dentro de liga × temporada × função (900+ min)
    cell = defaultdict(list)
    for (pid, season), o in whole.items():
        if o["min"] >= FULL and o["group"] not in GK:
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
    beta = beta_fit if beta_fit < 0 else 0.0
    for (pid, season, role), o in obs.items():
        o["s1"] = o["sig"] - beta * whole[(pid, season)]["dd"]
    for o in whole.values():
        o["s1"] = o["sig"] - beta * o["dd"]
    # variação por idade de uma temporada para a seguinte (temporada inteira, 900+ nas duas)
    tr_acc = defaultdict(list)
    for (pid, season), o in whole.items():
        nx = whole.get((pid, season + 1))
        if nx and o["group"] not in GK and o["min"] >= FULL and nx["min"] >= FULL and band(o["age"]) is not None:
            tr_acc[band(o["age"])].append((nx["s1"] - o["s1"], min(o["min"], nx["min"])))
    trend = {b: _wmean(v) for b, v in tr_acc.items() if len(v) >= 30}
    tr = lambda age: trend.get(band(age), 0.0) if age is not None else 0.0
    # média da função na liga, em σ mundo (o score da temporada já traz o ajuste de força)
    pm = defaultdict(list)
    for (pid, season, role), o in obs.items():
        pm[(o["comp"], season, role)].append((o["s1"], o["min"]))
    prior = {k: _wmean(v) for k, v in pm.items()}
    roles_of = defaultdict(lambda: defaultdict(dict))   # jogador -> temporada -> função -> obs
    for (pid, season, role), o in obs.items():
        roles_of[pid][season][role] = o

    # copa: na função principal da temporada, com a parte dos minutos que é daquela liga
    ev, cup_info = cup.evidence(conn, strength, rating, spread)
    group_of = {(pid, comp, season): group for pid, comp, season, _, _, group, _, _ in cards}
    cups: dict = {}                              # (jogador, temporada, função) -> minutos, jogos e Δσ por peso
    for (pid, comp, season), e in ev.items():
        role = group_of.get((pid, comp, season))
        o = obs.get((pid, season, role))
        if o is None:
            continue
        x = cups.setdefault((pid, season, role), {"min": 0, "n": 0, "delta": dict.fromkeys(cup.WEIGHTS, 0.0)})
        x["min"] += e["min"]
        x["n"] += e["n"]
        for w, dlt in e["delta"].items():
            x["delta"][w] += dlt * min(1.0, e["base_min"] / o["min"])

    def estimate(pid: int, t: int, role: str, d: float, k: float, rho: float, cw: float = 0.0) -> tuple[float, int, int, float]:
        hist = roles_of[pid]
        num = den = 0.0
        used = mins = 0
        w_t = 0.0
        for back in range(SPAN):
            s = t - back
            for r, o in hist.get(s, {}).items():
                f = 1.0 if r == role else rho
                if not f:
                    continue
                carry = sum(tr(o["age"] + y) for y in range(back)) if o["age"] is not None else 0.0
                x = cups.get((pid, s, r)) if cw else None
                w = ((o["min"] + (cw * x["min"] if x else 0)) / FULL) * d ** back * f
                num += w * (o["s1"] + (x["delta"][cw] if x else 0.0) + carry)
                den += w
                if r == role:
                    used += 1
                    mins += o["min"]
                    if back == 0:
                        w_t = w
        mu = prior.get((season_info[(pid, t)]["comp"], t, role))
        if mu is None:
            mu = 0.0
        mins_now = (hist.get(t, {}).get(role) or {}).get("min") or 0
        k_eff = adaptive_k(k, mins_now)
        return (num + k_eff * mu) / (den + k_eff), used, mins, w_t / (den + k_eff)

    # d, k e ρ: os que melhor preveem a temporada seguinte na mesma função (900+ min nela)
    targets = [(pid, t, role) for (pid, t, role) in obs
               if (pid, t + 1, role) in obs and obs[(pid, t + 1, role)]["min"] >= FULL]
    fit_on = [x for x in targets if x[2] not in GK]
    best = None
    for d in DECAYS:
        for k in KS:
            for rho in RHOS:
                err = wsum = 0.0
                for pid, t, role in fit_on:
                    nx = obs[(pid, t + 1, role)]
                    pred = estimate(pid, t, role, d, k, rho)[0] + tr(obs[(pid, t, role)]["age"])
                    err += nx["min"] * (nx["s1"] - pred) ** 2
                    wsum += nx["min"]
                mse = err / wsum if wsum else float("inf")
                if best is None or mse < best[0]:
                    best = (mse, d, k, rho)
    _, d, k, rho = best if best else (None, 0.9, 1.0, 0.5)
    rho_max = 0.5
    row = conn.execute("SELECT value FROM etl.setting WHERE key = 'rho_max'").fetchone()
    if row:
        rho_max = float(row[0])
    rho = min(rho, rho_max)
    # peso do minuto de copa, com o resto fixo; o alvo é sempre a temporada de liga seguinte
    err_w: dict = {w: defaultdict(float) for w in cup.WEIGHTS}
    n_cup = 0
    for pid, t, role in fit_on if cups else ():
        if not any((pid, t - b, r) in cups for b in range(SPAN) for r in roles_of[pid].get(t - b, ())):
            continue                             # sem copa no histórico a previsão é a mesma em todos os pesos
        n_cup += 1
        nx = obs[(pid, t + 1, role)]
        for w in cup.WEIGHTS:
            pred = estimate(pid, t, role, d, k, rho, w)[0] + tr(obs[(pid, t, role)]["age"])
            err_w[w][t + 1] += nx["min"] * (nx["s1"] - pred) ** 2
    cw, cup_fit = cup.pick_weight(err_w)
    fixed = conn.execute("SELECT value::float FROM etl.setting WHERE key = 'cup_weight_fixed'").fetchone()
    if fixed and fixed[0] >= 0:
        cw = min(cup.WEIGHTS, key=lambda w: abs(w - fixed[0]))
        cup_fit["fixo"] = True
    xs, x0, xb, ys, ws = [], [], [], [], []
    for pid, t, role in targets:
        nx = obs[(pid, t + 1, role)]
        base_pred = estimate(pid, t, role, d, k, rho)[0] + tr(obs[(pid, t, role)]["age"])
        x0.append(base_pred)
        xs.append(estimate(pid, t, role, d, k, rho, cw)[0] + tr(obs[(pid, t, role)]["age"]) if cw else base_pred)
        xb.append(obs[(pid, t, role)]["sig"])
        ys.append(nx["s1"])
        ws.append(nx["min"])
    check = {"nivel": _wcorr(xs, ys, ws), "temporada": _wcorr(xb, ys, ws), "pares": len(xs),
             "sem_copa": _wcorr(x0, ys, ws)}
    for name, on_gk in (("linha", False), ("goleiros", True)):
        i = [j for j, x in enumerate(targets) if (x[2] in GK) == on_gk]
        check[name] = _wcorr([xs[j] for j in i], [ys[j] for j in i], [ws[j] for j in i])
    # nível em cada função jogada; réguas por função (quem tem 900+ min nela na temporada)
    lvl = {key: estimate(key[0], key[1], key[2], d, k, rho) for key in obs}
    lvl_cup = {key: estimate(key[0], key[1], key[2], d, k, rho, cw) for key in obs} if cw else lvl
    gamma = read_gamma(conn)
    prior_of = league_prior(conn)
    if gamma:
        for key in list(lvl):
            if key[2] in GK:
                continue                         # a distância da liga já está no score do goleiro (gk_level.py)
            shift = league_shift(gamma, prior_of.get(obs[key]["comp"], 1.0))
            v, used, mins, w_t = lvl[key]
            lvl[key] = (v + shift, used, mins, w_t)
            if key in lvl_cup:
                vc, used, mins, w_t = lvl_cup[key]
                lvl_cup[key] = (vc + shift, used, mins, w_t)
    bias = mover_bias(obs, lvl)
    comps_of = defaultdict(list)
    for pid, comp, season, mins, sadj, group, country, by in cards:
        comps_of[(pid, season)].append((comp, country))
    reg = {"w": defaultdict(list), "l": defaultdict(list), "c": defaultdict(list)}
    for (pid, season, role), o in obs.items():
        if o["min"] < FULL:
            continue
        v = lvl[(pid, season, role)][0]
        reg["w"][(season, role)].append(v)
        for comp, country in comps_of[(pid, season)]:
            reg["l"][(comp, season, role)].append(v)
            reg["c"][(country, season, role)].append(v)
    stat = {}
    for r, g in reg.items():
        for key, vals in g.items():
            if len(vals) >= 5:
                mu = sum(vals) / len(vals)
                sd = math.sqrt(sum((v - mu) ** 2 for v in vals) / len(vals))
                if sd > 1e-9:
                    stat[(r, key)] = (mu, sd)
    res = []
    for (pid, season, role), o in obs.items():
        v, used, mins, w_t = lvl_cup[(pid, season, role)]
        seen = [cups[(pid, season - b, role)] for b in range(SPAN) if cw and (pid, season - b, role) in cups]
        cup_cols = (sum(x["n"] for x in seen), sum(x["min"] for x in seen), round(v - lvl[(pid, season, role)][0], 4))
        for comp, country in comps_of[(pid, season)]:
            sc = {}
            for r, key in (("w", (season, role)), ("l", (comp, season, role)), ("c", (country, season, role))):
                st_ = stat.get((r, key))
                sc[r] = to_score((v - st_[0]) / st_[1]) if st_ else None
            sd = lambda r, key: None if (r, key) not in stat else round(stat[(r, key)][1], 4)
            res.append((pid, comp, season, role, round(v, 4), sc["l"], sc["c"], sc["w"], used, mins, o["min"],
                        round(w_t, 4), sd("w", (season, role)), sd("l", (comp, season, role)),
                        sd("c", (country, season, role)), round(whole[(pid, season)]["dd"], 3), *cup_cols))
    with conn.transaction():
        conn.execute("DELETE FROM mart.player_level")
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO mart.player_level (player_id, competition_id, season, role, level, score, score_country,
                       score_adj, seasons, minutes_used, minutes_role, weight_current, sd_world, sd_league, sd_country,
                       schedule, cup_matches, cup_minutes, cup_effect)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", res)
        info = {"decay": d, "k": k, "rho": rho, "gamma": gamma, "vies_troca": bias,
                "beta": round(beta, 3), "beta_fit": round(beta_fit, 3),
                "beta_n": n_beta, "age_trend": {str(b): round(v, 3) for b, v in sorted(trend.items())},
                "check": {kk: (round(v, 3) if isinstance(v, float) else v) for kk, v in check.items()},
                "cup": {**cup_info, "peso": cw, "pares": n_cup, **cup_fit}}
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('league_shift_gamma', %s,
                            'deslocamento do nível em σ por ln(força Opta); γ ≥ 0, provisório até o Danilo escolher')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", (str(gamma),))
        conn.execute("DELETE FROM mart.predictive_check WHERE check_key = 'vies_troca_liga'")
        if bias.get("vies_sigma") is not None:
            conn.execute(
                """INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
                   VALUES ('vies_troca_liga', 'Diagnóstico: nível t − score mundo t+1 de quem trocou de liga',
                           %s, %s, NULL, NULL, %s)""",
                (bias["pares"], bias["vies_sigma"], json.dumps(bias, ensure_ascii=False)))
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('level_fit', %s,
                            'nível do jogador por função (level.py): decaimento, puxada, outras funções, adversários, idade, copa')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", (json.dumps(info),))
        if check["nivel"] is not None:
            conn.execute("DELETE FROM mart.predictive_check WHERE check_key = 'nivel'")
            conn.execute(
                """INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
                   VALUES ('nivel', 'Nível prevê a temporada seguinte na mesma função', %s, %s, %s,
                           'Só a temporada atual', %s)""",
                (check["pares"], round(check["nivel"], 3), None if check["temporada"] is None else round(check["temporada"], 3),
                 json.dumps(info)))
    log.info("nível: %s", json.dumps(info))
    return {"rows": len(res), **info}

"""Modelo conjunto de diagnóstico. Não altera o score publicado nem γ.

score mundo da temporada, em σ =
    habilidade do jogador (encolhida)
  + efeito da liga (pelos trocadores)
  + efeito do time-temporada, relativo à liga e encolhido para zero
  + curva de idade suave por função

O efeito do time é relativo à liga para não absorver o nível da liga. O time
não muda de competição, e a média do elenco carrega o próprio jogador. A ponte
Brasil↔Europa tem poucos trocadores; o prior da Opta entra fraco só nela.
"""
from __future__ import annotations

import json
import logging
import math
import random
from collections import defaultdict

import psycopg
from psycopg.types.json import Jsonb

from .level import K_LOGIT, read_gamma, sigma

log = logging.getLogger(__name__)

MIN_MINUTES = 450
K_PLAYER = 0.8
K_TEAM = 12.0
BRIDGE_N0 = 16.0
BOOT = 200
SEED = 20261231


def to_score(z: float) -> float:
    return 100 / (1 + math.exp(-K_LOGIT * z))


def corr(xs, ys):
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


def _r(v, n=3):
    return None if v is None else round(float(v), n)


def _solve(a, b):
    n = len(b)
    m = [a[i][:] + [b[i]] for i in range(n)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        m[col], m[piv] = m[piv], m[col]
        div = m[col][col] or 1e-9
        for j in range(col, n + 1):
            m[col][j] /= div
        for r in range(n):
            if r == col:
                continue
            fac = m[r][col]
            for j in range(col, n + 1):
                m[r][j] -= fac * m[col][j]
    return [m[i][n] for i in range(n)]


def _quad(xs, ys):
    xtx = [[0.0] * 3 for _ in range(3)]
    xty = [0.0] * 3
    for x, y in zip(xs, ys):
        row = (1.0, x, x * x)
        for i in range(3):
            xty[i] += row[i] * y
            for j in range(3):
                xtx[i][j] += row[i] * row[j]
    return _solve(xtx, xty)


def _component(diffs, members, anchor):
    leagues = sorted(members)
    idx = {c: i for i, c in enumerate(leagues)}
    n = len(leagues)
    a = [[0.0] * n for _ in range(n)]
    b = [0.0] * n
    for (fr, to), vals in diffs.items():
        if fr not in idx or to not in idx or not vals:
            continue
        mu = sum(vals) / len(vals)
        w = float(len(vals))
        i, j = idx[to], idx[fr]
        a[i][i] += w
        a[j][j] += w
        a[i][j] -= w
        a[j][i] -= w
        b[i] += w * mu
        b[j] -= w * mu
    a0 = idx[anchor]
    for j in range(n):
        a[a0][j] = 0.0
    a[a0][a0] = 1.0
    b[a0] = 0.0
    for i in range(n):
        if a[i][i] == 0:
            a[i][i] = 1.0
    vec = _solve(a, b)
    return {leagues[i]: vec[i] for i in range(n)}


def league_effects(diffs, prior, country, bridge_n0=BRIDGE_N0):
    brazil = [c for c in prior if country.get(c) == "Brazil"]
    europe = [c for c in prior if country.get(c) != "Brazil"]
    league = {}
    if brazil:
        league.update(_component(diffs, brazil, 1 if 1 in brazil else brazil[0]))
    if europe:
        league.update(_component(diffs, europe, 3 if 3 in europe else europe[0]))
    bridge = []
    for (fr, to), vals in diffs.items():
        if not vals or country.get(fr) == country.get(to):
            continue
        if country.get(fr) == "Brazil" and country.get(to) != "Brazil":
            bridge.extend(vals)
        elif country.get(to) == "Brazil" and country.get(fr) != "Brazil":
            bridge.extend([-v for v in vals])
    n = len(bridge)
    data = sum(bridge) / n if n else 0.0
    ab = league.get(2, 0.0) - league.get(1, 0.0)
    opta_ab = math.log(prior.get(2, 0.853)) - math.log(prior.get(1, 1.0))
    scale = ab / opta_ab if abs(opta_ab) > 1e-9 else 0.0
    opta = 0.0
    if europe and prior.get(1):
        opta = scale * (sum(math.log(prior[c]) for c in europe) / len(europe) - math.log(prior[1]))
    eu_mean = sum(league[c] for c in europe) / len(europe) if europe else 0.0
    br_mean = sum(league[c] for c in brazil) / len(brazil) if brazil else 0.0
    current = eu_mean - br_mean
    target = current + ((n * data + bridge_n0 * (opta - current)) / (n + bridge_n0) if (n + bridge_n0) else 0.0)
    for c in europe:
        league[c] = league.get(c, 0.0) + (target - current)
    info = {"n": n, "dado": data, "opta": opta, "antes": current, "depois": target,
            "deslocamento": target - current,
            "peso_prior": bridge_n0 / (n + bridge_n0) if (n + bridge_n0) else None}
    return league, info


def fit(rows, prior, country, k_player=K_PLAYER, k_team=K_TEAM, bridge_n0=BRIDGE_N0):
    by_role = defaultdict(list)
    for r in rows:
        by_role[r["role"]].append(r)
    age = {role: _quad([r["age"] - 27 for r in rs], [r["mundo"] for r in rs]) for role, rs in by_role.items()}

    def age_dev(role, years):
        coef = age.get(role) or (0.0, 0.0, 0.0)
        x = years - 27
        return coef[1] * x + coef[2] * x * x

    ability = defaultdict(float)
    team = defaultdict(float)
    league = {c: 0.0 for c in prior}
    bridge = {}
    for _ in range(10):
        acc = defaultdict(lambda: [0.0, 0.0])
        for r in rows:
            resid = (r["mundo"] - team[(r["comp"], r["season"], r["team"])]
                     - league.get(r["comp"], 0.0) - age_dev(r["role"], r["age"]))
            w = r["mins"] / 900
            acc[r["pid"]][0] += w * resid
            acc[r["pid"]][1] += w
        for pid, (sw, w) in acc.items():
            ability[pid] = (sw / w) * (w / (w + k_player)) if w else 0.0
        tacc = defaultdict(lambda: [0.0, 0.0])
        for r in rows:
            resid = (r["mundo"] - ability[r["pid"]] - league.get(r["comp"], 0.0)
                     - age_dev(r["role"], r["age"]))
            w = r["mins"] / 900
            key = (r["comp"], r["season"], r["team"])
            tacc[key][0] += w * resid
            tacc[key][1] += w
        raw = {key: (sw / w if w else 0.0) for key, (sw, w) in tacc.items()}
        by_ls = defaultdict(list)
        for (comp, season, _team), value in raw.items():
            by_ls[(comp, season)].append(value)
        mean_ls = {key: sum(vals) / len(vals) for key, vals in by_ls.items()}
        for key, (_sw, w) in tacc.items():
            rel = raw[key] - mean_ls[(key[0], key[1])]
            team[key] = rel * (w / (w + k_team)) if w else 0.0
        by_pid = defaultdict(dict)
        for r in rows:
            by_pid[r["pid"]][r["season"]] = r
        diffs = defaultdict(list)
        for pid, seasons in by_pid.items():
            for season, a in seasons.items():
                b = seasons.get(season + 1)
                if not b or a["comp"] == b["comp"]:
                    continue
                ra = (a["mundo"] - ability[pid] - team[(a["comp"], a["season"], a["team"])]
                      - age_dev(a["role"], a["age"]))
                rb = (b["mundo"] - ability[pid] - team[(b["comp"], b["season"], b["team"])]
                      - age_dev(b["role"], b["age"]))
                diffs[(a["comp"], b["comp"])].append(rb - ra)
        league, bridge = league_effects(diffs, prior, country, bridge_n0)
    return {"ability": dict(ability), "team": dict(team), "league": league, "age": age,
            "bridge": bridge, "age_dev": age_dev}


def predict(fit_, prev, target):
    ab = fit_["ability"].get(prev["pid"])
    if ab is None:
        return None
    te = fit_["team"].get((prev["comp"], prev["season"], prev["team"]), 0.0)
    age = fit_["age_dev"](prev["role"], target["age"])
    liga = ab + te + age
    return liga, liga + fit_["league"].get(prev["comp"], 0.0)


def _metrics(sample):
    return {
        "n": len(sample),
        "base_liga": _r(corr([p["base_liga"] for p in sample], [p["y_liga"] for p in sample])),
        "base_pais": _r(corr([p["base_pais"] for p in sample], [p["y_pais"] for p in sample])),
        "base_mundo": _r(corr([p["base_mundo"] for p in sample], [p["y_mundo"] for p in sample])),
        "mod_liga": _r(corr([p["mod_liga"] for p in sample], [p["y_liga"] for p in sample])),
        "mod_pais": _r(corr([p["mod_pais"] for p in sample], [p["y_pais"] for p in sample])),
    }


def oos_pairs(rows, prior, country):
    by = {(r["pid"], r["season"]): r for r in rows}
    seasons = sorted({r["season"] for r in rows})
    pairs, cuts = [], {}
    for cut in seasons[:-1]:
        train = [r for r in rows if r["season"] <= cut]
        if len(train) < 200:
            continue
        fitted = fit(train, prior, country)
        cuts[str(cut)] = {
            "liga": {str(k): _r(v) for k, v in fitted["league"].items()},
            "ponte": {k: _r(v) if isinstance(v, float) else v for k, v in fitted["bridge"].items()},
        }
        for target in rows:
            if target["season"] != cut + 1:
                continue
            prev = by.get((target["pid"], cut))
            if not prev:
                continue
            pred = predict(fitted, prev, target)
            if not pred:
                continue
            pairs.append({
                "pid": target["pid"], "season": target["season"],
                "moved": prev["comp"] != target["comp"],
                "base_liga": prev["liga"], "base_pais": prev["pais"], "base_mundo": prev["mundo"],
                "mod_liga": pred[0], "mod_pais": pred[1],
                "y_liga": target["liga"], "y_pais": target["pais"], "y_mundo": target["mundo"],
            })
    return pairs, cuts


def bootstrap_delta(pairs, key_mod, key_base, key_y, boot=BOOT, seed=SEED):
    by = defaultdict(list)
    for p in pairs:
        by[p["pid"]].append(p)
    pids = list(by)
    point = corr([p[key_mod] for p in pairs], [p[key_y] for p in pairs])
    base = corr([p[key_base] for p in pairs], [p[key_y] for p in pairs])
    if point is None or base is None:
        return {"delta": None}
    rng = random.Random(seed)
    draws = []
    for _ in range(boot):
        sample = []
        for _pid in pids:
            sample.extend(by[rng.choice(pids)])
        c1 = corr([p[key_mod] for p in sample], [p[key_y] for p in sample])
        c0 = corr([p[key_base] for p in sample], [p[key_y] for p in sample])
        if c1 is not None and c0 is not None:
            draws.append(c1 - c0)
    draws.sort()
    ic = None
    if len(draws) >= 50:
        ic = [_r(draws[int(0.025 * (len(draws) - 1))]), _r(draws[int(0.975 * (len(draws) - 1))])]
    return {"delta": _r(point - base), "ic95": ic, "modelo": _r(point), "base": _r(base)}


def gap_ab(rows, prior, country, boot=80, seed=SEED):
    fitted = fit(rows, prior, country)
    gap = fitted["league"].get(1, 0.0) - fitted["league"].get(2, 0.0)
    by = defaultdict(list)
    for r in rows:
        by[r["pid"]].append(r)
    pids = list(by)
    rng = random.Random(seed)
    draws = []
    for _ in range(boot):
        sample = []
        for _pid in pids:
            sample.extend(by[rng.choice(pids)])
        try:
            f = fit(sample, prior, country)
        except Exception:
            continue
        draws.append(f["league"].get(1, 0.0) - f["league"].get(2, 0.0))
    draws.sort()
    ic = None
    if len(draws) >= 30:
        ic = [_r(draws[int(0.025 * (len(draws) - 1))]), _r(draws[int(0.975 * (len(draws) - 1))])]
    opta = 2.0 * (math.log(prior.get(1, 1.0)) - math.log(prior.get(2, 0.853)))
    return {"gap_a_menos_b": _r(gap), "ic95": ic, "opta_gamma2": _r(opta),
            "ponte": {k: _r(v) if isinstance(v, float) else v for k, v in fitted["bridge"].items()},
            "liga": {str(k): _r(v) for k, v in fitted["league"].items()}}


def team_trap(rows):
    """Correlação do score com a média do time, com e sem o próprio jogador."""
    by_team = defaultdict(list)
    for r in rows:
        by_team[(r["comp"], r["season"], r["team"])].append(r)
    full_x, loo_x, y = [], [], []
    losses = []
    for key, members in by_team.items():
        if len(members) < 4:
            continue
        total = sum(m["mundo"] for m in members)
        for m in members:
            full = total / len(members)
            loo = (total - m["mundo"]) / (len(members) - 1)
            full_x.append(full)
            loo_x.append(loo)
            y.append(m["mundo"])
            if m["mundo"] >= 1.0 and full >= 0.4:
                losses.append({"pid": m["pid"], "name": m.get("name"), "season": m["season"],
                               "mundo": _r(m["mundo"]), "time": _r(full), "time_sem_ele": _r(loo),
                               "queda_z": _r(full - loo)})
    losses.sort(key=lambda r: -r["queda_z"])
    return {
        "n": len(y),
        "corr_com_ele": _r(corr(full_x, y)),
        "corr_sem_ele": _r(corr(loo_x, y)),
        "craques": losses[:8],
    }


def analyze(rows, prior, country, boot=BOOT):
    pairs, cuts = oos_pairs(rows, prior, country)
    stay = [p for p in pairs if not p["moved"]]
    moved = [p for p in pairs if p["moved"]]
    return {
        "altera_score": False,
        "altera_gamma": False,
        "n_linhas": len(rows),
        "oos": {
            "todos": _metrics(pairs),
            "ficou": _metrics(stay),
            "trocou": _metrics(moved),
            "delta_liga": bootstrap_delta(pairs, "mod_liga", "base_liga", "y_liga", boot=boot),
            "delta_pais": bootstrap_delta(pairs, "mod_pais", "base_pais", "y_pais", boot=boot, seed=SEED + 1),
        },
        "cortes": cuts,
        "gap": gap_ab(rows, prior, country, boot=max(40, boot // 4)),
        "armadilha_time": team_trap(rows),
        "nota": "Diagnóstico. Não altera o score publicado nem league_shift_gamma.",
    }


def rows_from_db(conn) -> list[dict]:
    rows = []
    for pid, season, comp, team, role, mins, score, score_c, score_w, birth in conn.execute(
            """SELECT c.player_id, c.season, c.competition_id, c.team, c.position_group, c.minutes,
                      f.score::float, f.score_country::float, f.score_adj::float, c.birth_date
               FROM mart.player_card c
               JOIN mart.player_score_final f USING (player_id, competition_id, season)
               WHERE c.minutes >= %s AND c.position_group NOT IN ('gk', 'GK')
                 AND f.score IS NOT NULL AND f.score_country IS NOT NULL AND f.score_adj IS NOT NULL""",
            (MIN_MINUTES,)):
        age = season - birth.year if birth else 26
        rows.append({"pid": pid, "season": season, "comp": comp, "team": team, "role": role,
                     "mins": mins, "age": age, "liga": sigma(score), "pais": sigma(score_c),
                     "mundo": sigma(score_w), "name": None})
    # uma linha por jogador-temporada: a competição de mais minutos já vem do card se filtrarmos
    best = {}
    for r in rows:
        key = (r["pid"], r["season"])
        if key not in best or r["mins"] > best[key]["mins"]:
            best[key] = r
    return list(best.values())


def compute(conn: psycopg.Connection) -> dict:
    before = conn.execute("SELECT value FROM etl.setting WHERE key = 'league_shift_gamma'").fetchone()
    gamma = read_gamma(conn)
    from .league_effect import league_prior
    prior = league_prior(conn)
    country = {cid: ctry for cid, ctry in conn.execute("SELECT competition_id, country FROM core.competition")}
    rows = rows_from_db(conn)
    info = analyze(rows, prior, country, boot=40) if len(rows) >= 400 else {
        "altera_score": False, "altera_gamma": False, "n_linhas": len(rows),
        "nota": "Poucas linhas para o modelo conjunto.",
    }
    info["gamma_atual"] = gamma
    delta = ((info.get("oos") or {}).get("delta_pais") or {}).get("delta")
    with conn.transaction():
        conn.execute("DELETE FROM mart.predictive_check WHERE check_key = 'modelo_conjunto'")
        conn.execute(
            """INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
               VALUES ('modelo_conjunto',
                       'Modelo conjunto: ganho de correlação país fora da amostra, sem alterar o score',
                       %s, %s, %s, 'Régua país atual, t × t+1', %s)""",
            (((info.get("oos") or {}).get("todos") or {}).get("n") or 0, delta,
             ((info.get("oos") or {}).get("todos") or {}).get("base_pais"), Jsonb(info)))
        conn.execute(
            """INSERT INTO etl.setting (key, value, note) VALUES ('joint_model_diag', %s,
                   'diagnóstico do modelo conjunto; não altera score nem γ')
               ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, note = EXCLUDED.note""",
            (json.dumps({"delta_pais": delta, "altera_score": False, "altera_gamma": False}, ensure_ascii=False),))
        after = conn.execute("SELECT value FROM etl.setting WHERE key = 'league_shift_gamma'").fetchone()
        if before and after and before[0] != after[0]:
            raise RuntimeError("modelo_conjunto não pode alterar league_shift_gamma")
    log.info("modelo conjunto: %s", json.dumps(info.get("oos"), ensure_ascii=False))
    return info

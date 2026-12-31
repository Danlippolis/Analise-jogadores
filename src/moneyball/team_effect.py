"""Força do time por temporada. Diagnóstico: não altera score nem γ.

Pergunta: o salto do score mundo de quem troca de liga, depois do controle do
PR do efeito de liga, vem da força do time de origem e de destino?

Força usada: saldo de gols por jogo, padronizado dentro da liga-temporada.
O saldo existe em toda partida encerrada (`mart.team_season_result`). O xG
falta no Brasil em 2022 e é ralo na Série B em 2023–24, então entra só como
sensibilidade. Elo não entra: não há essa série no banco.

O controle do DiD é a diferença em diferenças da força do time: a variação de
quem trocou menos a variação dos controles, que também podem mudar de clube
sem mudar de liga.
"""
from __future__ import annotations

import json
import logging
import math
import random
from collections import defaultdict

import psycopg
from psycopg.types.json import Jsonb

from .league_effect import (
    BOOT, MIN_MINUTES, SEED, _attach_dln, match_controls, sense, transitions,
)
from .level import read_gamma

log = logging.getLogger(__name__)

MIN_FIT = 30
XG_SHARE = 0.8


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _corr(xs, ys):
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


def z_within(raw: dict) -> dict:
    """raw[(liga, temporada, time)] = valor. Devolve z dentro da liga-temporada."""
    by = defaultdict(list)
    for (comp, season, team), value in raw.items():
        if value is None:
            continue
        by[(comp, season)].append((team, float(value)))
    out = {}
    for (comp, season), vals in by.items():
        xs = [v for _, v in vals]
        mu = sum(xs) / len(xs)
        sd = math.sqrt(sum((x - mu) ** 2 for x in xs) / len(xs)) or 1.0
        for team, value in vals:
            out[(comp, season, team)] = (value - mu) / sd
    return out


def ols(rows, ykey, xkeys):
    """Mínimos quadrados com intercepto. Poucas linhas: None."""
    k = len(xkeys) + 1
    xtx = [[0.0] * k for _ in range(k)]
    xty = [0.0] * k
    n = 0
    for row in rows:
        xs = [1.0] + [row.get(x) for x in xkeys]
        y = row.get(ykey)
        if y is None or any(v is None for v in xs):
            continue
        n += 1
        for i in range(k):
            xty[i] += xs[i] * y
            for j in range(k):
                xtx[i][j] += xs[i] * xs[j]
    if n < MIN_FIT or n <= k:
        return None
    a = [xtx[i][:] + [xty[i]] for i in range(k)]
    for col in range(k):
        piv = max(range(col, k), key=lambda r: abs(a[r][col]))
        if abs(a[piv][col]) < 1e-12:
            return None
        a[col], a[piv] = a[piv], a[col]
        div = a[col][col]
        for j in range(col, k + 1):
            a[col][j] /= div
        for r in range(k):
            if r == col:
                continue
            fac = a[r][col]
            for j in range(col, k + 1):
                a[r][j] -= fac * a[col][j]
    coef = [a[i][k] for i in range(k)]
    return {"n": n, "intercept": coef[0], **{xkeys[i]: coef[i + 1] for i in range(len(xkeys))}}


def correlations(seasons: list[dict], names: dict | None = None) -> dict:
    names = names or {}
    out = {"geral": {}, "por_liga": {}}
    xs_l, ys_l, ys_w = [], [], []
    by = defaultdict(lambda: {"z": [], "liga": [], "mundo": []})
    for row in seasons:
        if row.get("minutes", 0) < MIN_MINUTES or row.get("z") is None:
            continue
        if row.get("liga") is None or row.get("mundo") is None:
            continue
        xs_l.append(row["z"])
        ys_l.append(row["liga"])
        ys_w.append(row["mundo"])
        bucket = by[row["comp"]]
        bucket["z"].append(row["z"])
        bucket["liga"].append(row["liga"])
        bucket["mundo"].append(row["mundo"])
    out["geral"] = {"n": len(xs_l), "liga": _r(_corr(xs_l, ys_l)), "mundo": _r(_corr(xs_l, ys_w))}
    for comp, bucket in by.items():
        out["por_liga"][names.get(comp, str(comp))] = {
            "n": len(bucket["z"]),
            "liga": _r(_corr(bucket["z"], bucket["liga"])),
            "mundo": _r(_corr(bucket["z"], bucket["mundo"])),
        }
    return out


def attach_team(matched: list[dict], strength: dict, field_rows: dict) -> list[dict]:
    """strength[(pid, season)] = z. field_rows só documenta a origem do z."""
    out = []
    for row in matched:
        z0 = strength.get((row["pid"], row["t"]))
        z1 = strength.get((row["pid"], row["t"] + 1))
        if z0 is None or z1 is None:
            continue
        ctrl = []
        for pid in row.get("ctrl_pids") or []:
            c0, c1 = strength.get((pid, row["t"])), strength.get((pid, row["t"] + 1))
            if c0 is not None and c1 is not None:
                ctrl.append(c1 - c0)
        if not ctrl:
            continue
        out.append({
            **row,
            "z0": z0, "z1": z1,
            "did_team": (z1 - z0) - (sum(ctrl) / len(ctrl)),
            "neg_mundo": -row["did_mundo"],
            "neg_liga": -row["did_liga"],
        })
    return out


def _ci(xs):
    xs = sorted(xs)
    if len(xs) < 50:
        return None
    return [_r(xs[int(0.025 * (len(xs) - 1))]), _r(xs[int(0.975 * (len(xs) - 1))])]


def fit_residual(rows: list[dict], boot: int = BOOT, seed: int = SEED) -> dict:
    """γ do residual mundo antes e depois de controlar a Δforça do time."""
    base = ols(rows, "neg_mundo", ["dln"])
    adj = ols(rows, "neg_mundo", ["dln", "did_team"])
    if not base or not adj:
        return {"n": len(rows), "gamma_base": None, "gamma_ajustado": None, "fracao": None}
    frac = None if abs(base["dln"]) < 1e-9 else 1 - adj["dln"] / base["dln"]
    by = defaultdict(list)
    for row in rows:
        by[row["pid"]].append(row)
    pids = list(by)
    rng = random.Random(seed)
    draws_base, draws_adj, draws_frac, draws_beta = [], [], [], []
    for _ in range(boot):
        sample = []
        for _pid in pids:
            sample.extend(by[rng.choice(pids)])
        b, a = ols(sample, "neg_mundo", ["dln"]), ols(sample, "neg_mundo", ["dln", "did_team"])
        if not b or not a or abs(b["dln"]) < 1e-9:
            continue
        draws_base.append(b["dln"])
        draws_adj.append(a["dln"])
        draws_beta.append(a["did_team"])
        draws_frac.append(1 - a["dln"] / b["dln"])
    base_ci = _ci(draws_base)
    interpretable = bool(base_ci and (base_ci[0] > 0 or base_ci[1] < 0))
    return {
        "n": len(rows),
        "gamma_base": _r(base["dln"]),
        "gamma_base_ic95": base_ci,
        "gamma_ajustado": _r(adj["dln"]),
        "gamma_ajustado_ic95": _ci(draws_adj),
        "beta_time": _r(adj["did_team"]),
        "beta_time_ic95": _ci(draws_beta),
        "fracao": _r(frac) if interpretable else None,
        "fracao_ic95": _ci(draws_frac) if interpretable else None,
        "fracao_interpretavel": interpretable,
        "nota_fracao": None if interpretable else
        "O residual sem controle de time já cruza zero; a fração não se lê.",
    }


def _block(row, country):
    a, b = country.get(row["c0"]), country.get(row["c1"])
    if a == "Brazil" and b == "Brazil":
        return "serie_a_b"
    if a == "Brazil" or b == "Brazil":
        return "brasil_europa"
    return "europa"


def placebo(stayers, strength, prior, rng, n_fake=400) -> dict:
    leagues = sorted({s["c0"] for s in stayers})
    if len(leagues) < 2 or len(stayers) < 40:
        return {"n": 0}
    pool = list(stayers)
    rng.shuffle(pool)
    fake = []
    for row in pool[: min(n_fake, len(pool))]:
        dest = rng.choice([lg for lg in leagues if lg != row["c0"]])
        fake.append({**row, "c1": dest})
    matched, _ = match_controls(fake, stayers)
    matched = _attach_dln(matched, prior)
    controlled = attach_team(matched, strength, {})
    fit = fit_residual(controlled, boot=120, seed=SEED + 3)
    return {
        "n": len(controlled),
        "did_mundo": _r(_mean([r["did_mundo"] for r in controlled])),
        "did_team": _r(_mean([r["did_team"] for r in controlled])),
        "gamma_base": fit.get("gamma_base"),
        "gamma_base_ic95": fit.get("gamma_base_ic95"),
        "gamma_ajustado": fit.get("gamma_ajustado"),
        "gamma_ajustado_ic95": fit.get("gamma_ajustado_ic95"),
    }


def analyze(seasons: list[dict], strength: dict, prior: dict, names: dict | None = None,
            country: dict | None = None, boot: int = BOOT, seed: int = SEED) -> dict:
    names, country = names or {}, country or {}
    rows = transitions(seasons, min_minutes=MIN_MINUTES, same_role=True)
    movers = _attach_dln([r for r in rows if r["moved"]], prior)
    stayers = [r for r in rows if not r["moved"]]
    matched, unmatched = match_controls(movers, stayers)
    matched = _attach_dln(matched, prior)
    controlled = attach_team(matched, strength, {})
    blocks = {}
    for name in ("serie_a_b", "europa", "brasil_europa"):
        sub = [r for r in controlled if _block(r, country) == name]
        blocks[name] = fit_residual(sub, boot=boot, seed=seed + 11) if len(sub) >= MIN_FIT else {"n": len(sub)}
    pairs = defaultdict(list)
    for row in controlled:
        pairs[(row["c0"], row["c1"])].append(row)
    pair_rows = []
    for (a, b), vals in sorted(pairs.items(), key=lambda kv: -len(kv[1])):
        pair_rows.append({
            "de": names.get(a, str(a)), "para": names.get(b, str(b)),
            "n": len(vals),
            "sentido": sense(prior.get(a, 1.0), prior.get(b, 1.0)),
            "did_mundo": _r(_mean([v["did_mundo"] for v in vals])),
            "did_team": _r(_mean([v["did_team"] for v in vals])),
            "z_origem": _r(_mean([v["z0"] for v in vals])),
            "z_destino": _r(_mean([v["z1"] for v in vals])),
            "amostra_pequena": len(vals) < 30,
        })
    rng = random.Random(seed + 5)
    return {
        "altera_gamma": False,
        "altera_score": False,
        "forca": "saldo de gols por jogo, z dentro da liga-temporada",
        "amostra": {
            "trocadores": len(movers), "pareados": len(matched),
            "com_forca": len(controlled), "sem_controle": unmatched,
        },
        "correlacao": correlations(seasons, names),
        "residual": fit_residual(controlled, boot=boot, seed=seed),
        "por_bloco": blocks,
        "por_par": pair_rows,
        "placebo": placebo(stayers, strength, prior, rng),
        "nota": ("Diagnóstico. Não altera league_shift_gamma nem o score. "
                 "Fração positiva: a força do time explica parte do residual. "
                 "Fração negativa: controlar o time aumenta o residual."),
    }


def strength_from_team_rows(rows: list[tuple]) -> dict:
    """rows: pid, season, comp, team, minutes, gd_per_game."""
    raw = {}
    best = {}
    for pid, season, comp, team, minutes, gd in rows:
        if gd is None or team is None:
            continue
        raw[(comp, season, team)] = float(gd)
        key = (pid, season)
        if key not in best or minutes > best[key][0]:
            best[key] = (minutes, comp, team)
    z = z_within(raw)
    out = {}
    for (pid, season), (_mins, comp, team) in best.items():
        value = z.get((comp, season, team))
        if value is not None:
            out[(pid, season)] = value
    return out


def load_strength(conn: psycopg.Connection) -> dict:
    rows = conn.execute(
        """SELECT ps.player_id, ps.season, ps.competition_id, t.name, ps.minutes,
                  r.gd_per_game::float
           FROM mart.player_season ps
           JOIN core.team t ON t.team_id = ps.main_team_id
           JOIN mart.team_season_result r ON r.team_id = ps.main_team_id
                                        AND r.competition_id = ps.competition_id
                                        AND r.season = ps.season
           WHERE ps.minutes > 0"""
    ).fetchall()
    return strength_from_team_rows(rows)


def compute(conn: psycopg.Connection) -> dict:
    before = conn.execute("SELECT value FROM etl.setting WHERE key = 'league_shift_gamma'").fetchone()
    gamma = read_gamma(conn)
    from .league_effect import league_prior, load_seasons
    prior = league_prior(conn)
    seasons, names, country = load_seasons(conn, gamma, prior)
    strength = load_strength(conn)
    info = analyze(seasons, strength, prior, names, country)
    info["gamma_atual"] = gamma
    n = info["amostra"]["com_forca"]
    value = (info.get("residual") or {}).get("fracao")
    with conn.transaction():
        conn.execute("DELETE FROM mart.predictive_check WHERE check_key = 'forca_time_temporada'")
        conn.execute(
            """INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
               VALUES ('forca_time_temporada',
                       'Força do time: fração do residual mundo explicada, sem alterar score nem γ',
                       %s, %s, %s, 'γ residual mundo sem controle de time', %s)""",
            (n, value, (info.get("residual") or {}).get("gamma_base"), Jsonb(info)))
        conn.execute(
            """INSERT INTO etl.setting (key, value, note) VALUES ('team_strength_diag', %s,
                   'diagnóstico da força do time por temporada; não altera score nem γ')
               ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, note = EXCLUDED.note""",
            (json.dumps({
                "fracao": value,
                "gamma_base": (info.get("residual") or {}).get("gamma_base"),
                "gamma_ajustado": (info.get("residual") or {}).get("gamma_ajustado"),
                "altera_gamma": False, "altera_score": False,
            }, ensure_ascii=False),))
        after = conn.execute("SELECT value FROM etl.setting WHERE key = 'league_shift_gamma'").fetchone()
        if before and after and before[0] != after[0]:
            raise RuntimeError("forca_time_temporada não pode alterar league_shift_gamma")
    log.info("força do time: %s", json.dumps(info.get("residual"), ensure_ascii=False))
    return info

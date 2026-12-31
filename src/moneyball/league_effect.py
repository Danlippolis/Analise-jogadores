"""Efeito de liga com grupo de controle. Diagnóstico: não altera γ.

Quem troca de liga costuma sair depois de uma temporada acima da média. A variação
do score no ano seguinte mistura o nível da liga nova com a volta à média. O
controle são jogadores que ficaram na liga de origem, pareados no ano t.

Pareamento: igualdade em temporada, liga de origem e função; depois vizinhos mais
próximos em σ da liga, σ do nível (sem o deslocamento γ), idade e minutos, com
cáliper. Propensity score não é o método principal: o tratamento tem vários
destinos, e um modelo errado da chance de sair esconderia desbalanceamento. Com
poucas ligas e estratos exatos, o vizinho mais próximo é transparente e o
placebo mede o que sobrar.

A escala é σ da temporada, σ = ln(s/(100−s))/1,7017, para o efeito ser
comparável ao deslocamento γ·ln(prior Opta). O γ da régua liga mede o vão de
posição relativa. O γ residual da régua mundo mede o que ainda salta no score
que alimenta o nível. Nenhum dos dois grava `league_shift_gamma`.
"""
from __future__ import annotations

import json
import logging
import math
import random
from collections import defaultdict

import psycopg
from psycopg.types.json import Jsonb

from .level import league_shift, read_gamma, sigma

log = logging.getLogger(__name__)

MIN_MINUTES = 450
K_NEIGHBORS = 3
CALIPER_SIGMA = 0.40
CALIPER_AGE = 5
GAP = 0.05
SMALL_N = 30
BOOT = 400
SEED = 20261231
MIN_FIT = 30


def to_sigma(score: float | None) -> float | None:
    return sigma(score)


def sense(prior_from: float, prior_to: float) -> str:
    if prior_to - prior_from > GAP:
        return "subiu"
    if prior_from - prior_to > GAP:
        return "desceu"
    return "mesmo_nivel"


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def _sd(xs: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    mu = _mean(xs)
    return math.sqrt(sum((x - mu) ** 2 for x in xs) / (len(xs) - 1))


def _corr(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 3:
        return None
    mx, my = _mean(xs), _mean(ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def _r(v: float | None, n: int = 3) -> float | None:
    return None if v is None else round(float(v), n)


def distance(a: dict, b: dict, use_level: bool = True) -> float:
    ds = (a["liga0"] - b["liga0"]) / 0.35
    da = (a["age"] - b["age"]) / 4.0
    dm = (math.log(max(a["m0"], 1)) - math.log(max(b["m0"], 1))) / 0.45
    parts = [ds * ds, da * da, dm * dm]
    if use_level and a.get("nivel0") is not None and b.get("nivel0") is not None:
        dn = (a["nivel0"] - b["nivel0"]) / 0.40
        parts.append(dn * dn)
    return math.sqrt(sum(parts))


def match_controls(movers: list[dict], pool: list[dict], *, k: int = K_NEIGHBORS,
                   caliper_sigma: float = CALIPER_SIGMA, use_level: bool = True) -> tuple[list[dict], int]:
    """Pareia cada trocador com até k controles. Devolve (pares, sem controle)."""
    index: dict[tuple, list[dict]] = defaultdict(list)
    for row in pool:
        index[(row["t"], row["c0"], row["r0"])].append(row)
    matched = []
    unmatched = 0
    for mover in movers:
        cands = []
        for ctrl in index.get((mover["t"], mover["c0"], mover["r0"]), []):
            if ctrl["pid"] == mover["pid"]:
                continue
            if abs(ctrl["liga0"] - mover["liga0"]) > caliper_sigma:
                continue
            if abs(ctrl["age"] - mover["age"]) > CALIPER_AGE:
                continue
            cands.append((distance(mover, ctrl, use_level), ctrl))
        cands.sort(key=lambda item: item[0])
        chosen = [ctrl for _, ctrl in cands[:k]]
        if not chosen:
            unmatched += 1
            continue
        d_liga_c = _mean([c["liga1"] - c["liga0"] for c in chosen])
        d_mundo_c = _mean([c["mundo1"] - c["mundo0"] for c in chosen])
        matched.append({
            **mover,
            "n_ctrl": len(chosen),
            "ctrl_pids": [c["pid"] for c in chosen],
            "did_liga": (mover["liga1"] - mover["liga0"]) - d_liga_c,
            "did_mundo": (mover["mundo1"] - mover["mundo0"]) - d_mundo_c,
            "raw_liga": mover["liga1"] - mover["liga0"],
            "ctrl_liga": d_liga_c,
            "base_gap": mover["liga0"] - _mean([c["liga0"] for c in chosen]),
            "age_gap": mover["age"] - _mean([c["age"] for c in chosen]),
        })
    return matched, unmatched


def _ols_gamma(rows: list[dict], field: str) -> float | None:
    """γ em −DiD = γ · Δln(prior), sem intercepto. Vão zero quando a liga não muda."""
    num = den = 0.0
    n = 0
    for row in rows:
        dln = row["dln"]
        if abs(dln) < 1e-9:
            continue
        num += dln * (-row[field])
        den += dln * dln
        n += 1
    if n < MIN_FIT or den <= 0:
        return None
    return num / den


def _pair_table(matched: list[dict], prior: dict, names: dict) -> list[dict]:
    by = defaultdict(list)
    for row in matched:
        by[(row["c0"], row["c1"])].append(row)
    out = []
    for (a, b), rows in sorted(by.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        dln = math.log(prior.get(b, 1.0)) - math.log(prior.get(a, 1.0))
        dl = [r["did_liga"] for r in rows]
        dw = [r["did_mundo"] for r in rows]
        n = len(rows)
        se_l = (_sd(dl) / math.sqrt(n)) if n >= 2 and _sd(dl) is not None else None
        se_w = (_sd(dw) / math.sqrt(n)) if n >= 2 and _sd(dw) is not None else None
        out.append({
            "de": a, "para": b,
            "de_nome": names.get(a, str(a)), "para_nome": names.get(b, str(b)),
            "sentido": sense(prior.get(a, 1.0), prior.get(b, 1.0)),
            "n": n, "amostra_pequena": n < SMALL_N,
            "dln_prior": _r(dln, 4),
            "did_liga": _r(_mean(dl)),
            "ic_liga": None if se_l is None else [_r(_mean(dl) - 1.96 * se_l), _r(_mean(dl) + 1.96 * se_l)],
            "did_mundo": _r(_mean(dw)),
            "ic_mundo": None if se_w is None else [_r(_mean(dw) - 1.96 * se_w), _r(_mean(dw) + 1.96 * se_w)],
            "gamma_liga": None if abs(dln) < 1e-6 else _r(-_mean(dl) / dln, 2),
            "gamma_mundo": None if abs(dln) < 1e-6 else _r(-_mean(dw) / dln, 2),
        })
    return out


def _sense_table(matched: list[dict], prior: dict) -> dict:
    by = defaultdict(list)
    for row in matched:
        by[sense(prior.get(row["c0"], 1.0), prior.get(row["c1"], 1.0))].append(row)
    out = {}
    for name, rows in by.items():
        dl = [r["did_liga"] for r in rows]
        dw = [r["did_mundo"] for r in rows]
        n = len(rows)
        se_l = (_sd(dl) / math.sqrt(n)) if n >= 2 and _sd(dl) else None
        se_w = (_sd(dw) / math.sqrt(n)) if n >= 2 and _sd(dw) else None
        out[name] = {
            "n": n,
            "did_liga": _r(_mean(dl)),
            "ic_liga": None if se_l is None else [_r(_mean(dl) - 1.96 * se_l), _r(_mean(dl) + 1.96 * se_l)],
            "did_mundo": _r(_mean(dw)),
            "ic_mundo": None if se_w is None else [_r(_mean(dw) - 1.96 * se_w), _r(_mean(dw) + 1.96 * se_w)],
            "raw_liga": _r(_mean([r["raw_liga"] for r in rows])),
        }
    return out


def _symmetry(pairs: list[dict]) -> dict:
    index = {(p["de"], p["para"]): p for p in pairs}
    seen = set()
    rows = []
    for p in pairs:
        key = (p["de"], p["para"])
        rev = (p["para"], p["de"])
        if key in seen or rev not in index:
            continue
        seen.add(key)
        seen.add(rev)
        other = index[rev]
        soma = None
        if p["did_liga"] is not None and other["did_liga"] is not None:
            soma = p["did_liga"] + other["did_liga"]
        rows.append({
            "par": f"{p['de_nome']}↔{p['para_nome']}",
            "n": [p["n"], other["n"]],
            "did_liga": [p["did_liga"], other["did_liga"]],
            "soma": _r(soma),
            "amostra_pequena": p["amostra_pequena"] or other["amostra_pequena"],
        })
    somas = [abs(r["soma"]) for r in rows if r["soma"] is not None and not r["amostra_pequena"]]
    return {"pares": rows, "media_abs_soma": _r(_mean(somas)) if somas else None}


def _block(pair: dict, country: dict) -> str:
    a, b = country.get(pair["de"]), country.get(pair["para"])
    if a == "Brazil" and b == "Brazil":
        return "serie_a_b"
    if a == "Brazil" or b == "Brazil":
        return "brasil_europa"
    return "entre_europeias"


def _linearity(pairs: list[dict], field: str, country: dict | None = None) -> dict:
    country = country or {}
    usable = [p for p in pairs if p["n"] >= 15 and p["dln_prior"] and abs(p["dln_prior"]) >= 0.02
              and p[field] is not None]
    xs = [p["dln_prior"] for p in usable]
    ys = [-p[field] for p in usable]
    slope = None
    if len(usable) >= 3:
        mx, my = _mean(xs), _mean(ys)
        den = sum((x - mx) ** 2 for x in xs)
        if den > 0:
            slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
    groups = {"serie_a_b": [], "brasil_europa": [], "entre_europeias": []}
    for p in usable:
        groups[_block(p, country)].append(p)
    por_bloco = {}
    for name, rows in groups.items():
        if len(rows) >= 2:
            por_bloco[name] = {"pares": len(rows),
                               "correlacao": _r(_corr([p["dln_prior"] for p in rows], [-p[field] for p in rows]))}
        else:
            por_bloco[name] = {"pares": len(rows), "correlacao": None}
    return {
        "pares": len(usable),
        "correlacao": _r(_corr(xs, ys)),
        "inclinacao": _r(slope, 2),
        "por_bloco": por_bloco,
    }


def _bootstrap(matched: list[dict], field: str, reps: int, seed: int) -> dict | None:
    point = _ols_gamma(matched, field)
    if point is None:
        return None
    by_pid = defaultdict(list)
    for row in matched:
        by_pid[row["pid"]].append(row)
    pids = list(by_pid)
    rng = random.Random(seed)
    draws = []
    for _ in range(reps):
        sample = []
        for _pid in pids:
            sample.extend(by_pid[rng.choice(pids)])
        g = _ols_gamma(sample, field)
        if g is not None:
            draws.append(g)
    if len(draws) < 50:
        return {"gamma": _r(point, 3), "n_boot": len(draws)}
    draws.sort()
    lo = draws[int(0.025 * (len(draws) - 1))]
    hi = draws[int(0.975 * (len(draws) - 1))]
    return {"gamma": _r(point, 3), "ic95": [_r(lo, 3), _r(hi, 3)], "n_boot": len(draws),
            "ep": _r(_sd(draws), 3)}


def _placebo(stayers: list[dict], prior: dict, rng: random.Random, n_fake: int = 400) -> dict:
    leagues = sorted({s["c0"] for s in stayers})
    if len(leagues) < 2 or len(stayers) < 40:
        return {"n": 0, "nota": "poucos jogadores para o placebo"}
    pool = list(stayers)
    rng.shuffle(pool)
    fake = []
    for row in pool[: min(n_fake, len(pool))]:
        dest = rng.choice([lg for lg in leagues if lg != row["c0"]])
        fake.append({**row, "c1": dest})
    matched, unmatched = match_controls(fake, stayers)
    if not matched:
        return {"n": 0, "sem_controle": unmatched}
    by = defaultdict(list)
    for row in matched:
        by[sense(prior.get(row["c0"], 1.0), prior.get(row["c1"], 1.0))].append(row["did_liga"])
    return {
        "n": len(matched),
        "sem_controle": unmatched,
        "did_liga": _r(_mean([r["did_liga"] for r in matched])),
        "did_mundo": _r(_mean([r["did_mundo"] for r in matched])),
        "por_sentido": {k: {"n": len(v), "did_liga": _r(_mean(v))} for k, v in by.items()},
        "nota": "Falsos trocadores entre quem ficou. Efeito perto de zero indica que o pareamento não inventa vão.",
    }


def transitions(seasons: list[dict], min_minutes: int = MIN_MINUTES, same_role: bool = True) -> list[dict]:
    """seasons: uma linha por jogador × temporada na liga de mais minutos."""
    by = {(r["pid"], r["season"]): r for r in seasons}
    out = []
    for row in seasons:
        nxt = by.get((row["pid"], row["season"] + 1))
        if not nxt:
            continue
        if row["minutes"] < min_minutes or nxt["minutes"] < min_minutes:
            continue
        if row.get("liga") is None or nxt.get("liga") is None:
            continue
        if row.get("mundo") is None or nxt.get("mundo") is None:
            continue
        if row.get("role") in ("gk", "GK") or nxt.get("role") in ("gk", "GK"):
            continue
        if same_role and row["role"] != nxt["role"]:
            continue
        out.append({
            "pid": row["pid"], "t": row["season"],
            "c0": row["comp"], "c1": nxt["comp"],
            "r0": row["role"], "r1": nxt["role"],
            "m0": row["minutes"], "m1": nxt["minutes"],
            "age": row["age"] if row.get("age") is not None else 26,
            "liga0": row["liga"], "liga1": nxt["liga"],
            "mundo0": row["mundo"], "mundo1": nxt["mundo"],
            "nivel0": row.get("nivel"),
            "moved": row["comp"] != nxt["comp"],
            "same_role": row["role"] == nxt["role"],
        })
    return out


def _attach_dln(rows: list[dict], prior: dict) -> list[dict]:
    out = []
    for row in rows:
        p0, p1 = prior.get(row["c0"], 1.0), prior.get(row["c1"], 1.0)
        if p0 <= 0 or p1 <= 0:
            continue
        out.append({**row, "dln": math.log(p1) - math.log(p0)})
    return out


def analyze(seasons: list[dict], prior: dict, names: dict | None = None, *,
            min_minutes: int = MIN_MINUTES, k: int = K_NEIGHBORS,
            caliper_sigma: float = CALIPER_SIGMA, use_level: bool = True,
            same_role: bool = True, boot: int = BOOT, seed: int = SEED,
            current_gamma: float = 2.0, country: dict | None = None) -> dict:
    """Estima o efeito e o γ. Não devolve ordem para gravar league_shift_gamma."""
    names = names or {}
    rows = transitions(seasons, min_minutes=min_minutes, same_role=same_role)
    movers = _attach_dln([r for r in rows if r["moved"]], prior)
    stayers = [r for r in rows if not r["moved"]]
    matched, unmatched = match_controls(movers, stayers, k=k, caliper_sigma=caliper_sigma, use_level=use_level)
    matched = _attach_dln(matched, prior)
    pairs = _pair_table(matched, prior, names)
    gamma_liga = _bootstrap(matched, "did_liga", boot, seed)
    gamma_mundo = _bootstrap(matched, "did_mundo", boot, seed + 1)
    # O nível soma γ·ln(prior) em cima do score mundo. O residual dessa régua é o que ainda falta.
    # Residual negativo: a régua mundo já deixa a liga fraca abaixo do que o jogador rende ao sair.
    # γ fica travado em ≥ 0, então a proposta não passa de zero nesse caso.
    residual = None if not gamma_mundo else gamma_mundo["gamma"]
    proposto = None if residual is None else max(0.0, residual)
    rng = random.Random(seed + 7)
    uncontrolled = [r for r in movers]
    old = _ols_gamma([{**r, "did_liga": r["liga1"] - r["liga0"], "did_mundo": r["mundo1"] - r["mundo0"]}
                      for r in uncontrolled], "did_liga")
    balance = {
        "n_pareados": len(matched),
        "sem_controle": unmatched,
        "controles_medios": _r(_mean([r["n_ctrl"] for r in matched]), 2),
        "vies_sigma_liga": _r(_mean([r["base_gap"] for r in matched])),
        "vies_idade": _r(_mean([r["age_gap"] for r in matched]), 2),
    }
    return {
        "altera_gamma": False,
        "gamma_atual": current_gamma,
        "minutos": min_minutes,
        "pareamento": {
            "metodo": "igualdade em temporada, liga de origem e função; vizinhos mais próximos",
            "k": k, "caliper_sigma": caliper_sigma, "caliper_idade": CALIPER_AGE,
            "usa_nivel": use_level, "mesma_funcao": same_role,
            "porque": ("Propensity score exigiria um modelo da chance de ir a cada destino. "
                       "Os estratos exatos já separam liga, ano e função; o vizinho mais próximo "
                       "equilibra score, idade e minutos, que puxam a volta à média."),
        },
        "amostra": {
            "transicoes": len(rows), "trocadores": len(movers), "ficaram": len(stayers),
            "pareados": len(matched), "sem_controle": unmatched,
        },
        "balanceamento": balance,
        "por_sentido": _sense_table(matched, prior),
        "por_par": pairs,
        "gamma_liga": gamma_liga,
        "gamma_mundo_residual": gamma_mundo,
        "gamma_proposto": None if proposto is None else _r(proposto, 3),
        "gamma_proposto_ic95": None if not gamma_mundo else [max(0.0, gamma_mundo["ic95"][0]),
                                                            max(0.0, gamma_mundo["ic95"][1])]
        if gamma_mundo.get("ic95") else None,
        "gamma_sem_controle": _r(old, 3),
        "linearidade_liga": _linearity(pairs, "did_liga", country),
        "linearidade_mundo": _linearity(pairs, "did_mundo", country),
        "simetria": _symmetry(pairs),
        "placebo": _placebo(stayers, prior, rng),
        "nota": ("Diagnóstico. γ proposto não substitui league_shift_gamma. "
                 "γ da liga é o vão de posição relativa. γ residual da régua mundo é o salto "
                 "que ainda resta no score que alimenta o nível. γ continua ≥ 0."),
    }


def sensitivity(seasons: list[dict], prior: dict, names: dict | None = None, current_gamma: float = 2.0,
                country: dict | None = None) -> dict:
    specs = {
        "base": dict(min_minutes=450, k=3, caliper_sigma=0.40, use_level=True, same_role=True),
        "um_vizinho": dict(min_minutes=450, k=1, caliper_sigma=0.40, use_level=True, same_role=True),
        "caliper_025": dict(min_minutes=450, k=3, caliper_sigma=0.25, use_level=True, same_role=True),
        "sem_nivel": dict(min_minutes=450, k=3, caliper_sigma=0.40, use_level=False, same_role=True),
        "minutos_900": dict(min_minutes=900, k=3, caliper_sigma=0.40, use_level=True, same_role=True),
        "inclui_mudanca_funcao": dict(min_minutes=450, k=3, caliper_sigma=0.40, use_level=True, same_role=False),
    }
    out = {}
    for name, kw in specs.items():
        res = analyze(seasons, prior, names, boot=80, current_gamma=current_gamma, country=country, **kw)
        out[name] = {
            "pareados": res["amostra"]["pareados"],
            "gamma_liga": None if not res["gamma_liga"] else res["gamma_liga"].get("gamma"),
            "gamma_mundo_residual": None if not res["gamma_mundo_residual"] else res["gamma_mundo_residual"].get("gamma"),
            "subiu_liga": (res["por_sentido"].get("subiu") or {}).get("did_liga"),
            "desceu_liga": (res["por_sentido"].get("desceu") or {}).get("did_liga"),
        }
    return out


def seasons_from_rows(rows: list[tuple], gamma: float, prior: dict) -> list[dict]:
    """rows: pid, comp, season, minutes, role, score_liga, score_mundo, age, level."""
    best = {}
    for pid, comp, season, minutes, role, score, score_adj, age, level in rows:
        key = (pid, season)
        cur = best.get(key)
        if cur is None or minutes > cur["minutes"]:
            nivel = None
            if level is not None:
                nivel = float(level) - league_shift(gamma, prior.get(comp, 1.0))
            best[key] = {
                "pid": pid, "comp": comp, "season": season, "minutes": minutes or 0,
                "role": role, "liga": to_sigma(score), "mundo": to_sigma(score_adj),
                "age": age, "nivel": nivel,
            }
    return list(best.values())


def load_seasons(conn: psycopg.Connection, gamma: float, prior: dict) -> tuple[list[dict], dict, dict]:
    rows = conn.execute(
        """SELECT c.player_id, c.competition_id, c.season, c.minutes, c.position_group,
                  f.score::float, f.score_adj::float,
                  CASE WHEN c.birth_date IS NULL THEN NULL
                       ELSE c.season - extract(year FROM c.birth_date)::int END,
                  lv.level::float
           FROM mart.player_card c
           JOIN mart.player_score_final f USING (player_id, competition_id, season)
           LEFT JOIN mart.player_level lv ON lv.player_id = c.player_id
                                        AND lv.competition_id = c.competition_id
                                        AND lv.season = c.season
                                        AND lv.role = c.position_group
           WHERE c.minutes > 0 AND c.position_group NOT IN ('gk', 'GK')"""
    ).fetchall()
    names, country = {}, {}
    for cid, name, ctry in conn.execute("SELECT competition_id, name, country FROM core.competition"):
        country[cid] = ctry
        names[cid] = f"{name} ({ctry})" if ctry else name
    return seasons_from_rows(rows, gamma, prior), names, country


def league_prior(conn: psycopg.Connection) -> dict[int, float]:
    return {cid: float(p) for cid, p in conn.execute(
        """SELECT cl.competition_id, coalesce(cs.strength_prior, cl.strength, 1)
           FROM mart.competition_level cl
           LEFT JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition'
                                       AND x.internal_id = cl.competition_id
           LEFT JOIN mart.competition_strength cs ON cs.source = x.source AND cs.external_id = x.external_id""")}


def compute(conn: psycopg.Connection) -> dict:
    """Grava o diagnóstico. Não altera league_shift_gamma."""
    before = conn.execute("SELECT value FROM etl.setting WHERE key = 'league_shift_gamma'").fetchone()
    gamma = read_gamma(conn)
    prior = league_prior(conn)
    seasons, names, country = load_seasons(conn, gamma, prior)
    info = analyze(seasons, prior, names, current_gamma=gamma, boot=BOOT, country=country)
    info["sensibilidade"] = sensitivity(seasons, prior, names, current_gamma=gamma, country=country)
    n = info["amostra"]["pareados"]
    value = None if not info["gamma_liga"] else info["gamma_liga"].get("gamma")
    with conn.transaction():
        conn.execute("DELETE FROM mart.predictive_check WHERE check_key = 'efeito_liga_controle'")
        conn.execute(
            """INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
               VALUES ('efeito_liga_controle',
                       'Efeito de liga com controle: γ da régua liga, sem alterar o γ em uso',
                       %s, %s, %s, 'γ em uso no nível', %s)""",
            (n, value, gamma, Jsonb(info)))
        conn.execute(
            """INSERT INTO etl.setting (key, value, note) VALUES ('league_shift_gamma_hat', %s,
                   'γ estimado com grupo de controle; proposta apenas, não substitui league_shift_gamma')
               ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, note = EXCLUDED.note""",
            (json.dumps({
                "gamma_liga": info["gamma_liga"],
                "gamma_mundo_residual": info["gamma_mundo_residual"],
                "gamma_proposto": info["gamma_proposto"],
                "gamma_proposto_ic95": info["gamma_proposto_ic95"],
                "gamma_atual": gamma,
                "altera_gamma": False,
            }, ensure_ascii=False),))
        after = conn.execute("SELECT value FROM etl.setting WHERE key = 'league_shift_gamma'").fetchone()
        if before and after and before[0] != after[0]:
            raise RuntimeError("efeito_liga_controle não pode alterar league_shift_gamma")
    log.info("efeito de liga com controle: %s", json.dumps({
        "pareados": n, "gamma_liga": value, "gamma_proposto": info["gamma_proposto"],
        "gamma_atual": gamma}, ensure_ascii=False))
    return info

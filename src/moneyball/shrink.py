"""Quanto cada métrica precisa de amostra para valer: o K da puxada para a média, medido nos dados.

O valor que entra nos percentis é uma média ponderada entre o número do jogador e a média da função:

    valor_modelo = (valor × n + média × K) / (n + K)        n = minutos (métricas por 90) ou tentativas (taxas)

K é o tamanho de amostra em que o número do jogador e a média valem o mesmo. Ele sai da comparação entre duas
variâncias, dentro de cada competição e temporada (para a diferença entre ligas não contar como talento):

  * a observada: quanto o número dos jogadores varia em torno da média da função;
  * a do acaso: quanto ele variaria só por sorte, dado o tamanho da amostra de cada um.
    Contagens por 90 (gols, desarmes...) seguem Poisson: variância = taxa média × 90 / minutos.
    Taxas (duelos ganhos %, conversão...) seguem binomial: variância = p × (1 − p) / tentativas.

    sinal² = observada − acaso          K = (acaso de uma unidade de amostra) / sinal²

Métrica muito ruidosa (sinal pequeno) ganha K alto e fica perto da média até o jogador ter muita amostra;
métrica estável ganha K baixo.

Quando há jogo a jogo (core.player_match_stats), o acaso é medido direto, sem supor Poisson ou binomial:
os jogos de cada jogador são divididos em duas metades alternadas (1º, 3º, 5º... contra 2º, 4º, 6º...).
O que se repete entre as metades é o jogador (covariância entre elas = sinal²); a diferença entre as
metades é o acaso. Isso já inclui o fato de uns jogos terem mais ação que outros, que o Poisson ignora.
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict

import psycopg

log = logging.getLogger(__name__)

MIN_MINUTES = 270      # quem entra na medição (3 jogos): abaixo disso o número é quase só acaso
MIN_ROWS = 40          # jogadores-temporada por função; abaixo disso vale o K de todas as funções juntas
BOUNDS = {"minutes": (90.0, 4000.0), "attempts": (3.0, 1000.0)}
PADJ = ("tackles90", "interceptions90", "blocks90", "recoveries90")  # mesmas do ajuste de posse (012)
CHANGE = 0.05          # mudança relativa de K que justifica recalcular o mart


def _padj(possession):
    return 1.0 if possession is None else 2 / (1 + math.exp(-0.1 * (float(possession) - 50)))


def estimate(rows: list[dict], basis: str) -> dict | None:
    """rows: dicts com cs (competição, temporada), e para minutos: value, value_padj, minutes, padj;
    para tentativas: succ, att. Devolve {k, signal_sd, rows} ou None se não houver como medir."""
    if len(rows) < 3:
        return None
    by_cs = defaultdict(list)
    for r in rows:
        by_cs[r["cs"]].append(r)
    dev2, noise, unit = [], [], []
    for grp in by_cs.values():
        if len(grp) < 2:
            continue
        if basis == "minutes":
            mins = sum(r["minutes"] for r in grp)
            lam = sum(r["value"] * r["minutes"] for r in grp) / mins          # taxa crua (contagem por 90)
            mu = sum(r["value_padj"] * r["minutes"] for r in grp) / mins      # média do valor tratado
            for r in grp:
                per90 = lam * r["padj"] ** 2                                  # variância do acaso em 90 min
                dev2.append((r["value_padj"] - mu) ** 2)
                noise.append(per90 * 90 / r["minutes"])
                unit.append(per90)
        else:
            p = sum(r["succ"] for r in grp) / sum(r["att"] for r in grp)
            for r in grp:
                dev2.append((r["succ"] / r["att"] - p) ** 2)
                noise.append(p * (1 - p) / r["att"])
                unit.append(p * (1 - p))
    if len(dev2) < 3:
        return None
    n = len(dev2)
    signal2 = sum(dev2) / n - sum(noise) / n
    lo, hi = BOUNDS[basis]
    unit_noise = sum(unit) / n
    if unit_noise <= 0:
        return None
    if signal2 <= 0:
        k = hi
    else:
        k = min(hi, max(lo, unit_noise / signal2 * (90 if basis == "minutes" else 1)))
    return {"k": round(k, 1), "signal_sd": round(math.sqrt(max(signal2, 0)), 5), "rows": n}


# métricas por partida: contagem (numerador, denominador=None) ou taxa (acertos, tentativas)
MATCH_METRICS = {
    "goals90": lambda r: (r["goals"], None), "np_goals90": lambda r: (r["goals"] - r["pen_scored"], None),
    "assists90": lambda r: (r["assists"], None), "ga90": lambda r: (r["goals"] + r["assists"], None),
    "shots90": lambda r: (r["shots"], None), "shots_on90": lambda r: (r["shots_on"], None),
    "key_passes90": lambda r: (r["key_passes"], None), "passes90": lambda r: (r["passes"], None),
    "tackles90": lambda r: (r["tackles"], None), "interceptions90": lambda r: (r["interceptions"], None),
    "blocks90": lambda r: (r["blocks"], None), "recoveries90": lambda r: (r["tackles"] + r["interceptions"], None),
    "duels_won90": lambda r: (r["duels_won"], None), "dribbles90": lambda r: (r["dribbles_won"], None),
    "fouls_drawn90": lambda r: (r["fouls_drawn"], None), "fouls_committed90": lambda r: (r["fouls_committed"], None),
    "cards90": lambda r: (r["yellow"] + 2 * r["red"], None),
    "shot_on_pct": lambda r: (r["shots_on"], r["shots"]), "conversion": lambda r: (r["goals"], r["shots"]),
    "duel_pct": lambda r: (r["duels_won"], r["duels"]), "dribble_pct": lambda r: (r["dribbles_won"], r["dribbles"]),
}
GK_METRICS = {
    "saves90": lambda r: (r["saves"], None), "conceded90": lambda r: (r["conceded"], None),
    "save_pct": lambda r: (r["saves"], r["saves"] + r["conceded"]),
}
HALF_MIN_MINUTES = 180  # cada metade precisa de pelo menos 2 jogos completos


def split_half(conn: psycopg.Connection) -> dict:
    """K de cada (função, métrica) pelas duas metades dos jogos. Devolve {(função, métrica): (base, estimativa)}."""
    cols = ("goals", "pen_scored", "assists", "shots", "shots_on", "key_passes", "passes", "tackles", "interceptions",
            "blocks", "duels", "duels_won", "dribbles", "dribbles_won", "fouls_drawn", "fouls_committed", "yellow",
            "red", "saves", "conceded")
    halves: dict = {}   # (jogador, competição, temporada) -> [função, [minutos, {métrica: [num, den]}] × 2]
    for row in conn.execute(
            f"""SELECT ms.player_id, f.competition_id, f.season, g.position_group, ms.minutes,
                       {", ".join(f"coalesce(ms.{c}, 0)" for c in cols)}
                FROM core.player_match_stats ms
                JOIN core.fixture f USING (fixture_id)
                JOIN mart.player_group g ON g.player_id = ms.player_id AND g.competition_id = f.competition_id
                                        AND g.season = f.season
                WHERE ms.minutes > 0
                ORDER BY ms.player_id, f.competition_id, f.season, f.kickoff, f.fixture_id"""):
        key, group, mins = row[:3], row[3], row[4]
        r = dict(zip(cols, row[5:]))
        h = halves.setdefault(key, [group, [0, {}], [0, {}], 0])
        side = h[1 + h[3] % 2]
        h[3] += 1
        side[0] += mins
        defs = {**MATCH_METRICS, **(GK_METRICS if group in ("gk", "GK") else {})}
        for metric, fn in defs.items():
            num, den = fn(r)
            acc = side[1].setdefault(metric, [0, 0])
            acc[0] += num
            acc[1] += den or 0
    rows: dict = defaultdict(list)   # (função, métrica, base) -> linhas com as duas metades
    for (pid, comp, season), (group, a, b, _) in halves.items():
        if a[0] < HALF_MIN_MINUTES or b[0] < HALF_MIN_MINUTES:
            continue
        for metric in a[1]:
            (n1, d1), (n2, d2) = a[1][metric], b[1].get(metric, [0, 0])
            if metric in ("shot_on_pct", "conversion", "duel_pct", "dribble_pct", "save_pct"):
                if 0 < d1 and 0 < d2 and n1 <= d1 and n2 <= d2:
                    rows[(group, metric, "attempts")].append(((comp, season), n1, d1, n2, d2))
            else:
                rows[(group, metric, "minutes")].append(((comp, season), n1, a[0], n2, b[0]))
    out = {}
    for (group, metric, basis), rs in rows.items():
        if len(rs) < MIN_ROWS:
            continue
        by_cs = defaultdict(list)
        for r in rs:
            by_cs[r[0]].append(r)
        cov = noise = unit = 0.0
        n = 0
        for grp in by_cs.values():
            if len(grp) < 3:
                continue
            m1 = sum(r[1] for r in grp) / sum(r[2] for r in grp)
            m2 = sum(r[3] for r in grp) / sum(r[4] for r in grp)
            scale = 90 if basis == "minutes" else 1
            for _, x1, e1, x2, e2 in grp:
                d1, d2 = scale * (x1 / e1 - m1), scale * (x2 / e2 - m2)
                cov += d1 * d2
                noise += (d1 - d2) ** 2
                unit += (90 / e1 + 90 / e2) if basis == "minutes" else (1 / e1 + 1 / e2)
                n += 1
        if n < MIN_ROWS or unit <= 0:
            continue
        signal2, per_unit = cov / n, noise / unit
        lo, hi = BOUNDS[basis]
        k = hi if signal2 <= 0 else min(hi, max(lo, per_unit / signal2 * (90 if basis == "minutes" else 1)))
        out[(group, metric)] = (basis, {"k": round(k, 1), "signal_sd": round(math.sqrt(max(signal2, 0)), 5), "rows": n})
    return out


def fit_shrink(conn: psycopg.Connection) -> dict:
    """Mede K por função e métrica e grava em mart.metric_shrink. Usa os números brutos do mart (que não
    dependem de K). Devolve {"changed": bool, "fitted": n}."""
    data = defaultdict(list)       # (group, metric, basis) -> rows
    for group, metric, comp, season, value, value_padj, possession, succ, att, minutes in conn.execute(
            """SELECT g.position_group, pm.metric, pm.competition_id, pm.season, pm.value::float, pm.value_padj::float,
                      pm.possession, pm.succ::float, pm.att::float, ps.minutes
               FROM mart.player_metric pm
               JOIN mart.player_season ps USING (player_id, competition_id, season)
               JOIN mart.player_group g USING (player_id, competition_id, season)
               JOIN mart.metric_def d USING (metric)
               WHERE ps.minutes >= %s AND d.kind IN ('per90', 'rate')""", (MIN_MINUTES,)):
        if att is not None:
            if att <= 0 or succ > att:   # mais acertos que tentativas: erro de dado
                continue
            data[(group, metric, "attempts")].append({"cs": (comp, season), "succ": succ, "att": att})
        else:
            data[(group, metric, "minutes")].append({
                "cs": (comp, season), "value": value, "value_padj": value_padj, "minutes": float(minutes),
                "padj": _padj(possession) if metric in PADJ else 1.0})
    if not data:
        log.info("encolhimento: sem dados para medir K")
        return {"changed": False, "fitted": 0}

    pooled_rows = defaultdict(list)
    for (group, metric, basis), rows in data.items():
        pooled_rows[(metric, basis)].extend({**r, "cs": (group, *r["cs"])} for r in rows)
    pooled = {key: estimate(rows, key[1]) for key, rows in pooled_rows.items()}

    out = {}
    for (group, metric, basis), rows in data.items():
        own = estimate(rows, basis) if len(rows) >= MIN_ROWS else None
        est, is_pooled = (own, False) if own else (pooled.get((metric, basis)), True)
        if est:
            out[(group, metric)] = (basis, est, is_pooled)

    # com jogo a jogo, a medição pelas metades substitui a de Poisson/binomial onde houver jogadores suficientes
    method = {key: "poisson" for key in out}
    for key, (basis, est) in split_half(conn).items():
        if key in out and out[key][0] == basis:
            out[key] = (basis, est, False)
            method[key] = "split_half"

    old = {(g, m): float(k) for g, m, k in conn.execute("SELECT position_group, metric, k FROM mart.metric_shrink")}
    changed = set(old) != set(out) or any(abs(out[key][1]["k"] / old[key] - 1) > CHANGE for key in out)
    with conn.transaction():
        conn.execute("DELETE FROM mart.metric_shrink")
        for (group, metric), (basis, est, is_pooled) in out.items():
            conn.execute("""INSERT INTO mart.metric_shrink (position_group, metric, basis, k, signal_sd, rows_used, pooled, method)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                         (group, metric, basis, est["k"], est["signal_sd"], est["rows"], is_pooled, method[(group, metric)]))
    sample = {m: est["k"] for (g, m), (_, est, _) in out.items() if g == "st"}
    halves = sum(1 for v in method.values() if v == "split_half")
    log.info("encolhimento: K medido para %s pares função × métrica (%s pelas metades dos jogos; centroavante: %s)",
             len(out), halves, sample)
    return {"changed": changed, "fitted": len(out)}

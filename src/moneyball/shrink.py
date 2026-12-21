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
métrica estável ganha K baixo. Limitação: Poisson e binomial supõem jogos parecidos entre si. Na vida real
uns jogos têm mais ação que outros, então o acaso de verdade é um pouco maior e o K medido sai um pouco baixo.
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

    old = {(g, m): float(k) for g, m, k in conn.execute("SELECT position_group, metric, k FROM mart.metric_shrink")}
    changed = set(old) != set(out) or any(abs(out[key][1]["k"] / old[key] - 1) > CHANGE for key in out)
    with conn.transaction():
        conn.execute("DELETE FROM mart.metric_shrink")
        for (group, metric), (basis, est, is_pooled) in out.items():
            conn.execute("""INSERT INTO mart.metric_shrink (position_group, metric, basis, k, signal_sd, rows_used, pooled)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                         (group, metric, basis, est["k"], est["signal_sd"], est["rows"], is_pooled))
    sample = {m: est["k"] for (g, m), (_, est, _) in out.items() if g == "st"}
    log.info("encolhimento: K medido para %s pares função × métrica (centroavante: %s)", len(out), sample)
    return {"changed": changed, "fitted": len(out)}
